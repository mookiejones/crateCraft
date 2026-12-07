"""Backups home: status, change strip, and one-crate restore.

The cases use a temporary library. They do not open a live Serato database.
"""

from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

import app_config
import snapshots
from tests.fixture import TempLibrary
from tests.test_snapshots import DriveSpec, _crate, _drive, _quiet


class _ConfigCase(unittest.TestCase):
    """Point settings at a throwaway directory and stub the write gate."""

    def setUp(self) -> None:
        """Create an empty config directory and stub Serato as quit.

        Returns:
            None.
        """
        self._tmp = tempfile.TemporaryDirectory()
        self.config = Path(self._tmp.name) / "config"
        self.config.mkdir()
        self._env = mock.patch.dict(
            os.environ, {app_config.CONFIG_ENV: str(self.config)}
        )
        self._env.start()
        self._running = mock.patch("snapshots.serato_dj_running", return_value=False)
        self._running.start()
        self._block = mock.patch("snapshots.write_block_message", return_value=None)
        self._block.start()

    def tearDown(self) -> None:
        """Remove the temporary config directory.

        Returns:
            None.
        """
        self._block.stop()
        self._running.stop()
        self._env.stop()
        self._tmp.cleanup()


def _seed_friday(db: Path) -> None:
    """Insert one library crate named Friday with one track.

    Args:
        db: Temporary master.sqlite.

    Returns:
        None. The crate id is 10 and the track is Music/same-a.mp3.
    """
    with closing(sqlite3.connect(db)) as conn:
        conn.execute(
            """
            INSERT INTO container
                (id, parent_id, name, type, list_order, space_id)
            VALUES (10, 1, 'Friday', 1, 10, 1)
            """
        )
        conn.execute(
            "INSERT INTO container_asset (asset_id, container_id) VALUES (1, 10)"
        )
        conn.commit()


def _delete_friday(db: Path) -> None:
    """Remove crate 10 and its membership.

    Args:
        db: Temporary master.sqlite.

    Returns:
        None.
    """
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("DELETE FROM container_asset WHERE container_id = 10")
        conn.execute("DELETE FROM container WHERE id = 10")
        conn.commit()


def _names(db: Path) -> list[str]:
    """Return container display names in id order.

    Args:
        db: Temporary master.sqlite.

    Returns:
        Names from the container table.
    """
    with closing(sqlite3.connect(db)) as conn:
        rows = conn.execute("SELECT name FROM container ORDER BY id").fetchall()
    return [str(row[0]) for row in rows]


def _membership(db: Path, crate_id: int) -> list[str]:
    """Return portable ids stored through location_container.

    Args:
        db: Temporary master.sqlite.
        crate_id: Container id.

    Returns:
        Portable ids in list order. A crate with no location row is empty.
    """
    with closing(sqlite3.connect(db)) as conn:
        rows = conn.execute(
            """
            SELECT asset.portable_id
            FROM container_asset AS ca
            JOIN location_container AS lc ON lc.id = ca.location_container_id
            JOIN asset ON asset.id = ca.asset_id
            WHERE lc.container_id = ?
            ORDER BY ca.list_order, ca.id
            """,
            (crate_id,),
        ).fetchall()
    return [str(row[0]) for row in rows if row[0]]


class RestoreHomeTests(_ConfigCase):
    """Strip, deleted crates, and a restore that does not replace a live crate."""

    def test_missing_and_symlink_library_are_empty(self) -> None:
        """A missing file and a symlink return an empty home.

        Returns:
            None. The test fails if files_restored is true or the call raises.
        """
        root = Path(self._tmp.name)
        missing = snapshots.SnapshotStore(root / "missing.sqlite", drives=[])
        home = missing.home()
        self.assertTrue(home["empty"])
        self.assertIsNone(home["safe_until"])
        self.assertFalse(home["files_restored"])
        self.assertEqual(home["strip"], [])
        self.assertEqual(home["deleted"], [])
        real = root / "real.sqlite"
        real.write_bytes(b"not a database")
        link = root / "link.sqlite"
        try:
            link.symlink_to(real)
        except OSError:
            self.skipTest("symlink is not available")
        linked = snapshots.SnapshotStore(link, drives=[])
        linked_home = linked.home()
        self.assertTrue(linked_home["empty"])
        self.assertFalse(linked_home["files_restored"])

    def test_strip_marks_a_removed_library_crate(self) -> None:
        """Oldest bar counts its crates. A later removal is marked deleted.

        Returns:
            None. The test fails if Friday stays listed while it is live,
            or if the second bar is not marked.
        """
        with TempLibrary() as temp:
            _seed_friday(temp.db)
            store = _quiet(snapshots.SnapshotStore(temp.db, drives=[]))
            store.take("manual", "Friday is live")
            live = store.home()
            self.assertFalse(any(row["name"] == "Friday" for row in live["deleted"]))
            _delete_friday(temp.db)
            second = store.take("manual", "Friday is gone")
            home = store.home()
            self.assertEqual(home["strip"][0]["change"], 2)
            self.assertFalse(home["strip"][0]["deleted"])
            self.assertEqual(home["strip"][0]["crates"], 2)
            self.assertEqual(home["strip"][1]["change"], 1)
            self.assertTrue(home["strip"][1]["deleted"])
            self.assertEqual(home["deleted"][0]["name"], "Friday")
            self.assertEqual(home["deleted"][0]["path"], "container/10")
            self.assertIn("Music/same-a.mp3", home["deleted"][0]["tracks"])
            self.assertEqual(home["safe_until"], second["created"])
            self.assertFalse(home["files_restored"])

    def test_preview_writes_nothing(self) -> None:
        """confirm false returns the plan and leaves the database alone.

        Returns:
            None. The test fails if a container row appears.
        """
        with TempLibrary() as temp:
            _seed_friday(temp.db)
            store = _quiet(snapshots.SnapshotStore(temp.db, drives=[]))
            saved = store.take("manual", "before delete")
            _delete_friday(temp.db)
            before = _names(temp.db)
            plan = store.restore_crate(saved["id"], "container/10", confirm=False)
            self.assertFalse(plan["wrote"])
            self.assertFalse(plan["empty"])
            self.assertEqual(plan["restore_name"], "Friday")
            self.assertEqual(_names(temp.db), before)
            self.assertFalse(plan["files_restored"])

    def test_confirm_creates_a_new_crate(self) -> None:
        """Confirm adds Friday again and returns the preimage id.

        Returns:
            None. The test fails if membership is missing or files_restored
            is true.
        """
        with TempLibrary() as temp:
            _seed_friday(temp.db)
            store = _quiet(snapshots.SnapshotStore(temp.db, drives=[]))
            saved = store.take("manual", "before delete")
            _delete_friday(temp.db)
            result = store.restore_crate(saved["id"], "container/10", confirm=True)
            self.assertTrue(result["wrote"])
            self.assertFalse(result["files_restored"])
            self.assertEqual(result["restore_name"], "Friday")
            self.assertTrue(result["snapshot_id"])
            self.assertEqual(_membership(temp.db, int(result["crate_id"])), ["Music/same-a.mp3"])

    def test_name_clash_uses_restored_then_restored_2(self) -> None:
        """A live crate of the same name stays. The new names gain a suffix.

        Returns:
            None. The test fails if crate 11 changes or the second name
            is not Friday (restored 2).
        """
        with TempLibrary() as temp:
            _seed_friday(temp.db)
            store = _quiet(snapshots.SnapshotStore(temp.db, drives=[]))
            saved = store.take("manual", "original Friday")
            _delete_friday(temp.db)
            with closing(sqlite3.connect(temp.db)) as conn:
                conn.execute(
                    """
                    INSERT INTO container
                        (id, parent_id, name, type, list_order, space_id)
                    VALUES (11, 1, 'Friday', 1, 11, 1)
                    """
                )
                conn.commit()
            first = store.restore_crate(saved["id"], "container/10", confirm=True)
            second = store.restore_crate(saved["id"], "container/10", confirm=True)
            self.assertEqual(first["restore_name"], "Friday (restored)")
            self.assertEqual(second["restore_name"], "Friday (restored 2)")
            self.assertIn("Friday (restored)", _names(temp.db))
            self.assertIn("Friday (restored 2)", _names(temp.db))
            with closing(sqlite3.connect(temp.db)) as conn:
                kept = conn.execute(
                    "SELECT name FROM container WHERE id = 11"
                ).fetchone()
            self.assertIsNotNone(kept)
            self.assertEqual(kept[0], "Friday")
            self.assertEqual(_membership(temp.db, 11), [])
            self.assertEqual(
                _membership(temp.db, int(first["crate_id"])),
                ["Music/same-a.mp3"],
            )

    def test_live_path_is_not_replaced(self) -> None:
        """A crate that is still at that path returns an empty plan.

        Returns:
            None. The test fails if a snapshot is taken or the name changes.
        """
        with TempLibrary() as temp:
            _seed_friday(temp.db)
            store = _quiet(snapshots.SnapshotStore(temp.db, drives=[]))
            saved = store.take("manual", "still live")
            before = _names(temp.db)
            plan = store.restore_crate(saved["id"], "container/10", confirm=True)
            self.assertTrue(plan["empty"])
            self.assertFalse(plan["wrote"])
            self.assertEqual(_names(temp.db), before)
            self.assertEqual(len(store.list_snapshots()), 1)

    def test_drive_crate_is_not_a_deleted_row(self) -> None:
        """A .crate on a drive is recorded and is not recently deleted.

        An unplugged drive is present on the store and is not a deletion.

        Returns:
            None. The test fails if House is listed as deleted.
        """
        with TempLibrary() as temp:
            music, serato, present = _drive(temp.root, temp.db)
            (serato / "Subcrates").mkdir(parents=True)
            (serato / "Subcrates" / "House.crate").write_bytes(_crate(["track.mp3"]))
            store = _quiet(snapshots.SnapshotStore(temp.db, drives=[
                DriveSpec(
                    drive_id="tour",
                    label="Tour",
                    serato_root=serato,
                    music_root=music,
                    role="external",
                    present=True,
                ),
                DriveSpec(
                    drive_id="gone",
                    label="Gone",
                    serato_root=None,
                    music_root=None,
                    present=False,
                ),
            ]))
            saved = store.take("manual", "stick crate")
            loaded = store.load(saved["id"])
            house = [crate for crate in loaded["crates"] if crate["name"] == "House"]
            self.assertEqual(len(house), 1)
            self.assertEqual(house[0]["source"], "crate")
            home = store.home()
            self.assertFalse(any(row["name"] == "House" for row in home["deleted"]))
            self.assertFalse(any(row["name"] == "Gone" for row in home["deleted"]))
            del present

    def test_missing_crate_is_not_found(self) -> None:
        """A path the snapshot does not have is a 404.

        Returns:
            None. The test fails if the status is not 404.
        """
        with TempLibrary() as temp:
            store = _quiet(snapshots.SnapshotStore(temp.db, drives=[]))
            saved = store.take("manual", "empty of Friday")
            with self.assertRaises(snapshots.SnapshotError) as caught:
                store.restore_crate(saved["id"], "container/99", confirm=False)
            self.assertEqual(caught.exception.status, 404)
            self.assertEqual(caught.exception.message, snapshots.CRATE_NOT_IN_BACKUP)
