"""What djay will see (#559). Read-only, synthetic databases only.

Each database here is built in a temporary directory. None is a real
library. The rules under test come from djay Pro 6.0.1's own SQL, recorded
in docs/djay-probe.md.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from contextlib import closing
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import djay_view
import library
import server
import tags
from tests.fixture import TempLibrary

SMART_ID = "b17ec99c0028463db0f47e38a3898aa1"


def _build(path: Path, *, container_column: bool, library_space: bool = True) -> None:
    """Write a small Serato-shaped database.

    Args:
        path: Database file.
        container_column: Give ``container_asset`` a ``container_id`` column,
            as djay's query expects. False is the Serato 5.1 layout.
        library_space: Create the ``Serato Library`` space.
    """
    extra = ", container_id INTEGER" if container_column else ""
    with closing(sqlite3.connect(path)) as conn:
        conn.executescript(
            f"""
            CREATE TABLE space (id INTEGER PRIMARY KEY, name TEXT);
            CREATE TABLE asset (
                id INTEGER PRIMARY KEY, name TEXT, artist TEXT, file_name TEXT,
                portable_id TEXT, location_id INTEGER, rating INTEGER, dj_play_count INTEGER
            );
            CREATE TABLE space_asset (id INTEGER PRIMARY KEY, asset_id INTEGER, space_id INTEGER);
            CREATE TABLE container (
                id INTEGER PRIMARY KEY, parent_id INTEGER, name TEXT, type INTEGER,
                list_order INTEGER, space_id INTEGER
            );
            CREATE TABLE location_container (
                id INTEGER PRIMARY KEY, container_id INTEGER, location_id INTEGER
            );
            CREATE TABLE container_asset (
                id INTEGER PRIMARY KEY, asset_id INTEGER, location_container_id INTEGER,
                space_asset_id INTEGER, list_order INTEGER{extra}
            );
            """
        )
        if library_space:
            conn.execute("INSERT INTO space (id, name) VALUES (8, 'Serato Library')")
        conn.execute("INSERT INTO space (id, name) VALUES (9, 'Serato Video')")
        conn.commit()


class Lib:
    """Insert rows into a test database."""

    def __init__(self, path: Path, container_column: bool) -> None:
        self.path = path
        self.container_column = container_column
        self._next = 100

    def _id(self) -> int:
        self._next += 1
        return self._next

    def crate(self, crate_id: int, name: str, *, space: int = 8, kind: int = 1, parent: int | None = None) -> int:
        with closing(sqlite3.connect(self.path)) as conn:
            conn.execute(
                "INSERT INTO container (id, parent_id, name, type, list_order, space_id) VALUES (?, ?, ?, ?, ?, ?)",
                (crate_id, parent, name, kind, crate_id, space),
            )
            conn.execute(
                "INSERT INTO location_container (id, container_id, location_id) VALUES (?, ?, 1)",
                (crate_id + 1000, crate_id),
            )
            conn.commit()
        return crate_id

    def track(self, asset_id: int, name: str, portable_id: str | None, *, space: int = 8, crates: tuple[int, ...] = ()) -> int:
        with closing(sqlite3.connect(self.path)) as conn:
            conn.execute(
                "INSERT INTO asset (id, name, artist, file_name, portable_id, location_id, rating, dj_play_count) "
                "VALUES (?, ?, 'DJ', ?, ?, 1, 3, 4)",
                (asset_id, name, f"{name}.mp3", portable_id),
            )
            link = self._id()
            conn.execute("INSERT INTO space_asset (id, asset_id, space_id) VALUES (?, ?, ?)", (link, asset_id, space))
            for crate_id in crates:
                if self.container_column:
                    conn.execute(
                        "INSERT INTO container_asset (id, asset_id, location_container_id, space_asset_id, container_id) "
                        "VALUES (?, ?, ?, ?, ?)",
                        (self._id(), asset_id, crate_id + 1000, link, crate_id),
                    )
                else:
                    conn.execute(
                        "INSERT INTO container_asset (id, asset_id, location_container_id, space_asset_id) "
                        "VALUES (?, ?, ?, ?)",
                        (self._id(), asset_id, crate_id + 1000, link),
                    )
            conn.commit()
        return asset_id


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class ShownNameTests(unittest.TestCase):
    def test_cut_at_private_character(self) -> None:
        self.assertEqual(djay_view.shown_name(f"Smart{djay_view.NAME_CUT}{SMART_ID}"), "Smart")

    def test_plain_name_is_kept(self) -> None:
        self.assertEqual(djay_view.shown_name("Warmup"), "Warmup")

    def test_non_text_is_blank(self) -> None:
        self.assertEqual(djay_view.shown_name(None), "")


class _Base(unittest.TestCase):
    container_column = True

    def setUp(self) -> None:
        self._dir = tempfile.TemporaryDirectory()
        self.root = Path(self._dir.name)
        self.db = self.root / "master.sqlite"
        _build(self.db, container_column=self.container_column)
        self.lib = Lib(self.db, self.container_column)

    def tearDown(self) -> None:
        self._dir.cleanup()


class LibraryReportTests(_Base):
    """Crates and tracks djay leaves out. Serato 4 layout."""

    def test_missing_crate_and_hidden_tracks(self) -> None:
        warm = self.lib.crate(10, "Warmup")
        ghosts = self.lib.crate(11, "Ghosts")
        self.lib.crate(12, "Video set", space=9)
        self.lib.track(1, "Seen", "/music/seen.mp3", crates=(warm,))
        self.lib.track(2, "Blank", "", crates=(ghosts,))
        self.lib.track(3, "Null", None, crates=(ghosts,))
        self.lib.track(4, "Clip", "/video/clip.mp4", space=9, crates=(12,))
        result = djay_view.report(self.db)
        self.assertTrue(result["found"])
        expected = "matches" if self.container_column else "column_missing"
        self.assertEqual(result["membership_query"], expected)
        self.assertEqual(result["crate_count"], 2)
        self.assertEqual(result["track_count"], 1)
        crates = {(row["id"], row["reason"]) for row in result["crates"]}  # type: ignore[union-attr]
        self.assertEqual(crates, {(11, "all_tracks_hidden"), (12, "video_space")})
        video = next(row for row in result["crates"] if row["id"] == 12)  # type: ignore[union-attr]
        self.assertEqual(video["space"], "Serato Video")
        self.assertEqual(video["tracks"], 1)
        hidden = [(row["id"], row["reason"]) for row in result["tracks"]]  # type: ignore[union-attr]
        self.assertEqual(hidden, [(2, "no_portable_id"), (3, "no_portable_id")])
        self.assertEqual(result["hidden_tracks"], 2)
        self.assertIsNone(result["cues"])

    def test_crate_with_one_visible_track_is_not_listed(self) -> None:
        mixed = self.lib.crate(10, "Mixed")
        self.lib.track(1, "Seen", "/music/seen.mp3", crates=(mixed,))
        self.lib.track(2, "Blank", "", crates=(mixed,))
        result = djay_view.report(self.db)
        self.assertEqual(result["crates"], [])
        self.assertEqual(result["hidden_tracks"], 1)

    def test_empty_crate_is_not_called_hidden(self) -> None:
        self.lib.crate(10, "Empty")
        result = djay_view.report(self.db)
        self.assertEqual(result["crates"], [])
        self.assertEqual(result["crate_count"], 1)

    def test_smart_crate_name_drops_stored_id(self) -> None:
        smart = self.lib.crate(13, f"Smart{djay_view.NAME_CUT}{SMART_ID}", kind=2)
        self.lib.track(2, "Blank", "", crates=(smart,))
        result = djay_view.report(self.db)
        row = result["crates"][0]  # type: ignore[index]
        self.assertEqual((row["name"], row["reason"]), ("Smart", "all_tracks_hidden"))

    def test_root_and_other_types_are_not_counted(self) -> None:
        self.lib.crate(1, "Library", kind=0)
        self.lib.crate(2, "Folder", kind=3)
        self.lib.crate(10, "Crate")
        self.assertEqual(djay_view.report(self.db)["crate_count"], 1)

    def test_fields_djay_reads(self) -> None:
        result = djay_view.report(self.db)
        self.assertIn("rating", result["reads"])  # type: ignore[operator]
        self.assertIn("play_count", result["reads"])  # type: ignore[operator]
        self.assertIn("bpm", result["not_read"])  # type: ignore[operator]
        self.assertIn("beatgrid", result["not_read"])  # type: ignore[operator]
        self.assertEqual(result["djay_version"], "6.0.1")

    def test_database_is_not_written(self) -> None:
        crate = self.lib.crate(10, "Warmup")
        self.lib.track(1, "Seen", str(self.root / "seen.mp3"), crates=(crate,))
        (self.root / "seen.mp3").write_bytes(b"ID3")
        before = _digest(self.db)
        djay_view.report(self.db, crate)
        self.assertEqual(_digest(self.db), before)
        self.assertFalse((self.root / "master.sqlite-wal").exists())
        self.assertFalse((self.root / "master.sqlite-shm").exists())


class Serato51LayoutTests(LibraryReportTests):
    """Same rules on the Serato 5.1 layout: no ``container_asset.container_id``."""

    container_column = False

    def test_membership_query_is_flagged(self) -> None:
        self.assertEqual(djay_view.report(self.db)["membership_query"], "column_missing")


class NoSpaceTests(unittest.TestCase):
    def test_no_library_space_lists_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / "master.sqlite"
            _build(db, container_column=True, library_space=False)
            result = djay_view.report(db)
        self.assertFalse(result["found"])
        self.assertEqual(result["crates"], [])
        self.assertIsNone(result["cues"])

    def test_missing_database_is_404(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(library.LibraryError) as caught:
                djay_view.report(Path(folder) / "master.sqlite")
        self.assertEqual(caught.exception.status, 404)


class CueTests(_Base):
    """The cue pass for one crate. Tags are faked; files and paths are real."""

    def _file(self, name: str) -> str:
        path = self.root / name
        path.write_bytes(b"audio")
        return str(path)

    def _cues(self, counts: dict[str, int]):
        def read(path: str | None) -> dict[str, object]:
            name = Path(str(path)).name
            return {"cues": [{"index": n} for n in range(counts.get(name, 0))], "found": True}

        return mock.patch.object(tags, "read_serato_tags", side_effect=read)

    def test_missing_cues_are_listed(self) -> None:
        crate = self.lib.crate(10, "Set")
        self.lib.track(1, "Mp3", self._file("a.mp3"), crates=(crate,))
        self.lib.track(2, "Aiff", self._file("b.aiff"), crates=(crate,))
        self.lib.track(3, "Wav", self._file("c.WAV"), crates=(crate,))
        self.lib.track(4, "Plain", self._file("d.aif"), crates=(crate,))
        self.lib.track(5, "Hidden", "", crates=(crate,))
        self.lib.track(6, "Gone", str(self.root / "gone.mp3"), crates=(crate,))
        with self._cues({"a.mp3": 3, "b.aiff": 2, "c.WAV": 1, "d.aif": 0}):
            result = djay_view.report(self.db, crate)
        cues = result["cues"]
        assert isinstance(cues, dict)
        rows = [(row["id"], row["reason"], row["cues"]) for row in cues["tracks"]]
        self.assertEqual(rows, [
            (2, "format_unconfirmed", 2),
            (5, "track_hidden", None),
            (3, "format_unconfirmed", 1),
        ])
        self.assertEqual(cues["checked"], 4)
        self.assertEqual(cues["unread"], 1)

    def test_subcrate_tracks_are_included_once(self) -> None:
        parent = self.lib.crate(10, "Parent")
        child = self.lib.crate(11, "Child", parent=parent)
        self.lib.track(1, "Aiff", self._file("b.aiff"), crates=(parent, child))
        with self._cues({"b.aiff": 2}):
            cues = djay_view.report(self.db, parent)["cues"]
        assert isinstance(cues, dict)
        self.assertEqual([row["id"] for row in cues["tracks"]], [1])

    def test_offline_drive_is_unread_not_missing(self) -> None:
        crate = self.lib.crate(10, "Set")
        self.lib.track(1, "Away", "/Volumes/GIG/away.aiff", crates=(crate,))
        with mock.patch.object(djay_view.volumes, "absent_volume", return_value="GIG"):
            cues = djay_view.report(self.db, crate)["cues"]
        assert isinstance(cues, dict)
        self.assertEqual((cues["checked"], cues["unread"], cues["tracks"]), (0, 1, []))

    def test_windows_style_path_that_is_not_here_is_unread(self) -> None:
        crate = self.lib.crate(10, "Set")
        self.lib.track(1, "Win", "D:\\Music\\win.aiff", crates=(crate,))
        with mock.patch.object(djay_view.volumes, "absent_volume", return_value=None):
            cues = djay_view.report(self.db, crate)["cues"]
        assert isinstance(cues, dict)
        self.assertEqual((cues["checked"], cues["unread"]), (0, 1))

    def test_unreadable_tags_are_unread(self) -> None:
        crate = self.lib.crate(10, "Set")
        self.lib.track(1, "Bad", self._file("bad.aiff"), crates=(crate,))
        with mock.patch.object(tags, "read_serato_tags", side_effect=OSError("denied")):
            cues = djay_view.report(self.db, crate)["cues"]
        assert isinstance(cues, dict)
        self.assertEqual((cues["checked"], cues["unread"], cues["tracks"]), (0, 1, []))

    def test_audio_is_not_written(self) -> None:
        crate = self.lib.crate(10, "Set")
        path = self._file("b.aiff")
        self.lib.track(1, "Aiff", path, crates=(crate,))
        before = _digest(Path(path))
        with self._cues({"b.aiff": 2}):
            djay_view.report(self.db, crate)
        self.assertEqual(_digest(Path(path)), before)

    def test_crate_in_another_space_is_refused(self) -> None:
        video = self.lib.crate(12, "Video", space=9)
        with self.assertRaises(library.LibraryError) as caught:
            djay_view.report(self.db, video)
        self.assertEqual(caught.exception.status, 404)


class Serato51CueTests(CueTests):
    container_column = False


class CommandLineTests(_Base):
    def test_prints_json(self) -> None:
        self.lib.crate(10, "Warmup")
        out = mock.MagicMock()
        written: list[str] = []
        out.write.side_effect = written.append
        with mock.patch("sys.stdout", out):
            code = djay_view.main(["--database", str(self.db)])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads("".join(written))["crate_count"], 1)

    def test_missing_database_returns_one(self) -> None:
        with mock.patch("sys.stderr"):
            self.assertEqual(djay_view.main(["--database", str(self.root / "none.sqlite")]), 1)


class RouteTests(unittest.TestCase):
    """GET /api/djay-view against the suite fixture."""

    def setUp(self) -> None:
        self.library = TempLibrary().__enter__()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.library.__exit__(None, None, None)

    def _get(self, path: str) -> tuple[int, dict[str, object]]:
        url = f"http://127.0.0.1:{self.httpd.server_port}{path}"
        try:
            with urllib.request.urlopen(url, timeout=10) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as exc:
            body = json.loads(exc.read())
            exc.close()
            return exc.code, body

    def test_whole_library(self) -> None:
        before = _digest(Path(library.MASTER))
        status, body = self._get("/api/djay-view")
        self.assertEqual(status, 200)
        self.assertTrue(body["found"])
        self.assertEqual(body["track_count"], 2)
        self.assertIsNone(body["cues"])
        self.assertEqual(_digest(Path(library.MASTER)), before)

    def test_bad_crate_is_400(self) -> None:
        status, _ = self._get("/api/djay-view?crate=abc")
        self.assertEqual(status, 400)

    def test_unknown_crate_is_404(self) -> None:
        status, _ = self._get("/api/djay-view?crate=999")
        self.assertEqual(status, 404)


if __name__ == "__main__":
    unittest.main()
