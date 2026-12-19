"""Parse check after an outside change, and restore of the last good snapshot.

The files are synthetic. The check must not rewrite the live library.
"""

from __future__ import annotations

import hashlib
import os
import tempfile
import unittest
from pathlib import Path

import library
import library_readable
import snapshots
from snapshots import DriveSpec, SnapshotStore
from tests.fixture import TempLibrary
from tests.test_untrusted_input import _crate, _database_v2

HOUSE = "House.crate"
TRACK = "/Music/A.mp3"


def _stamp(folder: Path) -> dict[str, tuple[str, int]]:
    """Hash and mtime every file under ``folder``.

    Args:
        folder: Directory to walk.

    Returns:
        Relative path to ``(sha256, mtime_ns)``.
    """
    stamp: dict[str, tuple[str, int]] = {}
    for dirpath, dirnames, filenames in os.walk(folder, followlinks=False):
        dirnames[:] = [name for name in dirnames if name != "Backups"]
        current = Path(dirpath)
        for name in filenames:
            path = current / name
            if path.is_symlink() or not path.is_file():
                continue
            rel = path.relative_to(folder).as_posix()
            stamp[rel] = (hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns)
    return stamp


def _quiet(store: SnapshotStore) -> SnapshotStore:
    """Ignore a real Serato process.

    Args:
        store: Store under test.

    Returns:
        The same store.
    """
    store.serato_running = lambda: False
    store.process_names = lambda: []
    return store


def _drive(temp: TempLibrary) -> tuple[Path, SnapshotStore, snapshots.DriveSpec]:
    """Plant one ``_Serato_`` folder beside the temporary library.

    Args:
        temp: Open temporary library.

    Returns:
        The ``_Serato_`` folder, a quiet store, and the drive spec.
    """
    serato = temp.root / "_Serato_"
    (serato / "Subcrates").mkdir(parents=True)
    spec = DriveSpec(
        drive_id="tour",
        label="Tour",
        serato_root=serato,
        music_root=temp.root,
        role="external",
        present=True,
    )
    store = _quiet(SnapshotStore(temp.db, [spec]))
    return serato, store, spec


def _beatgrid_file(path: Path, payload: bytes) -> None:
    """Write a tiny ID3 file with one Serato BeatGrid frame.

    Args:
        path: File to create.
        payload: BeatGrid bytes.
    """
    description = b"Serato BeatGrid\x00"
    body = bytes([0]) + b"application/octet-stream\x00\x00" + description + payload
    frame = b"GEOB" + len(body).to_bytes(4, "big") + b"\x00\x00" + body
    size = len(frame)
    synchsafe = bytes((
        (size >> 21) & 0x7F,
        (size >> 14) & 0x7F,
        (size >> 7) & 0x7F,
        size & 0x7F,
    ))
    path.write_bytes(b"ID3" + bytes([3, 0, 0]) + synchsafe + frame)


class LibraryReadableTests(unittest.TestCase):
    """Read-only parse check and restore rules for #562."""

    def test_malformed_crate_is_named_once(self) -> None:
        """A cut-off crate is one problem named House."""
        with TempLibrary() as temp:
            serato, store, spec = _drive(temp)
            crate = serato / "Subcrates" / HOUSE
            crate.write_bytes(_crate([TRACK])[:-3])
            report = library_readable.check(temp.db, drives=[spec], store=store)
            names = [row["name"] for row in report["problems"]]
            self.assertEqual(names, ["House"])
            self.assertEqual(report["problems"][0]["kind"], "crate")
            self.assertFalse(report["written"])

    def test_malformed_database_v2_is_named(self) -> None:
        """A cut-off database V2 is named and the file is not rewritten."""
        with TempLibrary() as temp:
            serato, store, spec = _drive(temp)
            database = serato / "database V2"
            database.write_bytes(_database_v2([TRACK])[:-3])
            before = database.read_bytes()
            report = library_readable.check(temp.db, drives=[spec], store=store)
            self.assertEqual(
                [(row["kind"], row["name"]) for row in report["problems"]],
                [("database", "database V2")],
            )
            self.assertEqual(database.read_bytes(), before)

    def test_bad_tag_sample_names_the_track(self) -> None:
        """A BeatGrid this parser cannot read is named on that track."""
        with TempLibrary() as temp:
            serato, store, spec = _drive(temp)
            audio = temp.root / "bad.mp3"
            _beatgrid_file(audio, b"\x02short")
            import sqlite3
            from contextlib import closing

            with closing(sqlite3.connect(temp.db)) as conn:
                conn.execute(
                    "UPDATE asset SET portable_id = ?, name = ? WHERE id = 1",
                    (str(audio), "Opener"),
                )
                conn.commit()
            report = library_readable.check(temp.db, drives=[spec], store=store)
            tags = [row for row in report["problems"] if row["kind"] == "tag"]
            self.assertEqual(len(tags), 1)
            self.assertEqual(tags[0]["name"], "Opener")
            self.assertEqual(tags[0]["issue"], "beatgrid")
            self.assertGreaterEqual(report["sampled_tags"], 1)

    def test_clean_library_has_no_flags_and_leaves_files(self) -> None:
        """A library that parses produces no flags and the live files stay."""
        with TempLibrary() as temp:
            serato, store, spec = _drive(temp)
            (serato / "Subcrates" / HOUSE).write_bytes(_crate([TRACK]))
            (serato / "database V2").write_bytes(_database_v2([TRACK]))
            before = _stamp(temp.root)
            report = library_readable.check(temp.db, drives=[spec], store=store)
            self.assertEqual(report["problems"], [])
            self.assertEqual(_stamp(temp.root), before)
            self.assertFalse(report["written"])

    def test_no_good_snapshot_says_so_and_does_not_write(self) -> None:
        """With no snapshot, restore writes nothing and names salvage."""
        with TempLibrary() as temp:
            serato, store, spec = _drive(temp)
            crate = serato / "Subcrates" / HOUSE
            crate.write_bytes(_crate([TRACK])[:-3])
            before = crate.read_bytes()
            report = library_readable.check(temp.db, drives=[spec], store=store)
            self.assertIsNone(report["good_snapshot"])
            self.assertEqual(report["no_snapshot"], library_readable.NO_SNAPSHOT)
            self.assertIn("Salvage", str(report["salvage"]))
            with self.assertRaises(library.LibraryError) as caught:
                library_readable.action(
                    {"action": "restore", "confirm": True},
                    temp.db,
                    drives=[spec],
                    store=store,
                )
            self.assertEqual(caught.exception.message, library_readable.NO_SNAPSHOT)
            self.assertEqual(crate.read_bytes(), before)

    def test_restore_uses_the_last_good_snapshot_and_rolls_back(self) -> None:
        """Restore puts the good crate back, and a failed read-back rolls back."""
        with TempLibrary() as temp:
            serato, store, spec = _drive(temp)
            crate = serato / "Subcrates" / HOUSE
            good = _crate([TRACK])
            crate.write_bytes(good)
            saved = store.take("manual", "Before the outside change.")
            broken = good[:-3]
            crate.write_bytes(broken)
            report = library_readable.check(temp.db, drives=[spec], store=store)
            self.assertEqual(report["good_snapshot"]["id"], saved["id"])
            preview = library_readable.action(
                {"action": "restore"},
                temp.db,
                drives=[spec],
                store=store,
            )
            self.assertFalse(preview["written"])
            self.assertEqual(crate.read_bytes(), broken)
            result = library_readable.action(
                {"action": "restore", "confirm": True, "snapshot_id": saved["id"]},
                temp.db,
                drives=[spec],
                store=store,
            )
            self.assertTrue(result["written"])
            self.assertEqual(crate.read_bytes(), good)
            self.assertTrue(result.get("undo_snapshot"))

            crate.write_bytes(broken)

            def corrupt() -> None:
                data = bytearray(crate.read_bytes())
                data[-1] ^= 0xFF
                crate.write_bytes(bytes(data))

            store.restore_fault = snapshots.RestoreFault(after_apply=corrupt)
            with self.assertRaises(library.LibraryError):
                library_readable.action(
                    {"action": "restore", "confirm": True},
                    temp.db,
                    drives=[spec],
                    store=store,
                )
            self.assertEqual(crate.read_bytes(), broken)

    def test_docs_name_the_route(self) -> None:
        """The route and the module are named in the agent notes."""
        root = Path(__file__).resolve().parents[1]
        agents = (root / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("`library_readable.py`", agents)
        self.assertIn("`/api/library-readable`", agents)
        self.assertEqual(agents, (root / "CLAUDE.md").read_text(encoding="utf-8"))
        self.assertIn("`/api/library-readable`", (root / "docs" / "architecture.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
