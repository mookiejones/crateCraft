"""DJ Wrapped year-in-review (#602).

Each test builds a temporary library. Times are Unix seconds, like
Serato's ``history_entry.start_time``. The report is read-only. A year
with no history is zeros and empty lists. Absolute Windows and macOS
paths stored on the row do not appear in the JSON.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
import unittest
import urllib.error
import urllib.request
from contextlib import closing
from datetime import datetime
from http.server import ThreadingHTTPServer
from pathlib import Path

import dj_wrapped
import library
import server
from tests.fixture import TempLibrary

YEAR = 2024
MAC_PATH = "/Users/dj/Music/secret.mp3"
WIN_PATH = "C:\\Users\\dj\\Music\\secret.mp3"
POSIX_DRIVE = "C:/Users/dj/Music/secret.mp3"
RELATIVE_AUDIO = "Music/same-a.mp3"
PATH_RE = re.compile(r"^(?:/|[A-Za-z]:[\\/]|\\\\)")


def _at(year: int, month: int, day: int, hour: int = 15) -> int:
    return int(datetime(year, month, day, hour).timestamp())


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _strings(value: object) -> list[str]:
    found: list[str] = []
    if isinstance(value, str):
        found.append(value)
    elif isinstance(value, dict):
        for item in value.values():
            found.extend(_strings(item))
    elif isinstance(value, list):
        for item in value:
            found.extend(_strings(item))
    return found


class _History:
    """Add assets, sessions, and plays to the fixture library."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn
        self.entry = 100
        self.conn.execute("DELETE FROM history_entry")
        self.conn.execute("DELETE FROM history_session")

    def asset(
        self,
        asset_id: int,
        name: str,
        artist: str,
        *,
        added: int | None,
        genre: str = "",
        year: str = "",
        bpm: float | None = None,
        key: str = "",
        length_ms: int | None = None,
        length_sec: int | None = None,
        portable_id: str = "",
        file_name: str = "",
    ) -> None:
        self.conn.execute(
            """
            INSERT INTO asset
                (id, name, artist, genre, year, bpm, key, length_ms, length_sec,
                 time_added, portable_id, file_name, location_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
            """,
            (asset_id, name, artist, genre, year, bpm, key, length_ms, length_sec, added, portable_id, file_name),
        )
        self.conn.execute("INSERT INTO space_asset (asset_id, space_id) VALUES (?, 1)", (asset_id,))

    def session(self, session_id: int, start: int, name: str = "Night") -> None:
        self.conn.execute(
            "INSERT INTO history_session (id, name, start_time, end_time) VALUES (?, ?, ?, ?)",
            (session_id, name, start, start + 4 * 3600),
        )

    def play(
        self,
        session_id: int,
        asset_id: int | None,
        when: int,
        *,
        name: str = "",
        artist: str = "",
        end: int | None = None,
        bpm: float | None = None,
        key: str = "",
        length_ms: int | None = None,
        file_name: str = "",
        notes: str = "",
        played: int = 1,
    ) -> None:
        self.entry += 1
        self.conn.execute(
            """
            INSERT INTO history_entry
                (id, session_id, asset_id, name, artist, start_time, end_time,
                 bpm, key, length_ms, played, file_name, notes)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (self.entry, session_id, asset_id, name, artist, when, end, bpm, key, length_ms, played, file_name, notes),
        )


class WrappedTests(unittest.TestCase):
    """A year with history, a year with none, and no absolute paths."""

    def setUp(self) -> None:
        self.fixture = TempLibrary().__enter__()
        with closing(sqlite3.connect(self.fixture.db)) as conn:
            history = _History(conn)
            history.asset(
                10, "Opener", "Ada",
                added=_at(YEAR, 3, 2), genre="House", year="1972", bpm=120, key="8A",
                length_ms=180_000, portable_id=MAC_PATH, file_name="opener.mp3",
            )
            history.asset(
                11, "Anthem", "Bea",
                added=_at(YEAR, 4, 4), genre="house ", year="2019", bpm=140, key="1A",
                length_sec=200, portable_id=WIN_PATH, file_name=WIN_PATH,
            )
            history.asset(
                12, "Club / Remix", "Cee",
                added=_at(YEAR, 5, 5), genre="Techno", year="", bpm=128, key="8A",
                file_name=RELATIVE_AUDIO,
            )
            history.asset(
                13, MAC_PATH, WIN_PATH,
                added=_at(YEAR, 6, 6), genre=MAC_PATH, year=POSIX_DRIVE, bpm=100, key="5A",
                portable_id=POSIX_DRIVE, file_name=MAC_PATH,
            )
            history.asset(
                14, "Shelf", "Dee",
                added=_at(YEAR, 7, 7), genre="Disco", year="1990", bpm=110, key="4A",
            )
            history.asset(
                15, "Last Year", "Ada",
                added=_at(YEAR - 1, 6, 1), genre="House", year="1980", bpm=126, key="8A",
            )
            history.session(1, _at(YEAR - 1, 11, 2), "Old gig")
            history.play(1, 15, _at(YEAR - 1, 11, 2, 16), name="Last Year", artist="Ada", bpm=126, key="8A")
            history.session(2, _at(YEAR, 6, 10), "June")
            history.play(
                2, 10, _at(YEAR, 6, 10, 16),
                name="Opener", artist="Ada", end=_at(YEAR, 6, 10, 16) + 300,
                bpm=120, key="8A", file_name=MAC_PATH, notes=MAC_PATH,
            )
            history.play(
                2, 11, _at(YEAR, 6, 10, 18),
                name="Anthem", artist="Bea", bpm=140, key="1A",
                file_name=WIN_PATH, notes=WIN_PATH,
            )
            history.play(
                2, 11, _at(YEAR, 6, 10, 19),
                name="Anthem", artist="Bea", length_ms=180_000, bpm=140, key="1A",
            )
            history.session(3, _at(YEAR, 8, 1), "August")
            history.play(
                3, 12, _at(YEAR, 8, 1, 16),
                name="Club / Remix", artist="Cee", bpm=128, key="8A",
            )
            history.play(
                3, 13, _at(YEAR, 8, 1, 17),
                name=MAC_PATH, artist=WIN_PATH, bpm=100, key="5A", file_name=WIN_PATH,
            )
            history.play(
                3, 10, _at(YEAR, 8, 1, 18),
                name="Skipped", artist="Ada", played=0, file_name=MAC_PATH,
            )
            history.session(4, _at(YEAR, 9, 1), "Empty deck")
            history.play(4, 14, _at(YEAR, 9, 1, 16), name="Shelf", artist="Dee", played=0)
            history.conn.commit()

    def tearDown(self) -> None:
        self.fixture.__exit__(None, None, None)

    def test_a_year_with_history_fills_the_fields(self) -> None:
        before = _digest(self.fixture.db)
        names = sorted(path.name for path in self.fixture.root.iterdir())
        body = dj_wrapped.report(self.fixture.db, YEAR)
        self.assertEqual(_digest(self.fixture.db), before)
        self.assertEqual(names, sorted(path.name for path in self.fixture.root.iterdir()))
        self.assertEqual(body["year"], YEAR)
        self.assertEqual(body["plays"], 5)
        self.assertEqual(body["gigs"], 2)
        self.assertEqual(body["played_seconds"], 300 + 200 + 180)
        self.assertEqual(body["played_time_known"], 3)
        self.assertEqual(
            body["played_time_fields"],
            ["asset.length_sec", "history_entry.end_time", "history_entry.length_ms"],
        )
        tracks = body["top_tracks"]
        self.assertIsInstance(tracks, list)
        assert isinstance(tracks, list)
        self.assertEqual(tracks[0]["title"], "Anthem")
        self.assertEqual(tracks[0]["plays"], 2)
        self.assertEqual([row["title"] for row in tracks], ["Anthem", "Club / Remix", "Opener"])
        artists = body["top_artists"]
        assert isinstance(artists, list)
        self.assertEqual(artists[0]["artist"], "Bea")
        self.assertEqual(artists[0]["plays"], 2)
        genres = body["top_genres"]
        assert isinstance(genres, list)
        self.assertEqual(genres[0]["genre"], "house")
        self.assertEqual(genres[0]["plays"], 3)
        self.assertEqual(body["usual_tempo"], 128)
        keys = body["usual_keys"]
        assert isinstance(keys, list)
        self.assertEqual(keys[0]["key"], "8A")
        self.assertGreaterEqual(int(str(keys[0]["plays"])), int(str(keys[1]["plays"])))
        self.assertEqual(body["first_time_plays"], 4)
        first = body["first_plays"]
        assert isinstance(first, list)
        self.assertIn("Opener", [row["title"] for row in first])
        self.assertNotIn("Last Year", [row["title"] for row in first])
        oldest = body["oldest"]
        assert isinstance(oldest, dict)
        self.assertEqual(oldest["field"], "year")
        self.assertEqual(oldest["value"], "1972")
        self.assertEqual(oldest["title"], "Opener")
        self.assertEqual((body["new_adds"], body["new_adds_played"]), (5, 4))
        self.assertNotIn("asset_id", json.dumps(body))
        self.assertNotIn("portable_id", json.dumps(body))

    def test_paths_on_windows_and_macos_rows_stay_out(self) -> None:
        body = dj_wrapped.report(self.fixture.db, YEAR)
        raw = json.dumps(body)
        self.assertNotIn(MAC_PATH, raw)
        self.assertNotIn(WIN_PATH.replace("\\", "\\\\"), raw)
        self.assertNotIn("Users/dj", raw)
        self.assertNotIn("Users\\dj", raw)
        self.assertNotIn(POSIX_DRIVE, raw)
        self.assertNotIn(RELATIVE_AUDIO, raw)
        self.assertNotIn(str(self.fixture.db), raw)
        for text in _strings(body):
            self.assertNotRegex(text, PATH_RE, text)
            self.assertNotIn("\\", text)
            self.assertFalse(text.startswith("/"), text)
        self.assertIn("Club / Remix", raw)

    def test_a_year_with_no_history_is_empty(self) -> None:
        body = dj_wrapped.report(self.fixture.db, 2031)
        self.assertEqual(body["plays"], 0)
        self.assertEqual(body["played_seconds"], 0)
        self.assertEqual(body["gigs"], 0)
        self.assertEqual(body["top_tracks"], [])
        self.assertEqual(body["top_artists"], [])
        self.assertEqual(body["top_genres"], [])
        self.assertIsNone(body["usual_tempo"])
        self.assertEqual(body["usual_keys"], [])
        self.assertEqual(body["first_time_plays"], 0)
        self.assertEqual(body["first_plays"], [])
        self.assertIsNone(body["oldest"])
        self.assertEqual(body["new_adds"], 0)
        self.assertEqual(body["new_adds_played"], 0)

    def test_oldest_uses_time_added_when_no_year_is_stored(self) -> None:
        with closing(sqlite3.connect(self.fixture.db)) as conn:
            conn.execute("UPDATE asset SET year = ''")
            conn.commit()
        body = dj_wrapped.report(self.fixture.db, YEAR)
        oldest = body["oldest"]
        assert isinstance(oldest, dict)
        self.assertEqual(oldest["field"], "time_added")
        self.assertEqual(oldest["value"], datetime.fromtimestamp(_at(YEAR, 3, 2)).date().isoformat())
        self.assertEqual(oldest["title"], "Opener")

    def test_missing_history_tables_are_empty(self) -> None:
        with closing(sqlite3.connect(self.fixture.db)) as conn:
            conn.execute("DROP TABLE history_entry")
            conn.execute("DROP TABLE history_session")
            conn.commit()
        body = dj_wrapped.report(self.fixture.db, YEAR)
        self.assertEqual(body["plays"], 0)
        self.assertEqual(body["top_tracks"], [])
        self.assertEqual(body["new_adds"], 5)

    def test_a_bad_year_is_400(self) -> None:
        for raw in ("nope", "1969", "2101", "20245", "-1"):
            with self.subTest(raw=raw), self.assertRaises(library.LibraryError) as caught:
                dj_wrapped.parse_year(raw)
            self.assertEqual(caught.exception.status, 400)
        self.assertEqual(dj_wrapped.parse_year(""), datetime.now().astimezone().year)
        self.assertEqual(dj_wrapped.parse_year(None, now=datetime(YEAR, 6, 1)), YEAR)


class ApiTests(unittest.TestCase):
    """``GET /api/wrapped``."""

    def _get(self, query: str) -> tuple[int, dict[str, object], str]:
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        host, port = httpd.server_address[:2]
        try:
            try:
                with urllib.request.urlopen(f"http://{host!s}:{port}/api/wrapped{query}") as response:
                    raw = response.read().decode("utf-8")
                    return response.status, json.loads(raw), raw
            except urllib.error.HTTPError as error:
                with error:
                    raw = error.read().decode("utf-8")
                    return error.code, json.loads(raw), raw
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=3)

    def test_an_empty_year_is_still_200(self) -> None:
        with TempLibrary() as fixture:
            before = _digest(fixture.db)
            status, body, raw = self._get("?year=2031")
            self.assertEqual(status, 200)
            self.assertEqual(body["plays"], 0)
            self.assertEqual(body["top_tracks"], [])
            self.assertEqual(body["gigs"], 0)
            self.assertNotIn(str(fixture.db), raw)
            self.assertNotRegex(raw, r"[A-Za-z]:\\\\")
            status, body, _raw = self._get("")
            self.assertEqual(status, 200)
            self.assertEqual(body["year"], datetime.now().astimezone().year)
            for bad in ("?year=nope", "?year=1969"):
                with self.subTest(bad=bad):
                    status, body, _raw = self._get(bad)
                    self.assertEqual((status, body.get("code")), (400, "invalid_request"))
            self.assertEqual(_digest(fixture.db), before)
