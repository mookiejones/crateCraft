"""Missing parent crates are recreated empty, and the child file stays put.

The live Serato library is not opened. Each test builds its own temporary
folder. Undo uses an exact restore because a keep-later restore leaves a
file that was created after the snapshot.
"""

from __future__ import annotations

import unittest
from pathlib import Path
from unittest import mock

import drive_crates
import library
import library_guard
import orphan_parents
from snapshots import DriveSpec, SnapshotStore
from tests.fixture import TempLibrary


def _quiet(store: SnapshotStore) -> SnapshotStore:
    """Point process checks at empty results.

    Args:
        store: Store under test.

    Returns:
        The same store.
    """
    store.serato_running = lambda: False
    store.process_names = lambda: []
    return store


def _drive(root: Path, master: Path) -> tuple[Path, SnapshotStore]:
    """Create one ``_Serato_`` drive beside a library.

    Args:
        root: Temporary directory.
        master: ``master.sqlite``.

    Returns:
        The ``_Serato_`` directory and a quiet snapshot store.
    """
    music = root / "music"
    serato = music / "_Serato_"
    (serato / "Subcrates").mkdir(parents=True)
    store = _quiet(SnapshotStore(master, [DriveSpec(
        drive_id="orphan-parents",
        label="Library",
        serato_root=serato,
        music_root=music,
        role="internal",
        present=True,
    )], recover=False))
    return serato, store


class OrphanParentTests(unittest.TestCase):
    """Scan, refuse, write, and undo empty parent crates."""

    def test_planner_orders_a_deeper_chain_and_skips_blank_pieces(self) -> None:
        """``A%%B%%C`` needs both parents. ``A%%%%C`` needs only ``A``.

        Returns:
            None. The test fails if the order, the blank name, or a
            non-crate path is wrong.
        """
        self.assertEqual(
            orphan_parents.ancestor_rels("Subcrates/A%%B%%C.crate"),
            ["Subcrates/A.crate", "Subcrates/A%%B.crate"],
        )
        self.assertEqual(
            orphan_parents.missing_stub_rels(set(), ["Subcrates/A%%B%%C.crate"]),
            ["Subcrates/A.crate", "Subcrates/A%%B.crate"],
        )
        self.assertEqual(
            orphan_parents.ancestor_rels("Subcrates/A%%%%C.crate"),
            ["Subcrates/A.crate"],
        )
        self.assertEqual(orphan_parents.ancestor_rels("SmartCrates/A%%B.scrate"), [])
        self.assertEqual(orphan_parents.ancestor_rels("Subcrates/Only.crate"), [])
        present = {"subcrates/a.crate"}
        self.assertEqual(
            orphan_parents.missing_stub_rels(present, ["Subcrates/A%%B%%C.crate"]),
            ["Subcrates/A%%B.crate"],
        )

    def test_scan_flags_one_missing_parent_and_ignores_a_real_parent(self) -> None:
        """A missing parent is listed. A parent file that exists is not.

        Returns:
            None. The test fails if the scan writes or hides a present parent.
        """
        with TempLibrary() as temp:
            serato, _store = _drive(temp.root, temp.db)
            sub = serato / "Subcrates"
            child = sub / "Parent%%Child.crate"
            child.write_bytes(b"child")
            found = orphan_parents.scan(serato)
            self.assertFalse(found["wrote"])
            self.assertEqual(found["sqlite_hiding"], "unverified")
            self.assertEqual(found["stubs"], ["Subcrates/Parent.crate"])
            self.assertEqual(found["orphans"][0]["name"], "Child")
            (sub / "Parent.crate").write_bytes(b"real")
            clear = orphan_parents.scan(serato)
            self.assertEqual(clear["stubs"], [])
            self.assertEqual(clear["orphans"], [])
            self.assertEqual(child.read_bytes(), b"child")

    def test_scan_skips_shortcuts_smart_crates_and_casefolds_the_parent(self) -> None:
        """A shortcut is not a parent. ``house.crate`` covers ``House``.

        Returns:
            None. The test fails if a shortcut or a smart crate is repaired.
        """
        with TempLibrary() as temp:
            serato, _store = _drive(temp.root, temp.db)
            sub = serato / "Subcrates"
            child = sub / "House%%Child.crate"
            child.write_bytes(b"child")
            link = sub / "House.crate"
            link.symlink_to(child)
            found = orphan_parents.scan(serato)
            self.assertEqual(found["stubs"], ["Subcrates/House.crate"])
            link.unlink()
            (sub / "house.crate").write_bytes(b"real")
            self.assertEqual(orphan_parents.scan(serato)["stubs"], [])
            (sub / "house.crate").unlink()
            (sub / "Other.scrate").write_bytes(b"smart")
            smart = orphan_parents.scan(serato)
            self.assertEqual(smart["stubs"], ["Subcrates/House.crate"])
            self.assertTrue(all(not str(row["path"]).endswith(".scrate") for row in smart["orphans"]))

    def test_preview_writes_nothing_until_confirm(self) -> None:
        """Without confirm, the report lists the stub and leaves the disk alone.

        Returns:
            None. The test fails if a file or a snapshot appears.
        """
        with TempLibrary() as temp:
            serato, store = _drive(temp.root, temp.db)
            child = serato / "Subcrates" / "Parent%%Child.crate"
            child.write_bytes(b"child")
            body = library_guard.action(
                {"action": "recreate-parents", "confirm": False},
                temp.db,
                serato=serato,
                store=store,
            )
            self.assertFalse(body["written"])
            self.assertEqual(body["orphans"]["stubs"], ["Subcrates/Parent.crate"])
            self.assertFalse((serato / "Subcrates" / "Parent.crate").exists())
            self.assertEqual(store.list_snapshots(), [])
            self.assertEqual(child.read_bytes(), b"child")

    def test_fix_writes_empty_parents_and_exact_undo_removes_them(self) -> None:
        """A deeper chain gets every missing level. Exact undo removes only those.

        Returns:
            None. The test fails if a parent has tracks, the child changes,
            or undo leaves a stub.
        """
        with TempLibrary() as temp:
            serato, store = _drive(temp.root, temp.db)
            sub = serato / "Subcrates"
            child = sub / "A%%B%%C.crate"
            child.write_bytes(b"deep")
            body = library_guard.action(
                {"action": "recreate-parents", "confirm": True},
                temp.db,
                serato=serato,
                store=store,
            )
            empty = drive_crates._crate_bytes([])
            self.assertTrue(body["written"])
            self.assertEqual((sub / "A.crate").read_bytes(), empty)
            self.assertEqual((sub / "A%%B.crate").read_bytes(), empty)
            self.assertEqual(child.read_bytes(), b"deep")
            store.restore(str(body["snapshot_id"]), exact=True, exact_confirm=True)
            self.assertFalse((sub / "A.crate").exists())
            self.assertFalse((sub / "A%%B.crate").exists())
            self.assertEqual(child.read_bytes(), b"deep")

    def test_existing_parent_is_not_replaced(self) -> None:
        """A parent file that exists is left alone, and no snapshot is saved.

        Returns:
            None. The test fails if the parent bytes change or a snapshot appears.
        """
        with TempLibrary() as temp:
            serato, store = _drive(temp.root, temp.db)
            sub = serato / "Subcrates"
            parent = sub / "Parent.crate"
            child = sub / "Parent%%Child.crate"
            parent.write_bytes(b"keep-me")
            child.write_bytes(b"child")
            body = library_guard.action(
                {"action": "recreate-parents", "confirm": True},
                temp.db,
                serato=serato,
                store=store,
            )
            self.assertFalse(body["written"])
            self.assertEqual(parent.read_bytes(), b"keep-me")
            self.assertEqual(child.read_bytes(), b"child")
            self.assertEqual(store.list_snapshots(), [])

    def test_writer_refuses_to_replace_a_parent_or_a_shortcut(self) -> None:
        """The stub writer raises before it changes either file.

        Returns:
            None. The test fails if a byte changes.
        """
        with TempLibrary() as temp:
            serato, _store = _drive(temp.root, temp.db)
            sub = serato / "Subcrates"
            parent = sub / "Parent.crate"
            child = sub / "Parent%%Child.crate"
            parent.write_bytes(b"keep-me")
            child.write_bytes(b"child")
            with self.assertRaises(drive_crates.CratePlaceError) as caught:
                drive_crates.write_empty_stubs(serato, ["Subcrates/Parent.crate"])
            self.assertEqual(caught.exception.message, orphan_parents.PARENT_EXISTS)
            self.assertEqual(parent.read_bytes(), b"keep-me")
            parent.unlink()
            parent.symlink_to(child)
            with self.assertRaises(drive_crates.CratePlaceError):
                drive_crates.write_empty_stubs(serato, ["Subcrates/Parent.crate"])
            self.assertTrue(parent.is_symlink())
            self.assertEqual(child.read_bytes(), b"child")

    def test_open_serato_and_an_unreadable_check_write_nothing(self) -> None:
        """Serato open, or a process check that raises, saves no snapshot.

        Returns:
            None. The test fails if the parent file appears.
        """
        with TempLibrary() as temp:
            serato, store = _drive(temp.root, temp.db)
            child = serato / "Subcrates" / "Parent%%Child.crate"
            child.write_bytes(b"child")
            store.serato_running = lambda: True
            with self.assertRaises(library.LibraryError) as running:
                library_guard.action(
                    {"action": "recreate-parents", "confirm": True},
                    temp.db,
                    serato=serato,
                    store=store,
                )
            self.assertIn("Serato", str(running.exception))
            self.assertFalse((serato / "Subcrates" / "Parent.crate").exists())
            self.assertEqual(store.list_snapshots(), [])

            def boom() -> bool:
                raise OSError("unread")

            store.serato_running = boom
            with self.assertRaises(library.LibraryError) as unread:
                library_guard.action(
                    {"action": "recreate-parents", "confirm": True},
                    temp.db,
                    serato=serato,
                    store=store,
                )
            self.assertIn("nothing was written", str(unread.exception))
            self.assertFalse((serato / "Subcrates" / "Parent.crate").exists())
            self.assertEqual(child.read_bytes(), b"child")

    def test_read_back_mismatch_restores_the_snapshot(self) -> None:
        """A parent that does not read back is removed by an exact restore.

        Returns:
            None. The test fails if the bad file remains or the child changes.
        """
        with TempLibrary() as temp:
            serato, store = _drive(temp.root, temp.db)
            child = serato / "Subcrates" / "Parent%%Child.crate"
            child.write_bytes(b"child")

            def bad(path: Path, _data: bytes) -> None:
                path.write_bytes(b"bad")

            with mock.patch.object(drive_crates, "_replace", bad):
                with self.assertRaises(library.LibraryError):
                    library_guard.action(
                        {"action": "recreate-parents", "confirm": True},
                        temp.db,
                        serato=serato,
                        store=store,
                    )
            self.assertFalse((serato / "Subcrates" / "Parent.crate").exists())
            self.assertEqual(child.read_bytes(), b"child")

    def test_import_writes_parents_before_the_child_and_refuses_a_destination(self) -> None:
        """Import places stubs first. An existing child writes nothing.

        Returns:
            None. The test fails if the order is wrong or an existing file changes.
        """
        with TempLibrary() as temp:
            serato, _store = _drive(temp.root, temp.db)
            sub = serato / "Subcrates"
            order = drive_crates.place_imported(serato, {"Subcrates/A%%B%%C.crate": b"child"})
            self.assertEqual(
                order,
                ["Subcrates/A.crate", "Subcrates/A%%B.crate", "Subcrates/A%%B%%C.crate"],
            )
            self.assertEqual((sub / "A.crate").read_bytes(), drive_crates._crate_bytes([]))
            self.assertEqual((sub / "A%%B%%C.crate").read_bytes(), b"child")
            (sub / "A.crate").write_bytes(b"keep-me")
            kept = drive_crates.place_imported(serato, {"Subcrates/A%%D.crate": b"other"})
            self.assertEqual(kept[0], "Subcrates/A%%D.crate")
            self.assertNotIn("Subcrates/A.crate", kept)
            self.assertEqual((sub / "A.crate").read_bytes(), b"keep-me")
            before = (sub / "A%%B%%C.crate").read_bytes()
            with self.assertRaises(drive_crates.CratePlaceError):
                drive_crates.place_imported(serato, {"Subcrates/A%%B%%C.crate": b"nope"})
            self.assertEqual((sub / "A%%B%%C.crate").read_bytes(), before)

    def test_restore_creates_missing_parents_and_does_not_empty_an_existing_one(self) -> None:
        """Restore writes a missing parent before the child and leaves a real parent.

        Returns:
            None. The test fails if the stub is missing or the real parent is emptied.
        """
        with TempLibrary() as temp:
            serato, store = _drive(temp.root, temp.db)
            sub = serato / "Subcrates"
            child = sub / "Parent%%Child.crate"
            child.write_bytes(b"child-bytes")
            info = store.take("manual", "before")
            store.restore(info["id"])
            self.assertEqual((sub / "Parent.crate").read_bytes(), drive_crates._crate_bytes([]))
            self.assertEqual(child.read_bytes(), b"child-bytes")
            (sub / "Parent.crate").write_bytes(b"keep-me")
            again = store.take("manual", "with parent")
            store.restore(again["id"])
            self.assertEqual((sub / "Parent.crate").read_bytes(), b"keep-me")
            self.assertEqual(child.read_bytes(), b"child-bytes")
