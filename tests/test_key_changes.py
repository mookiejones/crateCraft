"""A key Serato changed after crateCraft wrote it (#601).

The cases use a temporary library. They do not open a real Serato database
or a real audio file.
"""

from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

import jobs
import key_changes
import last_written
import library
from tests.fixture import TempLibrary


def _set(db: Path, asset_id: int, *, key: str | None = None, portable: str | None = None) -> None:
    """Update one fixture row.

    Args:
        db: Temporary master.sqlite.
        asset_id: Asset id.
        key: New musical key, or None to leave it.
        portable: New portable id, or None to leave it.
    """
    with closing(sqlite3.connect(db)) as conn:
        if key is not None:
            conn.execute("UPDATE asset SET key = ? WHERE id = ?", (key, asset_id))
        if portable is not None:
            conn.execute(
                "UPDATE asset SET portable_id = ? WHERE id = ?",
                (portable, asset_id),
            )
        conn.commit()


def _key_row(db: Path, asset_id: int) -> tuple[object, object]:
    """Return the stored key and key type.

    Args:
        db: Temporary master.sqlite.
        asset_id: Asset id.

    Returns:
        ``key`` and ``key_value``.
    """
    with closing(sqlite3.connect(db)) as conn:
        row = conn.execute(
            "SELECT key, key_value FROM asset WHERE id = ?",
            (asset_id,),
        ).fetchone()
    assert row is not None
    return row[0], row[1]


class KeyChangeTests(unittest.TestCase):
    """Scan, filter, restore, and refuse."""

    def setUp(self) -> None:
        """Point settings at a temporary folder."""
        self._config = tempfile.TemporaryDirectory()
        self._env = mock.patch.dict(
            os.environ,
            {"CRATECRAFT_CONFIG_DIR": str(Path(self._config.name).resolve())},
        )
        self._env.start()

    def tearDown(self) -> None:
        """Drop the temporary settings folder."""
        self._env.stop()
        self._config.cleanup()

    def test_unchanged_key_does_not_disagree(self) -> None:
        """A key that still matches the remembered value is not a change."""
        with TempLibrary() as temp:
            _set(temp.db, 1, key="8A")
            last_written.remember_fields({"#1": {"key": "8A"}})
            report = key_changes.scan(temp.db, library.LIBRARY_SPACE)
            row = next(item for item in report["tracks"] if item["id"] == 1)  # type: ignore[index, union-attr]
            self.assertFalse(row["disagree"])
            self.assertEqual(row["old"], "8A")
            self.assertEqual(row["new"], "8A")
            self.assertEqual(report["changed"], 0)
            self.assertFalse(report["written"])

    def test_changed_key_names_old_and_new(self) -> None:
        """A live key that moved is listed with both values."""
        with TempLibrary() as temp:
            last_written.remember_fields({"#1": {"key": "8A"}})
            report = key_changes.scan(temp.db, library.LIBRARY_SPACE)
            row = next(item for item in report["tracks"] if item["id"] == 1)  # type: ignore[index, union-attr]
            self.assertTrue(row["disagree"])
            self.assertEqual(row["old"], "8A")
            self.assertEqual(row["new"], "1A")
            self.assertEqual(report["changed"], 1)
            self.assertIn("Re-scan File Info", str(report["note"]))

    def test_disagree_only_hides_matches_and_still_counts(self) -> None:
        """The filter drops a match. The changed count stays."""
        with TempLibrary() as temp:
            _set(temp.db, 1, key="8A")
            last_written.remember_fields({"#1": {"key": "8A"}, "#2": {"key": "5A"}})
            report = key_changes.scan(temp.db, library.LIBRARY_SPACE, disagree_only=True)
            ids = [item["id"] for item in report["tracks"]]  # type: ignore[index, union-attr]
            self.assertEqual(ids, [2])
            self.assertEqual(report["changed"], 1)
            self.assertTrue(report["disagree_only"])

    def test_restore_without_confirm_writes_nothing(self) -> None:
        """A cancelled restore leaves the live key."""
        with TempLibrary() as temp:
            last_written.remember_fields({"#1": {"key": "8A"}})
            result = key_changes.action({
                "action": "restore",
                "confirm": False,
                "ids": [1],
                "expected": {"1": "1A"},
                "space": library.LIBRARY_SPACE,
            })
            self.assertFalse(result["written"])
            self.assertEqual(_key_row(temp.db, 1)[0], "1A")

    def test_empty_ids_write_nothing(self) -> None:
        """Confirm with no accepted ids does not write."""
        with TempLibrary() as temp:
            last_written.remember_fields({"#1": {"key": "8A"}})
            with mock.patch("snapshots.serato_dj_running", return_value=False):
                result = key_changes.action({
                    "action": "restore",
                    "confirm": True,
                    "ids": [],
                    "space": library.LIBRARY_SPACE,
                })
            self.assertFalse(result["written"])
            self.assertEqual(result["restored"], 0)
            self.assertEqual(_key_row(temp.db, 1)[0], "1A")

    def test_confirm_restore_writes_key_and_not_audio(self) -> None:
        """Restore writes the key columns and does not add an audio file."""
        with TempLibrary() as temp:
            last_written.remember_fields({"#1": {"key": "8A"}})
            with mock.patch("snapshots.serato_dj_running", return_value=False):
                result = key_changes.action({
                    "action": "restore",
                    "confirm": True,
                    "ids": [1],
                    "expected": {"1": "1A"},
                    "space": library.LIBRARY_SPACE,
                })
            self.assertTrue(result["written"])
            key, key_value = _key_row(temp.db, 1)
            self.assertEqual(key, "8A")
            self.assertEqual(key_value, library.serato_key_type("8A"))
            names = {path.name for path in temp.root.iterdir()}
            self.assertTrue(names <= {"master.sqlite", "master.sqlite-wal", "master.sqlite-shm"})

    def test_stale_expected_refuses_before_write(self) -> None:
        """A list that no longer matches the live key writes nothing."""
        with TempLibrary() as temp:
            last_written.remember_fields({"#1": {"key": "8A"}})
            with mock.patch("snapshots.serato_dj_running", return_value=False):
                with self.assertRaises(library.LibraryError) as caught:
                    key_changes.action({
                        "action": "restore",
                        "confirm": True,
                        "ids": [1],
                        "expected": {"1": "9A"},
                        "space": library.LIBRARY_SPACE,
                    })
            self.assertEqual(caught.exception.status, 409)
            self.assertEqual(caught.exception.message, key_changes.LIST_STALE)
            self.assertEqual(_key_row(temp.db, 1)[0], "1A")

    def test_undo_refuses_when_the_key_moved_again(self) -> None:
        """Undo is refused when the live key is no longer the restored value."""
        with TempLibrary() as temp:
            last_written.remember_fields({"#1": {"key": "8A"}})
            with mock.patch("snapshots.serato_dj_running", return_value=False):
                result = key_changes.restore(
                    temp.db,
                    library.LIBRARY_SPACE,
                    [1],
                    {1: "1A"},
                )
                snapshot_id = result["snapshot_id"]
                self.assertIsInstance(snapshot_id, str)
                _set(temp.db, 1, key="3A")
                with self.assertRaises(library.LibraryError) as caught:
                    key_changes.undo(str(snapshot_id))
            self.assertEqual(caught.exception.message, key_changes.OUTSIDE)
            self.assertEqual(_key_row(temp.db, 1)[0], "3A")

    def test_windows_and_macos_paths_stay_as_stored(self) -> None:
        """The scan reports the portable id the library stored."""
        with TempLibrary() as temp:
            _set(temp.db, 1, key="8A", portable=r"C:\Music\a.mp3")
            _set(temp.db, 2, key="8A", portable="/Users/dj/Music/a.mp3")
            last_written.remember_fields({"#1": {"key": "8A"}, "#2": {"key": "8A"}})
            report = key_changes.scan(temp.db, library.LIBRARY_SPACE)
            by_id = {item["id"]: item["path"] for item in report["tracks"]}  # type: ignore[index, union-attr]
            self.assertEqual(by_id[1], r"C:\Music\a.mp3")
            self.assertEqual(by_id[2], "/Users/dj/Music/a.mp3")

    def test_no_remembered_keys_changes_nothing(self) -> None:
        """An empty memory is not a changed key."""
        with TempLibrary() as temp:
            report = key_changes.scan(temp.db, library.LIBRARY_SPACE)
            self.assertEqual(report["changed"], 0)
            self.assertEqual(report["tracks"], [])

    def test_remember_fields_keeps_strings_and_writes_hashes(self) -> None:
        """The track section stays text. The hash section is sha256."""
        with TempLibrary():
            last_written.remember_fields({"#1": {"key": "8A", "genre": "House"}})
            self.assertEqual(last_written.all_track_fields()["#1"]["key"], "8A")
            self.assertEqual(
                last_written.all_track_hashes()["#1"]["key"],
                last_written.field_hash("8A"),
            )
            self.assertIsInstance(last_written.all_track_fields()["#1"]["genre"], str)

    def test_tag_undo_refuses_when_serato_changed_the_key(self) -> None:
        """A tag-job undo does not restore when the live key moved."""
        with TempLibrary():
            last_written.remember_fields({"#1": {"key": "8A"}})
            old_loaded = jobs._loaded
            old_jobs = dict(jobs._jobs)
            jobs._loaded = True
            jobs._jobs["job-key"] = {
                "id": "job-key",
                "kind": jobs.KIND_TAG,
                "snapshot_id": "snap-1",
                "assets": [1],
                "field": "key",
            }
            try:
                with mock.patch("jobs.snapshots.current_store") as store:
                    with self.assertRaises(library.LibraryError) as caught:
                        jobs.undo("job-key")
                self.assertEqual(caught.exception.message, key_changes.OUTSIDE)
                store.assert_not_called()
            finally:
                jobs._jobs.clear()
                jobs._jobs.update(old_jobs)
                jobs._loaded = old_loaded
