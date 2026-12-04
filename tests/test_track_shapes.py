"""Crate-list waveform preview and sound-shape sort (#541).

Waveforms are synthetic SWF1 bodies written into a temporary cache. The live
Serato library is not opened, and no audio file or database is written.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import numpy as np

import app_config
import audio_stream
import error_codes
import library
import server
import track_shapes
import waveform
from tests.fixture import TempLibrary, open_database

ROOT = Path(__file__).resolve().parents[1]


def _body(envelope: list[float], *, bass: float = 1.0, seconds: float = 8.0) -> bytes:
    """Return a real SWF1 body for a tone whose loudness follows ``envelope``."""
    rate = waveform.ANALYZE_RATE
    total = int(rate * seconds)
    t = np.arange(total) / rate
    steps = np.interp(np.linspace(0, len(envelope) - 1, total), range(len(envelope)), envelope)
    tone = bass * np.sin(2 * np.pi * 80 * t) + (1 - bass) * np.sin(2 * np.pi * 3000 * t)
    return waveform.analyze_samples((0.8 * steps * tone).astype(np.float64), rate)


BUILD = _body([1, 1, 1, 1, 1, 1, 1, 1])
BUILD_LIKE = _body([0.95, 1, 1, 1, 0.95, 1, 1, 1])
INTRO = _body([0.05, 0.05, 0.05, 0.05, 1, 1, 1, 1], bass=0.2)
QUIET_HIGH = _body([0.3, 0.3, 0.3, 0.3, 0.3, 0.3, 0.3, 0.3], bass=0.0)


class ThumbTests(unittest.TestCase):
    def test_thumb_has_the_requested_bars_and_duration(self) -> None:
        body = track_shapes.thumb(INTRO, points=16)
        self.assertTrue(body["available"])
        self.assertEqual(body["duration_ms"], 8000)
        points = body["points"]
        assert isinstance(points, list)
        self.assertEqual(len(points), 16)
        self.assertLess(points[0], points[-1])
        self.assertTrue(all(0 <= value <= 255 for value in points))

    def test_no_cache_means_no_thumb(self) -> None:
        self.assertEqual(track_shapes.thumb(None), {"available": False, "duration_ms": 0, "points": []})
        self.assertFalse(track_shapes.thumb(b"SWF1 damaged")["available"])

    def test_thumb_for_reads_the_cache_and_never_decodes(self) -> None:
        with tempfile.TemporaryDirectory() as config, tempfile.TemporaryDirectory() as music:
            with mock.patch.dict(os.environ, {app_config.CONFIG_ENV: config}):
                audio = Path(music) / "song.mp3"
                audio.write_bytes(b"not decoded")
                with mock.patch.object(waveform, "load", side_effect=AssertionError("decoded")):
                    self.assertFalse(track_shapes.thumb_for(audio)["available"])
                    info = audio.lstat()
                    key = waveform.cache_key(audio, info.st_size, info.st_mtime_ns, waveform.ANALYZER_VERSION)
                    waveform._write_cache(key, BUILD)
                    self.assertTrue(track_shapes.thumb_for(audio)["available"])
                self.assertEqual(audio.read_bytes(), b"not decoded")


class OrderTests(unittest.TestCase):
    def setUp(self) -> None:
        shapes = {1: track_shapes.shape(BUILD), 2: track_shapes.shape(INTRO), 3: track_shapes.shape(BUILD_LIKE), 4: track_shapes.shape(QUIET_HIGH)}
        self.shapes = {key: value for key, value in shapes.items() if value is not None}
        self.assertEqual(len(self.shapes), 4)

    def test_similar_tracks_sit_together_from_the_anchor(self) -> None:
        self.assertEqual(track_shapes.order([1, 2, 3, 4], self.shapes, 1)[:2], [1, 3])
        self.assertEqual(track_shapes.order([1, 2, 3, 4], self.shapes, 3)[:2], [3, 1])

    def test_a_long_intro_is_far_from_a_cold_open(self) -> None:
        build = self.shapes[1]
        self.assertGreater(track_shapes.distance(build, self.shapes[2]), track_shapes.distance(build, self.shapes[3]))

    def test_unshaped_tracks_go_last_in_incoming_order(self) -> None:
        shapes = {1: self.shapes[1], 3: self.shapes[3]}
        self.assertEqual(track_shapes.order([9, 1, 8, 3], shapes, 1), [1, 3, 9, 8])
        self.assertEqual(track_shapes.order([9, 8], {}, None), [9, 8])

    def test_ties_keep_incoming_order_and_the_result_is_stable(self) -> None:
        same = self.shapes[1]
        shapes = {10: same, 11: same, 12: same, 13: same}
        self.assertEqual(track_shapes.order([12, 10, 13, 11], shapes, 12), [12, 10, 13, 11])
        first = track_shapes.order([4, 3, 2, 1], self.shapes, None)
        self.assertEqual(track_shapes.order([4, 3, 2, 1], self.shapes, None), first)
        self.assertEqual(first[0], 4)

    def test_missing_anchor_starts_from_the_first_shaped_track_and_duplicates_collapse(self) -> None:
        self.assertEqual(track_shapes.order([2, 2, 1], self.shapes, 77)[0], 2)
        self.assertEqual(sorted(track_shapes.order([2, 2, 1, 1], self.shapes, None)), [1, 2])

    def test_silence_has_no_shape(self) -> None:
        silent = waveform.analyze_samples(np.zeros(waveform.ANALYZE_RATE * 2), waveform.ANALYZE_RATE)
        self.assertIsNone(track_shapes.shape(silent))


class SortReportTests(unittest.TestCase):
    def setUp(self) -> None:
        self._config = tempfile.TemporaryDirectory()
        self._env = mock.patch.dict(os.environ, {app_config.CONFIG_ENV: self._config.name})
        self._env.start()
        self._music = tempfile.TemporaryDirectory()
        self.music = Path(self._music.name)
        self.paths: dict[int, Path] = {}
        for asset_id, body in ((1, BUILD), (2, INTRO), (3, BUILD_LIKE)):
            path = self.music / f"{asset_id}.mp3"
            path.write_bytes(f"audio {asset_id}".encode())
            info = path.lstat()
            waveform._write_cache(
                waveform.cache_key(path, info.st_size, info.st_mtime_ns, waveform.ANALYZER_VERSION), body
            )
            self.paths[asset_id] = path
        cold = self.music / "4.mp3"
        cold.write_bytes(b"audio 4")
        self.paths[4] = cold

    def tearDown(self) -> None:
        self._env.stop()
        self._music.cleanup()
        self._config.cleanup()

    def _resolve(self, asset_id: int, _space: str) -> Path | None:
        return self.paths.get(asset_id)

    def test_cache_only_sort_puts_uncached_last_and_writes_nothing(self) -> None:
        before = {key: hashlib.sha256(path.read_bytes()).hexdigest() for key, path in self.paths.items()}
        with mock.patch.object(waveform, "load", side_effect=AssertionError("decoded")):
            body = track_shapes.sort_report([4, 2, 1, 3, 99], anchor=1, resolve=self._resolve)
        self.assertEqual(body["order"], [1, 3, 2, 4, 99])
        self.assertEqual(body["unshaped"], [4, 99])
        self.assertEqual((body["shaped"], body["analyzed"]), (3, 0))
        self.assertEqual({key: hashlib.sha256(path.read_bytes()).hexdigest() for key, path in self.paths.items()}, before)

    def test_analyze_decodes_only_uncached_tracks_and_stops_at_the_limit(self) -> None:
        calls: list[Path] = []

        def fake_load(path: Path) -> tuple[bytes, bool]:
            calls.append(path)
            return QUIET_HIGH, False

        with mock.patch.object(waveform, "load", side_effect=fake_load):
            body = track_shapes.sort_report([1, 2, 3, 4], anchor=1, analyze=True, resolve=self._resolve)
        self.assertEqual(calls, [self.paths[4]])
        self.assertEqual((body["shaped"], body["analyzed"], body["unshaped"]), (4, 1, []))
        with mock.patch.object(track_shapes, "ANALYZE_LIMIT", 0), mock.patch.object(waveform, "load", side_effect=AssertionError("over limit")):
            limited = track_shapes.sort_report([1, 4], analyze=True, resolve=self._resolve)
        self.assertEqual(limited["unshaped"], [4])

    def test_action_validates_the_payload(self) -> None:
        for payload in (
            {"action": "save", "ids": [1]},
            {"action": "sort", "ids": "1,2"},
            {"action": "sort", "ids": [1, True]},
            {"action": "sort", "ids": [1], "anchor": "1"},
            {"action": "sort", "ids": [1], "space": "Nope"},
        ):
            with self.assertRaises(library.LibraryError, msg=payload):
                track_shapes.action(payload)
        with self.assertRaises(library.LibraryError) as caught:
            track_shapes.action({"action": "sort", "ids": list(range(track_shapes.SORT_LIMIT + 1))})
        self.assertEqual(error_codes.code_for(caught.exception.message), "track_shapes_too_many")


class RouteTests(unittest.TestCase):
    def _add(self, temp: TempLibrary, asset_id: int, name: str) -> Path:
        path = temp.root / "music" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(f"audio {asset_id}".encode())
        with open_database(temp.db) as conn:
            conn.execute(
                "INSERT INTO asset (id, name, artist, portable_id, file_name, is_missing, length_ms)"
                " VALUES (?, 'Tune', 'DJ', ?, ?, 0, 8000)",
                (asset_id, str(path), path.name),
            )
            conn.execute("INSERT INTO space_asset (id, asset_id, space_id) VALUES (?, ?, 1)", (asset_id, asset_id))
        audio_stream.invalidate_index()
        return path

    def test_thumb_and_sort_routes_do_not_write(self) -> None:
        config = tempfile.TemporaryDirectory()
        env = mock.patch.dict(os.environ, {app_config.CONFIG_ENV: config.name})
        env.start()
        try:
            with TempLibrary() as temp:
                cached = self._add(temp, 501, "cached.mp3").resolve()
                self._add(temp, 502, "cold.mp3")
                info = cached.lstat()
                waveform._write_cache(
                    waveform.cache_key(cached, info.st_size, info.st_mtime_ns, waveform.ANALYZER_VERSION), BUILD
                )
                db_before = hashlib.sha256(temp.db.read_bytes()).hexdigest()
                httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
                threading.Thread(target=httpd.serve_forever, daemon=True).start()
                host, port = httpd.server_address[:2]
                base = f"http://{host}:{port}"

                def get(url: str) -> dict[str, object]:
                    with urllib.request.urlopen(f"{base}{url}", timeout=10) as response:
                        return json.loads(response.read().decode("utf-8"))

                def post(payload: object) -> dict[str, object]:
                    request = urllib.request.Request(
                        f"{base}/api/track-shapes",
                        data=json.dumps(payload).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with urllib.request.urlopen(request, timeout=10) as response:
                        return json.loads(response.read().decode("utf-8"))

                try:
                    with mock.patch.object(waveform, "load", side_effect=AssertionError("decoded")):
                        warm = get("/api/waveform/thumb?id=501")
                        cold = get("/api/waveform/thumb?id=502")
                        sorted_body = post({"action": "sort", "ids": [502, 501], "anchor": 501})
                    with self.assertRaises(urllib.error.HTTPError) as refused:
                        post({"action": "sort", "ids": "x"})
                finally:
                    httpd.shutdown()
                    httpd.server_close()
                self.assertEqual(hashlib.sha256(temp.db.read_bytes()).hexdigest(), db_before)
                self.assertEqual(cached.read_bytes(), b"audio 501")
        finally:
            env.stop()
            config.cleanup()
        self.assertTrue(warm["available"])
        self.assertEqual(len(warm["points"]), track_shapes.THUMB_POINTS)  # type: ignore[arg-type]
        self.assertFalse(cold["available"])
        self.assertEqual(sorted_body["order"], [501, 502])
        self.assertEqual(sorted_body["unshaped"], [502])
        self.assertEqual(refused.exception.code, 400)

    def test_docs_name_the_routes(self) -> None:
        agents = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("`track_shapes.py`", agents)
        self.assertIn("`/api/track-shapes`", agents)
        self.assertIn("`/api/waveform/thumb`", agents)
        self.assertEqual(agents, (ROOT / "CLAUDE.md").read_text(encoding="utf-8"))
        self.assertIn("`/api/track-shapes`", (ROOT / "docs" / "architecture.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
