"""Spreadsheet tag round-trip (#515).

Export is CSV or XLSX. Paths stay relative. Import writes only accepted
cells, skips a file that changed, and takes a snapshot first.
"""

from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import os
import sqlite3
import tempfile
import threading
import unittest
import urllib.request
from contextlib import closing
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import app_config
import library
import server
import sheet_tags
from tests.fixture import TempLibrary


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _set(db: Path, asset_id: int, **fields: object) -> None:
    columns = ", ".join(f"{name} = ?" for name in fields)
    with closing(sqlite3.connect(db)) as conn:
        conn.execute(
            f"UPDATE asset SET {columns} WHERE id = ?",
            (*fields.values(), asset_id),
        )
        conn.commit()


def _genre(db: Path, asset_id: int = 1) -> str | None:
    with closing(sqlite3.connect(db)) as conn:
        row = conn.execute("SELECT genre, key, comments FROM asset WHERE id = ?", (asset_id,)).fetchone()
    return None if row is None else row[0]


def _key(db: Path, asset_id: int = 1) -> str | None:
    with closing(sqlite3.connect(db)) as conn:
        row = conn.execute("SELECT key FROM asset WHERE id = ?", (asset_id,)).fetchone()
    return None if row is None else row[0]


def _rewrite(text: str, track_id: int, column: str, value: str) -> str:
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    rows = list(reader)
    for row in rows:
        if row["track_id"] == str(track_id):
            row[column] = sheet_tags.escape_cell(value)
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=list(sheet_tags.COLUMNS), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue()


class SheetTagTests(unittest.TestCase):
    """Round-trip, stale rows, and the snapshot gate."""

    def setUp(self) -> None:
        self.fixture = TempLibrary().__enter__()
        self._config = tempfile.TemporaryDirectory()
        self._env = mock.patch.dict(os.environ, {app_config.CONFIG_ENV: self._config.name})
        self._env.start()
        self._running = mock.patch("snapshots.serato_dj_running", return_value=False)
        self._running.start()
        self.audio = Path(self._config.name)

    def tearDown(self) -> None:
        self._running.stop()
        self._env.stop()
        self._config.cleanup()
        self.fixture.__exit__(None, None, None)

    def test_formula_escape_and_unescape(self) -> None:
        for raw in ("=1+1", "+1", "-1", "@cmd", "\t=1"):
            escaped = sheet_tags.escape_cell(raw)
            self.assertTrue(escaped.startswith("'"))
            self.assertEqual(sheet_tags.unescape_cell(escaped), raw)
        self.assertEqual(sheet_tags.unescape_cell("'House"), "'House")

    def test_paths_stay_relative(self) -> None:
        cases = (
            ("Music/same-a.mp3", "Music/same-a.mp3"),
            ("E:\\Music\\same-a.mp3", "Music/same-a.mp3"),
            ("/Volumes/GIG/Music/a.mp3", "Music/a.mp3"),
        )
        for stored, expect in cases:
            _set(self.fixture.db, 1, portable_id=stored)
            row = sheet_tags.export_rows()[0]
            self.assertEqual(row["path"], expect)
            self.assertFalse(row["path"].startswith("/"))
            self.assertNotIn(":\\", row["path"])
            self.assertFalse(len(row["path"]) >= 2 and row["path"][1] == ":")

    def test_mac_and_linux_prefixes_strip_when_this_computer_is_windows(self) -> None:
        with mock.patch("volumes.sys.platform", "win32"):
            self.assertEqual(sheet_tags.relative_path("/Volumes/GIG/Music/a.mp3"), "Music/a.mp3")
            self.assertEqual(sheet_tags.relative_path("/media/dj/USB/Music/a.mp3"), "Music/a.mp3")
            self.assertEqual(
                sheet_tags.relative_path("/run/media/dj/USB/Music/a.mp3"),
                "Music/a.mp3",
            )
            self.assertEqual(sheet_tags.relative_path("/mnt/USB/Music/a.mp3"), "Music/a.mp3")
            self.assertEqual(sheet_tags.relative_path("E:\\Music\\a.mp3"), "Music/a.mp3")
            self.assertEqual(sheet_tags.relative_path("\\\\nas\\music\\a.mp3"), "a.mp3")

    def test_multi_value_genre_is_one_cell_and_round_trips(self) -> None:
        text = sheet_tags.csv_text(sheet_tags.export_rows())
        body = _rewrite(text, 1, "genre", "House; Techno")
        result = sheet_tags.apply({
            "action": "apply",
            "body": body,
            "accept": [{"track_id": 1, "column": "genre"}],
            "space": library.LIBRARY_SPACE,
        })
        self.assertGreaterEqual(int(result["written"]), 1)
        self.assertIsInstance(result["snapshot_id"], str)
        self.assertNotEqual(result["snapshot_id"], "")
        self.assertEqual(_genre(self.fixture.db), "House; Techno")

    def test_camelot_alone_writes_key_and_key_wins_when_both_are_accepted(self) -> None:
        text = sheet_tags.csv_text(sheet_tags.export_rows())
        camelot_only = _rewrite(text, 1, "camelot", "8A")
        sheet_tags.apply({
            "action": "apply",
            "body": camelot_only,
            "accept": [{"track_id": 1, "column": "camelot"}],
            "space": library.LIBRARY_SPACE,
        })
        self.assertEqual(_key(self.fixture.db), "8A")
        text = sheet_tags.csv_text(sheet_tags.export_rows())
        both = _rewrite(_rewrite(text, 1, "key", "Am"), 1, "camelot", "5B")
        sheet_tags.apply({
            "action": "apply",
            "body": both,
            "accept": [
                {"track_id": 1, "column": "key"},
                {"track_id": 1, "column": "camelot"},
            ],
            "space": library.LIBRARY_SPACE,
        })
        self.assertEqual(_key(self.fixture.db), "Am")

    def test_changed_file_is_skipped_and_an_unchanged_file_is_written(self) -> None:
        changed = self.audio / "changed.mp3"
        changed.write_bytes(b"aaaa")
        steady = self.audio / "steady.mp3"
        steady.write_bytes(b"bbbb")
        _set(self.fixture.db, 1, portable_id=str(changed), genre="House")
        _set(self.fixture.db, 2, portable_id=str(steady), genre="Deep")
        text = sheet_tags.csv_text(sheet_tags.export_rows())
        os.utime(changed, (changed.stat().st_atime, changed.stat().st_mtime + 30))
        changed.write_bytes(b"aaaa-more")
        body = _rewrite(_rewrite(text, 1, "genre", "Techno"), 2, "genre", "House; Techno")
        before = _digest(self.fixture.db)
        result = sheet_tags.apply({
            "action": "apply",
            "body": body,
            "accept": [
                {"track_id": 1, "column": "genre"},
                {"track_id": 2, "column": "genre"},
            ],
            "space": library.LIBRARY_SPACE,
        })
        self.assertIn(1, result["stale"])
        self.assertEqual(_genre(self.fixture.db, 1), "House")
        self.assertEqual(_genre(self.fixture.db, 2), "House; Techno")
        self.assertNotEqual(_digest(self.fixture.db), before)

    def test_empty_accept_does_not_write_or_snapshot(self) -> None:
        text = _rewrite(sheet_tags.csv_text(sheet_tags.export_rows()), 1, "genre", "House")
        before = _digest(self.fixture.db)
        result = sheet_tags.apply({
            "action": "apply",
            "body": text,
            "accept": [],
            "space": library.LIBRARY_SPACE,
        })
        self.assertEqual(result["written"], 0)
        self.assertIsNone(result["snapshot_id"])
        self.assertEqual(_digest(self.fixture.db), before)
        self.assertIsNone(_genre(self.fixture.db))

    def test_serato_open_writes_nothing(self) -> None:
        text = _rewrite(sheet_tags.csv_text(sheet_tags.export_rows()), 1, "genre", "House")
        before = _digest(self.fixture.db)
        with mock.patch("snapshots.serato_dj_running", return_value=True):
            with self.assertRaises(library.SeratoOpen):
                sheet_tags.apply({
                    "action": "apply",
                    "body": text,
                    "accept": [{"track_id": 1, "column": "genre"}],
                    "space": library.LIBRARY_SPACE,
                })
        self.assertEqual(_digest(self.fixture.db), before)

    def test_preview_does_not_change_the_database(self) -> None:
        text = _rewrite(sheet_tags.csv_text(sheet_tags.export_rows()), 1, "comment", "=cmd")
        before = _digest(self.fixture.db)
        result = sheet_tags.preview({
            "action": "preview",
            "body": text,
            "space": library.LIBRARY_SPACE,
        })
        self.assertEqual(_digest(self.fixture.db), before)
        changes = result["changes"]
        self.assertIsInstance(changes, list)
        assert isinstance(changes, list)
        comments = [item for item in changes if isinstance(item, dict) and item["column"] == "comment"]
        self.assertEqual(comments[0]["after"], "=cmd")

    def test_absent_file_that_appears_is_stale(self) -> None:
        target = self.audio / "later.mp3"
        _set(self.fixture.db, 1, portable_id=str(target), genre="House")
        text = sheet_tags.csv_text(sheet_tags.export_rows())
        target.write_bytes(b"now-here")
        body = _rewrite(text, 1, "genre", "Techno")
        result = sheet_tags.apply({
            "action": "apply",
            "body": body,
            "accept": [{"track_id": 1, "column": "genre"}],
            "space": library.LIBRARY_SPACE,
        })
        self.assertEqual(result["written"], 0)
        self.assertIsNone(result["snapshot_id"])
        self.assertEqual(_genre(self.fixture.db), "House")

    def test_xlsx_round_trip_of_one_cell(self) -> None:
        _set(self.fixture.db, 1, genre="House; Techno", comments="=1+1")
        raw = sheet_tags.xlsx_bytes()
        result = sheet_tags.preview({
            "action": "preview",
            "xlsx_base64": base64.b64encode(raw).decode("ascii"),
            "space": library.LIBRARY_SPACE,
        })
        self.assertEqual(result["changes"], [])


class RouteTests(unittest.TestCase):
    """GET CSV stays relative. POST preview does not write the library."""

    def test_csv_download_and_preview(self) -> None:
        with TempLibrary() as temp:
            before = _digest(temp.db)
            httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            host, port = httpd.server_address[:2]
            base = f"http://{host}:{port}"
            try:
                with urllib.request.urlopen(
                    base + "/api/sheet-tags.csv?space=Serato%20Library&crate=all",
                    timeout=5,
                ) as response:
                    raw = response.read()
                    disposition = response.headers.get("Content-Disposition") or ""
                text = raw.decode("utf-8-sig")
                rows = list(csv.DictReader(io.StringIO(text)))
                edited = _rewrite(text, 1, "genre", "House")
                request = urllib.request.Request(
                    base + "/api/sheet-tags",
                    data=json.dumps({
                        "action": "preview",
                        "space": library.LIBRARY_SPACE,
                        "crate": "all",
                        "body": edited,
                    }).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                )
                with urllib.request.urlopen(request, timeout=5) as response:
                    payload = json.loads(response.read().decode("utf-8"))
            finally:
                httpd.shutdown()
                httpd.server_close()
            self.assertIn("tag-export.csv", disposition)
            self.assertTrue(text.startswith("path,track_id,"))
            self.assertTrue(rows)
            path = rows[0]["path"]
            self.assertIn("Music/", path)
            self.assertFalse(path.startswith("/"))
            self.assertNotIn(":\\", path)
            self.assertEqual(_digest(temp.db), before)
            self.assertFalse(payload["written"])
            self.assertTrue(payload["changes"])
