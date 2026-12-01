"""Quit-first notice for a backup, export, or readiness read (issue #503).

Serato writes new crates and deletions into ``_Serato_`` when it quits.
These tests use synthetic crate files. They do not open a live library
and they do not write inside a fixture ``_Serato_`` folder.
"""

from __future__ import annotations

import json
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from io import StringIO
from pathlib import Path
from unittest import mock

import library
import server
import session_flush
from library import SeratoOpen
from snapshots import DriveSpec, SnapshotStore
from tests.fixture import TempLibrary

FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures"


def _names(root: Path) -> list[str]:
    return session_flush.crate_names(root)


class CrateReadTests(unittest.TestCase):
    """The read lists crate files on disk and does not invent any."""

    def test_serato_4_and_serato_5_fixtures_keep_their_crate_names(self) -> None:
        """Serato 4 and Serato 5 fixture trees name the crates on disk.

        Returns:
            None. The test fails if a generation drops House or Empty, or
            if the non-Latin child crate is flattened to the parent.
        """
        four = FIXTURES / "serato4" / "_Serato_"
        five = FIXTURES / "serato5" / "_Serato_"
        before = sorted(path.relative_to(four).as_posix() for path in four.rglob("*"))
        self.assertEqual(_names(four), ["Empty", "House", "House / Café"])
        self.assertEqual(_names(five), ["Empty", "House", "House / 深夜"])
        after = sorted(path.relative_to(four).as_posix() for path in four.rglob("*"))
        self.assertEqual(after, before)

    def test_export_backups_and_lexicon_are_not_crates(self) -> None:
        """A backup folder and Lexicon are not today's crates.

        Returns:
            None. The test fails if Skip is listed, or if the sibling
            Export Backups-extra crate is skipped with them.
        """
        root = FIXTURES / "drive_check" / "GIGDRIVE" / "_Serato_"
        names = _names(root)
        self.assertIn("House", names)
        self.assertIn("House / Peak", names)
        self.assertIn("Warmup", names)
        self.assertIn("Keep", names)
        self.assertNotIn("Skip", names)

    def test_a_missing_or_empty_folder_has_no_crates(self) -> None:
        """An unplugged drive and an empty library list no crates.

        A Windows-shaped path and a macOS volume path that are not mounted
        are the same answer. Nothing is created.

        Returns:
            None. The test fails if a missing folder raises or invents a name.
        """
        self.assertEqual(_names(Path("/Volumes/UNPLUGGED/_Serato_")), [])
        self.assertEqual(_names(Path("C:/Users/DJ/Music/_Serato_")), [])
        with TempLibrary() as temp:
            empty = temp.root / "Music" / "_Serato_"
            empty.mkdir(parents=True)
            (empty / "database V2").write_bytes(b"not-a-crate")
            (empty / "Subcrates").mkdir()
            (empty / "Subcrates" / "notes.txt").write_text("Tonight", encoding="utf-8")
            self.assertEqual(session_flush.read_now([empty], running=False)["crates"], [])

    def test_a_symlink_crate_is_not_listed(self) -> None:
        """A shortcut to a crate file is not a second crate.

        Returns:
            None. The test fails if Ghost is listed beside House.
        """
        with TempLibrary() as temp:
            sub = temp.root / "_Serato_" / "Subcrates"
            sub.mkdir(parents=True)
            house = sub / "House.crate"
            house.write_bytes(b"crate")
            ghost = sub / "Ghost.crate"
            ghost.symlink_to(house)
            self.assertEqual(_names(temp.root / "_Serato_"), ["House"])

    def test_quit_includes_the_new_crate_and_drops_the_deleted_one(self) -> None:
        """The next read after quit sees the flush, and nothing invented.

        While Serato is open the notice is set and Tonight is absent,
        because that file is not on disk yet. After the files change and
        Serato is quit, Tonight is listed and Old is not.

        Returns:
            None. The test fails if the open read invents Tonight, or if
            the quit read still lists Old.
        """
        with TempLibrary() as temp:
            sub = temp.root / "_Serato_" / "Subcrates"
            sub.mkdir(parents=True)
            (sub / "Old.crate").write_bytes(b"old")
            (sub / "House%%Café.crate").write_bytes(b"cafe")
            open_read = session_flush.read_now([temp.root / "_Serato_"], running=True)
            self.assertEqual(open_read["crates_pending_flush"], True)
            self.assertEqual(open_read["message"], session_flush.QUIT_FIRST)
            self.assertEqual(open_read["may_miss"], session_flush.MAY_MISS)
            self.assertEqual(open_read["crates"], ["House / Café", "Old"])
            self.assertNotIn("Tonight", open_read["crates"])
            (sub / "Tonight.crate").write_bytes(b"new")
            (sub / "Old.crate").unlink()
            quit_read = session_flush.read_now([temp.root / "_Serato_"], running=False)
            self.assertEqual(quit_read["crates_pending_flush"], False)
            self.assertNotIn("message", quit_read)
            self.assertEqual(quit_read["crates"], ["House / Café", "Tonight"])

    def test_warn_prints_only_while_serato_is_open(self) -> None:
        """The CLI lines go to stderr and do not create a file.

        Returns:
            None. The test fails if a quit prints the prompt, or if the
            open warning writes into the folder it just read.
        """
        with TempLibrary() as temp:
            root = temp.root / "_Serato_"
            root.mkdir()
            quiet = StringIO()
            with mock.patch("snapshots.serato_dj_running", return_value=False):
                session_flush.warn(quiet)
            self.assertEqual(quiet.getvalue(), "")
            noisy = StringIO()
            with mock.patch("snapshots.serato_dj_running", return_value=True):
                session_flush.warn(noisy)
            self.assertIn(session_flush.QUIT_FIRST, noisy.getvalue())
            self.assertIn(session_flush.MAY_MISS, noisy.getvalue())
            self.assertEqual(list(root.iterdir()), [])

    def test_backup_after_quit_has_the_flushed_crate(self) -> None:
        """A snapshot taken after the files change stores the new crate only.

        Returns:
            None. The test fails if the second backup still has Old or
            never stored Tonight.
        """
        with TempLibrary() as temp:
            serato = temp.root / "music" / "_Serato_"
            sub = serato / "Subcrates"
            sub.mkdir(parents=True)
            source = FIXTURES / "serato4" / "_Serato_" / "Subcrates" / "Empty.crate"
            (sub / "Old.crate").write_bytes(source.read_bytes())
            store = SnapshotStore(temp.db, [DriveSpec(
                drive_id="tour",
                label="Tour",
                serato_root=serato,
                music_root=serato.parent,
                role="external",
                present=True,
            )])
            store.serato_running = lambda: False
            store.process_names = lambda: []
            first = store.take("manual", "While the session is still open.")
            paths = _crate_paths(store, first["id"])
            self.assertIn("Subcrates/Old.crate", paths)
            self.assertNotIn("Subcrates/Tonight.crate", paths)
            (sub / "Tonight.crate").write_bytes(source.read_bytes())
            (sub / "Old.crate").unlink()
            second = store.take("manual", "After Serato quit.")
            paths = _crate_paths(store, second["id"])
            self.assertIn("Subcrates/Tonight.crate", paths)
            self.assertNotIn("Subcrates/Old.crate", paths)

    def test_a_crate_write_stays_blocked_while_serato_is_running(self) -> None:
        """Creating a crate while Serato is open does not change the database.

        Returns:
            None. The test fails if the write is allowed or the file changes.
        """
        with TempLibrary() as temp:
            before = temp.db.read_bytes()
            with mock.patch("snapshots.serato_dj_running", return_value=True), self.assertRaises(SeratoOpen):
                library.crate_action({
                    "action": "create",
                    "name": "Tonight",
                    "space": library.LIBRARY_SPACE,
                })
            self.assertEqual(temp.db.read_bytes(), before)


def _crate_paths(store: SnapshotStore, snapshot_id: str) -> list[str]:
    loaded = store.load(snapshot_id)
    return [str(item["path"]) for item in loaded["crates"]]


class RouteTests(unittest.TestCase):
    """The backup, export, and readiness routes attach the same notice."""

    def setUp(self) -> None:
        self.library = TempLibrary()
        self.library.__enter__()
        self.serato = self.library.root / "_Serato_" / "Subcrates"
        self.serato.mkdir(parents=True)
        (self.serato / "House.crate").write_bytes(b"house")
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        host, port = self.httpd.server_address
        self.base = f"http://{host}:{port}"
        self.running = mock.patch("snapshots.serato_dj_running", return_value=True)
        self.roots = mock.patch(
            "session_flush.serato_roots",
            return_value=[self.library.root / "_Serato_"],
        )
        self.running.start()
        self.roots.start()

    def tearDown(self) -> None:
        self.roots.stop()
        self.running.stop()
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=3)
        self.library.__exit__(None, None, None)

    def _open(self, path: str, payload: dict | None = None) -> tuple[int, dict[str, str], bytes]:
        data = None
        headers = {}
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(self.base + path, data=data, headers=headers)
        try:
            with urllib.request.urlopen(request) as response:
                return response.status, dict(response.headers), response.read()
        except urllib.error.HTTPError as exc:
            body = exc.read()
            status = exc.code
            header_map = dict(exc.headers)
            exc.close()
            return status, header_map, body

    def test_readiness_export_and_backup_name_the_open_session(self) -> None:
        """Each read reports the quit-first notice and the crates on disk.

        Returns:
            None. The test fails if a route omits the notice, invents a
            crate, or leaves off the pending header on a file download.
        """
        status, _headers, raw = self._open("/api/gig-check?space=Serato%20Library&crate=all")
        self.assertEqual(status, 200)
        gig = json.loads(raw.decode("utf-8"))
        self.assertEqual(gig["session_flush"]["crates_pending_flush"], True)
        self.assertEqual(gig["session_flush"]["message"], session_flush.QUIT_FIRST)
        self.assertEqual(gig["session_flush"]["crates"], ["House"])

        status, headers, _body = self._open("/api/export.m3u?space=Serato%20Library&crate=all")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get(session_flush.PENDING_HEADER), "1")

        status, _headers, raw = self._open(
            "/api/export.rekordbox.xml?space=Serato%20Library&crate=all&report=1"
        )
        self.assertEqual(status, 200)
        report = json.loads(raw.decode("utf-8"))
        self.assertEqual(report["session_flush"]["crates"], ["House"])
        self.assertTrue(str(report["xml"]).startswith("<?xml"))

        status, _headers, raw = self._open("/api/snapshots", {"action": "create"})
        self.assertEqual(status, 200)
        saved = json.loads(raw.decode("utf-8"))
        self.assertEqual(saved["session_flush"]["may_miss"], session_flush.MAY_MISS)
        self.assertEqual(saved["session_flush"]["crates"], ["House"])

    def test_a_crate_post_does_not_write_the_library(self) -> None:
        """A crate create while Serato is open is queued and does not write.

        The page queues that edit. The library file stays byte for byte.

        Returns:
            None. The test fails if the route writes the database.
        """
        before = self.library.db.read_bytes()
        status, _headers, raw = self._open("/api/crate", {
            "action": "create",
            "name": "Tonight",
            "space": library.LIBRARY_SPACE,
        })
        body = json.loads(raw.decode("utf-8"))
        self.assertEqual(status, 200)
        self.assertIs(body.get("queued"), True)
        self.assertEqual(self.library.db.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
