"""Salvage a partly readable database V2 or crate without inventing tracks.

The bytes are synthetic. Nothing here is a user's library or audio file.
"""

from __future__ import annotations

import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import crate_salvage
import error_codes
import library
import snapshots
from tests.fixture import TempLibrary
from tests.test_untrusted_input import _chunk, _crate, _otrk, _text_chunk

A = "/Music/A.mp3"
B = "/Music/B.mp3"
C = "/Music/C.mp3"
D = "/Music/D.mp3"


def _symlinks_work() -> bool:
    """Return whether this OS lets the test create a symlink."""
    with tempfile.TemporaryDirectory() as tmp:
        try:
            os.symlink(Path(tmp) / "target", Path(tmp) / "link")
        except (OSError, NotImplementedError):
            return False
    return True


def _db_otrk(row: dict[str, object]) -> bytes:
    """Encode one database V2 track without using the salvage writer.

    Args:
        row: Path plus any of title, artist, album, bpm, type, and
            serato_missing.

    Returns:
        One ``otrk`` chunk.
    """
    bits: list[bytes] = []
    for tag, key in (
        ("tsng", "title"),
        ("tart", "artist"),
        ("talb", "album"),
        ("tbpm", "bpm"),
        ("ttyp", "type"),
    ):
        if key in row:
            bits.append(_text_chunk(tag, str(row[key])))
    if "serato_missing" in row:
        flag = b"\x01" if row["serato_missing"] else b"\x00"
        bits.append(_chunk("bmis", flag))
    bits.append(_text_chunk("pfil", str(row["path"])))
    return _chunk("otrk", b"".join(bits))


def _database(rows: list[dict[str, object]]) -> bytes:
    """Encode a synthetic database V2 file.

    Args:
        rows: Track rows.

    Returns:
        A ``vrsn`` chunk plus one ``otrk`` per row.
    """
    parts = [_text_chunk("vrsn", "2.0/Serato Scratch LIVE Database")]
    parts.extend(_db_otrk(row) for row in rows)
    return b"".join(parts)


def _plant(root: Path, relative: str, data: bytes) -> Path:
    """Write one synthetic Serato file under ``root``.

    Args:
        root: Temporary directory.
        relative: Path whose parents include ``_Serato_``.
        data: File bytes.

    Returns:
        The file that was written.
    """
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def _names(root: Path) -> list[str]:
    """Return sorted relative names under ``root``.

    Args:
        root: Directory to list.

    Returns:
        Relative POSIX paths. Shortcuts are not followed.
    """
    found: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        current = Path(dirpath)
        for name in dirnames:
            found.append((current / name).relative_to(root).as_posix() + "/")
        for name in filenames:
            found.append((current / name).relative_to(root).as_posix())
    return sorted(found)


class CrateSalvageTests(unittest.TestCase):
    """Analyze, rebuild, and swap stay inside the rules for #546."""

    def test_partial_crate_fills_from_newest_backup(self) -> None:
        """A cut-off crate keeps the readable tracks and the newest suffix."""
        full = _crate([A, B, C])
        partial = full[:-3]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            crate = _plant(root, "Stick/_Serato_/Subcrates/House.crate", partial)
            before = crate.read_bytes()
            listing = _names(root)
            report = crate_salvage.analyze_path(
                str(crate),
                [
                    crate_salvage.BackupCopy("new", full),
                    crate_salvage.BackupCopy("old", _crate([A, B, C, D])),
                ],
            )
            self.assertEqual(crate.read_bytes(), before)
            self.assertEqual(_names(root), listing)
            self.assertEqual(report["kind"], "crate")
            self.assertFalse(report["written"])
            self.assertFalse(report["preview"])
            self.assertEqual(report["sha256"], hashlib.sha256(partial).hexdigest())
            self.assertEqual(
                [(row["path"], row["source"]) for row in report["readable"]],
                [(A, "live"), (B, "live")],
            )
            self.assertEqual(
                [(row["path"], row["source"]) for row in report["filled"]],
                [(C, "new")],
            )
            self.assertEqual(report["unreadable"], [{"name": "truncated-body"}])
            self.assertNotIn(D, [row["path"] for row in report["filled"]])

    def test_partial_database_v2_fills_fields(self) -> None:
        """A cut-off database V2 copies fields from the backup, not a guess."""
        first = {"path": A, "title": "Alpha", "artist": "One"}
        second = {
            "path": B,
            "title": "Beta",
            "artist": "Two",
            "album": "Night",
            "bpm": "120",
            "serato_missing": True,
        }
        full = _database([first, second])
        partial = full[:-3]
        with tempfile.TemporaryDirectory() as tmp:
            path = _plant(Path(tmp), "Stick/_Serato_/database V2", partial)
            report = crate_salvage.analyze_path(
                str(path),
                [crate_salvage.BackupCopy("db-snap", full)],
            )
            self.assertEqual(report["kind"], "database")
            self.assertEqual(len(report["readable"]), 1)
            live = report["readable"][0]
            self.assertEqual(live["path"], A)
            self.assertEqual(live["title"], "Alpha")
            self.assertEqual(live["artist"], "One")
            self.assertEqual(live["source"], "live")
            self.assertNotIn("serato_missing", live)
            self.assertEqual(len(report["filled"]), 1)
            filled = report["filled"][0]
            self.assertEqual(filled["path"], B)
            self.assertEqual(filled["title"], "Beta")
            self.assertEqual(filled["artist"], "Two")
            self.assertEqual(filled["album"], "Night")
            self.assertEqual(filled["bpm"], "120")
            self.assertIs(filled["serato_missing"], True)
            self.assertEqual(filled["source"], "db-snap")
            self.assertEqual(report["unreadable"], [{"name": "truncated-body"}])

    def test_missing_backup_lists_unreadable_and_does_not_invent(self) -> None:
        """No backup means the gap stays empty."""
        partial = _crate([A, B, C])[:-3]
        with tempfile.TemporaryDirectory() as tmp:
            crate = _plant(Path(tmp), "Stick/_Serato_/Subcrates/House.crate", partial)
            report = crate_salvage.analyze_path(str(crate), [])
            self.assertEqual([row["path"] for row in report["readable"]], [A, B])
            self.assertEqual(report["filled"], [])
            self.assertEqual(report["unreadable"], [{"name": "truncated-body"}])
            self.assertNotIn(C, [row["path"] for row in report["readable"]])

    def test_complete_crate_does_not_resurrect_deleted(self) -> None:
        """A file that parses clean is not filled from a longer backup."""
        with tempfile.TemporaryDirectory() as tmp:
            crate = _plant(Path(tmp), "Stick/_Serato_/Subcrates/House.crate", _crate([A, B]))
            report = crate_salvage.analyze_path(
                str(crate),
                [crate_salvage.BackupCopy("old", _crate([A, B, C]))],
            )
            self.assertEqual(report["unreadable"], [])
            self.assertEqual(report["filled"], [])
            self.assertNotIn(C, [row["path"] for row in report["readable"]])

    def test_newer_empty_suffix_does_not_fall_through(self) -> None:
        """A newer backup that already ends at the live tracks wins."""
        partial = _crate([A, B, C])[:-3]
        with tempfile.TemporaryDirectory() as tmp:
            crate = _plant(Path(tmp), "Stick/_Serato_/Subcrates/House.crate", partial)
            report = crate_salvage.analyze_path(
                str(crate),
                [
                    crate_salvage.BackupCopy("new", _crate([A, B])),
                    crate_salvage.BackupCopy("old", _crate([A, B, C])),
                ],
            )
            self.assertEqual(report["filled"], [])

    def test_older_backup_fills_when_newer_prefix_differs(self) -> None:
        """A newer backup that does not start with the live tracks is skipped."""
        partial = _crate([A, B, C])[:-3]
        with tempfile.TemporaryDirectory() as tmp:
            crate = _plant(Path(tmp), "Stick/_Serato_/Subcrates/House.crate", partial)
            report = crate_salvage.analyze_path(
                str(crate),
                [
                    crate_salvage.BackupCopy("new", _crate(["/Music/Z.mp3"])),
                    crate_salvage.BackupCopy("old", _crate([A, B, C])),
                ],
            )
            self.assertEqual(
                [(row["path"], row["source"]) for row in report["filled"]],
                [(C, "old")],
            )

    def test_empty_prefix_fills_the_matching_backup(self) -> None:
        """No readable track still takes the newest backup that starts empty."""
        data = _text_chunk("vrsn", "1.0/Serato ScratchLive Crate")[:-3]
        with tempfile.TemporaryDirectory() as tmp:
            crate = _plant(Path(tmp), "Stick/_Serato_/Subcrates/House.crate", data)
            report = crate_salvage.analyze_path(
                str(crate),
                [crate_salvage.BackupCopy("snap", _crate([A, B]))],
            )
            self.assertEqual(report["readable"], [])
            self.assertEqual(
                [(row["path"], row["source"]) for row in report["filled"]],
                [(A, "snap"), (B, "snap")],
            )

    def test_failed_verify_leaves_original_and_deletes_temp(self) -> None:
        """A rebuild that does not reparse is deleted and the file stays."""
        payload = _crate([A, B])
        with tempfile.TemporaryDirectory() as tmp:
            crate = _plant(Path(tmp), "Stick/_Serato_/Subcrates/House.crate", payload)
            digest = hashlib.sha256(payload).hexdigest()
            created: list[str] = []
            real_mkstemp = tempfile.mkstemp
            real_assemble = crate_salvage._assemble

            def spy(*args: object, **kwargs: object) -> tuple[int, str]:
                fd, name = real_mkstemp(*args, **kwargs)
                created.append(name)
                return fd, name

            def bad(data: bytes, filled: list[dict[str, object]], kind: str) -> bytes:
                return real_assemble(data, filled, kind) + _otrk("ptrk", "/Music/Extra.mp3")

            with (
                mock.patch("crate_salvage.tempfile.mkstemp", side_effect=spy),
                mock.patch("crate_salvage._assemble", side_effect=bad),
                mock.patch("safe_write.run", side_effect=AssertionError("swap")),
            ):
                with self.assertRaises(library.LibraryError) as caught:
                    crate_salvage.action(
                        {"action": "apply", "path": str(crate), "confirm": True},
                        [],
                    )
            self.assertEqual(caught.exception.message, crate_salvage.VERIFY)
            self.assertEqual(hashlib.sha256(crate.read_bytes()).hexdigest(), digest)
            self.assertTrue(created)
            for name in created:
                self.assertFalse(Path(name).exists())

    def test_path_outside_serato_macos_and_windows(self) -> None:
        """A path outside ``_Serato_`` is refused before the file is read."""
        outside = [
            "/tmp/not-serato/House.crate",
            r"C:\Music\House.crate",
            r"C:\Library\database V2",
            r"D:\Sets\_Serato_\..\House.crate",
        ]
        with mock.patch.object(Path, "read_bytes", side_effect=AssertionError("read")):
            for raw in outside:
                with self.subTest(raw=raw):
                    with self.assertRaises(library.LibraryError) as caught:
                        crate_salvage.guard_path(raw)
                    self.assertEqual(caught.exception.message, crate_salvage.OUTSIDE)
            with self.assertRaises(library.LibraryError) as bad:
                crate_salvage.guard_path(r"C:\Music\_Serato_\notes.txt")
            self.assertEqual(bad.exception.message, crate_salvage.BAD_NAME)

    def test_bad_name_and_null_never_touch_the_file(self) -> None:
        """A wrong name, a null, or a non-string is refused before Path."""
        samples: list[object] = ["", "House.CRATE", "nope", None, 12, "House.crate\x00"]
        with mock.patch.object(Path, "read_bytes", side_effect=AssertionError("read")):
            with mock.patch.object(Path, "lstat", side_effect=AssertionError("stat")):
                for raw in samples:
                    with self.subTest(raw=raw):
                        with self.assertRaises(library.LibraryError) as caught:
                            crate_salvage.guard_path(raw)
                        self.assertEqual(caught.exception.message, crate_salvage.BAD_NAME)

    def test_missing_file_is_error(self) -> None:
        """A missing crate is an error and nothing is written."""
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "Stick" / "_Serato_" / "Subcrates"
            folder.mkdir(parents=True)
            missing = folder / "House.crate"
            with mock.patch.object(Path, "read_bytes", side_effect=AssertionError("read")):
                with self.assertRaises(library.LibraryError) as caught:
                    crate_salvage.guard_path(str(missing))
            self.assertEqual(caught.exception.message, crate_salvage.MISSING)
            self.assertFalse(missing.exists())

    @unittest.skipUnless(_symlinks_work(), "symlinks are not available")
    def test_symlink_escape(self) -> None:
        """A shortcut that leaves ``_Serato_`` is refused before a read."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            outside = root / "outside" / "House.crate"
            outside.parent.mkdir()
            outside.write_bytes(_crate([A]))
            link = root / "Stick" / "_Serato_" / "Subcrates" / "House.crate"
            link.parent.mkdir(parents=True)
            os.symlink(outside, link)
            with mock.patch.object(Path, "read_bytes", side_effect=AssertionError("read")):
                with self.assertRaises(library.LibraryError) as caught:
                    crate_salvage.guard_path(str(link))
            self.assertEqual(caught.exception.message, crate_salvage.SYMLINK)

    @unittest.skipUnless(_symlinks_work(), "symlinks are not available")
    def test_parent_symlink_escape(self) -> None:
        """A real file reached through a shortcut directory is refused."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            outside = root / "outside"
            outside.mkdir()
            target = outside / "House.crate"
            target.write_bytes(_crate([A]))
            serato = root / "Stick" / "_Serato_"
            serato.mkdir(parents=True)
            os.symlink(outside, serato / "Subcrates")
            with mock.patch.object(Path, "read_bytes", side_effect=AssertionError("read")):
                with self.assertRaises(library.LibraryError) as caught:
                    crate_salvage.guard_path(str(serato / "Subcrates" / "House.crate"))
            self.assertEqual(caught.exception.message, crate_salvage.SYMLINK)

    @unittest.skipUnless(_symlinks_work(), "symlinks are not available")
    def test_symlink_inside_returns_the_target(self) -> None:
        """A shortcut that stays inside ``_Serato_`` resolves to the file."""
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "Stick" / "_Serato_" / "Subcrates"
            folder.mkdir(parents=True)
            real = folder / "Real.crate"
            real.write_bytes(_crate([A]))
            link = folder / "Alias.crate"
            os.symlink(real, link)
            found = crate_salvage.guard_path(str(link))
            self.assertEqual(found, real.resolve())
            self.assertTrue(found.is_file())

    def test_preview_writes_nothing(self) -> None:
        """Preview does not create a temp file or change the crate."""
        payload = _crate([A, B, C])[:-3]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            crate = _plant(root, "Stick/_Serato_/Subcrates/House.crate", payload)
            before = crate.read_bytes()
            listing = _names(root)
            with mock.patch("crate_salvage.tempfile.mkstemp", side_effect=AssertionError("temp")):
                report = crate_salvage.action(
                    {"action": "preview", "path": str(crate)},
                    [],
                )
            self.assertTrue(report["preview"])
            self.assertFalse(report["written"])
            self.assertEqual(crate.read_bytes(), before)
            self.assertEqual(_names(root), listing)
            self.assertEqual(report["filled"], [])

    def test_apply_without_confirm_writes_nothing(self) -> None:
        """Apply without confirm does not build a temp file."""
        with tempfile.TemporaryDirectory() as tmp:
            crate = _plant(Path(tmp), "Stick/_Serato_/Subcrates/House.crate", _crate([A]))
            before = crate.read_bytes()
            with mock.patch("crate_salvage.tempfile.mkstemp", side_effect=AssertionError("temp")):
                with self.assertRaises(library.LibraryError) as caught:
                    crate_salvage.action(
                        {"action": "apply", "path": str(crate), "confirm": False},
                        [],
                    )
            self.assertEqual(caught.exception.message, crate_salvage.NEEDS_CONFIRM)
            self.assertEqual(crate.read_bytes(), before)

    def test_empty_readable_does_not_write(self) -> None:
        """Nothing readable and no backup fill does not write."""
        data = _text_chunk("vrsn", "1.0/Serato ScratchLive Crate")[:-3]
        with tempfile.TemporaryDirectory() as tmp:
            crate = _plant(Path(tmp), "Stick/_Serato_/Subcrates/House.crate", data)
            before = crate.read_bytes()
            with (
                mock.patch("crate_salvage.tempfile.mkstemp", side_effect=AssertionError("temp")),
                mock.patch("safe_write.run", side_effect=AssertionError("swap")),
            ):
                report = crate_salvage.action(
                    {"action": "apply", "path": str(crate), "confirm": True},
                    [],
                )
            self.assertFalse(report["written"])
            self.assertFalse(report["preview"])
            self.assertEqual(report["message"], crate_salvage.NOTHING)
            self.assertEqual(report["code"], "crate_salvage_empty")
            self.assertEqual(crate.read_bytes(), before)

    def test_unknown_action_and_undo_guards(self) -> None:
        """A bad action, a missing confirm, and a missing id do not restore."""
        with mock.patch("safe_write.undo_preimage", side_effect=AssertionError("undo")):
            with self.assertRaises(library.LibraryError) as unknown:
                crate_salvage.action({"action": "nope"})
            self.assertEqual(unknown.exception.message, "That action is not available.")
            self.assertEqual(unknown.exception.status, 404)
            with self.assertRaises(library.LibraryError) as needs:
                crate_salvage.action({"action": "undo", "confirm": False, "snapshot_id": "abc"})
            self.assertEqual(needs.exception.message, crate_salvage.NEEDS_UNDO)
            with self.assertRaises(library.LibraryError) as missing:
                crate_salvage.action({"action": "undo", "confirm": True, "snapshot_id": ""})
            self.assertEqual(missing.exception.message, crate_salvage.MISSING_UNDO)

    def test_apply_and_undo(self) -> None:
        """Apply swaps the checked rebuild and undo puts the original back."""
        full = _crate([A, B, C])
        partial = full[:-3]
        with tempfile.TemporaryDirectory() as tmp:
            crate = _plant(Path(tmp), "Stick/_Serato_/Subcrates/House.crate", partial)
            before = hashlib.sha256(partial).hexdigest()
            with TempLibrary():
                with (
                    mock.patch("library.status", return_value={"open": False}),
                    mock.patch("snapshots.write_block_message", return_value=None),
                    mock.patch("snapshots.serato_dj_running", return_value=False),
                ):
                    report = crate_salvage.action(
                        {"action": "apply", "path": str(crate), "confirm": True},
                        [crate_salvage.BackupCopy("snap", full)],
                    )
                    self.assertTrue(report["written"])
                    self.assertIsInstance(report["snapshot_id"], str)
                    self.assertNotEqual(report["snapshot_id"], "")
                    self.assertEqual(snapshots.parse_serato_bytes(crate.read_bytes()), [A, B, C])
                    crate_salvage.action(
                        {
                            "action": "undo",
                            "confirm": True,
                            "snapshot_id": report["snapshot_id"],
                        }
                    )
                    self.assertEqual(hashlib.sha256(crate.read_bytes()).hexdigest(), before)

    def test_readable_without_backup_rewrites_complete_chunks(self) -> None:
        """Readable tracks with no fill still replace the cut-off tail."""
        partial = _crate([A, B, C])[:-3]
        with tempfile.TemporaryDirectory() as tmp:
            crate = _plant(Path(tmp), "Stick/_Serato_/Subcrates/House.crate", partial)
            with TempLibrary():
                with (
                    mock.patch("library.status", return_value={"open": False}),
                    mock.patch("snapshots.write_block_message", return_value=None),
                    mock.patch("snapshots.serato_dj_running", return_value=False),
                ):
                    report = crate_salvage.action(
                        {"action": "apply", "path": str(crate), "confirm": True},
                        [],
                    )
            self.assertTrue(report["written"])
            self.assertEqual(snapshots.parse_serato_bytes(crate.read_bytes()), [A, B])

    def test_error_sentences_match_catalog(self) -> None:
        """Each fixed sentence is the catalog key for its stable code."""
        pairs = {
            crate_salvage.OUTSIDE: "crate_salvage_outside",
            crate_salvage.BAD_NAME: "crate_salvage_name",
            crate_salvage.MISSING: "crate_salvage_missing",
            crate_salvage.SYMLINK: "crate_salvage_symlink",
            crate_salvage.NEEDS_CONFIRM: "crate_salvage_confirm",
            crate_salvage.NEEDS_UNDO: "crate_salvage_undo",
            crate_salvage.MISSING_UNDO: "crate_salvage_undo_missing",
            crate_salvage.NOTHING: "crate_salvage_empty",
            crate_salvage.VERIFY: "crate_salvage_verify",
        }
        for sentence, code in pairs.items():
            self.assertEqual(error_codes.ERROR_CODES[sentence], code)
