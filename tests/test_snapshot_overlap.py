"""Stop a snapshot restore that shares no tracks with this library (#604).

Zero overlap writes nothing until a second confirm. Fewer than one match
in a hundred is named and does not stop. A same-library restore still runs.
"""

from __future__ import annotations

import os
import sqlite3
import tempfile
import unicodedata
import unittest
from pathlib import Path
from unittest import mock

import app_config
import jobs
import server
import snapshots
from tests.fixture import TempLibrary, open_database
from tests.test_snapshots import _drive

FOREIGN = snapshots.OVERLAP_FOREIGN
NOTE_ZERO = "0 of 0 snapshot tracks are in this library"
NOTE_ONE = "1 of 1 snapshot track is in this library"
NOTE_TWO = "2 of 2 snapshot tracks are in this library"
NOTE_FOREIGN = "0 of 2 snapshot tracks are in this library"


def _add_tracks(
    path: Path,
    start: int,
    count: int,
    space_id: int = 1,
    portable: str | None = None,
) -> None:
    """Insert library rows with one portable id each.

    Args:
        path: Database file.
        start: First asset id. ``space_asset.id`` uses the same number.
        count: How many rows to add.
        space_id: Space those rows belong to. 1 is Serato Library.
        portable: Stored portable id. None builds ``Music/extra-<id>.mp3``.

    Returns:
        None.
    """
    with open_database(path) as conn:
        for offset in range(count):
            asset_id = start + offset
            stored = portable if portable is not None else f"Music/extra-{asset_id}.mp3"
            conn.execute(
                """
                INSERT INTO asset
                    (id, name, artist, album, bpm, key, length_ms, color, is_missing,
                     file_name, portable_id, location_id, time_added, dj_play_count)
                VALUES
                    (?, 'Extra', 'Artist', 'Album', 120, '1A', 180000, 0, 0,
                     ?, ?, 1, 10, 0)
                """,
                (asset_id, f"extra-{asset_id}.mp3", stored),
            )
            conn.execute(
                "INSERT INTO space_asset (id, asset_id, space_id) VALUES (?, ?, ?)",
                (asset_id, asset_id, space_id),
            )


def _set_portable(path: Path, asset_id: int, portable: str) -> None:
    """Replace one stored portable id.

    Args:
        path: Database file.
        asset_id: Asset row.
        portable: New portable id, including a blank or a NUL.

    Returns:
        None.
    """
    with open_database(path) as conn:
        conn.execute(
            "UPDATE asset SET portable_id = ? WHERE id = ?",
            (portable, asset_id),
        )


class _Json:
    """Record the body ``_post_snapshots`` sends."""

    def __init__(self) -> None:
        """Start with nothing sent."""
        self.sent: object = None

    def send_json(self, body: object) -> None:
        """Remember one JSON body.

        Args:
            body: Payload the handler would write.

        Returns:
            None.
        """
        self.sent = body


class OverlapUnitTests(unittest.TestCase):
    """Classify overlap without opening a library."""

    def test_level_and_note(self) -> None:
        """One in a hundred is the same library. One in 101 is low.

        Returns:
            None. Treating 1 of 100 as low, or 0 of 0 as foreign, fails
            this test.
        """
        self.assertEqual(snapshots.overlap_level(1, 100), "same")
        self.assertEqual(snapshots.overlap_level(1, 101), "low")
        self.assertEqual(snapshots.overlap_level(0, 2), "none")
        self.assertEqual(snapshots.overlap_level(0, 0), "same")
        self.assertEqual(snapshots.overlap_level(2, 2), "same")
        self.assertEqual(snapshots.overlap_note(0, 0), NOTE_ZERO)
        self.assertEqual(snapshots.overlap_note(1, 1), NOTE_ONE)
        self.assertEqual(
            snapshots.overlap_note(2, 4810),
            "2 of 4810 snapshot tracks are in this library",
        )

    def test_portable_keys_fold_only_when_asked(self) -> None:
        """Case stays distinct until fold is on. Blanks do not collapse.

        Returns:
            None. Folding when asked not to, or grouping a blank with a
            path, fails this test.
        """
        split, blanks = snapshots.portable_key_counts(
            ["Music/A.mp3", "music/a.mp3"],
            fold_case=False,
        )
        self.assertEqual(len(split), 2)
        self.assertEqual(blanks, 0)
        folded, blanks = snapshots.portable_key_counts(
            ["Music/A.mp3", "music/a.mp3"],
            fold_case=True,
        )
        self.assertEqual(len(folded), 1)
        self.assertEqual(blanks, 0)
        keys, blanks = snapshots.portable_key_counts(
            [5, None, "", "\x00", b"x"],
            fold_case=False,
        )
        self.assertEqual(keys, set())
        self.assertEqual(blanks, 5)
        for values in ("Music/a.mp3", None, b"Music/a.mp3"):
            with self.assertRaises(TypeError) as caught:
                snapshots.portable_key_counts(values)
            self.assertEqual(
                str(caught.exception),
                "portable ids are a sequence of values, not one string",
            )

    def test_pad_bytes_are_unknown_and_do_not_fall_through(self) -> None:
        """A database with no Serato tables is unknown.

        Returns:
            None. Reading those bytes a second time from a temp file fails
            this test.
        """
        conn = sqlite3.connect(":memory:", isolation_level=None)
        try:
            serialize = getattr(conn, "serialize", None)
            if not callable(serialize):
                self.skipTest("sqlite serialize is missing")
            conn.execute("CREATE TABLE pad (blob BLOB)")
            conn.execute("INSERT INTO pad (blob) VALUES (?)", (b"x",))
            raw = serialize()
        finally:
            conn.close()
        with mock.patch(
            "snapshots._portable_counts_from_temp",
            side_effect=AssertionError("temp"),
        ):
            self.assertIsNone(snapshots._portable_counts_from_bytes(raw))

    def test_post_snapshots_passes_overlap_confirm_only_when_true(self) -> None:
        """Pass boolean true. A number does not. Exact still confirms first.

        Returns:
            None. Opening a library fails this test.
        """
        sender = _Json()
        store = mock.Mock()
        store.restore.return_value = {"ok": True}
        with mock.patch("snapshots.current_store", return_value=store):
            server.Handler._post_snapshots(sender, {
                "action": "restore",
                "confirm": True,
                "id": "snap",
                "overlap_confirm": True,
            })
            self.assertIs(store.restore.call_args.kwargs["overlap_confirm"], True)
            store.restore.reset_mock()
            server.Handler._post_snapshots(sender, {
                "action": "restore",
                "confirm": True,
                "id": "snap",
                "overlap_confirm": 1,
            })
            self.assertIs(store.restore.call_args.kwargs["overlap_confirm"], False)
            store.restore.reset_mock()
            server.Handler._post_snapshots(sender, {
                "action": "restore",
                "confirm": True,
                "id": "snap",
                "parts": ["database"],
                "overlap_confirm": True,
            })
            self.assertEqual(store.restore.call_args.kwargs["parts"], ["database"])
            self.assertIs(store.restore.call_args.kwargs["overlap_confirm"], True)
            store.restore.reset_mock()
            with self.assertRaises(snapshots.SnapshotError) as caught:
                server.Handler._post_snapshots(sender, {
                    "action": "restore",
                    "confirm": True,
                    "id": "snap",
                    "restore_mode": "exact",
                })
            self.assertEqual(str(caught.exception), snapshots.EXACT_REWIND_CONFIRM)
            store.restore.assert_not_called()


class OverlapTests(unittest.TestCase):
    """Compare a fixture library with its own snapshot."""

    def setUp(self) -> None:
        """Isolate settings and treat Serato as quit before any store opens.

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

    def test_zero_overlap_stops_until_the_second_confirm(self) -> None:
        """A backup with no shared tracks writes nothing until confirm.

        Returns:
            None. Restoring without boolean true, or saving a snapshot
            before that refusal, fails this test.
        """
        with TempLibrary() as temp:
            _music, _serato, store = _drive(temp.root, temp.db)
            saved = store.take("manual", "Before the paths changed.")
            with open_database(temp.db) as conn:
                conn.execute(
                    "UPDATE asset SET portable_id = 'Music/other-' || id",
                )
            before = temp.db.read_bytes()
            count = len(store.list_snapshots())
            plan = store.plan(saved["id"])
            self.assertEqual(plan["overlap_matched"], 0)
            self.assertEqual(plan["overlap_total"], 2)
            self.assertEqual(plan["overlap_level"], "none")
            self.assertEqual(plan["overlap_note"], NOTE_FOREIGN)
            self.assertEqual(temp.db.read_bytes(), before)
            self.assertEqual(len(store.list_snapshots()), count)
            with self.assertRaises(snapshots.SnapshotError) as exact:
                store.restore(saved["id"], exact=True)
            self.assertEqual(str(exact.exception), snapshots.EXACT_REWIND_CONFIRM)
            self.assertEqual(len(store.list_snapshots()), count)
            with self.assertRaises(snapshots.SnapshotError) as number:
                store.restore(saved["id"], overlap_confirm=1)  # type: ignore[arg-type]
            self.assertEqual(str(number.exception), FOREIGN)
            self.assertEqual(len(store.list_snapshots()), count)
            with self.assertRaises(snapshots.SnapshotError) as blocked:
                store.restore(saved["id"])
            self.assertEqual(str(blocked.exception), FOREIGN)
            self.assertEqual(len(store.list_snapshots()), count)
            self.assertEqual(temp.db.read_bytes(), before)
            store.restore(saved["id"], overlap_confirm=True)
            self.assertEqual(len(store.list_snapshots()), count + 1)

    def test_low_overlap_is_named_and_does_not_stop(self) -> None:
        """One match in 101 tracks is a warning, not a block.

        Returns:
            None. Requiring the second confirm fails this test.
        """
        with TempLibrary() as temp:
            _add_tracks(temp.db, 3, 99)
            _music, _serato, store = _drive(temp.root, temp.db)
            saved = store.take("manual", "One hundred and one tracks.")
            with open_database(temp.db) as conn:
                conn.execute(
                    "UPDATE asset SET portable_id = 'Music/other-' || id WHERE id != 1",
                )
            count = len(store.list_snapshots())
            plan = store.plan(saved["id"])
            self.assertEqual(plan["overlap_matched"], 1)
            self.assertEqual(plan["overlap_total"], 101)
            self.assertEqual(plan["overlap_level"], "low")
            self.assertEqual(
                plan["overlap_note"],
                "1 of 101 snapshot tracks are in this library",
            )
            store.restore(saved["id"])
            self.assertEqual(len(store.list_snapshots()), count + 1)

    def test_same_library_restores_without_the_flag(self) -> None:
        """Two of two matching tracks restore as they do today.

        Returns:
            None. Asking for a second confirm fails this test.
        """
        with TempLibrary() as temp:
            _music, _serato, store = _drive(temp.root, temp.db)
            saved = store.take("manual", "Same library.")
            count = len(store.list_snapshots())
            plan = store.plan(saved["id"])
            self.assertEqual(plan["overlap_matched"], 2)
            self.assertEqual(plan["overlap_total"], 2)
            self.assertEqual(plan["overlap_level"], "same")
            self.assertEqual(plan["overlap_note"], NOTE_TWO)
            store.restore(saved["id"])
            self.assertEqual(len(store.list_snapshots()), count + 1)

    def test_empty_snapshot_is_not_a_foreign_library(self) -> None:
        """A snapshot with no Serato Library tracks does not block.

        Returns:
            None. Refusing that restore fails this test.
        """
        with TempLibrary() as temp:
            with open_database(temp.db) as conn:
                conn.execute("DELETE FROM space_asset")
            _music, _serato, store = _drive(temp.root, temp.db)
            saved = store.take("manual", "No library tracks.")
            count = len(store.list_snapshots())
            plan = store.plan(saved["id"])
            self.assertEqual(plan["overlap_matched"], 0)
            self.assertEqual(plan["overlap_total"], 0)
            self.assertEqual(plan["overlap_level"], "same")
            self.assertEqual(plan["overlap_note"], NOTE_ZERO)
            store.restore(saved["id"])
            self.assertEqual(len(store.list_snapshots()), count + 1)

    def test_missing_master_is_zero_overlap_and_does_not_snapshot(self) -> None:
        """A missing library file is no shared tracks, and the refusal saves nothing.

        Returns:
            None. Taking a pre-restore snapshot fails this test.
        """
        with TempLibrary() as temp:
            _music, _serato, store = _drive(temp.root, temp.db)
            saved = store.take("manual", "Before the file was removed.")
            temp.db.unlink()
            count = len(store.list_snapshots())
            plan = store.plan(saved["id"])
            self.assertEqual(plan["overlap_matched"], 0)
            self.assertEqual(plan["overlap_total"], 2)
            self.assertEqual(plan["overlap_level"], "none")
            self.assertEqual(plan["overlap_note"], NOTE_FOREIGN)
            with self.assertRaises(snapshots.SnapshotError) as caught:
                store.restore(saved["id"])
            self.assertEqual(str(caught.exception), FOREIGN)
            self.assertEqual(len(store.list_snapshots()), count)

    def test_nfc_and_nfd_are_one_track(self) -> None:
        """Two spellings of one path count once and still match.

        Returns:
            None. Counting them as two tracks fails this test.
        """
        nfc = "Music/café.mp3"
        nfd = unicodedata.normalize("NFD", nfc)
        self.assertNotEqual(nfc, nfd)
        with TempLibrary() as temp:
            _set_portable(temp.db, 1, nfc)
            _set_portable(temp.db, 2, nfd)
            _music, _serato, store = _drive(temp.root, temp.db)
            saved = store.take("manual", "One path, two spellings.")
            plan = store.plan(saved["id"])
            self.assertEqual(plan["overlap_matched"], 1)
            self.assertEqual(plan["overlap_total"], 1)
            self.assertEqual(plan["overlap_level"], "same")
            self.assertEqual(plan["overlap_note"], NOTE_ONE)

    def test_blank_portable_ids_count_and_do_not_match(self) -> None:
        """Blank and NUL rows raise the total and stay unmatched.

        Returns:
            None. Collapsing those rows into the real paths fails this test.
        """
        with TempLibrary() as temp:
            _add_tracks(temp.db, 3, 1, portable="")
            _add_tracks(temp.db, 4, 1, portable="")
            _add_tracks(temp.db, 5, 1, portable="\x00")
            _music, _serato, store = _drive(temp.root, temp.db)
            saved = store.take("manual", "Blanks stay unmatched.")
            plan = store.plan(saved["id"])
            self.assertEqual(plan["overlap_matched"], 2)
            self.assertEqual(plan["overlap_total"], 5)
            self.assertEqual(plan["overlap_level"], "same")
            self.assertEqual(
                plan["overlap_note"],
                "2 of 5 snapshot tracks are in this library",
            )

    def test_prepare_space_is_not_counted(self) -> None:
        """A Prepare-only row does not change the Serato Library total.

        Returns:
            None. Counting that row fails this test.
        """
        with TempLibrary() as temp:
            _add_tracks(temp.db, 3, 1, space_id=2, portable="Music/prepare-only.mp3")
            _music, _serato, store = _drive(temp.root, temp.db)
            saved = store.take("manual", "Prepare stays out.")
            plan = store.plan(saved["id"])
            self.assertEqual(plan["overlap_matched"], 2)
            self.assertEqual(plan["overlap_total"], 2)
            self.assertEqual(plan["overlap_level"], "same")
            self.assertEqual(plan["overlap_note"], NOTE_TWO)
