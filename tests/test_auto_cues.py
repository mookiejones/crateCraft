"""Batch auto-cue template for tracks with no cues (#111).

Synthetic audio frames only. The live Serato library is not opened.
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
import struct
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import auto_cues
import cue_edit
import error_codes
import library
import safe_write
import server
import snapshot_frames
import tags
from tests.fixture import TempLibrary, open_database
from tests.test_library_health import _add_track, _crate, _member
from tests.test_tags import _cue, _entry, _geob_frame, _id3_pack

SPACE = library.LIBRARY_SPACE


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _grid(*markers: tuple[float, int | float]) -> bytes:
    """Encode a BeatGrid. Each marker is ``(position, beats)``; the last is ``(position, bpm)``."""
    body = bytes([1, 0]) + len(markers).to_bytes(4, "big")
    for index, (position, value) in enumerate(markers):
        body += struct.pack(">f", position)
        if index == len(markers) - 1:
            body += struct.pack(">f", float(value))
        else:
            body += int(value).to_bytes(4, "big")
    return body


def _markers2(cues: list[tuple[int, int, str]] = ()) -> bytes:  # type: ignore[assignment]
    decoded = _entry("COLOR", b"\x00\xcc\x00\x00") + _entry("BPMLOCK", b"\x00")
    for index, start_ms, name in cues:
        decoded += _entry("CUE", _cue(index, start_ms, b"\xcc\x00\x00", name))
    decoded += b"\x00"
    return b"\x01\x01" + base64.b64encode(decoded)


def _mp3(path: Path, *, grid: bytes | None, cues: list[tuple[int, int, str]] | None = None) -> None:
    frames = [_geob_frame("Serato Markers2", _markers2(cues or []))]
    if grid is not None:
        frames.append(_geob_frame("Serato BeatGrid", grid))
    path.write_bytes(_id3_pack(frames) + b"\xff\xfb\x90\x00")


def _point(conn: object, asset_id: int, path: Path) -> None:
    conn.execute(  # type: ignore[attr-defined]
        "UPDATE asset SET portable_id = ?, file_name = ? WHERE id = ?",
        (str(path), path.name, asset_id),
    )


class TemplateTests(unittest.TestCase):
    """The template is rule-based on the stored grid."""

    def test_single_tempo_grid_places_four_pads_on_bars(self) -> None:
        markers = [{"position": 0.5, "bpm": 120.0}]
        pads = auto_cues.template_pads(markers, 300_000)
        assert pads is not None
        self.assertEqual(len(pads), 8)
        self.assertEqual(
            [(pad["start_ms"], pad["name"]) if pad else None for pad in pads],
            [
                (500, "Start"),
                (32_500, "+16 bars"),
                (64_500, "+32 bars"),
                # 599 whole beats start before 300 s; the last bar starts at beat 596,
                # 32 bars earlier is beat 468 = 0.5 + 468 * 0.5.
                (234_500, "Last 32 bars"),
                None,
                None,
                None,
                None,
            ],
        )
        self.assertEqual([pad["color"] for pad in pads[:4] if pad], list(cue_edit.PALETTE[:4]))

    def test_a_grid_that_starts_before_zero_uses_the_first_downbeat_in_the_track(self) -> None:
        pads = auto_cues.template_pads([{"position": -0.3, "bpm": 120.0}], 300_000)
        assert pads is not None and pads[0] is not None and pads[1] is not None
        self.assertEqual(pads[0]["start_ms"], 1700)
        self.assertEqual(pads[1]["start_ms"], 1700 + 64 * 500)

    def test_a_multi_marker_grid_follows_each_segment(self) -> None:
        markers = [{"position": 0.0, "beats": 8}, {"position": 4.0, "bpm": 60.0}]
        self.assertEqual(auto_cues.beat_time(markers, 8), 4.0)
        self.assertEqual(auto_cues.beat_time(markers, 64), 4.0 + 56)
        pads = auto_cues.template_pads(markers, 600_000)
        assert pads is not None and pads[1] is not None
        self.assertEqual(pads[1]["start_ms"], 60_000)

    def test_a_short_track_gets_only_the_pads_that_fit(self) -> None:
        pads = auto_cues.template_pads([{"position": 0.5, "bpm": 120.0}], 20_000)
        assert pads is not None
        self.assertEqual([pad["name"] if pad else None for pad in pads[:4]], ["Start", None, None, None])

    def test_last_32_is_dropped_when_it_would_not_follow_pad_three(self) -> None:
        # 100 s at 120 BPM: +32 bars is 64.5 s; the last-32 pad would sit before it.
        pads = auto_cues.template_pads([{"position": 0.5, "bpm": 120.0}], 100_000)
        assert pads is not None
        self.assertEqual([pad["name"] if pad else None for pad in pads[:4]], ["Start", "+16 bars", "+32 bars", None])

    def test_unknown_length_skips_only_the_last_32_pad(self) -> None:
        pads = auto_cues.template_pads([{"position": 0.5, "bpm": 120.0}], None)
        assert pads is not None
        self.assertEqual([pad["name"] if pad else None for pad in pads[:4]], ["Start", "+16 bars", "+32 bars", None])

    def test_unusable_grids_give_no_template(self) -> None:
        for markers in (
            [],
            [{"position": 0.0, "bpm": 0.0}],
            [{"position": math.nan, "bpm": 120.0}],
            [{"position": 0.0, "bpm": math.inf}],
            [{"position": 5.0, "beats": 4}, {"position": 1.0, "bpm": 120.0}],
            [{"position": 0.0, "beats": 0}, {"position": 1.0, "bpm": 120.0}],
            [{"position": 0.0, "beats": True}, {"position": 1.0, "bpm": 120.0}],
        ):
            with self.subTest(markers=markers):
                self.assertIsNone(auto_cues.template_pads(markers, 300_000))


class BatchTests(unittest.TestCase):
    """Preview writes nothing; apply writes only no-cue tracks; undo restores."""

    def _library(self, temp: TempLibrary) -> dict[str, Path]:
        paths = {
            "ready": temp.root / "ready.mp3",
            "cued": temp.root / "cued.mp3",
            "nogrid": temp.root / "nogrid.mp3",
            "second": temp.root / "second.mp3",
        }
        _mp3(paths["ready"], grid=_grid((0.5, 120.0)))
        _mp3(paths["cued"], grid=_grid((0.5, 120.0)), cues=[(2, 9000, "Hand placed")])
        _mp3(paths["nogrid"], grid=None)
        _mp3(paths["second"], grid=_grid((0.0, 8), (4.0, 60.0)))
        with open_database(temp.db) as conn:
            _crate(conn, 50, "Prep")
            _crate(conn, 51, "Sub", parent_id=50)
            for asset_id, key in ((10, "ready"), (11, "cued"), (12, "nogrid"), (14, "second")):
                _add_track(conn, asset_id, name=key.title(), length_ms=300_000)
                _point(conn, asset_id, paths[key])
            _add_track(conn, 13, name="Gone")
            conn.execute(
                "UPDATE asset SET portable_id = ? WHERE id = 13",
                (str(temp.root / "gone.mp3"),),
            )
            for asset_id in (10, 11, 12, 13):
                _member(conn, 50, asset_id)
            _member(conn, 51, 14)
        return paths

    def test_preview_lists_each_reason_and_writes_nothing(self) -> None:
        with TempLibrary() as temp:
            paths = self._library(temp)
            before = {key: _digest(path) for key, path in paths.items()}
            db_before = _digest(temp.db)
            plan = auto_cues.preview(SPACE, 50)
            status = {row["id"]: row["status"] for row in plan["tracks"]}
            self.assertEqual(status, {10: "ready", 11: "has_cues", 12: "no_beatgrid", 13: "missing", 14: "ready"})
            self.assertEqual(plan["ready"], 2)
            self.assertEqual(plan["counts"]["has_cues"], 1)
            self.assertFalse(plan["written"])
            ready = next(row for row in plan["tracks"] if row["id"] == 10)
            self.assertEqual([cue["start_ms"] for cue in ready["cues"]], [500, 32_500, 64_500, 234_500])
            skipped = next(row for row in plan["tracks"] if row["id"] == 11)
            self.assertEqual(skipped["cues"], [])
            self.assertEqual({key: _digest(path) for key, path in paths.items()}, before)
            self.assertEqual(_digest(temp.db), db_before)

    def test_apply_writes_only_tracks_without_cues_and_undo_restores(self) -> None:
        with TempLibrary() as temp:
            paths = self._library(temp)
            original = {key: path.read_bytes() for key, path in paths.items()}
            grids = {key: snapshot_frames.read_stored_frames(path).get("BeatGrid") for key, path in paths.items()}
            result = auto_cues.apply(SPACE, 50)
            self.assertTrue(result["written"])
            self.assertEqual(sorted(result["written_ids"]), [10, 14])
            self.assertIsInstance(result["snapshot_id"], str)
            cues = tags.read_serato_tags(str(paths["ready"]))["cues"]
            self.assertEqual(
                [(cue["index"], cue["start_ms"], cue["name"]) for cue in cues],
                [(0, 500, "Start"), (1, 32_500, "+16 bars"), (2, 64_500, "+32 bars"), (3, 234_500, "Last 32 bars")],
            )
            self.assertEqual(tags.read_serato_tags(str(paths["second"]))["cues"][1]["start_ms"], 60_000)
            # The hand-cued and gridless files are byte-identical.
            self.assertEqual(paths["cued"].read_bytes(), original["cued"])
            self.assertEqual(paths["nogrid"].read_bytes(), original["nogrid"])
            for key in ("ready", "second"):
                self.assertEqual(snapshot_frames.read_stored_frames(paths[key]).get("BeatGrid"), grids[key])
            after = {row["id"]: row["status"] for row in result["tracks"]}
            self.assertEqual(after[10], "has_cues")
            # A second run finds nothing left to do and writes nothing.
            again = auto_cues.apply(SPACE, 50)
            self.assertFalse(again["written"])
            undone = auto_cues.action({"action": "undo", "confirm": True, "snapshot_id": result["snapshot_id"]})
            self.assertTrue(undone["written"])
            self.assertEqual(tags.read_serato_tags(str(paths["ready"]))["cues"], [])
            for key in ("ready", "second"):
                self.assertEqual(
                    snapshot_frames.read_stored_frames(paths[key]).get("Markers2"),
                    _markers_of(temp.root, original[key]),
                )

    def test_ids_limit_the_batch(self) -> None:
        with TempLibrary() as temp:
            paths = self._library(temp)
            second = paths["second"].read_bytes()
            result = auto_cues.apply(SPACE, 50, [10])
            self.assertEqual(result["written_ids"], [10])
            self.assertEqual(paths["second"].read_bytes(), second)

    def test_a_track_that_gains_cues_after_preview_is_not_overwritten(self) -> None:
        with TempLibrary() as temp:
            paths = self._library(temp)
            plan = auto_cues.preview(SPACE, 50)
            self.assertIn(10, [row["id"] for row in plan["tracks"] if row["status"] == "ready"])
            _mp3(paths["ready"], grid=_grid((0.5, 120.0)), cues=[(0, 1234, "Mine")])
            changed = paths["ready"].read_bytes()
            result = auto_cues.apply(SPACE, 50, [10])
            self.assertFalse(result["written"])
            self.assertEqual(paths["ready"].read_bytes(), changed)

    def test_a_failed_read_back_rolls_every_file_back(self) -> None:
        with TempLibrary() as temp:
            paths = self._library(temp)
            original = {key: path.read_bytes() for key, path in paths.items()}
            real = cue_edit._cue_map
            calls: list[Path] = []

            def flaky(path: Path) -> dict[int, tuple[int, str, str | None]]:
                calls.append(path)
                if len(calls) == 2:
                    return {}
                return real(path)

            with mock.patch.object(cue_edit, "_cue_map", side_effect=flaky):
                with self.assertRaises((library.LibraryError, safe_write.VerifyMismatch)):
                    auto_cues.apply(SPACE, 50)
            self.assertEqual(len(calls), 2)
            for key, data in original.items():
                self.assertEqual(paths[key].read_bytes(), data, key)

    def test_protected_cues_are_not_written(self) -> None:
        with TempLibrary() as temp:
            paths = self._library(temp)
            original = paths["ready"].read_bytes()
            with mock.patch("protected_fields.blocked", return_value=True):
                plan = auto_cues.preview(SPACE, 50)
                result = auto_cues.apply(SPACE, 50)
            self.assertEqual({row["status"] for row in plan["tracks"]} - {"protected"}, set())
            self.assertFalse(result["written"])
            self.assertEqual(paths["ready"].read_bytes(), original)

    def test_serato_running_refuses_the_write(self) -> None:
        with TempLibrary() as temp:
            paths = self._library(temp)
            original = paths["ready"].read_bytes()
            with open_database(temp.db) as conn:
                conn.execute(
                    "INSERT INTO lock (owner_process_id, owner_process_name) VALUES (99, 'Serato DJ Pro')"
                )
            with mock.patch("library._process_is_serato", return_value=True):
                with self.assertRaises(library.SeratoOpen):
                    auto_cues.apply(SPACE, 50)
            self.assertEqual(paths["ready"].read_bytes(), original)

    def test_action_needs_a_crate_and_confirm(self) -> None:
        with TempLibrary() as temp:
            self._library(temp)
            with self.assertRaises(library.LibraryError) as no_crate:
                auto_cues.action({"action": "preview", "space": SPACE})
            self.assertEqual(no_crate.exception.message, auto_cues.NEEDS_CRATE)
            with self.assertRaises(library.LibraryError) as no_confirm:
                auto_cues.action({"action": "apply", "space": SPACE, "crate": 50})
            self.assertEqual(no_confirm.exception.message, auto_cues.NEEDS_CONFIRM)
            with self.assertRaises(library.LibraryError):
                auto_cues.action({"action": "apply", "space": SPACE, "crate": 50, "confirm": True, "ids": ["x"]})
            with self.assertRaises(library.LibraryError):
                auto_cues.action({"action": "undo", "snapshot_id": "x"})
            with self.assertRaises(library.LibraryError):
                auto_cues.action({"action": "preview", "space": SPACE, "crate": 999})

    def test_batch_limit(self) -> None:
        with TempLibrary() as temp:
            self._library(temp)
            with mock.patch.object(auto_cues, "BATCH_LIMIT", 1):
                with self.assertRaises(library.LibraryError) as caught:
                    auto_cues.apply(SPACE, 50)
            self.assertEqual(caught.exception.message, auto_cues.TOO_MANY)

    def test_error_sentences_have_codes(self) -> None:
        self.assertEqual(error_codes.code_for(auto_cues.NEEDS_CRATE), "auto_cues_needs_crate")
        self.assertEqual(error_codes.code_for(auto_cues.TOO_MANY), "auto_cues_too_many")
        self.assertEqual(error_codes.code_for(auto_cues.NEEDS_CONFIRM), "cue_edit_needs_confirm")


def _markers_of(root: Path, data: bytes) -> bytes | None:
    scratch = root / "scratch-copy.mp3"
    scratch.write_bytes(data)
    try:
        return snapshot_frames.read_stored_frames(scratch).get("Markers2")
    finally:
        scratch.unlink()


class RouteTests(unittest.TestCase):
    """``POST /api/auto-cues``."""

    def _post(self, payload: dict[str, object]) -> tuple[int, dict[str, object]]:
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        host, port = httpd.server_address[:2]
        request = urllib.request.Request(
            f"http://{host!s}:{port}/api/auto-cues",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))
        finally:
            httpd.shutdown()
            thread.join(timeout=5)

    def test_preview_then_apply(self) -> None:
        with TempLibrary() as temp:
            path = temp.root / "route.mp3"
            _mp3(path, grid=_grid((0.5, 120.0)))
            with open_database(temp.db) as conn:
                _crate(conn, 70, "Route")
                _add_track(conn, 60, name="Route", length_ms=300_000)
                _point(conn, 60, path)
                _member(conn, 70, 60)
            original = path.read_bytes()
            status, plan = self._post({"action": "preview", "space": SPACE, "crate": 70})
            self.assertEqual(status, 200)
            self.assertEqual(plan["ready"], 1)
            self.assertEqual(path.read_bytes(), original)
            status, refused = self._post({"action": "apply", "space": SPACE, "crate": 70})
            self.assertEqual(status, 400)
            self.assertEqual(refused["code"], "cue_edit_needs_confirm")
            self.assertEqual(path.read_bytes(), original)
            status, applied = self._post({"action": "apply", "space": SPACE, "crate": 70, "confirm": True})
            self.assertEqual(status, 200)
            self.assertTrue(applied["written"])
            self.assertEqual(len(tags.read_serato_tags(str(path))["cues"]), 4)

    def test_docs_name_the_route(self) -> None:
        root = Path(__file__).resolve().parents[1]
        self.assertIn("`/api/auto-cues`", (root / "docs" / "architecture.md").read_text(encoding="utf-8"))
        agents = (root / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("`auto_cues.py`", agents)
        self.assertIn("`/api/auto-cues`", agents)
        self.assertEqual(agents, (root / "CLAUDE.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
