"""Played tonight: version spread, session overlay, and an undoable crate.

Uses a temporary library. The live Serato database is not opened. The
overlay file sits beside settings, not in the library folder. History
rows and play counts are not rewritten.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import unittest
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import cast
from unittest import mock

import library
import played_tonight
import related

# Importing the queue pulls error_codes, which reads queue constants.
# Load the codes first so that cycle finishes.
import error_codes  # noqa: E402
import write_queue  # noqa: E402
from library import LibraryError
from tests import test_server
from tests.fixture import TempLibrary, open_database


NOW = datetime(2026, 12, 2, 22, 30, tzinfo=timezone.utc)
INSIDE = int(datetime(2026, 12, 2, 21, 0, tzinfo=timezone.utc).timestamp())
OUTSIDE = int(datetime(2026, 12, 1, 21, 0, tzinfo=timezone.utc).timestamp())


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _clear_sidecars() -> None:
    for path in (
        played_tonight.overlay_path(),
        played_tonight.overlay_path().with_suffix(".json.tmp"),
        played_tonight._undo_path(),
    ):
        if path.is_file():
            path.unlink()
    related_path = related.related_db_path()
    for extra in (related_path, Path(str(related_path) + "-wal"), Path(str(related_path) + "-shm")):
        if extra.is_file():
            extra.unlink()


def _seed(database: Path) -> None:
    """Insert synthetic versions. Does not copy a real library."""
    rows = (
        (10, "Midnight (Acapella)", "Nova", "Music/midnight-acapella.mp3"),
        (11, "Midnight (Original Mix)", "Nova", "Music/midnight-original.mp3"),
        (12, "Midnight (Instrumental)", "Nova", "Music/midnight-instrumental.mp3"),
        (13, "Club Dub (Remix)", "Nova", "Music/club-dub-remix.mp3"),
        (14, "Midnight (Acapella)", "Other", "Music/midnight-other.mp3"),
        (16, "Midnight (A Cappella)", "Nova", "Music/midnight-a-cappella.mp3"),
        (17, "Dawn (Original)", "Nova", "Music/dawn-original.mp3"),
        (18, "Dawn (Instrumental)", "Nova", "Music/dawn-instrumental.mp3"),
        (19, "Harbor (Clean)", "Nova", "Music/harbor-clean.mp3"),
        (20, "Harbor (Dirty)", "Nova", "Music/harbor-dirty.mp3"),
        (21, "Harbor Dub (Remix)", "Nova", "Music/harbor-dub-remix.mp3"),
        (22, "Harbor (Clean)", "Other", "Music/harbor-other.mp3"),
        (23, "North Star", "Ada", "Music/north-star.mp3"),
        (24, "Blue Note", "Ada", "Music/blue-note.mp3"),
        (25, "Red Note", "Ada", "Music/red-note.mp3"),
        (26, "Pale Note", "Ada", "Music/pale-note.mp3"),
    )
    with open_database(database) as conn:
        for asset_id, name, artist, portable in rows:
            conn.execute(
                """
                INSERT INTO asset (id, name, artist, portable_id, file_name, location_id, dj_play_count)
                VALUES (?, ?, ?, ?, ?, 1, 0)
                """,
                (asset_id, name, artist, portable, Path(portable).name),
            )
            conn.execute(
                "INSERT INTO space_asset (asset_id, space_id) VALUES (?, 1)",
                (asset_id,),
            )
        conn.execute(
            """
            INSERT INTO history_entry
                (id, session_id, asset_id, name, artist, played, start_time)
            VALUES
                (2, 1, 10, 'Midnight (Acapella)', 'Nova', 1, ?),
                (3, 1, 11, 'Midnight (Original Mix)', 'Nova', 1, ?),
                (4, 1, 2, 'Same', 'Artist', 0, ?),
                (5, 1, 19, 'Harbor (Clean)', 'Nova', NULL, ?)
            """,
            (INSIDE, OUTSIDE, INSIDE, INSIDE),
        )


def _ids(report: dict[str, object]) -> list[int]:
    raw = report["ids"]
    assert isinstance(raw, list)
    return [int(item) for item in raw]


def _history(database: Path) -> list[tuple[object, ...]]:
    with closing(sqlite3.connect(database)) as conn:
        return list(
            conn.execute(
                """
                SELECT id, asset_id, played, start_time
                FROM history_entry ORDER BY id
                """
            )
        )


def _counts(database: Path) -> list[tuple[object, ...]]:
    with closing(sqlite3.connect(database)) as conn:
        return list(conn.execute("SELECT id, dj_play_count FROM asset ORDER BY id"))


def _library_names(root: Path) -> list[str]:
    return sorted(path.name for path in root.iterdir())


def _path(asset_id: int) -> str:
    for track in related.load_catalog(library.LIBRARY_SPACE):
        if track.asset_id == asset_id:
            return track.path
    raise AssertionError(asset_id)


class SpreadTests(unittest.TestCase):
    """A mark, a history play, and a version link spread. A remix stem does not."""

    def setUp(self) -> None:
        self.fixture = TempLibrary().__enter__()
        _clear_sidecars()
        _seed(self.fixture.db)
        self.running = mock.patch("snapshots.serato_dj_running", return_value=False)
        self.running.start()

    def tearDown(self) -> None:
        self.running.stop()
        _clear_sidecars()
        self.fixture.__exit__(None, None, None)

    def test_history_spreads_to_the_version_family_and_writes_nothing(self) -> None:
        before = _digest(self.fixture.db)
        names = _library_names(self.fixture.root)
        history = _history(self.fixture.db)
        counts = _counts(self.fixture.db)
        report = played_tonight.report(library.LIBRARY_SPACE, now=NOW)
        self.assertEqual(report["written"], False)
        self.assertEqual(report["overlay_written"], False)
        self.assertEqual(report["from_history"], [10])
        self.assertEqual(_ids(report), [10, 11, 12, 16])
        reasons = {row["id"]: row["reasons"] for row in report["tracks"]}  # type: ignore[index]
        self.assertEqual(reasons[10], ["history"])
        self.assertEqual(reasons[11], ["version"])
        self.assertNotIn(13, _ids(report))
        self.assertNotIn(14, _ids(report))
        self.assertNotIn(17, _ids(report))
        self.assertNotIn(1, _ids(report))
        self.assertFalse(played_tonight.overlay_path().exists())
        self.assertEqual(_digest(self.fixture.db), before)
        self.assertEqual(_library_names(self.fixture.root), names)
        self.assertEqual(_history(self.fixture.db), history)
        self.assertEqual(_counts(self.fixture.db), counts)

    def test_mark_spreads_across_clean_and_dirty_and_not_a_different_stem(self) -> None:
        before = _digest(self.fixture.db)
        marked = played_tonight.mark(library.LIBRARY_SPACE, [19], now=NOW)
        self.assertEqual(marked["written"], False)
        self.assertEqual(marked["overlay_written"], True)
        self.assertIn(19, _ids(marked))
        self.assertIn(20, _ids(marked))
        self.assertNotIn(21, _ids(marked))
        self.assertNotIn(22, _ids(marked))
        self.assertEqual(_digest(self.fixture.db), before)
        self.assertFalse(played_tonight.overlay_path().is_relative_to(self.fixture.root))

    def test_version_link_spreads_and_another_note_does_not(self) -> None:
        related.add_link(_path(23), _path(24), mutual=False, note="version")
        related.add_link(_path(23), _path(25), mutual=True, note="blend")
        related.add_link(_path(23), _path(26), mutual=True, note="Version")
        before = _digest(self.fixture.db)
        marked = played_tonight.mark(library.LIBRARY_SPACE, [24], now=NOW)
        found = set(_ids(marked))
        self.assertIn(23, found)
        self.assertIn(24, found)
        self.assertNotIn(25, found)
        self.assertNotIn(26, found)
        self.assertEqual(_digest(self.fixture.db), before)

    def test_same_title_without_a_version_marker_is_not_a_family(self) -> None:
        marked = played_tonight.mark(library.LIBRARY_SPACE, [1], now=NOW)
        self.assertIn(1, _ids(marked))
        self.assertNotIn(2, _ids(marked))

    def test_preview_names_the_component_and_does_not_create_the_file(self) -> None:
        preview = played_tonight.action(
            {"action": "preview", "space": library.LIBRARY_SPACE, "id": 19, "now": "1970-01-01"},
            now=NOW,
        )
        self.assertEqual(preview["would_add"], [19, 20])
        self.assertEqual(preview["day"], "2026-12-02")
        self.assertFalse(played_tonight.overlay_path().exists())
        self.assertEqual(preview["written"], False)


class OverlayTests(unittest.TestCase):
    """The session file changes. The library file does not."""

    def setUp(self) -> None:
        self.fixture = TempLibrary().__enter__()
        _clear_sidecars()
        _seed(self.fixture.db)
        self.running = mock.patch("snapshots.serato_dj_running", return_value=True)
        self.running.start()

    def tearDown(self) -> None:
        self.running.stop()
        _clear_sidecars()
        self.fixture.__exit__(None, None, None)

    def test_mark_while_serato_is_open_stays_in_the_session_file(self) -> None:
        before = _digest(self.fixture.db)
        history = _history(self.fixture.db)
        marked = played_tonight.mark(library.LIBRARY_SPACE, [19], now=NOW)
        self.assertEqual(marked["written"], False)
        self.assertEqual(json.loads(played_tonight.overlay_path().read_text(encoding="utf-8"))["ids"], [19, 20])
        first = played_tonight.overlay_path().read_bytes()
        again = played_tonight.mark(library.LIBRARY_SPACE, [20], now=NOW)
        self.assertEqual(again["overlay_written"], False)
        self.assertEqual(played_tonight.overlay_path().read_bytes(), first)
        self.assertEqual(_digest(self.fixture.db), before)
        self.assertEqual(_history(self.fixture.db), history)

    def test_clear_removes_the_component_and_history_stays_visible(self) -> None:
        before_counts = _counts(self.fixture.db)
        played_tonight.mark(library.LIBRARY_SPACE, [10], now=NOW)
        cleared = played_tonight.clear(library.LIBRARY_SPACE, [12], clear_all=False, now=NOW)
        self.assertEqual(cleared["overlay"], [])
        self.assertEqual(_ids(cleared), [10, 11, 12, 16])
        self.assertEqual(_counts(self.fixture.db), before_counts)
        wiped = played_tonight.action(
            {"action": "clear", "all": True, "space": library.LIBRARY_SPACE},
            now=NOW,
        )
        self.assertEqual(wiped["overlay"], [])
        self.assertEqual(_ids(wiped), [10, 11, 12, 16])

    def test_clear_without_an_id_writes_nothing(self) -> None:
        played_tonight.mark(library.LIBRARY_SPACE, [19], now=NOW)
        before = played_tonight.overlay_path().read_bytes()
        with self.assertRaises(LibraryError) as caught:
            played_tonight.action({"action": "clear", "space": library.LIBRARY_SPACE}, now=NOW)
        self.assertEqual(caught.exception.message, "Track id is required.")
        self.assertEqual(played_tonight.overlay_path().read_bytes(), before)

    def test_a_missing_track_is_refused_before_the_file_changes(self) -> None:
        with self.assertRaises(LibraryError) as caught:
            played_tonight.mark(library.LIBRARY_SPACE, [404], now=NOW)
        self.assertEqual(caught.exception.status, 404)
        self.assertEqual(caught.exception.message, "Track is not in this space.")
        self.assertFalse(played_tonight.overlay_path().exists())

    def test_a_boolean_id_is_rejected(self) -> None:
        with self.assertRaises(LibraryError) as caught:
            played_tonight.action({"action": "mark", "id": True}, now=NOW)
        self.assertEqual(caught.exception.message, "That request is not valid.")
        self.assertFalse(played_tonight.overlay_path().exists())

    def test_a_previous_day_is_not_visible_and_is_not_rewritten_by_a_read(self) -> None:
        played_tonight._write_ids("2026-12-01", [19, 20])
        before = played_tonight.overlay_path().read_bytes()
        report = played_tonight.report(library.LIBRARY_SPACE, now=NOW)
        self.assertNotIn(19, _ids(report))
        self.assertEqual(played_tonight.overlay_path().read_bytes(), before)
        played_tonight.mark(library.LIBRARY_SPACE, [23], now=NOW)
        stored = json.loads(played_tonight.overlay_path().read_text(encoding="utf-8"))
        self.assertEqual(stored["day"], "2026-12-02")
        self.assertEqual(stored["ids"], [23])

    def test_a_damaged_file_reads_as_empty_and_is_left_in_place(self) -> None:
        played_tonight.overlay_path().parent.mkdir(parents=True, exist_ok=True)
        played_tonight.overlay_path().write_text("{", encoding="utf-8")
        before = played_tonight.overlay_path().read_bytes()
        report = played_tonight.report(library.LIBRARY_SPACE, now=NOW)
        self.assertEqual(report["overlay"], [])
        self.assertEqual(played_tonight.overlay_path().read_bytes(), before)


class CrateTests(unittest.TestCase):
    """The crate is confirmed, undoable, and does not invent plays."""

    def setUp(self) -> None:
        self.fixture = TempLibrary().__enter__()
        _clear_sidecars()
        _seed(self.fixture.db)
        self.running = mock.patch("snapshots.serato_dj_running", return_value=False)
        self.running.start()

    def tearDown(self) -> None:
        self.running.stop()
        _clear_sidecars()
        self.fixture.__exit__(None, None, None)

    def test_create_without_confirm_does_not_write(self) -> None:
        before = _digest(self.fixture.db)
        result = played_tonight.action(
            {"action": "create", "confirm": "true", "space": library.LIBRARY_SPACE},
            now=NOW,
        )
        self.assertEqual((result["preview"], result["written"]), (True, False))
        self.assertEqual(_digest(self.fixture.db), before)
        self.assertFalse(played_tonight._undo_path().exists())

    def test_an_empty_night_does_not_write(self) -> None:
        with open_database(self.fixture.db) as conn:
            conn.execute("DELETE FROM history_entry")
        before = _digest(self.fixture.db)
        result = played_tonight.create(library.LIBRARY_SPACE, now=NOW)
        self.assertEqual(result["written"], False)
        self.assertEqual(result["count"], 0)
        self.assertEqual(_digest(self.fixture.db), before)

    def test_create_copies_the_visible_set_and_leaves_history_alone(self) -> None:
        history = _history(self.fixture.db)
        counts = _counts(self.fixture.db)
        made = played_tonight.create(library.LIBRARY_SPACE, now=NOW)
        self.assertEqual(made["written"], True)
        self.assertEqual(made["crate"], "Played tonight")
        self.assertEqual(made["folder"], "_crateCraft generated")
        self.assertEqual(sorted(made["members"]), [10, 11, 12, 16])  # type: ignore[arg-type]
        self.assertIsInstance(made["snapshot_id"], str)
        self.assertEqual(_history(self.fixture.db), history)
        self.assertEqual(_counts(self.fixture.db), counts)
        self.assertFalse(played_tonight.overlay_path().exists())
        again = played_tonight.create(library.LIBRARY_SPACE, now=NOW)
        self.assertEqual(again["written"], False)
        snapshot = str(made["snapshot_id"])
        before = _digest(self.fixture.db)
        probe = played_tonight.action({"action": "undo", "snapshot_id": snapshot}, now=NOW)
        self.assertEqual(probe["written"], False)
        self.assertEqual(probe["snapshot_id"], snapshot)
        self.assertEqual(_digest(self.fixture.db), before)
        undone = played_tonight.undo(snapshot)
        self.assertEqual(undone["undone"], True)
        self.assertIsNone(played_tonight.report(library.LIBRARY_SPACE, now=NOW)["snapshot_id"])
        self.assertEqual(_history(self.fixture.db), history)

    def test_a_dj_crate_with_the_same_name_survives(self) -> None:
        library.crate_action(
            {"action": "create", "space": library.LIBRARY_SPACE, "name": "Played tonight"}
        )
        made = played_tonight.create(library.LIBRARY_SPACE, now=NOW)
        self.assertEqual(made["written"], True)

        def named() -> list[int | None]:
            with closing(sqlite3.connect(self.fixture.db)) as conn:
                rows = conn.execute("SELECT parent_id, name FROM container").fetchall()
            return [
                parent
                for parent, name in rows
                if library.display_name(str(name)) == "Played tonight"
            ]

        parents = named()
        self.assertIn(1, parents)
        self.assertTrue(any(parent != 1 for parent in parents))
        played_tonight.undo(str(made["snapshot_id"]))
        self.assertEqual(named(), [1])

    def test_undo_refuses_a_different_id_and_a_later_edit(self) -> None:
        made = played_tonight.create(library.LIBRARY_SPACE, now=NOW)
        snapshot = str(made["snapshot_id"])
        before = _digest(self.fixture.db)
        with self.assertRaises(LibraryError) as missing:
            played_tonight.undo("other-id")
        self.assertEqual(missing.exception.status, 409)
        self.assertEqual(missing.exception.message, played_tonight.UNDO_MISSING)
        self.assertEqual(_digest(self.fixture.db), before)
        with open_database(self.fixture.db) as conn:
            conn.execute("UPDATE asset SET dj_play_count = 9 WHERE id = 10")
        with self.assertRaises(LibraryError) as stale:
            played_tonight.undo(snapshot)
        self.assertEqual(stale.exception.message, played_tonight.UNDO_STALE)
        with closing(sqlite3.connect(self.fixture.db)) as conn:
            count = conn.execute("SELECT dj_play_count FROM asset WHERE id = 10").fetchone()
        self.assertEqual(count[0], 9)

    def test_create_and_undo_refuse_while_serato_is_running(self) -> None:
        made = played_tonight.create(library.LIBRARY_SPACE, now=NOW)
        played_tonight.mark(library.LIBRARY_SPACE, [19], now=NOW)
        before = _digest(self.fixture.db)
        with mock.patch("snapshots.serato_dj_running", return_value=True):
            with self.assertRaises(LibraryError) as caught:
                played_tonight.create(library.LIBRARY_SPACE, now=NOW)
            self.assertEqual(caught.exception.status, 409)
            self.assertEqual(_digest(self.fixture.db), before)
            with self.assertRaises(LibraryError):
                played_tonight.undo(str(made["snapshot_id"]))
        self.assertEqual(_digest(self.fixture.db), before)

    def test_queued_create_reverses_as_undo(self) -> None:
        reverse = write_queue._reverse_for(
            {
                "path": "/api/played-tonight",
                "payload": {"action": "create", "space": library.LIBRARY_SPACE},
            },
            {"result": {"snapshot_id": "snap-1", "written": True}},
        )
        self.assertIsNotNone(reverse)
        assert reverse is not None
        self.assertEqual(
            reverse["payload"],
            {
                "action": "undo",
                "confirm": True,
                "snapshot_id": "snap-1",
                "space": library.LIBRARY_SPACE,
            },
        )
        self.assertIsNone(
            write_queue._reverse_for(
                {"path": "/api/played-tonight", "payload": {"action": "create"}},
                {"result": {"written": False}},
            )
        )


class ApiTests(unittest.TestCase):
    """GET and POST /api/played-tonight against a temporary library."""

    setUp = test_server.ApiTests.setUp
    tearDown = test_server.ApiTests.tearDown
    request = test_server.ApiTests.request

    def test_mark_create_and_undo_over_http(self) -> None:
        _clear_sidecars()
        _seed(self.library.db)
        with mock.patch("snapshots.serato_dj_running", return_value=False):
            status, preview = self.request("/api/played-tonight")
            self.assertEqual(status, 200)
            self.assertEqual(cast(dict, preview)["written"], False)
            self.assertFalse(played_tonight.overlay_path().exists())
            before = _digest(self.library.db)
            history = _history(self.library.db)
            status, marked = self.request(
                "/api/played-tonight",
                {"action": "mark", "id": 19},
            )
            self.assertEqual(status, 200)
            body = cast(dict, marked)
            self.assertEqual(body["written"], False)
            self.assertEqual(body["overlay_written"], True)
            self.assertIn(20, body["ids"])
            self.assertEqual(_digest(self.library.db), before)
            status, denied = self.request("/api/played-tonight", {"action": "create"})
            self.assertEqual(status, 200)
            self.assertEqual(cast(dict, denied)["written"], False)
            self.assertEqual(_digest(self.library.db), before)
            status, made = self.request(
                "/api/played-tonight",
                {"action": "create", "confirm": True},
            )
            self.assertEqual(status, 200)
            created = cast(dict, made)
            self.assertEqual(created["written"], True)
            self.assertEqual(_history(self.library.db), history)
            snapshot = str(created["snapshot_id"])
            status, undone = self.request(
                "/api/played-tonight",
                {"action": "undo", "confirm": True, "snapshot_id": snapshot},
            )
            self.assertEqual(status, 200)
            self.assertEqual(cast(dict, undone)["undone"], True)
            status, unknown = self.request("/api/played-tonight", {"action": "wipe", "confirm": True})
            self.assertEqual(status, 400)
            self.assertEqual(cast(dict, unknown)["error"], "That action is not available.")

    def test_a_crate_write_is_queued_while_serato_is_open_and_a_mark_is_not(self) -> None:
        _clear_sidecars()
        _seed(self.library.db)
        before = _digest(self.library.db)
        with mock.patch("snapshots.serato_dj_running", return_value=True):
            status, marked = self.request("/api/played-tonight", {"action": "mark", "id": 19})
            self.assertEqual(status, 200)
            self.assertEqual(cast(dict, marked).get("queued", False), False)
            self.assertEqual(cast(dict, marked)["overlay_written"], True)
            status, queued = self.request(
                "/api/played-tonight",
                {"action": "create", "confirm": True},
            )
            self.assertEqual(status, 200)
            self.assertEqual(cast(dict, queued)["queued"], True)
        self.assertEqual(_digest(self.library.db), before)


if __name__ == "__main__":
    unittest.main()
