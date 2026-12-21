"""Venue repeat guard: tag History, flag repeats, Fresh crate (#520).

Uses a temporary library. History rows and play counts are not rewritten.
Venue tags sit beside settings. A Fresh crate write needs Serato quit.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import unittest
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, cast
from unittest import mock
from urllib.parse import quote

import library
import venue_repeat
from library import LibraryError
from tests import test_server
from tests.fixture import TempLibrary, open_database

SPACE = library.LIBRARY_SPACE
NOW = datetime(2026, 12, 19, 22, 0, tzinfo=timezone.utc)
RECENT = int(datetime(2026, 12, 1, 21, 0, tzinfo=timezone.utc).timestamp())
OLD = int(datetime(2026, 6, 1, 21, 0, tzinfo=timezone.utc).timestamp())
UNTAGGED_PLAY = int(datetime(2026, 12, 10, 21, 0, tzinfo=timezone.utc).timestamp())


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _history(database: Path) -> list[tuple[object, ...]]:
    with closing(sqlite3.connect(database)) as conn:
        sessions = list(
            conn.execute(
                "SELECT id, name, start_time, end_time, notes FROM history_session ORDER BY id"
            )
        )
        entries = list(
            conn.execute(
                """
                SELECT id, session_id, asset_id, played, start_time
                FROM history_entry ORDER BY id
                """
            )
        )
        counts = list(conn.execute("SELECT id, dj_play_count FROM asset ORDER BY id"))
    return [("session", *row) for row in sessions] + [("entry", *row) for row in entries] + [
        ("count", *row) for row in counts
    ]


def _members(crate_id: int) -> list[int]:
    with closing(library.read_conn()) as conn:
        rows = conn.execute(
            """
            SELECT ca.asset_id FROM container_asset ca
            JOIN location_container lc ON lc.id = ca.location_container_id
            WHERE lc.container_id = ?
            ORDER BY ca.list_order, ca.id
            """,
            (crate_id,),
        ).fetchall()
    return [int(row[0]) for row in rows]


def _fresh_id(name: str) -> int | None:
    with closing(library.read_conn()) as conn:
        rows = conn.execute("SELECT id, name, type FROM container").fetchall()
    for row in rows:
        if library.display_name(str(row[1])) == name and int(row[2]) != 0:
            return int(row[0])
    return None


@contextmanager
def _serato_quit() -> Iterator[None]:
    with mock.patch("snapshots.serato_dj_running", return_value=False):
        yield


def _seed(database: Path) -> None:
    """Add a second session, a later play, and a crate of both fixture tracks."""
    with open_database(database) as conn:
        conn.execute(
            """
            INSERT INTO history_session (id, name, start_time, end_time, notes)
            VALUES
                (2, 'Saturday', ?, ?, ''),
                (3, 'Club Night', ?, ?, '')
            """,
            (UNTAGGED_PLAY, UNTAGGED_PLAY + 100, OLD, OLD + 100),
        )
        conn.execute(
            """
            INSERT INTO history_entry
                (id, session_id, asset_id, name, artist, played, start_time, file_name, is_missing)
            VALUES
                (2, 2, 2, 'Same', 'Artist', 1, ?, 'same-b.mp3', 0),
                (3, 3, 1, 'Same', 'Artist', 1, ?, 'same-a.mp3', 0),
                (4, 1, 1, 'Same', 'Artist', 1, ?, 'same-a.mp3', 0)
            """,
            (UNTAGGED_PLAY, OLD, RECENT),
        )
        conn.commit()


def _crate() -> int:
    with _serato_quit():
        made = library.crate_action(
            {"action": "create", "name": "Gig prep", "space": SPACE, "assets": [1, 2]}
        )
    raw = made["id"]
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise AssertionError(made)
    return raw


class VenueStoreTests(unittest.TestCase):
    """Tagging writes crateCraft's store and leaves History alone."""

    def setUp(self) -> None:
        self.library = TempLibrary()
        self.library.__enter__()
        _seed(self.library.db)
        self.addCleanup(self.library.__exit__, None, None, None)
        for path in (
            venue_repeat.store_path(),
            venue_repeat.store_path().with_suffix(".json.tmp"),
            venue_repeat._undo_path(),
            venue_repeat.bookings_path(),
        ):
            if path.is_file():
                path.unlink()

    def test_tag_is_atomic_and_history_stays(self) -> None:
        before_db = _digest(self.library.db)
        before_history = _history(self.library.db)
        body = venue_repeat.tag_session(1, "  Thekla  ")
        self.assertEqual(body["venue"], "Thekla")
        self.assertTrue(body["store_written"])
        self.assertTrue(venue_repeat.store_path().is_file())
        self.assertFalse(venue_repeat.store_path().with_suffix(".json.tmp").is_file())
        stored = json.loads(venue_repeat.store_path().read_text(encoding="utf-8"))
        library_key = str(Path(library.MASTER).resolve())
        self.assertEqual(stored["libraries"][library_key]["1"], "Thekla")
        self.assertEqual(_digest(self.library.db), before_db)
        self.assertEqual(_history(self.library.db), before_history)
        listed = venue_repeat.report(SPACE, now=NOW)
        sessions = {int(row["id"]): row for row in cast(list[dict[str, object]], listed["sessions"])}
        self.assertEqual(sessions[1]["venue"], "Thekla")
        self.assertTrue(sessions[1]["tagged"])
        self.assertIsNone(sessions[2]["venue"])
        self.assertFalse(sessions[2]["tagged"])

    def test_untagged_session_is_not_guessed_from_its_name(self) -> None:
        listed = venue_repeat.report(SPACE, now=NOW)
        sessions = {int(row["id"]): row for row in cast(list[dict[str, object]], listed["sessions"])}
        self.assertEqual(sessions[1]["name"], "Friday")
        self.assertIsNone(sessions[1]["venue"])
        self.assertFalse(sessions[1]["tagged"])
        self.assertIsNone(sessions[1]["suggested_venue"])
        crate = _crate()
        with self.assertRaises(LibraryError) as caught:
            venue_repeat.flags(SPACE, crate, "", now=NOW)
        self.assertEqual(caught.exception.message, venue_repeat.NEEDS_VENUE)

    def test_booking_suggests_a_venue_and_does_not_tag(self) -> None:
        day = datetime.fromtimestamp(100, tz=timezone.utc).date().isoformat()
        venue_repeat.bookings_path().write_text(
            json.dumps({"bookings": [{"venue": "Thekla", "date": day}]}),
            encoding="utf-8",
        )
        listed = venue_repeat.report(SPACE, now=NOW)
        sessions = {int(row["id"]): row for row in cast(list[dict[str, object]], listed["sessions"])}
        self.assertEqual(sessions[1]["suggested_venue"], "Thekla")
        self.assertFalse(sessions[1]["tagged"])
        self.assertIsNone(sessions[1]["venue"])
        self.assertEqual(listed["bookings"], [{"venue": "Thekla", "date": day}])

    def test_missing_session_is_refused(self) -> None:
        with self.assertRaises(LibraryError) as caught:
            venue_repeat.tag_session(99, "Thekla")
        self.assertEqual(caught.exception.status, 404)


class VenueFlagTests(unittest.TestCase):
    """Repeats use tagged sessions only and show the last-played date."""

    def setUp(self) -> None:
        self.library = TempLibrary()
        self.library.__enter__()
        _seed(self.library.db)
        self.addCleanup(self.library.__exit__, None, None, None)
        if venue_repeat.store_path().is_file():
            venue_repeat.store_path().unlink()

    def test_flags_repeats_with_last_played_at_venue(self) -> None:
        crate = _crate()
        venue_repeat.tag_session(1, "Thekla")
        venue_repeat.tag_session(3, "Thekla")
        before = _digest(self.library.db)
        report = venue_repeat.flags(SPACE, crate, "thekla", days=90, now=NOW)
        self.assertFalse(report["written"])
        repeats = {int(row["id"]): row for row in cast(list[dict[str, object]], report["repeats"])}
        self.assertIn(1, repeats)
        self.assertEqual(repeats[1]["last_played"], "2026-12-01")
        self.assertNotIn(2, repeats)
        fresh_ids = [int(row["id"]) for row in cast(list[dict[str, object]], report["fresh"])]
        self.assertEqual(fresh_ids, [2])
        self.assertEqual(_digest(self.library.db), before)

    def test_untagged_plays_do_not_count_as_venue_repeats(self) -> None:
        crate = _crate()
        venue_repeat.tag_session(1, "Thekla")
        report = venue_repeat.flags(SPACE, crate, "Thekla", days=90, now=NOW)
        repeats = {int(row["id"]): row for row in cast(list[dict[str, object]], report["repeats"])}
        self.assertIn(1, repeats)
        self.assertNotIn(2, repeats)
        fresh_ids = [int(row["id"]) for row in cast(list[dict[str, object]], report["fresh"])]
        self.assertIn(2, fresh_ids)

    def test_old_play_is_a_repeat_and_still_fresh_after_the_window(self) -> None:
        crate = _crate()
        venue_repeat.tag_session(3, "Thekla")
        report = venue_repeat.flags(SPACE, crate, "Thekla", days=90, now=NOW)
        repeats = {int(row["id"]): row for row in cast(list[dict[str, object]], report["repeats"])}
        self.assertEqual(repeats[1]["last_played"], "2026-06-01")
        fresh_ids = [int(row["id"]) for row in cast(list[dict[str, object]], report["fresh"])]
        self.assertIn(1, fresh_ids)
        self.assertIn(2, fresh_ids)


class FreshCrateTests(unittest.TestCase):
    """Fresh crate writes need Serato quit, a snapshot, and undo."""

    def setUp(self) -> None:
        self.library = TempLibrary()
        self.library.__enter__()
        _seed(self.library.db)
        self.addCleanup(self.library.__exit__, None, None, None)
        for path in (venue_repeat.store_path(), venue_repeat._undo_path()):
            if path.is_file():
                path.unlink()

    def test_create_without_confirm_does_not_write(self) -> None:
        crate = _crate()
        venue_repeat.tag_session(1, "Thekla")
        before = _digest(self.library.db)
        body = venue_repeat.action(
            {
                "action": "create",
                "space": SPACE,
                "crate": crate,
                "venue": "Thekla",
            },
            now=NOW,
        )
        self.assertFalse(body["written"])
        self.assertEqual(_digest(self.library.db), before)
        self.assertIsNone(_fresh_id("Fresh for Thekla"))

    def test_create_refuses_while_serato_is_open(self) -> None:
        crate = _crate()
        venue_repeat.tag_session(1, "Thekla")
        before = _digest(self.library.db)
        with mock.patch("snapshots.serato_dj_running", return_value=True):
            with self.assertRaises(library.SeratoOpen):
                venue_repeat.create(SPACE, crate, "Thekla", now=NOW)
        self.assertEqual(_digest(self.library.db), before)

    def test_create_snapshots_and_undo_restores(self) -> None:
        crate = _crate()
        venue_repeat.tag_session(1, "Thekla")
        history = _history(self.library.db)
        with _serato_quit():
            made = venue_repeat.create(SPACE, crate, "Thekla", days=90, now=NOW)
        self.assertTrue(made["written"])
        snapshot = made.get("snapshot_id")
        self.assertIsInstance(snapshot, str)
        fresh = _fresh_id("Fresh for Thekla")
        self.assertIsNotNone(fresh)
        assert fresh is not None
        self.assertEqual(_members(fresh), [2])
        self.assertEqual(_members(crate), [1, 2])
        self.assertEqual(_history(self.library.db), history)
        with _serato_quit():
            undone = venue_repeat.undo(str(snapshot))
        self.assertTrue(undone["undone"])
        self.assertIsNone(_fresh_id("Fresh for Thekla"))
        self.assertEqual(_history(self.library.db), history)
        tags = json.loads(venue_repeat.store_path().read_text(encoding="utf-8"))
        self.assertIn("1", tags["libraries"][str(Path(library.MASTER).resolve())])


class ApiTests(unittest.TestCase):
    """GET and POST /api/venue-repeat against a temporary library."""

    setUp = test_server.ApiTests.setUp
    tearDown = test_server.ApiTests.tearDown
    request = test_server.ApiTests.request

    def test_http_tag_flags_and_fresh_crate(self) -> None:
        _seed(self.library.db)
        crate = _crate()
        before = _digest(self.library.db)
        history = _history(self.library.db)
        status, tagged = self.request(
            "/api/venue-repeat",
            {"action": "tag", "session": 1, "venue": "Thekla", "space": SPACE},
        )
        self.assertEqual(status, 200)
        self.assertEqual(cast(dict[str, object], tagged)["venue"], "Thekla")
        self.assertEqual(_digest(self.library.db), before)
        self.assertEqual(_history(self.library.db), history)
        status, listed = self.request(f"/api/venue-repeat?space={quote(SPACE)}")
        self.assertEqual(status, 200)
        sessions = {
            int(row["id"]): row
            for row in cast(list[dict[str, object]], cast(dict[str, object], listed)["sessions"])
        }
        self.assertEqual(sessions[1]["venue"], "Thekla")
        self.assertIsNone(sessions[2]["venue"])
        status, flagged = self.request(
            f"/api/venue-repeat?space={quote(SPACE)}&crate={crate}&venue=Thekla&days=90"
        )
        self.assertEqual(status, 200)
        payload = cast(dict[str, object], flagged)
        self.assertFalse(payload["written"])
        repeats = cast(list[dict[str, object]], payload["repeats"])
        self.assertEqual(repeats[0]["id"], 1)
        self.assertTrue(repeats[0]["last_played"])
        status, denied = self.request(
            "/api/venue-repeat",
            {
                "action": "create",
                "space": SPACE,
                "crate": crate,
                "venue": "Thekla",
                "days": 90,
            },
        )
        self.assertEqual(status, 200)
        self.assertFalse(cast(dict[str, object], denied)["written"])
        with _serato_quit():
            status, made = self.request(
                "/api/venue-repeat",
                {
                    "action": "create",
                    "confirm": True,
                    "space": SPACE,
                    "crate": crate,
                    "venue": "Thekla",
                    "days": 90,
                },
            )
        self.assertEqual(status, 200)
        created = cast(dict[str, object], made)
        self.assertTrue(created["written"])
        snapshot = str(created["snapshot_id"])
        with _serato_quit():
            status, undone = self.request(
                "/api/venue-repeat",
                {
                    "action": "undo",
                    "confirm": True,
                    "snapshot_id": snapshot,
                    "space": SPACE,
                },
            )
        self.assertEqual(status, 200)
        self.assertTrue(cast(dict[str, object], undone)["undone"])
        self.assertEqual(_history(self.library.db), history)


class DocTests(unittest.TestCase):
    """The route is named in the architecture note and both agent copies."""

    def test_docs_name_the_route(self) -> None:
        root = Path(__file__).resolve().parents[1]
        architecture = (root / "docs" / "architecture.md").read_text(encoding="utf-8")
        agents = (root / "AGENTS.md").read_text(encoding="utf-8")
        claude = (root / "CLAUDE.md").read_text(encoding="utf-8")
        guide = (root / "docs" / "guide" / "history.md").read_text(encoding="utf-8")
        wiki = (root / "docs" / "wiki" / "Venue-Repeat-Guard.md").read_text(encoding="utf-8")
        self.assertIn("`/api/venue-repeat`", architecture)
        self.assertIn("venue_repeat.py", architecture)
        self.assertIn("### `venue_repeat.py`", architecture)
        self.assertEqual(agents, claude)
        self.assertIn("/api/venue-repeat", agents)
        self.assertIn("venue_repeat.py", agents)
        self.assertIn("Fresh for", guide)
        self.assertIn("Fresh for", wiki)


if __name__ == "__main__":
    unittest.main()
