"""Default restore keeps crates and tracks added after the snapshot (#603).

Exact rewind is a separate confirm. A cancelled exact rewind writes nothing.
An item with no usable time is kept. Cue edits are named, not claimed kept.
"""

from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

import app_config
import jobs
import library
import snapshots
from tests.fixture import TempLibrary, open_database
from tests.test_snapshots import _crate, _drive

LATER = 2_000_000_000
OLDER = 1_700_000_000
ZERO = (
    "Kept 0 crates and 0 tracks you added after this backup"
)
EXACT_ZERO = (
    "Exact rewind removes 0 crates and 0 tracks added after this backup"
)


def _names(path: Path) -> list[tuple[int, str | None]]:
    """Return container id and name rows.

    Args:
        path: Database file.

    Returns:
        Rows in id order.
    """
    conn = sqlite3.connect(path)
    try:
        return list(conn.execute("SELECT id, name FROM container ORDER BY id"))
    finally:
        conn.close()


def _asset_name(path: Path, asset_id: int) -> str | None:
    """Return one asset name.

    Args:
        path: Database file.
        asset_id: Asset id.

    Returns:
        The name, or None when the row is gone.
    """
    conn = sqlite3.connect(path)
    try:
        row = conn.execute(
            "SELECT name FROM asset WHERE id = ?", (asset_id,),
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        return None
    return str(row[0]) if row[0] is not None else None


def _columns(path: Path, table: str) -> list[str]:
    """Return column names in table order.

    Args:
        path: Database file.
        table: Table name.

    Returns:
        Column names from ``PRAGMA table_info``.
    """
    conn = sqlite3.connect(path)
    try:
        return [str(row[1]) for row in conn.execute(f"PRAGMA table_info({table})")]
    finally:
        conn.close()


def _table(path: Path, table: str) -> list[tuple[object, ...]]:
    """Return every row of one table.

    Args:
        path: Database file.
        table: Table name.

    Returns:
        Rows in id order when the table has an id column.
    """
    conn = sqlite3.connect(path)
    try:
        return list(conn.execute(f"SELECT * FROM {table} ORDER BY id"))
    finally:
        conn.close()


def _seed_job(job_id: str, body: dict[str, object]) -> None:
    """Put one queued restore job in memory.

    Args:
        job_id: Job id.
        body: Private start payload.
    """
    jobs._jobs[job_id] = {
        "id": job_id,
        "kind": jobs.KIND_RESTORE,
        "label": jobs.LABEL_RESTORE,
        "state": jobs.QUEUED,
        "done": 0,
        "total": 0,
        "current": "",
        "errors": [],
        "snapshot_id": None,
        "receipt_id": None,
        "cancelable": True,
        "created_at": 1.0,
        "finished_at": None,
        "_body": body,
    }


class _FakeRestore:
    """Record restore calls and return a finished receipt."""

    def __init__(self) -> None:
        """Start with no calls."""
        self.calls: list[tuple[object, object, bool, bool, bool]] = []

    def restore(
        self,
        snapshot_id: str,
        parts: list[str] | None = None,
        *,
        exact: bool = False,
        exact_confirm: bool = False,
        overlap_confirm: bool = False,
    ) -> dict[str, object]:
        """Record one restore and return a receipt.

        Args:
            snapshot_id: Snapshot id.
            parts: Selected parts, or None.
            exact: Exact rewind.
            exact_confirm: Confirm flag.
            overlap_confirm: Second confirm for a backup with no shared tracks.

        Returns:
            A receipt ``_finish`` can store.
        """
        self.calls.append((snapshot_id, parts, exact, exact_confirm, overlap_confirm))
        return {"receipt_id": "r", "undo_snapshot": "u", "crates_skipped": []}


class KeepLaterTests(unittest.TestCase):
    """Keep later crates and tracks unless exact rewind is confirmed."""

    def setUp(self) -> None:
        """Isolate settings, logs, and the Serato process check.

        Returns:
            None.
        """
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        self.config = root / "config"
        self.logs = root / "logs"
        self.config.mkdir()
        self.logs.mkdir()
        self._env = mock.patch.dict(
            os.environ,
            {
                app_config.CONFIG_ENV: str(self.config),
                app_config.LOG_ENV: str(self.logs),
            },
        )
        self._env.start()
        self._running = mock.patch("snapshots.serato_dj_running", return_value=False)
        self._running.start()
        jobs.reset()

    def tearDown(self) -> None:
        """Drop jobs and the temporary settings directory.

        Returns:
            None.
        """
        jobs.reset()
        self._running.stop()
        self._env.stop()
        self._tmp.cleanup()

    def test_plan_with_nothing_later_names_zero(self) -> None:
        """Name zero crates and zero tracks before any write.

        Returns:
            None.
        """
        with TempLibrary() as temp:
            _music, _serato, store = _drive(temp.root, temp.db)
            saved = store.take("manual", "Nothing later.")
            before = temp.db.read_bytes()
            count = len(store.list_snapshots())
            plan = store.plan(saved["id"])
            self.assertEqual(plan["kept_note"], ZERO)
            self.assertEqual(plan["exact_note"], EXACT_ZERO)
            self.assertIs(plan["kept_undatable"], False)
            self.assertIsNone(plan["kept_cues"])
            self.assertEqual(temp.db.read_bytes(), before)
            self.assertEqual(len(store.list_snapshots()), count)

    def test_later_crate_is_kept_and_an_edit_is_replaced(self) -> None:
        """Keep a new crate and put an edited track name back.

        Returns:
            None.
        """
        with TempLibrary() as temp:
            _music, _serato, store = _drive(temp.root, temp.db)
            saved = store.take("manual", "Before a new crate.")
            with open_database(temp.db) as conn:
                conn.execute("UPDATE asset SET name = 'Edited' WHERE id = 1")
                conn.execute(
                    "INSERT INTO container (id, name, time_added) VALUES (9, 'Later', ?)",
                    (LATER,),
                )
            count = len(store.list_snapshots())
            plan = store.plan(saved["id"])
            self.assertEqual(
                plan["kept_note"],
                "Kept 1 crate and 0 tracks you added after this backup",
            )
            result = store.restore(saved["id"])
            changes = result["changes"]
            assert isinstance(changes, dict)
            self.assertEqual(changes["kept_note"], plan["kept_note"])
            self.assertEqual(_asset_name(temp.db, 1), "Same")
            self.assertIn((9, "Later"), _names(temp.db))
            self.assertEqual(len(store.list_snapshots()), count + 1)

    def test_later_track_is_kept(self) -> None:
        """Keep a new track and its membership in a snapshot crate.

        Returns:
            None.
        """
        with TempLibrary() as temp:
            _music, _serato, store = _drive(temp.root, temp.db)
            saved = store.take("manual", "Before a new track.")
            with open_database(temp.db) as conn:
                conn.execute(
                    "INSERT INTO asset (id, name, time_added) VALUES (50, 'New', ?)",
                    (LATER,),
                )
                conn.execute(
                    """
                    INSERT INTO container_asset (id, asset_id, container_id, time_added)
                    VALUES (50, 50, 2, ?)
                    """,
                    (LATER,),
                )
            plan = store.plan(saved["id"])
            self.assertEqual(
                plan["kept_note"],
                "Kept 0 crates and 1 track you added after this backup",
            )
            store.restore(saved["id"])
            self.assertEqual(_asset_name(temp.db, 50), "New")
            conn = sqlite3.connect(temp.db)
            try:
                member = conn.execute(
                    "SELECT asset_id, container_id FROM container_asset WHERE id = 50"
                ).fetchone()
            finally:
                conn.close()
            self.assertEqual(member, (50, 2))

    def test_exact_rewind_removes_the_later_crate_and_track(self) -> None:
        """Remove later rows only after exact rewind is confirmed.

        Returns:
            None.
        """
        with TempLibrary() as temp:
            _music, _serato, store = _drive(temp.root, temp.db)
            saved = store.take("manual", "Before both.")
            with open_database(temp.db) as conn:
                conn.execute(
                    "INSERT INTO container (id, name, time_added) VALUES (9, 'Later', ?)",
                    (LATER,),
                )
                conn.execute(
                    "INSERT INTO asset (id, name, time_added) VALUES (50, 'New', ?)",
                    (LATER,),
                )
            plan = store.plan(saved["id"])
            self.assertEqual(
                plan["exact_note"],
                "Exact rewind removes 1 crate and 1 track added after this backup",
            )
            result = store.restore(saved["id"], exact=True, exact_confirm=True)
            changes = result["changes"]
            assert isinstance(changes, dict)
            self.assertEqual(changes["exact_note"], plan["exact_note"])
            self.assertNotIn(9, [row[0] for row in _names(temp.db)])
            self.assertIsNone(_asset_name(temp.db, 50))

    def test_exact_rewind_without_confirm_writes_nothing(self) -> None:
        """Refuse exact rewind before any snapshot or library write.

        Returns:
            None.
        """
        with TempLibrary() as temp:
            _music, _serato, store = _drive(temp.root, temp.db)
            saved = store.take("manual", "Before cancel.")
            with open_database(temp.db) as conn:
                conn.execute(
                    "INSERT INTO container (id, name, time_added) VALUES (9, 'Later', ?)",
                    (LATER,),
                )
            count = len(store.list_snapshots())
            for confirm in (False, 1):
                with self.assertRaises(snapshots.SnapshotError) as caught:
                    store.restore(saved["id"], exact=True, exact_confirm=confirm)
                self.assertNotIsInstance(caught.exception, snapshots.SnapshotBlocked)
                self.assertEqual(str(caught.exception), snapshots.EXACT_REWIND_CONFIRM)
            self.assertEqual(len(store.list_snapshots()), count)
            self.assertIn((9, "Later"), _names(temp.db))

    def test_cancelled_exact_rewind_stays_the_confirm_sentence_while_serato_is_open(self) -> None:
        """Name the confirm, even when Serato DJ is running.

        Returns:
            None.
        """
        with TempLibrary() as temp:
            _music, _serato, store = _drive(temp.root, temp.db)
            saved = store.take("manual", "Serato still open.")
            count = len(store.list_snapshots())
            with mock.patch("snapshots.serato_dj_running", return_value=True):
                store.serato_running = lambda: True
                with self.assertRaises(snapshots.SnapshotError) as caught:
                    store.restore(saved["id"], exact=True)
                self.assertNotIsInstance(caught.exception, snapshots.SnapshotBlocked)
                self.assertEqual(str(caught.exception), snapshots.EXACT_REWIND_CONFIRM)
            self.assertEqual(len(store.list_snapshots()), count)

    def test_undatable_crate_is_kept(self) -> None:
        """Keep a crate whose time cannot be read, and say so.

        Returns:
            None.
        """
        with TempLibrary() as temp:
            _music, _serato, store = _drive(temp.root, temp.db)
            saved = store.take("manual", "Before an undated crate.")
            with open_database(temp.db) as conn:
                conn.execute(
                    "INSERT INTO container (id, name, time_added) VALUES (9, 'Undated', 1)",
                )
            plan = store.plan(saved["id"])
            self.assertIs(plan["kept_undatable"], True)
            self.assertEqual(
                plan["kept_note"],
                "Kept 1 crate and 0 tracks you added after this backup",
            )
            store.restore(saved["id"])
            self.assertIn((9, "Undated"), _names(temp.db))

    def test_cue_sentence_follows_the_cue_diff(self) -> None:
        """Name cue edits only when the diff lists one.

        Returns:
            None.
        """
        with TempLibrary() as temp:
            _music, _serato, store = _drive(temp.root, temp.db)
            saved = store.take("manual", "Cue sentence.")
            empty = store._keep_report(saved["id"], {}, strict=False)
            listed = store._keep_report(saved["id"], {"cues": []}, strict=False)
            filled = store._keep_report(
                saved["id"], {"cues": [{"path": "a"}]}, strict=False,
            )
            self.assertIsNone(empty.cues)
            self.assertIsNone(listed.cues)
            self.assertEqual(filled.cues, snapshots.CUE_NOT_KEPT)
            diff: dict[str, object] = {}
            snapshots._attach_keep(diff, filled)
            self.assertEqual(diff["kept_cues"], snapshots.CUE_NOT_KEPT)
            snapshots._attach_keep(diff, empty)
            self.assertIsNone(diff["kept_cues"])

    def test_later_drive_crates_are_kept_and_an_older_one_is_removed(self) -> None:
        """Keep crate files newer than the snapshot and drop an older extra.

        A file whose name is already a snapshot crate is not counted.

        Returns:
            None.
        """
        with TempLibrary() as temp:
            _music, serato, store = _drive(temp.root, temp.db)
            sub = serato / "Subcrates"
            sub.mkdir()
            saved = store.take("manual", "Before drive crates.")
            later = sub / "Later.crate"
            night = sub / "深夜.crate"
            older = sub / "Older.crate"
            library_crate = sub / "Library.crate"
            for path, when in (
                (later, LATER),
                (night, LATER),
                (older, OLDER),
                (library_crate, LATER),
            ):
                path.write_bytes(_crate([]))
                os.utime(path, (when, when))
            plan = store.plan(saved["id"])
            self.assertEqual(
                plan["kept_note"],
                "Kept 2 crates and 0 tracks you added after this backup",
            )
            store.restore(saved["id"])
            self.assertTrue(later.is_file())
            self.assertTrue(night.is_file())
            self.assertFalse(older.exists())
            self.assertFalse(library_crate.exists())

    def test_exact_rewind_removes_a_later_drive_crate(self) -> None:
        """Remove a later crate file when exact rewind is confirmed.

        Returns:
            None.
        """
        with TempLibrary() as temp:
            _music, serato, store = _drive(temp.root, temp.db)
            sub = serato / "Subcrates"
            sub.mkdir()
            saved = store.take("manual", "Before a drive crate.")
            later = sub / "Later.crate"
            later.write_bytes(_crate([]))
            os.utime(later, (LATER, LATER))
            store.restore(saved["id"], exact=True, exact_confirm=True)
            self.assertFalse(later.exists())

    def test_an_unplugged_drive_is_not_counted_or_deleted(self) -> None:
        """Leave a later crate on a drive that is not present.

        Returns:
            None.
        """
        with TempLibrary() as temp:
            _music, serato, store = _drive(temp.root, temp.db)
            sub = serato / "Subcrates"
            sub.mkdir()
            saved = store.take("manual", "Drive was present.")
            later = sub / "Later.crate"
            later.write_bytes(_crate([]))
            os.utime(later, (LATER, LATER))
            assert store.drives is not None
            store.drives = [replace(store.drives[0], present=False)]
            plan = store.plan(saved["id"])
            self.assertEqual(plan["kept_crates"], 0)
            self.assertTrue(later.is_file())
            store.restore(saved["id"])
            self.assertTrue(later.is_file())

    def test_a_colliding_crate_id_is_not_inserted(self) -> None:
        """Refuse a later row whose id is already in the database.

        Returns:
            None.
        """
        with TempLibrary() as temp:
            _music, _serato, store = _drive(temp.root, temp.db)
            columns = _columns(temp.db, "container")
            rows = _table(temp.db, "container")
            kept = snapshots._KeepPlan()
            kept.rows["container"] = [rows[0]]
            kept.snap_columns["container"] = columns
            kept.live_columns["container"] = columns
            before = _table(temp.db, "container")
            with self.assertRaises(snapshots.SnapshotError) as caught:
                store._reinsert_kept(kept)
            self.assertEqual(str(caught.exception), snapshots.KEEP_COLLISION)
            self.assertEqual(_table(temp.db, "container"), before)

    def test_a_missing_master_is_not_unreadable(self) -> None:
        """Treat a missing database as nothing later to keep.

        Returns:
            None.
        """
        with TempLibrary() as temp:
            _music, _serato, store = _drive(temp.root, temp.db)
            saved = store.take("manual", "Then the file is gone.")
            temp.db.unlink()
            plan = store._keep_report(saved["id"], {"cues": []}, strict=True)
            self.assertEqual(plan.crates, 0)
            self.assertIs(plan.undatable, False)
            self.assertIs(plan.unreadable, False)

    def test_a_symlink_master_is_unreadable(self) -> None:
        """Stop before a write when the library database is a shortcut.

        Returns:
            None.
        """
        with TempLibrary() as temp:
            _music, _serato, store = _drive(temp.root, temp.db)
            saved = store.take("manual", "Before the shortcut.")
            original = temp.db.read_bytes()
            renamed = temp.db.with_name("master.real.sqlite")
            temp.db.rename(renamed)
            temp.db.symlink_to(renamed)
            count = len(store.list_snapshots())
            for exact in (False, True):
                with self.assertRaises(snapshots.SnapshotError) as caught:
                    store.restore(
                        saved["id"], exact=exact, exact_confirm=exact,
                    )
                self.assertEqual(str(caught.exception), snapshots.KEEP_UNREADABLE)
            self.assertEqual(len(store.list_snapshots()), count)
            self.assertEqual(renamed.read_bytes(), original)

    def test_garbage_database_is_unreadable_and_the_plan_does_not_write(self) -> None:
        """Refuse a restore of a file that is not a database.

        Returns:
            None.
        """
        with TempLibrary() as temp:
            _music, _serato, store = _drive(temp.root, temp.db)
            saved = store.take("manual", "Before garbage.")
            temp.db.write_bytes(b"not a database")
            count = len(store.list_snapshots())
            plan = store.plan(saved["id"])
            self.assertIs(plan["kept_undatable"], True)
            self.assertNotIn("overlap_matched", plan)
            self.assertNotIn("overlap_total", plan)
            self.assertNotIn("overlap_level", plan)
            self.assertNotIn("overlap_note", plan)
            self.assertEqual(len(store.list_snapshots()), count)
            for exact in (False, True):
                with self.assertRaises(snapshots.SnapshotError) as caught:
                    store.restore(
                        saved["id"], exact=exact, exact_confirm=exact,
                    )
                self.assertEqual(str(caught.exception), snapshots.KEEP_UNREADABLE)
            self.assertEqual(len(store.list_snapshots()), count)
            self.assertEqual(temp.db.read_bytes(), b"not a database")

    def test_jobs_start_refuses_exact_rewind_before_a_thread(self) -> None:
        """Raise the confirm sentence and do not open the library.

        Returns:
            None.
        """
        with mock.patch(
            "snapshots.current_store", side_effect=AssertionError("live"),
        ) as guard:
            for confirm in (None, 1):
                payload: dict[str, object] = {
                    "kind": "snapshot_restore",
                    "confirm": True,
                    "id": "snap",
                    "restore_mode": "exact",
                }
                if confirm is not None:
                    payload["exact_confirm"] = confirm
                with self.assertRaises(library.LibraryError) as caught:
                    jobs.start(payload)
                self.assertEqual(str(caught.exception), jobs.EXACT_NEEDS_CONFIRM)
            self.assertEqual(jobs.listing()["jobs"], [])
            guard.assert_not_called()

    def test_jobs_start_rejects_a_bad_mode_before_the_library(self) -> None:
        """Reject a restore mode that is not keep or exact.

        Returns:
            None.
        """
        with mock.patch(
            "snapshots.current_store", side_effect=AssertionError("live"),
        ) as guard:
            with self.assertRaises(library.LibraryError) as caught:
                jobs.start({
                    "kind": "snapshot_restore",
                    "confirm": True,
                    "id": "snap",
                    "restore_mode": "rewind",
                })
            self.assertEqual(str(caught.exception), "That request is not valid.")
            self.assertEqual(jobs.listing()["jobs"], [])
            guard.assert_not_called()

    def test_jobs_start_checks_parts_before_exact_confirm(self) -> None:
        """Reject a parts value that is not a list before the exact gate.

        Returns:
            None.
        """
        with mock.patch(
            "snapshots.current_store", side_effect=AssertionError("live"),
        ) as guard:
            with self.assertRaises(library.LibraryError) as caught:
                jobs.start({
                    "kind": "snapshot_restore",
                    "confirm": True,
                    "id": "snap",
                    "parts": "database",
                    "restore_mode": "exact",
                })
            self.assertEqual(str(caught.exception), "That restore part is not valid.")
            guard.assert_not_called()

    def test_run_restore_passes_exact_on_both_branches(self) -> None:
        """Pass exact and its confirm through both restore call shapes.

        Returns:
            None.
        """
        plain = _FakeRestore()
        _seed_job("plain", {"id": "snap", "exact": True})
        jobs._run_restore("plain", plain)  # type: ignore[arg-type]
        self.assertEqual(plain.calls, [("snap", None, True, True, False)])
        listed = _FakeRestore()
        _seed_job("listed", {"id": "snap", "exact": True, "parts": ["database"]})
        jobs._run_restore("listed", listed)  # type: ignore[arg-type]
        self.assertEqual(listed.calls, [("snap", ["database"], True, True, False)])
        keep = _FakeRestore()
        _seed_job("keep", {"id": "snap"})
        jobs._run_restore("keep", keep)  # type: ignore[arg-type]
        self.assertEqual(keep.calls, [("snap", None, False, False, False)])

    def test_run_restore_forwards_overlap_confirm_only_when_true(self) -> None:
        """Forward boolean true. A number or the string true stays off.

        Returns:
            None.
        """
        flagged = _FakeRestore()
        _seed_job("flagged", {"id": "snap", "overlap_confirm": True})
        jobs._run_restore("flagged", flagged)  # type: ignore[arg-type]
        self.assertEqual(flagged.calls, [("snap", None, False, False, True)])
        number = _FakeRestore()
        _seed_job("number", {"id": "snap", "overlap_confirm": 1})
        jobs._run_restore("number", number)  # type: ignore[arg-type]
        self.assertEqual(number.calls, [("snap", None, False, False, False)])
        text = _FakeRestore()
        _seed_job("text", {"id": "snap", "overlap_confirm": "true"})
        jobs._run_restore("text", text)  # type: ignore[arg-type]
        self.assertEqual(text.calls, [("snap", None, False, False, False)])

    def test_jobs_start_stores_overlap_confirm_only_when_true(self) -> None:
        """Keep the second confirm on the job only when it is boolean true.

        Returns:
            None. Opening the library from the worker fails this test.
        """
        with mock.patch("jobs._worker", lambda _job_id: None):
            started = jobs.start({
                "kind": "snapshot_restore",
                "confirm": True,
                "id": "snap",
                "overlap_confirm": True,
            })
            body = jobs._jobs[str(started["id"])]["_body"]
            self.assertIs(body["overlap_confirm"], True)
            for flag in (1, "true", False):
                started = jobs.start({
                    "kind": "snapshot_restore",
                    "confirm": True,
                    "id": "snap",
                    "overlap_confirm": flag,
                })
                body = jobs._jobs[str(started["id"])]["_body"]
                self.assertNotIn("overlap_confirm", body)
