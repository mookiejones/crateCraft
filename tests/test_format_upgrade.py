"""Snapshot the library before a crateCraft write-format change.

The cases use a temporary library. They do not open a live Serato
database.
"""

from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import library
import snapshots
from library import LibraryError
from serato_web.completeness import is_complete
from snapshots import SnapshotStore
from tests.fixture import TempLibrary
from tests.test_app_upgrade import _BLOCK, _serato4, _store


def _env(root: Path) -> dict[str, str]:
    """Point version detection at Serato 4 and hide the machine plist.

    Args:
        root: Temporary directory.

    Returns:
        Environment for ``mock.patch.dict``. The preferences key is omitted
        so the caller can drop a machine value inside the patch.
    """
    env = _serato4(root)
    env.pop("CRATECRAFT_PREFERENCES")
    return {key: value for key, value in env.items() if value is not None}


class FormatUpgradeTests(unittest.TestCase):
    """Record a write format, and snapshot only when it changes."""

    def setUp(self) -> None:
        """Drop a write block left by another test.

        Returns:
            None.
        """
        snapshots.clear_library_write_block()

    def tearDown(self) -> None:
        """Drop a write block this test set.

        Returns:
            None.
        """
        snapshots.clear_library_write_block()

    def test_first_format_is_recorded_and_upgrade_is_not_called(self) -> None:
        """Record the first write format and leave the library unsaved.

        Returns:
            None. The test fails if a snapshot is taken or the upgrade runs.
        """
        with TempLibrary() as temp:
            store = _store(temp)
            called: list[int] = []

            def upgrade() -> None:
                called.append(1)

            self.assertIsNone(store.check_write_format(snapshots.WRITE_FORMAT, upgrade))
            self.assertEqual(called, [])
            self.assertEqual(store.list_snapshots(), [])
            self.assertEqual(store._load_state().get("write_format"), snapshots.WRITE_FORMAT)
            self.assertIsNone(store.check_write_format(snapshots.WRITE_FORMAT, upgrade))
            self.assertEqual(called, [])
            self.assertEqual(store.list_snapshots(), [])

    def test_changed_format_snapshots_before_the_state_key_updates(self) -> None:
        """Save ``before write format`` and only then record the new number.

        Returns:
            None. The test fails if the state key changes before the
            snapshot, if the upgrade runs first, or if the library file
            changes.
        """
        with TempLibrary() as temp:
            store = _store(temp)
            store._save_state({"write_format": 1, "cratecraft_version": "1.0.0"})
            original = store.take
            seen: list[str] = []
            upgraded: list[int] = []

            def wrapped(trigger: str, reason: str, source: str | None = None) -> snapshots.SnapshotInfo:
                state = store._load_state()
                self.assertEqual(state.get("write_format"), 1)
                self.assertEqual(trigger, "format-upgrade")
                self.assertEqual(reason, "before write format 2")
                seen.append(reason)
                return original(trigger, reason, source)

            def upgrade() -> None:
                self.assertEqual(store._load_state().get("write_format"), 1)
                upgraded.append(1)

            store.take = wrapped  # type: ignore[method-assign]
            before = temp.db.read_bytes()
            with mock.patch.dict(os.environ, _env(temp.root), clear=False):
                os.environ.pop("CRATECRAFT_PREFERENCES", None)
                saved = store.check_write_format(2, upgrade)
            assert saved is not None
            self.assertEqual(seen, ["before write format 2"])
            self.assertEqual(upgraded, [1])
            self.assertEqual(saved["trigger"], "format-upgrade")
            self.assertEqual(saved["reason"], "before write format 2")
            self.assertTrue(is_complete(store._snapshot_dir(saved["id"])))
            self.assertEqual(store._load_state().get("write_format"), 2)
            self.assertEqual(store._load_state().get("cratecraft_version"), "1.0.0")
            self.assertEqual(temp.db.read_bytes(), before)
            self.assertEqual(len(store.list_snapshots()), 1)
            self.assertIsNone(store.check_write_format(2, upgrade))
            self.assertEqual(upgraded, [1])
            self.assertEqual(len(store.list_snapshots()), 1)

    def test_open_serato_does_not_snapshot_or_upgrade(self) -> None:
        """Refuse the format snapshot while Serato is open.

        Returns:
            None. The test fails if ``take`` or the upgrade runs, or if
            the status line keeps a version code.
        """
        with TempLibrary() as temp:
            store = _store(temp)
            store._save_state({"write_format": 1})
            store.serato_running = lambda: True
            before = temp.db.read_bytes()
            taken: list[str] = []
            called: list[int] = []

            def wrapped(trigger: str, reason: str, source: str | None = None) -> snapshots.SnapshotInfo:
                del reason, source
                taken.append(trigger)
                raise AssertionError("take")

            def upgrade() -> None:
                called.append(1)

            store.take = wrapped  # type: ignore[method-assign]
            with self.assertRaises(snapshots.SnapshotError) as raised:
                store.check_write_format(2, upgrade)
            self.assertIn("still running", str(raised.exception))
            self.assertEqual(taken, [])
            self.assertEqual(called, [])
            self.assertEqual(store._load_state().get("write_format"), 1)
            self.assertEqual(store.list_snapshots(), [])
            self.assertEqual(snapshots.library_write_block(), _BLOCK)
            notice = snapshots.library_write_block_notice()
            assert notice is not None
            self.assertIsNone(notice.code)
            self.assertEqual(temp.db.read_bytes(), before)
            self._assert_plain_block_hides_version_code(temp)

    def test_missing_library_records_format_and_creates_no_database(self) -> None:
        """Record a format change when ``master.sqlite`` is absent.

        Returns:
            None. The test fails if a database file is created, a snapshot
            is taken, or the upgrade runs.
        """
        with tempfile.TemporaryDirectory() as tmp:
            master = Path(tmp) / "Library" / "master.sqlite"
            called: list[int] = []

            def upgrade() -> None:
                called.append(1)

            store = SnapshotStore(master, [], recover=False)
            self.assertIsNone(store.check_write_format(1, upgrade))
            self.assertIsNone(store.check_write_format(1, upgrade))
            self.assertIsNone(store.check_write_format(2, upgrade))
            self.assertEqual(store._load_state().get("write_format"), 2)
            self.assertEqual(called, [])
            self.assertEqual(store.list_snapshots(), [])
            self.assertFalse(master.exists())

    def test_failed_take_does_not_upgrade_or_record_the_format(self) -> None:
        """Keep the old format when the snapshot cannot be saved.

        Returns:
            None. The test fails if the upgrade runs or a snapshot remains.
        """
        with TempLibrary() as temp:
            store = _store(temp)
            store._save_state({"write_format": 1})
            before = temp.db.read_bytes()
            called: list[int] = []

            def boom(trigger: str, reason: str, source: str | None = None) -> snapshots.SnapshotInfo:
                del trigger, reason, source
                raise snapshots.SnapshotError("The snapshot was not finished.")

            def upgrade() -> None:
                called.append(1)

            store.take = boom  # type: ignore[method-assign]
            with self.assertRaises(snapshots.SnapshotError):
                store.check_write_format(2, upgrade)
            self.assertEqual(called, [])
            self.assertEqual(store._load_state().get("write_format"), 1)
            self.assertEqual(store.list_snapshots(), [])
            self.assertEqual(snapshots.library_write_block(), _BLOCK)
            notice = snapshots.library_write_block_notice()
            assert notice is not None
            self.assertIsNone(notice.code)
            self.assertEqual(temp.db.read_bytes(), before)
            self._assert_plain_block_hides_version_code(temp)

    def test_failed_upgrade_keeps_the_snapshot_and_the_old_format(self) -> None:
        """Keep the pre-upgrade snapshot when the format change does not finish.

        Returns:
            None. The test fails if the snapshot is deleted, the new format
            is recorded, the library file changes, or a later write is
            allowed.
        """
        with TempLibrary() as temp:
            store = _store(temp)
            store._save_state({"write_format": 1})
            before = temp.db.read_bytes()

            def upgrade() -> None:
                raise RuntimeError("format write failed")

            with mock.patch.dict(os.environ, _env(temp.root), clear=False):
                os.environ.pop("CRATECRAFT_PREFERENCES", None)
                with self.assertRaises(snapshots.SnapshotError) as raised:
                    store.check_write_format(2, upgrade)
            self.assertEqual(store._load_state().get("write_format"), 1)
            self.assertEqual(temp.db.read_bytes(), before)
            listed = store.list_snapshots()
            self.assertEqual(len(listed), 1)
            snap_id = listed[0]["id"]
            self.assertTrue(is_complete(store._snapshot_dir(snap_id)))
            self.assertIn(snap_id, str(raised.exception))
            self.assertIn("Backups", str(raised.exception))
            self.assertIn("confirm", str(raised.exception))
            notice = snapshots.library_write_block_notice()
            assert notice is not None
            self.assertEqual(notice.code, "format_upgrade_incomplete")
            self.assertEqual(notice.params, {"snapshot": snap_id})
            self._assert_format_block_wins(snap_id)
            with mock.patch.object(library, "status", return_value={"open": False}):
                with self.assertRaises(LibraryError) as caught:
                    library.begin_write()
            self.assertEqual(caught.exception.status, 409)
            self.assertEqual(caught.exception.code, "format_upgrade_incomplete")
            self.assertEqual(caught.exception.params, {"snapshot": snap_id})
            self.assertIn(snap_id, caught.exception.message)
            self.assertEqual(temp.db.read_bytes(), before)
            with mock.patch.dict(os.environ, _env(temp.root), clear=False):
                os.environ.pop("CRATECRAFT_PREFERENCES", None)
                saved = store.check_write_format(2)
            assert saved is not None
            self.assertEqual(store._load_state().get("write_format"), 2)
            ids = [item["id"] for item in store.list_snapshots()]
            self.assertIn(snap_id, ids)
            self.assertIn(saved["id"], ids)
            self.assertNotEqual(saved["id"], snap_id)
            self.assertEqual(temp.db.read_bytes(), before)

    def test_non_int_state_snapshots(self) -> None:
        """Treat a corrupt write-format value as a change.

        A JSON boolean is an int in Python. ``true`` must not count as
        format 1.

        Returns:
            None. The test fails if either corrupt value skips the snapshot.
        """
        self._assert_corrupt_value_snapshots("nope")
        self._assert_corrupt_value_snapshots(True)

    def test_restore_puts_back_the_pre_upgrade_library(self) -> None:
        """Restore the format snapshot and leave that snapshot listed.

        Returns:
            None. The test fails if the row added after the snapshot
            remains, or if the original snapshot id disappears.
        """
        with TempLibrary() as temp:
            store = _store(temp)
            store._save_state({"write_format": 1})
            with mock.patch.dict(os.environ, _env(temp.root), clear=False):
                os.environ.pop("CRATECRAFT_PREFERENCES", None)
                saved = store.check_write_format(2)
                assert saved is not None
                conn = sqlite3.connect(temp.db)
                try:
                    conn.execute(
                        "INSERT INTO space (id, name) VALUES (99, 'Format probe')"
                    )
                    conn.commit()
                    present = conn.execute(
                        "SELECT name FROM space WHERE id = 99"
                    ).fetchone()
                finally:
                    conn.close()
                self.assertEqual(present, ("Format probe",))
                with mock.patch.object(snapshots, "serato_dj_running", return_value=False):
                    result = store.restore(saved["id"])
                conn = sqlite3.connect(temp.db)
                try:
                    gone = conn.execute(
                        "SELECT name FROM space WHERE id = 99"
                    ).fetchone()
                finally:
                    conn.close()
            self.assertIsNone(gone)
            self.assertEqual(result["restored"], saved["id"])
            ids = [item["id"] for item in store.list_snapshots()]
            self.assertIn(saved["id"], ids)
            self.assertGreaterEqual(len(ids), 2)

    def _assert_corrupt_value_snapshots(self, seen: object) -> None:
        """Snapshot when the stored write format is not the current int.

        Args:
            seen: Value already stored under ``write_format``.

        Returns:
            None. The test fails if no snapshot is saved.
        """
        with TempLibrary() as temp:
            store = _store(temp)
            store._save_state({"write_format": seen})
            before = temp.db.read_bytes()
            with mock.patch.dict(os.environ, _env(temp.root), clear=False):
                os.environ.pop("CRATECRAFT_PREFERENCES", None)
                saved = store.check_write_format(2)
            assert saved is not None
            self.assertEqual(saved["trigger"], "format-upgrade")
            self.assertEqual(saved["reason"], "before write format 2")
            self.assertEqual(store._load_state().get("write_format"), 2)
            self.assertEqual(temp.db.read_bytes(), before)

    def _assert_plain_block_hides_version_code(self, temp: TempLibrary) -> None:
        """Show the plain update block instead of a Serato version code.

        Args:
            temp: Open temporary library. Unused except to keep the
                database path in scope for ``library.status``.

        Returns:
            None. The test fails if the status keeps a version code.
        """
        del temp
        version = snapshots.CodedNotice(
            "Serato version is unknown",
            "serato_version_unknown",
            {"build": "unknown"},
        )
        with mock.patch.object(snapshots, "library_gate", return_value=(version, "unknown")):
            with mock.patch.object(snapshots, "serato_dj_running", return_value=True):
                info = library.status()
        self.assertEqual(info["message"], _BLOCK)
        self.assertIs(info["writable"], False)
        self.assertNotIn("code", info)
        self.assertNotIn("params", info)

    def _assert_format_block_wins(self, snap_id: str) -> None:
        """Show the format sentence even when Serato looks open.

        Args:
            snap_id: Snapshot named by the block.

        Returns:
            None. The test fails if a version notice or the open sentence
            replaces the format sentence.
        """
        version = snapshots.CodedNotice(
            "Serato version is unknown",
            "serato_version_unknown",
            {"build": "unknown"},
        )
        with mock.patch.object(snapshots, "library_gate", return_value=(version, "unknown")):
            with mock.patch.object(snapshots, "serato_dj_running", return_value=True):
                info = library.status()
        self.assertEqual(info["code"], "format_upgrade_incomplete")
        self.assertEqual(info["params"], {"snapshot": snap_id})
        self.assertIn(snap_id, str(info["message"]))
        self.assertIn("Backups", str(info["message"]))
        self.assertIs(info["writable"], False)
