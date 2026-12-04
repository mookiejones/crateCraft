"""Key changes inside a track (#540).

Audio is synthesised: a scale-weighted chord for each key. The live Serato
library is not opened. The database, the Serato key field, and the audio
bytes are hashed before and after.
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
import wave
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import numpy as np

import app_config
import audio_stream
import error_codes
import key_timeline
import library
import server
from tests.fixture import TempLibrary, open_database

RATE = key_timeline.RATE
ROOT = Path(__file__).resolve().parents[1]


def _tonal(tonic: int, minor: bool, seconds: float) -> np.ndarray:
    scale = [0, 2, 3, 5, 7, 8, 10] if minor else [0, 2, 4, 5, 7, 9, 11]
    triad = [0, 3, 7] if minor else [0, 4, 7]
    t = np.arange(int(RATE * seconds)) / RATE
    out = np.zeros_like(t)
    for step in scale:
        weight = 1.0 if step in triad else 0.35
        for octave in (3, 4):
            freq = 440.0 * 2 ** (((tonic + step) % 12 - 9) / 12 + (octave - 4))
            out += weight * (np.sin(2 * np.pi * freq * t) + 0.3 * np.sin(4 * np.pi * freq * t))
    return 0.05 * out


def _wav(path: Path, samples: np.ndarray) -> Path:
    data = np.clip(samples * 32767, -32768, 32767).astype("<i2")
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(RATE)
        handle.writeframes(data.tobytes())
    return path


class AnalyzeTests(unittest.TestCase):
    def test_single_key_is_one_segment(self) -> None:
        result = key_timeline.analyze([_tonal(9, True, 40)])
        self.assertEqual(result["changes"], 0)
        segments = result["segments"]
        assert isinstance(segments, list)
        self.assertEqual([(s["key"], s["name"], s["start"], s["end"]) for s in segments], [("8A", "A minor", 0.0, 40.0)])
        self.assertGreater(segments[0]["confidence"], 0.8)

    def test_modulation_is_found_at_the_change(self) -> None:
        audio = np.concatenate([_tonal(0, False, 60), _tonal(2, False, 60)])
        pieces = [audio[index : index + 50_000] for index in range(0, audio.size, 50_000)]
        result = key_timeline.analyze(pieces)
        segments = result["segments"]
        assert isinstance(segments, list)
        self.assertEqual([s["key"] for s in segments], ["8B", "10B"])
        self.assertEqual(result["changes"], 1)
        self.assertAlmostEqual(float(segments[1]["start"]), 60.0, delta=4.0)
        self.assertEqual(segments[-1]["end"], 120.0)

    def test_a_short_detour_is_merged_away(self) -> None:
        audio = np.concatenate([_tonal(0, False, 40), _tonal(6, False, 8), _tonal(0, False, 40)])
        self.assertEqual([s["key"] for s in key_timeline.analyze([audio])["segments"]], ["8B"])  # type: ignore[index, union-attr]

    def test_silence_and_too_short_have_no_segments(self) -> None:
        self.assertEqual(key_timeline.analyze([np.zeros(RATE * 20)])["segments"], [])
        self.assertEqual(key_timeline.analyze([_tonal(0, False, 2)])["segments"], [])

    def test_camelot_table(self) -> None:
        self.assertEqual(key_timeline.camelot(0, False), "8B")
        self.assertEqual(key_timeline.camelot(9, True), "8A")
        self.assertEqual(key_timeline.camelot(6, False), "2B")
        self.assertEqual(key_timeline.camelot(7, True), "6A")
        self.assertEqual(key_timeline.camelot(11, False), "1B")
        self.assertEqual(key_timeline.camelot(8, True), "1A")


class CacheTests(unittest.TestCase):
    def setUp(self) -> None:
        self._config = tempfile.TemporaryDirectory()
        self._env = mock.patch.dict(os.environ, {app_config.CONFIG_ENV: self._config.name})
        self._env.start()
        self._music = tempfile.TemporaryDirectory()
        self.audio = _wav(Path(self._music.name) / "mod.wav", np.concatenate([_tonal(0, False, 30), _tonal(7, False, 30)]))

    def tearDown(self) -> None:
        self._env.stop()
        self._music.cleanup()
        self._config.cleanup()

    def test_cache_only_until_asked_then_cached_beside_settings(self) -> None:
        before = hashlib.sha256(self.audio.read_bytes()).hexdigest()
        self.assertEqual(key_timeline.timeline(self.audio), {"available": False})
        built = key_timeline.timeline(self.audio, analyze_now=True)
        self.assertTrue(built["available"])
        self.assertFalse(built["cached"])
        self.assertEqual([s["key"] for s in built["segments"]], ["8B", "9B"])  # type: ignore[union-attr]
        self.assertEqual(key_timeline.cache_path().parent, app_config.config_dir())
        with mock.patch.object(key_timeline, "analyze", side_effect=AssertionError("recomputed")):
            again = key_timeline.timeline(self.audio, analyze_now=True)
        self.assertTrue(again["cached"])
        self.assertEqual(again["segments"], built["segments"])
        self.assertEqual(hashlib.sha256(self.audio.read_bytes()).hexdigest(), before)
        self.assertEqual(sorted(p.name for p in self.audio.parent.iterdir()), ["mod.wav"])

    def test_a_changed_file_is_not_served_from_the_cache(self) -> None:
        key_timeline.timeline(self.audio, analyze_now=True)
        _wav(self.audio, _tonal(9, True, 30))
        os.utime(self.audio, ns=(5, 5))
        self.assertEqual(key_timeline.timeline(self.audio), {"available": False})
        fresh = key_timeline.timeline(self.audio, analyze_now=True)
        self.assertEqual([s["key"] for s in fresh["segments"]], ["8A"])  # type: ignore[union-attr]

    def test_rebuild_one_and_all(self) -> None:
        key_timeline.timeline(self.audio, analyze_now=True)
        self.assertEqual(key_timeline.rebuild(self.audio), {"cleared": 1})
        self.assertEqual(key_timeline.rebuild(self.audio), {"cleared": 0})
        key_timeline.timeline(self.audio, analyze_now=True)
        self.assertEqual(key_timeline.rebuild(), {"cleared": 1})
        self.assertFalse(key_timeline.cache_path().exists())

    def test_undecodable_file_is_422_and_not_cached(self) -> None:
        junk = self.audio.with_name("junk.mp3")
        junk.write_bytes(b"<html></html>")
        with self.assertRaises(library.LibraryError) as caught:
            key_timeline.timeline(junk, analyze_now=True)
        self.assertEqual(caught.exception.status, 422)
        self.assertEqual(error_codes.code_for(key_timeline.UNAVAILABLE), "key_timeline_unavailable")
        self.assertFalse(key_timeline.cache_path().exists())

    def test_failed_save_is_reported(self) -> None:
        with mock.patch.object(key_timeline.os, "replace", side_effect=OSError("full")):
            with self.assertRaises(library.LibraryError) as caught:
                key_timeline.timeline(self.audio, analyze_now=True)
        self.assertEqual(error_codes.code_for(caught.exception.message), "key_timeline_not_saved")

    def test_action_validates(self) -> None:
        for payload in ({"action": "nope"}, {"action": "analyze", "id": "1"}, {"action": "analyze", "id": True}, {"action": "analyze", "id": 1, "space": "Nope"}):
            with self.assertRaises(library.LibraryError, msg=payload):
                key_timeline.action(payload)


class RouteTests(unittest.TestCase):
    def test_get_analyze_rebuild_and_the_serato_key_stays(self) -> None:
        config = tempfile.TemporaryDirectory()
        env = mock.patch.dict(os.environ, {app_config.CONFIG_ENV: config.name})
        env.start()
        try:
            with TempLibrary() as temp:
                (temp.root / "music").mkdir()
                audio = _wav(temp.root / "music" / "mod.wav", np.concatenate([_tonal(0, False, 30), _tonal(5, False, 30)]))
                with open_database(temp.db) as conn:
                    conn.execute(
                        "INSERT INTO asset (id, name, artist, key, portable_id, file_name, is_missing, length_ms)"
                        " VALUES (701, 'Mod', 'DJ', '8A', ?, 'mod.wav', 0, 60000)",
                        (str(audio),),
                    )
                    conn.execute("INSERT INTO space_asset (id, asset_id, space_id) VALUES (701, 701, 1)")
                audio_stream.invalidate_index()
                db_before = hashlib.sha256(temp.db.read_bytes()).hexdigest()
                audio_before = hashlib.sha256(audio.read_bytes()).hexdigest()
                httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
                threading.Thread(target=httpd.serve_forever, daemon=True).start()
                host, port = httpd.server_address[:2]
                base = f"http://{host}:{port}"

                def get(url: str) -> dict[str, object]:
                    with urllib.request.urlopen(f"{base}{url}", timeout=30) as response:
                        return json.loads(response.read().decode("utf-8"))

                def post(payload: object) -> dict[str, object]:
                    request = urllib.request.Request(
                        f"{base}/api/key-timeline",
                        data=json.dumps(payload).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with urllib.request.urlopen(request, timeout=60) as response:
                        return json.loads(response.read().decode("utf-8"))

                try:
                    cold = get("/api/key-timeline?id=701")
                    built = post({"action": "analyze", "id": 701})
                    warm = get("/api/key-timeline?id=701")
                    cleared = post({"action": "rebuild"})
                    with self.assertRaises(urllib.error.HTTPError) as bad:
                        get("/api/key-timeline?id=abc")
                finally:
                    httpd.shutdown()
                    httpd.server_close()
                self.assertEqual(hashlib.sha256(temp.db.read_bytes()).hexdigest(), db_before)
                self.assertEqual(hashlib.sha256(audio.read_bytes()).hexdigest(), audio_before)
                with open_database(temp.db) as conn:
                    self.assertEqual(conn.execute("SELECT key FROM asset WHERE id = 701").fetchone()[0], "8A")
        finally:
            env.stop()
            config.cleanup()
        self.assertEqual(cold, {"available": False})
        self.assertEqual([s["key"] for s in built["segments"]], ["8B", "7B"])  # type: ignore[union-attr]
        self.assertTrue(warm["cached"])
        self.assertEqual(cleared, {"cleared": 1})
        self.assertEqual(bad.exception.code, 400)

    def test_docs(self) -> None:
        agents = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("`key_timeline.py`", agents)
        self.assertIn("`/api/key-timeline`", agents)
        self.assertEqual(agents, (ROOT / "CLAUDE.md").read_text(encoding="utf-8"))
        self.assertIn("`/api/key-timeline`", (ROOT / "docs" / "architecture.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
