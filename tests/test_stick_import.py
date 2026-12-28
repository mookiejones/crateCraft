"""Import a stick into the library. Synthetic sticks only.

The live Serato library is not opened. The stick is never written.
"""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import os
import sqlite3
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from contextlib import closing
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import library
import server
import stick_import
from tests.fixture import TempLibrary
from tests.test_usb_playlist_drift import build_pdb


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"


def _builder():
    path = FIXTURES / "build_fixtures.py"
    spec = importlib.util.spec_from_file_location("stick_import_fixture_builder", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("The fixture builder could not be loaded.")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


BUILDER = _builder()


def _entry(kind: str, blob: bytes) -> bytes:
    return kind.encode("ascii") + b"\x00" + len(blob).to_bytes(4, "big") + blob


def _cue(index: int, start_ms: int, name: str) -> bytes:
    raw = bytearray(13 + len(name))
    raw[1] = index
    raw[2:6] = start_ms.to_bytes(4, "big")
    raw[7:10] = b"\xcc\x00\x00"
    raw[12:] = name.encode("utf-8") + b"\x00"
    return bytes(raw)


def _id3(path: Path, payload: bytes, title: str = "New", artist: str = "DJ") -> None:
    """Write a tiny ID3v2.3 file with title, artist, and Markers2."""
    frames = b""
    for frame_id, text in ((b"TIT2", title), (b"TPE1", artist)):
        body = b"\x00" + text.encode("latin-1")
        frames += frame_id + len(body).to_bytes(4, "big") + b"\x00\x00" + body
    description = b"Serato Markers2\x00"
    geob = bytes([0]) + b"application/octet-stream\x00" + b"\x00" + description + payload
    frames += b"GEOB" + len(geob).to_bytes(4, "big") + b"\x00\x00" + geob
    size = len(frames)
    synchsafe = bytes(
        ((size >> 21) & 0x7F, (size >> 14) & 0x7F, (size >> 7) & 0x7F, size & 0x7F)
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"ID3" + bytes([3, 0, 0]) + synchsafe + frames + b"\x00" * 64)


def _payload(cues: list[tuple[int, int, str]]) -> bytes:
    decoded = b"".join(_entry("CUE", _cue(index, start, name)) for index, start, name in cues)
    return b"\x01\x01" + base64.b64encode(decoded)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _crate_names(db: Path) -> list[str]:
    with closing(sqlite3.connect(db)) as conn:
        rows = conn.execute("SELECT name FROM container ORDER BY id").fetchall()
    return [str(row[0]) for row in rows]


def _asset_count(db: Path) -> int:
    with closing(sqlite3.connect(db)) as conn:
        row = conn.execute("SELECT COUNT(*) FROM asset").fetchone()
    return int(row[0])


class StickImportTests(unittest.TestCase):
    """Preview is read-only. Apply copies only new files and recreates crates."""

    def setUp(self) -> None:
        self._config = tempfile.TemporaryDirectory()
        self._dest_home = tempfile.TemporaryDirectory()
        self._env = mock.patch.dict(os.environ, {"CRATECRAFT_CONFIG_DIR": self._config.name})
        self._running = mock.patch("snapshots.serato_dj_running", return_value=False)
        self._block = mock.patch("snapshots.write_block_message", return_value=None)
        self._env.start()
        self._running.start()
        self._block.start()

    def tearDown(self) -> None:
        self._block.stop()
        self._running.stop()
        self._env.stop()
        self._config.cleanup()
        self._dest_home.cleanup()

    def _dest(self) -> Path:
        return Path(self._dest_home.name) / "From stick"

    def _serato_stick(self, root: Path, tracks: list[tuple[str, bytes]]) -> Path:
        stick = root / "SERATO STICK"
        music = stick / "Music"
        crates = stick / "_Serato_" / "Subcrates"
        crates.mkdir(parents=True)
        paths = []
        for name, payload in tracks:
            path = music / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(payload)
            paths.append(f"Music/{name}")
        (crates / "Friday.crate").write_bytes(BUILDER.crate_bytes(paths))
        return stick

    def test_serato_stick_preview_lists_crates_and_does_not_write(self) -> None:
        with TempLibrary() as temp:
            stick = self._serato_stick(
                temp.root,
                [("fresh.mp3", b"ID3fresh-bytes")],
            )
            dest = self._dest()
            before_stick = _sha(stick / "Music" / "fresh.mp3")
            before_db = temp.db.read_bytes()
            listed = stick_import.listing(str(stick))
            self.assertEqual(listed["kind"], "serato")
            self.assertEqual(listed["crates"][0]["name"], "Friday")
            plan = stick_import.preview(str(stick), str(dest), library.LIBRARY_SPACE)
            self.assertTrue(plan["preview"])
            self.assertFalse(plan["written"])
            self.assertEqual(plan["copy_count"], 1)
            self.assertFalse(dest.exists())
            self.assertEqual(temp.db.read_bytes(), before_db)
            self.assertEqual(_sha(stick / "Music" / "fresh.mp3"), before_stick)

    def test_serato_apply_copies_new_file_recreates_crate_and_carries_cues(self) -> None:
        with TempLibrary() as temp:
            stick = temp.root / "SERATO STICK"
            track = stick / "Music" / "fresh.mp3"
            _id3(track, _payload([(0, 1500, "Drop")]), title="Fresh", artist="DJ")
            crates = stick / "_Serato_" / "Subcrates"
            crates.mkdir(parents=True)
            (crates / "Friday.crate").write_bytes(BUILDER.crate_bytes(["Music/fresh.mp3"]))
            dest = self._dest()
            stick_before = track.read_bytes()
            plan = stick_import.preview(str(stick), str(dest), library.LIBRARY_SPACE)
            applied = stick_import.action(
                {
                    "action": "apply",
                    "drive": str(stick),
                    "dest": str(dest),
                    "space": library.LIBRARY_SPACE,
                    "confirm": True,
                    "fingerprint": plan["fingerprint"],
                }
            )
            self.assertTrue(applied["written"])
            copied = dest / "Music" / "fresh.mp3"
            self.assertTrue(copied.is_file())
            self.assertEqual(copied.read_bytes(), stick_before)
            self.assertEqual(track.read_bytes(), stick_before)
            names = _crate_names(temp.db)
            self.assertIn("_crateCraft generated", names)
            self.assertIn("From stick", names)
            self.assertIn("Friday", names)
            self.assertGreater(_asset_count(temp.db), 2)
            # The writer stores the real path. macOS temp folders are reached
            # through /var, which resolves to /private/var.
            portable = library._portable_for_existing_file(str(copied.resolve()))
            with closing(sqlite3.connect(temp.db)) as conn:
                row = conn.execute(
                    "SELECT name, artist FROM asset WHERE portable_id = ?",
                    (portable,),
                ).fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row[0], "Fresh")
            self.assertEqual(row[1], "DJ")
            friday = applied["crates"]
            self.assertEqual(friday[0]["added"], 1)
            import tags

            cues = tags.read_serato_tags(str(copied))["cues"]
            self.assertEqual(cues[0]["name"], "Drop")
            self.assertTrue(applied.get("snapshot_id"))
            self.assertEqual(applied.get("copy_count"), 1)
            undone = stick_import.action(
                {
                    "action": "undo",
                    "confirm": True,
                    "snapshot_id": applied["snapshot_id"],
                }
            )
            self.assertTrue(undone["undone"])
            self.assertFalse(copied.exists())
            self.assertNotIn("Friday", _crate_names(temp.db))

    def test_rekordbox_stick_lists_playlists_and_copies_new_files(self) -> None:
        with TempLibrary() as temp:
            stick = temp.root / "RB STICK"
            track = stick / "Contents" / "new.mp3"
            track.parent.mkdir(parents=True)
            track.write_bytes(b"ID3rekordbox-new")
            pdb_dir = stick / "PIONEER" / "rekordbox"
            pdb_dir.mkdir(parents=True)
            (pdb_dir / "export.pdb").write_bytes(
                build_pdb([("Saturday", ["/Contents/new.mp3"])])
            )
            dest = self._dest()
            listed = stick_import.listing(str(stick))
            self.assertEqual(listed["kind"], "rekordbox")
            self.assertEqual(listed["crates"][0]["name"], "Saturday")
            applied = stick_import.apply(
                str(stick),
                str(dest),
                library.LIBRARY_SPACE,
                rekordbox_open=lambda: False,
            )
            self.assertTrue(applied["written"])
            self.assertTrue((dest / "Contents" / "new.mp3").is_file())
            self.assertEqual((dest / "Contents" / "new.mp3").read_bytes(), b"ID3rekordbox-new")
            self.assertIn("Saturday", _crate_names(temp.db))
            self.assertEqual(track.read_bytes(), b"ID3rekordbox-new")

    def test_duplicate_fingerprint_skips_the_copy(self) -> None:
        with TempLibrary() as temp:
            payload = b"ID3same-recording"
            library_file = temp.root / "Music" / "same-a.mp3"
            library_file.parent.mkdir(parents=True)
            library_file.write_bytes(payload)
            with closing(sqlite3.connect(temp.db)) as conn:
                conn.execute(
                    "UPDATE asset SET portable_id = ?, file_name = ? WHERE id = 1",
                    (str(library_file), library_file.name),
                )
                conn.commit()
            stick = self._serato_stick(temp.root, [("fresh.mp3", payload)])
            dest = self._dest()
            plan = stick_import.preview(str(stick), str(dest), library.LIBRARY_SPACE)
            self.assertEqual(plan["copy_count"], 0)
            self.assertEqual(plan["matched_count"], 1)
            self.assertEqual(plan["matched"][0]["match"], "fingerprint")
            applied = stick_import.apply(str(stick), str(dest), library.LIBRARY_SPACE)
            self.assertTrue(applied["written"])
            self.assertFalse((dest / "Music" / "fresh.mp3").exists())
            self.assertEqual(library_file.read_bytes(), payload)
            self.assertIn("Friday", _crate_names(temp.db))

    def test_refused_overwrite_leaves_the_existing_file(self) -> None:
        with TempLibrary() as temp:
            stick = self._serato_stick(temp.root, [("fresh.mp3", b"ID3stick-bytes")])
            dest = self._dest()
            dest.mkdir(parents=True)
            existing = dest / "Music" / "fresh.mp3"
            existing.parent.mkdir(parents=True)
            existing.write_bytes(b"ID3library-bytes")
            plan = stick_import.preview(str(stick), str(dest), library.LIBRARY_SPACE)
            self.assertGreaterEqual(plan["overwrite_refused"], 1)
            with self.assertRaises(library.LibraryError) as raised:
                stick_import.apply(str(stick), str(dest), library.LIBRARY_SPACE)
            self.assertEqual(raised.exception.message, stick_import.OVERWRITE)
            self.assertEqual(existing.read_bytes(), b"ID3library-bytes")
            self.assertEqual((stick / "Music" / "fresh.mp3").read_bytes(), b"ID3stick-bytes")

    def test_apply_without_confirm_does_not_write(self) -> None:
        with TempLibrary() as temp:
            stick = self._serato_stick(temp.root, [("fresh.mp3", b"ID3fresh")])
            dest = self._dest()
            before = temp.db.read_bytes()
            plan = stick_import.action(
                {
                    "action": "apply",
                    "drive": str(stick),
                    "dest": str(dest),
                    "space": library.LIBRARY_SPACE,
                }
            )
            self.assertTrue(plan["preview"])
            self.assertFalse(plan["written"])
            self.assertFalse(dest.exists())
            self.assertEqual(temp.db.read_bytes(), before)

    def test_crate_path_cannot_leave_the_stick(self) -> None:
        with TempLibrary() as temp:
            outside = temp.root / "outside.mp3"
            outside.write_bytes(b"ID3outside")
            stick = temp.root / "SERATO STICK"
            crates = stick / "_Serato_" / "Subcrates"
            crates.mkdir(parents=True)
            (stick / "Music").mkdir()
            (crates / "Friday.crate").write_bytes(BUILDER.crate_bytes(["../outside.mp3"]))
            listed = stick_import.listing(str(stick))
            track = listed["crates"][0]["tracks"][0]
            self.assertIsNone(track["path"])
            dest = self._dest()
            plan = stick_import.preview(str(stick), str(dest), library.LIBRARY_SPACE)
            self.assertEqual(plan["copy_count"], 0)
            self.assertFalse(dest.exists())
            self.assertEqual(outside.read_bytes(), b"ID3outside")

    def test_symlink_stick_is_refused(self) -> None:
        with TempLibrary() as temp:
            stick = self._serato_stick(temp.root, [("fresh.mp3", b"ID3fresh")])
            link = temp.root / "stick-link"
            link.symlink_to(stick)
            with self.assertRaises(library.LibraryError) as raised:
                stick_import.listing(str(link))
            self.assertEqual(raised.exception.message, stick_import.STICK_LINK)
            self.assertEqual((stick / "Music" / "fresh.mp3").read_bytes(), b"ID3fresh")

    def test_unmounted_drive_is_not_connected(self) -> None:
        missing = Path(tempfile.gettempdir()) / "cratecraft-missing-stick-534"
        report = stick_import.listing(str(missing))
        self.assertEqual(report["status"], "not_connected")
        self.assertEqual(report["crates"], [])

    def test_matched_library_cues_are_not_clobbered(self) -> None:
        with TempLibrary() as temp:
            library_file = temp.root / "Music" / "same-a.mp3"
            _id3(library_file, _payload([(0, 1000, "Lib")]), title="Same", artist="Artist")
            with closing(sqlite3.connect(temp.db)) as conn:
                conn.execute(
                    "UPDATE asset SET portable_id = ?, name = ?, artist = ? WHERE id = 1",
                    (str(library_file), "Same", "Artist"),
                )
                conn.commit()
            stick = temp.root / "SERATO STICK"
            stick_file = stick / "Music" / "fresh.mp3"
            _id3(stick_file, _payload([(0, 9000, "Deck")]), title="Same", artist="Artist")
            crates = stick / "_Serato_" / "Subcrates"
            crates.mkdir(parents=True)
            (crates / "Friday.crate").write_bytes(BUILDER.crate_bytes(["Music/fresh.mp3"]))
            dest = self._dest()
            before = library_file.read_bytes()
            stick_import.apply(str(stick), str(dest), library.LIBRARY_SPACE)
            self.assertEqual(library_file.read_bytes(), before)

    def test_tag_match_skips_the_copy(self) -> None:
        with TempLibrary() as temp:
            library_file = temp.root / "Music" / "same-a.mp3"
            library_file.parent.mkdir(parents=True, exist_ok=True)
            library_file.write_bytes(b"ID3library-other-bytes")
            with closing(sqlite3.connect(temp.db)) as conn:
                conn.execute(
                    "UPDATE asset SET portable_id = ?, name = ?, artist = ? WHERE id = 1",
                    (str(library_file), "Same", "Artist"),
                )
                conn.commit()
            stick = temp.root / "SERATO STICK"
            stick_file = stick / "Music" / "fresh.mp3"
            _id3(stick_file, _payload([(0, 9000, "Deck")]), title="Same", artist="Artist")
            crates = stick / "_Serato_" / "Subcrates"
            crates.mkdir(parents=True)
            (crates / "Friday.crate").write_bytes(BUILDER.crate_bytes(["Music/fresh.mp3"]))
            dest = self._dest()
            plan = stick_import.preview(str(stick), str(dest), library.LIBRARY_SPACE)
            self.assertEqual(plan["copy_count"], 0)
            self.assertEqual(plan["matched_count"], 1)
            self.assertEqual(plan["matched"][0]["match"], "tags")
            applied = stick_import.apply(str(stick), str(dest), library.LIBRARY_SPACE)
            self.assertTrue(applied["written"])
            self.assertFalse((dest / "Music" / "fresh.mp3").exists())
            self.assertEqual(library_file.read_bytes(), b"ID3library-other-bytes")

    def test_copy_folder_on_the_stick_is_refused(self) -> None:
        with TempLibrary() as temp:
            stick = self._serato_stick(temp.root, [("fresh.mp3", b"ID3fresh")])
            dest = stick / "Music"
            with self.assertRaises(library.LibraryError) as raised:
                stick_import.preview(str(stick), str(dest), library.LIBRARY_SPACE)
            self.assertEqual(raised.exception.message, stick_import.DEST_STICK)
            self.assertEqual((stick / "Music" / "fresh.mp3").read_bytes(), b"ID3fresh")

    def test_apply_without_preview_fingerprint_does_not_write(self) -> None:
        with TempLibrary() as temp:
            stick = self._serato_stick(temp.root, [("fresh.mp3", b"ID3fresh")])
            dest = self._dest()
            before = temp.db.read_bytes()
            with self.assertRaises(library.LibraryError) as raised:
                stick_import.action(
                    {
                        "action": "apply",
                        "drive": str(stick),
                        "dest": str(dest),
                        "space": library.LIBRARY_SPACE,
                        "confirm": True,
                    }
                )
            self.assertEqual(raised.exception.message, stick_import.FINGERPRINT)
            self.assertFalse(dest.exists())
            self.assertEqual(temp.db.read_bytes(), before)

    def test_same_file_name_in_two_folders_keeps_the_layout(self) -> None:
        with TempLibrary() as temp:
            stick = temp.root / "SERATO STICK"
            crates = stick / "_Serato_" / "Subcrates"
            crates.mkdir(parents=True)
            first = stick / "Music" / "A" / "tune.mp3"
            second = stick / "Music" / "B" / "tune.mp3"
            _id3(first, _payload([]), title="One", artist="A")
            _id3(second, _payload([]), title="Two", artist="B")
            (crates / "Friday.crate").write_bytes(
                BUILDER.crate_bytes(["Music/A/tune.mp3", "Music/B/tune.mp3"])
            )
            dest = self._dest()
            plan = stick_import.preview(str(stick), str(dest), library.LIBRARY_SPACE)
            self.assertEqual(plan["copy_count"], 2)
            self.assertEqual(plan["overwrite_refused"], 0)
            applied = stick_import.apply(str(stick), str(dest), library.LIBRARY_SPACE)
            self.assertTrue(applied["written"])
            self.assertTrue((dest / "Music" / "A" / "tune.mp3").is_file())
            self.assertTrue((dest / "Music" / "B" / "tune.mp3").is_file())

    def test_cue_import_is_part_of_the_preview_fingerprint(self) -> None:
        with TempLibrary() as temp:
            library_file = temp.root / "Music" / "same-a.mp3"
            library_file.parent.mkdir(parents=True, exist_ok=True)
            library_file.write_bytes(b"ID3library-no-cues")
            with closing(sqlite3.connect(temp.db)) as conn:
                conn.execute(
                    "UPDATE asset SET portable_id = ?, name = ?, artist = ? WHERE id = 1",
                    (str(library_file), "Same", "Artist"),
                )
                conn.commit()
            stick = temp.root / "SERATO STICK"
            stick_file = stick / "Music" / "fresh.mp3"
            _id3(stick_file, _payload([(0, 9000, "Deck")]), title="Same", artist="Artist")
            crates = stick / "_Serato_" / "Subcrates"
            crates.mkdir(parents=True)
            (crates / "Friday.crate").write_bytes(BUILDER.crate_bytes(["Music/fresh.mp3"]))
            dest = self._dest()
            plan = stick_import.preview(
                str(stick), str(dest), library.LIBRARY_SPACE, import_cues=False
            )
            self.assertEqual(plan["cue_fills"], [])
            with self.assertRaises(library.LibraryError) as raised:
                stick_import.action(
                    {
                        "action": "apply",
                        "drive": str(stick),
                        "dest": str(dest),
                        "space": library.LIBRARY_SPACE,
                        "confirm": True,
                        "import_cues": True,
                        "fingerprint": plan["fingerprint"],
                    }
                )
            self.assertEqual(raised.exception.message, stick_import.FINGERPRINT)
            self.assertEqual(library_file.read_bytes(), b"ID3library-no-cues")

    def test_undo_keeps_an_edited_copy_and_removes_an_unchanged_copy(self) -> None:
        with TempLibrary() as temp:
            stick = temp.root / "SERATO STICK"
            crates = stick / "_Serato_" / "Subcrates"
            crates.mkdir(parents=True)
            keep = stick / "Music" / "keep.mp3"
            edit = stick / "Music" / "edit.mp3"
            _id3(keep, _payload([]), title="Keep", artist="DJ")
            _id3(edit, _payload([]), title="Edit", artist="DJ")
            (crates / "Friday.crate").write_bytes(
                BUILDER.crate_bytes(["Music/keep.mp3", "Music/edit.mp3"])
            )
            dest = self._dest()
            applied = stick_import.apply(str(stick), str(dest), library.LIBRARY_SPACE)
            kept = dest / "Music" / "keep.mp3"
            changed = dest / "Music" / "edit.mp3"
            changed.write_bytes(changed.read_bytes() + b"edited")
            undone = stick_import.undo(str(applied["snapshot_id"]))
            self.assertTrue(undone["undone"])
            self.assertEqual(undone["removed"], 1)
            self.assertFalse(kept.exists())
            self.assertTrue(changed.is_file())
            self.assertTrue(changed.read_bytes().endswith(b"edited"))

    def test_undo_refuses_when_the_library_changed(self) -> None:
        with TempLibrary() as temp:
            stick = self._serato_stick(temp.root, [("fresh.mp3", b"ID3fresh")])
            dest = self._dest()
            applied = stick_import.apply(str(stick), str(dest), library.LIBRARY_SPACE)
            with closing(sqlite3.connect(temp.db)) as conn:
                conn.execute("UPDATE asset SET name = ? WHERE id = 1", ("Changed",))
                conn.commit()
            with self.assertRaises(library.LibraryError) as raised:
                stick_import.undo(str(applied["snapshot_id"]))
            self.assertEqual(raised.exception.message, stick_import.UNDO_CHANGED)
            self.assertTrue((dest / "Music" / "fresh.mp3").is_file())

    def test_already_copied_file_joins_the_recreated_crate(self) -> None:
        with TempLibrary() as temp:
            stick = self._serato_stick(temp.root, [("fresh.mp3", b"ID3fresh-bytes")])
            dest = self._dest()
            copied = dest / "Music" / "fresh.mp3"
            copied.parent.mkdir(parents=True)
            copied.write_bytes(b"ID3fresh-bytes")
            plan = stick_import.preview(str(stick), str(dest), library.LIBRARY_SPACE)
            self.assertEqual(plan["copy_count"], 1)
            self.assertTrue(plan["copy"][0]["present"])
            applied = stick_import.apply(str(stick), str(dest), library.LIBRARY_SPACE)
            self.assertTrue(applied["written"])
            self.assertEqual(applied["crates"][0]["added"], 1)
            self.assertEqual(copied.read_bytes(), b"ID3fresh-bytes")
            stick_import.undo(str(applied["snapshot_id"]))
            self.assertTrue(copied.is_file())

    def test_windows_drive_prefix_resolves_on_the_stick(self) -> None:
        with TempLibrary() as temp:
            stick = self._serato_stick(temp.root, [("fresh.mp3", b"ID3fresh")])
            crates = stick / "_Serato_" / "Subcrates"
            (crates / "Friday.crate").write_bytes(
                BUILDER.crate_bytes(["D:/Music/fresh.mp3"])
            )
            listed = stick_import.listing(str(stick))
            self.assertEqual(
                listed["crates"][0]["tracks"][0]["path"],
                str((stick / "Music" / "fresh.mp3").resolve()),
            )

    def test_copied_track_keeps_tags_when_dest_is_reached_through_a_symlink(self) -> None:
        with TempLibrary() as temp:
            stick = temp.root / "SERATO STICK"
            track = stick / "Music" / "fresh.mp3"
            _id3(track, _payload([(0, 1500, "Drop")]), title="Fresh", artist="DJ")
            crates = stick / "_Serato_" / "Subcrates"
            crates.mkdir(parents=True)
            (crates / "Friday.crate").write_bytes(BUILDER.crate_bytes(["Music/fresh.mp3"]))
            real = Path(self._dest_home.name) / "real"
            real.mkdir()
            link = Path(self._dest_home.name) / "link"
            link.symlink_to(real)
            dest = link / "From stick"
            applied = stick_import.apply(str(stick), str(dest), library.LIBRARY_SPACE)
            self.assertTrue(applied["written"])
            copied = dest / "Music" / "fresh.mp3"
            self.assertTrue(copied.is_file())
            portable = library._portable_for_existing_file(str(copied.resolve()))
            with closing(sqlite3.connect(temp.db)) as conn:
                row = conn.execute(
                    "SELECT name, artist FROM asset WHERE portable_id = ?",
                    (portable,),
                ).fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row[0], "Fresh")
            self.assertEqual(row[1], "DJ")
            self.assertNotEqual(str(copied), str(copied.resolve()))

    def test_docs_name_the_route(self) -> None:
        architecture = (ROOT / "docs" / "architecture.md").read_text(encoding="utf-8")
        agents = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("`/api/stick-import`", architecture)
        self.assertIn("`/api/stick-import`", agents)


class StickImportHttpTests(unittest.TestCase):
    """GET and POST /api/stick-import."""

    def setUp(self) -> None:
        self._config = tempfile.TemporaryDirectory()
        self._dest_home = tempfile.TemporaryDirectory()
        self._env = mock.patch.dict(os.environ, {"CRATECRAFT_CONFIG_DIR": self._config.name})
        self._running = mock.patch("snapshots.serato_dj_running", return_value=False)
        self._block = mock.patch("snapshots.write_block_message", return_value=None)
        self._env.start()
        self._running.start()
        self._block.start()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self._block.stop()
        self._running.stop()
        self._env.stop()
        self._config.cleanup()
        self._dest_home.cleanup()

    def _call(self, path: str, payload: dict[str, object] | None = None) -> tuple[int, dict]:
        host, port = self.server.server_address[:2]
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(
            f"http://{host}:{port}{path}",
            data=data,
            method="GET" if payload is None else "POST",
            headers={"Content-Type": "application/json"} if payload is not None else {},
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def test_get_lists_without_writing(self) -> None:
        status, body = self._call("/api/stick-import")
        self.assertEqual(status, 200)
        self.assertFalse(body["writes"])
        self.assertIn("drives", body)

    def test_apply_without_confirm_is_preview(self) -> None:
        with TempLibrary() as temp:
            stick = temp.root / "SERATO STICK"
            (stick / "_Serato_" / "Subcrates").mkdir(parents=True)
            (stick / "Music").mkdir()
            (stick / "Music" / "fresh.mp3").write_bytes(b"ID3x")
            (stick / "_Serato_" / "Subcrates" / "Friday.crate").write_bytes(
                BUILDER.crate_bytes(["Music/fresh.mp3"])
            )
            dest = Path(self._dest_home.name) / "out"
            status, body = self._call(
                "/api/stick-import",
                {
                    "action": "apply",
                    "drive": str(stick),
                    "dest": str(dest),
                    "space": library.LIBRARY_SPACE,
                },
            )
            self.assertEqual(status, 200)
            self.assertTrue(body["preview"])
            self.assertFalse(dest.exists())
