"""FLAC seek-table flags, padding writes, and stick ``._`` skips (#645).

Fixtures are synthetic silent FLAC files in a temporary directory. The
scan does not open a real Serato library. Apply tests patch Serato so a
running DJ does not decide the result.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import flac_seek
import library
from tests.flac_bytes import write_silent_flac
from tests.fixture import TempLibrary


def _apply_previewed(
    db: Path,
    space: str,
    crate_id: int | None = None,
    drive: str | None = None,
) -> dict[str, object]:
    """Preview, then apply only the files that preview listed."""
    plan = flac_seek.preview(db, space, crate_id, drive)
    writable = plan.get("writable")
    return flac_seek.apply(db, space, crate_id, drive, writable)


def _link(db: Path, asset_id: int, audio: Path) -> None:
    """Point one fixture asset at ``audio``."""
    import sqlite3

    conn = sqlite3.connect(db)
    try:
        conn.execute(
            "UPDATE asset SET portable_id = ?, file_name = ? WHERE id = ?",
            (str(audio), audio.name, asset_id),
        )
        conn.commit()
    finally:
        conn.close()


class InspectTests(unittest.TestCase):
    """Read-only SEEKTABLE detection."""

    def test_missing_table_is_flagged(self) -> None:
        """A FLAC with padding and no SEEKTABLE can take a fix."""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "plain.flac"
            write_silent_flac(path, padding=4096)
            info = flac_seek.inspect_flac(path)
            self.assertFalse(info["has_seektable"])
            self.assertTrue(info["can_fix"])
            self.assertEqual(info["reason"], "")

    def test_existing_table_is_not_flagged(self) -> None:
        """A FLAC that already has a SEEKTABLE is left as it is."""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "table.flac"
            point = (0).to_bytes(8, "big") + (0).to_bytes(8, "big") + (4096).to_bytes(2, "big")
            write_silent_flac(path, padding=128, seektable=point)
            info = flac_seek.inspect_flac(path)
            self.assertTrue(info["has_seektable"])
            self.assertFalse(info["can_fix"])

    def test_too_little_padding_cannot_fix(self) -> None:
        """A file with almost no padding is reported and cannot be fixed."""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "tight.flac"
            write_silent_flac(path, padding=8)
            before = path.read_bytes()
            info = flac_seek.inspect_flac(path)
            self.assertFalse(info["has_seektable"])
            self.assertFalse(info["can_fix"])
            self.assertEqual(info["reason"], "padding")
            self.assertEqual(path.read_bytes(), before)

    def test_block_walk_respects_the_cap(self) -> None:
        """A file with more blocks than the cap is unreadable, not rewritten."""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "many.flac"
            write_silent_flac(path, padding=64)
            data = path.read_bytes()
            # STREAMINFO is first. Insert empty padding blocks before the last.
            from tests.flac_bytes import flac_block

            extra = b"".join(flac_block(1, b"", False) for _ in range(tags_limit()))
            # Rebuild: keep magic + streaminfo without last flag, add extras, keep rest.
            # Simpler: call inspect after writing a crafted header walk via monkeypatch.
            self.assertGreater(len(data), 8)
            with mock.patch("flac_seek.tags.FLAC_BLOCK_LIMIT", 1):
                info = flac_seek.inspect_flac(path)
            self.assertFalse(info["opened"])
            del extra


def tags_limit() -> int:
    """Return the FLAC block cap."""
    import tags

    return tags.FLAC_BLOCK_LIMIT


class WriteTests(unittest.TestCase):
    """Padding write keeps size, mtime, and audio."""

    def test_apply_adds_table_inside_padding(self) -> None:
        """A confirmed write adds a SEEKTABLE and leaves audio, size, and mtime."""
        with TempLibrary() as temp:
            path = temp.root / "plain.flac"
            write_silent_flac(path, seconds=12, padding=4096)
            _link(temp.db, 1, path)
            before = path.read_bytes()
            stat = path.stat()
            audio_at = flac_seek.inspect_flac(path)["audio_offset"]
            with mock.patch("snapshots.serato_dj_running", return_value=False):
                result = _apply_previewed(temp.db, library.LIBRARY_SPACE, None)
            self.assertTrue(result["written"])
            after = path.read_bytes()
            info = flac_seek.inspect_flac(path)
            self.assertTrue(info["has_seektable"])
            self.assertEqual(path.stat().st_size, stat.st_size)
            self.assertEqual(path.stat().st_mtime_ns, stat.st_mtime_ns)
            self.assertEqual(after[int(audio_at):], before[int(audio_at):])
            self.assertEqual(info["audio_offset"], audio_at)

    def test_preview_does_not_write(self) -> None:
        """Preview lists the file and leaves the bytes unchanged."""
        with TempLibrary() as temp:
            path = temp.root / "plain.flac"
            write_silent_flac(path, padding=4096)
            _link(temp.db, 1, path)
            before = path.read_bytes()
            report = flac_seek.preview(temp.db, library.LIBRARY_SPACE, None)
            self.assertTrue(report["preview"])
            self.assertGreaterEqual(int(report["missing"]), 1)
            self.assertEqual(path.read_bytes(), before)

    def test_too_little_padding_is_left_alone(self) -> None:
        """Apply refuses a plan whose only file has too little padding."""
        with TempLibrary() as temp:
            path = temp.root / "tight.flac"
            write_silent_flac(path, padding=8)
            _link(temp.db, 1, path)
            before = path.read_bytes()
            with mock.patch("snapshots.serato_dj_running", return_value=False):
                with self.assertRaises(library.LibraryError):
                    _apply_previewed(temp.db, library.LIBRARY_SPACE, None)
            self.assertEqual(path.read_bytes(), before)

    def test_undo_puts_the_original_bytes_back(self) -> None:
        """Undo restores the pre-write FLAC."""
        with TempLibrary() as temp:
            path = temp.root / "plain.flac"
            write_silent_flac(path, padding=4096)
            _link(temp.db, 1, path)
            before = path.read_bytes()
            with mock.patch("snapshots.serato_dj_running", return_value=False):
                result = _apply_previewed(temp.db, library.LIBRARY_SPACE, None)
                snapshot_id = result.get("snapshot_id")
                self.assertIsInstance(snapshot_id, str)
                flac_seek.undo(str(snapshot_id))
            self.assertEqual(path.read_bytes(), before)
            self.assertFalse(flac_seek.inspect_flac(path)["has_seektable"])

    def test_apply_without_confirm_does_not_write(self) -> None:
        """POST apply without confirm is refused and writes nothing."""
        with TempLibrary() as temp:
            path = temp.root / "plain.flac"
            write_silent_flac(path, padding=4096)
            _link(temp.db, 1, path)
            before = path.read_bytes()
            with self.assertRaises(library.LibraryError):
                flac_seek.action({"action": "apply", "space": library.LIBRARY_SPACE})
            self.assertEqual(path.read_bytes(), before)

    def test_undo_refuses_a_file_changed_after_the_write(self) -> None:
        """Undo leaves a DJ edit in place and does not restore the old bytes."""
        with TempLibrary() as temp:
            path = temp.root / "plain.flac"
            write_silent_flac(path, padding=4096)
            _link(temp.db, 1, path)
            with mock.patch("snapshots.serato_dj_running", return_value=False):
                result = _apply_previewed(temp.db, library.LIBRARY_SPACE, None)
                snapshot_id = result.get("snapshot_id")
                self.assertIsInstance(snapshot_id, str)
                edited = bytearray(path.read_bytes())
                edited[-1] ^= 0x01
                path.write_bytes(edited)
                with self.assertRaises(library.LibraryError) as raised:
                    flac_seek.undo(str(snapshot_id))
            self.assertEqual(raised.exception.message, flac_seek.UNDO_STALE)
            self.assertEqual(path.read_bytes(), bytes(edited))
            self.assertTrue(flac_seek.inspect_flac(path)["has_seektable"])

    def test_undo_refuses_a_replaced_file(self) -> None:
        """Undo leaves a replacement FLAC in place and does not restore the old file."""
        with TempLibrary() as temp:
            path = temp.root / "plain.flac"
            write_silent_flac(path, padding=4096)
            _link(temp.db, 1, path)
            with mock.patch("snapshots.serato_dj_running", return_value=False):
                result = _apply_previewed(temp.db, library.LIBRARY_SPACE, None)
                snapshot_id = result.get("snapshot_id")
                self.assertIsInstance(snapshot_id, str)
                write_silent_flac(path, seconds=30, padding=4096)
                replaced = path.read_bytes()
                with self.assertRaises(library.LibraryError) as raised:
                    flac_seek.undo(str(snapshot_id))
            self.assertEqual(raised.exception.message, flac_seek.UNDO_STALE)
            self.assertEqual(path.read_bytes(), replaced)

    def test_apply_writes_only_the_previewed_files(self) -> None:
        """A file that becomes writable after preview is not written."""
        with TempLibrary() as temp:
            first = temp.root / "a.flac"
            second = temp.root / "b.flac"
            write_silent_flac(first, padding=4096)
            write_silent_flac(second, padding=8)
            _link(temp.db, 1, first)
            _link(temp.db, 2, second)
            plan = flac_seek.preview(temp.db, library.LIBRARY_SPACE, None)
            writable = plan.get("writable")
            self.assertIsInstance(writable, list)
            write_silent_flac(second, padding=4096)
            before_second = second.read_bytes()
            with mock.patch("snapshots.serato_dj_running", return_value=False):
                result = flac_seek.apply(
                    temp.db, library.LIBRARY_SPACE, None, expected=writable
                )
            self.assertEqual(result.get("files"), ["a.flac"])
            self.assertTrue(flac_seek.inspect_flac(first)["has_seektable"])
            self.assertEqual(second.read_bytes(), before_second)
            self.assertFalse(flac_seek.inspect_flac(second)["has_seektable"])

    def test_apply_without_preview_files_does_not_write(self) -> None:
        """Apply without the previewed file list writes nothing."""
        with TempLibrary() as temp:
            path = temp.root / "plain.flac"
            write_silent_flac(path, padding=4096)
            _link(temp.db, 1, path)
            before = path.read_bytes()
            with mock.patch("snapshots.serato_dj_running", return_value=False):
                with self.assertRaises(library.LibraryError):
                    flac_seek.apply(temp.db, library.LIBRARY_SPACE, None)
            self.assertEqual(path.read_bytes(), before)

    def test_library_archive_drive_is_refused(self) -> None:
        """A library FLAC on an archive-role drive is not written."""
        with TempLibrary() as temp:
            path = temp.root / "plain.flac"
            write_silent_flac(path, padding=4096)
            _link(temp.db, 1, path)
            before = path.read_bytes()
            plan = flac_seek.preview(temp.db, library.LIBRARY_SPACE, None)
            with mock.patch("flac_seek.drive_roles.volume_key", return_value="/Volumes/ARCHIVE"):
                with mock.patch("flac_seek.drive_roles.get_role", return_value="archive"):
                    with mock.patch("snapshots.serato_dj_running", return_value=False):
                        with self.assertRaises(library.LibraryError):
                            flac_seek.apply(
                                temp.db,
                                library.LIBRARY_SPACE,
                                None,
                                expected=plan.get("writable"),
                            )
            self.assertEqual(path.read_bytes(), before)


class StickScanTests(unittest.TestCase):
    """Stick walks skip names that start with a dot."""

    def test_dot_flac_is_not_listed(self) -> None:
        """A ``._`` AppleDouble file is not reported as a track."""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            real = root / "track.flac"
            apple = root / "._track.flac"
            write_silent_flac(real, padding=4096)
            apple.write_bytes(b"AppleDouble")
            report = flac_seek.scan(Path("missing.sqlite"), library.LIBRARY_SPACE, None, str(root))
            names = [row["file"] for row in report["files"]]  # type: ignore[index]
            self.assertIn("track.flac", names)
            self.assertNotIn("._track.flac", names)

    def test_skip_stick_name(self) -> None:
        """Names starting with a dot are skipped. A normal name is kept."""
        self.assertTrue(flac_seek.skip_stick_name("._track.flac"))
        self.assertTrue(flac_seek.skip_stick_name(".hidden.flac"))
        self.assertFalse(flac_seek.skip_stick_name("track.flac"))

    def test_stick_health_skips_dot_audio(self) -> None:
        """Stick check does not sample a ``._`` file as audio."""
        import stick_health

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "song.mp3").write_bytes(b"ID3" + bytes(64))
            (root / "._song.mp3").write_bytes(b"AppleDouble")
            found = stick_health._collect_audio(root)
            names = [path.name for path in found]
            self.assertIn("song.mp3", names)
            self.assertNotIn("._song.mp3", names)

    def test_missing_drive_is_refused(self) -> None:
        """A drive that is not a directory is refused and is not walked."""
        with self.assertRaises(library.LibraryError):
            flac_seek.scan(
                Path("missing.sqlite"),
                library.LIBRARY_SPACE,
                None,
                "/no/such/flac-seek-stick",
            )

    def test_inspect_refuses_a_file_outside_the_root(self) -> None:
        """A FLAC outside the named root is not opened."""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "stick"
            outside = Path(folder) / "outside.flac"
            root.mkdir()
            write_silent_flac(outside, padding=4096)
            info = flac_seek.inspect_flac(outside, str(root))
            self.assertFalse(info["opened"])
            self.assertEqual(outside.read_bytes()[:4], b"fLaC")

    def test_dotdot_drive_stays_on_the_resolved_stick(self) -> None:
        """A ``..`` drive path is resolved, then only that folder is walked."""
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            stick = base / "stick"
            nested = stick / "nested"
            nested.mkdir(parents=True)
            outside = base / "outside.flac"
            inside = stick / "track.flac"
            write_silent_flac(outside, padding=4096)
            write_silent_flac(inside, padding=4096)
            report = flac_seek.scan(
                Path("missing.sqlite"),
                library.LIBRARY_SPACE,
                None,
                str(nested / ".."),
            )
            names = [row["file"] for row in report["files"]]  # type: ignore[index]
            self.assertIn("track.flac", names)
            self.assertNotIn("outside.flac", names)

    def test_symlink_flac_is_not_listed(self) -> None:
        """A shortcut FLAC is not followed off the stick."""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            real = root / "track.flac"
            link = root / "alias.flac"
            write_silent_flac(real, padding=4096)
            link.symlink_to(real)
            report = flac_seek.scan(Path("missing.sqlite"), library.LIBRARY_SPACE, None, str(root))
            names = [row["file"] for row in report["files"]]  # type: ignore[index]
            self.assertIn("track.flac", names)
            self.assertNotIn("alias.flac", names)

    def test_archive_drive_is_refused(self) -> None:
        """An archive-role stick is not written."""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / "track.flac"
            write_silent_flac(path, padding=4096)
            before = path.read_bytes()
            with mock.patch("flac_seek.drive_roles.volume_key", return_value="/Volumes/ARCHIVE"):
                with mock.patch("flac_seek.drive_roles.get_role", return_value="archive"):
                    with mock.patch("snapshots.serato_dj_running", return_value=False):
                        with self.assertRaises(library.LibraryError):
                            _apply_previewed(
                                Path("missing.sqlite"),
                                library.LIBRARY_SPACE,
                                None,
                                str(root),
                            )
            self.assertEqual(path.read_bytes(), before)


class HttpTests(unittest.TestCase):
    """``GET`` and ``POST /api/flac-seek``."""

    def test_get_lists_missing_table_and_post_preview_does_not_write(self) -> None:
        """GET lists the file. POST preview leaves the bytes unchanged."""
        import json
        import threading
        import urllib.request
        from http.server import ThreadingHTTPServer

        import server

        with TempLibrary() as temp:
            path = temp.root / "plain.flac"
            write_silent_flac(path, padding=4096)
            _link(temp.db, 1, path)
            before = path.read_bytes()
            httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
            thread = threading.Thread(target=httpd.serve_forever, daemon=True)
            thread.start()
            try:
                host, port = httpd.server_address[:2]
                with urllib.request.urlopen(
                    f"http://{host}:{port}/api/flac-seek?space=Serato%20Library&crate=all"
                ) as response:
                    payload = json.loads(response.read().decode("utf-8"))
                self.assertGreaterEqual(payload["missing"], 1)
                request = urllib.request.Request(
                    f"http://{host}:{port}/api/flac-seek",
                    data=json.dumps({"action": "preview", "space": "Serato Library"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(request) as response:
                    preview = json.loads(response.read().decode("utf-8"))
                self.assertTrue(preview["preview"])
                self.assertEqual(path.read_bytes(), before)
            finally:
                httpd.shutdown()
                thread.join(timeout=5)
                httpd.server_close()


class GigCheckTests(unittest.TestCase):
    """The gig check lists a missing seek table."""

    def test_gig_check_lists_missing_seek_table(self) -> None:
        """Ready names a FLAC with no SEEKTABLE and does not write it."""
        import gig_check

        with TempLibrary() as temp:
            path = temp.root / "plain.flac"
            write_silent_flac(path, padding=4096)
            _link(temp.db, 1, path)
            before = path.read_bytes()
            report = gig_check.report_to_dict(
                gig_check.run_gig_check(temp.db, space=library.LIBRARY_SPACE)
            )
            text = " ".join(
                str(line.get("summary") if isinstance(line, dict) else line)
                for line in report.get("holding_it_back", [])
            )
            self.assertIn("seek table", text.lower())
            self.assertEqual(path.read_bytes(), before)
