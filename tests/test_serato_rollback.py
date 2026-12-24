"""Roll back Serato safely: closed-Serato gate, Flexible-only warning, snapshot.

The cases build a temporary library. They do not open a live Serato
database, uninstall Serato, or download an installer.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import library
import serato_rollback
import server
import snapshots
from snapshots import DriveSpec, SnapshotStore
from tests.fixture import TempLibrary, open_database
from tests.test_tags import _beatgrid_payload, _geob_frame, _id3_pack


def _add_track(
    conn: sqlite3.Connection,
    asset_id: int,
    *,
    name: str,
    path: Path,
    missing: int = 0,
) -> None:
    """Insert one Serato Library track that points at ``path``."""
    conn.execute(
        """
        INSERT INTO asset
            (id, name, artist, bpm, key, genre, is_missing, length_ms,
             file_name, portable_id)
        VALUES (?, ?, 'DJ', 128, '8A', 'House', ?, 180000, ?, ?)
        """,
        (asset_id, name, missing, path.name, str(path)),
    )
    conn.execute(
        "INSERT INTO space_asset (asset_id, space_id) VALUES (?, 1)",
        (asset_id,),
    )


def _quiet(store: SnapshotStore) -> SnapshotStore:
    """Stop the store from treating this process as Serato DJ."""
    store.serato_running = lambda: False
    return store


class RollbackPreviewTests(unittest.TestCase):
    """Read-only warning, closed-Serato gate, and a complete snapshot."""

    def test_preview_lists_a_file_with_no_classic_grid_and_does_not_write(self) -> None:
        """A present file with no BeatGrid is a Flexible-only candidate.

        A file with a classic BeatGrid stays off the list. The library
        bytes stay the same.
        """
        with TempLibrary() as temp:
            music = temp.root / "music"
            music.mkdir()
            classic = music / "classic.mp3"
            classic.write_bytes(
                _id3_pack([_geob_frame("Serato BeatGrid", _beatgrid_payload())])
            )
            bare = music / "bare.mp3"
            bare.write_bytes(_id3_pack([]))
            unread = music / "unread.mp3"
            unread.write_bytes(_id3_pack([_geob_frame("Serato BeatGrid", b"\x01\x00")]))
            gone = temp.root / "missing" / "gone.mp3"
            with open_database(temp.db) as conn:
                _add_track(conn, 40, name="Classic", path=classic)
                _add_track(conn, 41, name="Bare", path=bare)
                _add_track(conn, 42, name="Unread", path=unread)
                _add_track(conn, 43, name="Gone", path=gone, missing=1)
            before = temp.db.read_bytes()
            report = serato_rollback.preview(
                library.LIBRARY_SPACE,
                serato_running=lambda: False,
            )
            after = temp.db.read_bytes()
        ids = [int(row["id"]) for row in report["flexible_only"]]
        self.assertEqual(ids, [41])
        self.assertEqual(report["flexible_only_count"], 1)
        self.assertGreaterEqual(int(report["skipped_count"]), 1)
        self.assertFalse(report["flexible_only_safe"])
        self.assertFalse(report["downgrade_safe"])
        self.assertFalse(report["lucid_parsed"])
        self.assertFalse(report["uninstalls"])
        self.assertFalse(report["written"])
        self.assertTrue(report["preview"])
        self.assertIn("Flexible Beatgrid", str(report["promise"]))
        self.assertIn("no Beatgrid will show", str(report["promise"]))
        self.assertEqual(report["archive_url"], serato_rollback.ARCHIVE_URL)
        self.assertEqual(before, after)
        self.assertNotIn(40, ids)
        self.assertNotIn(42, ids)
        self.assertNotIn(43, ids)

    def test_classic_grid_library_does_not_list_flexible_only_tracks(self) -> None:
        """A library whose present files all have a classic grid stays empty."""
        with TempLibrary() as temp:
            music = temp.root / "music"
            music.mkdir()
            classic = music / "classic.mp3"
            classic.write_bytes(
                _id3_pack([_geob_frame("Serato BeatGrid", _beatgrid_payload())])
            )
            with open_database(temp.db) as conn:
                _add_track(conn, 40, name="Classic", path=classic)
            report = serato_rollback.preview(
                library.LIBRARY_SPACE,
                serato_running=lambda: False,
            )
        self.assertEqual(report["flexible_only"], [])
        self.assertEqual(report["flexible_only_count"], 0)
        self.assertFalse(report["flexible_only_safe"])

    def test_preview_still_runs_while_serato_is_open(self) -> None:
        """Detection stays read-only while Serato holds the library."""
        with TempLibrary() as temp:
            before = temp.db.read_bytes()
            report = serato_rollback.preview(
                library.LIBRARY_SPACE,
                serato_running=lambda: True,
            )
            after = temp.db.read_bytes()
        self.assertTrue(report["serato_running"])
        self.assertFalse(report["snapshot_allowed"])
        self.assertFalse(report["written"])
        self.assertEqual(before, after)

    def test_snapshot_refuses_while_serato_is_running(self) -> None:
        """A confirmed snapshot writes nothing while Serato is open."""
        with TempLibrary() as temp:
            store = _quiet(SnapshotStore(temp.db, drives=[]))
            store.serato_running = lambda: True
            before = list(store.list_snapshots())
            with self.assertRaises(library.LibraryError) as caught:
                serato_rollback.take_snapshot(
                    library.LIBRARY_SPACE,
                    confirm=True,
                    serato_running=lambda: True,
                    store=store,
                )
            after = list(store.list_snapshots())
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(caught.exception.message, serato_rollback.SERATO_RUNNING)
        self.assertEqual(before, after)

    def test_snapshot_without_confirm_writes_nothing(self) -> None:
        """POST snapshot without confirm true stays a preview."""
        with TempLibrary() as temp:
            store = _quiet(SnapshotStore(temp.db, drives=[]))
            report = serato_rollback.take_snapshot(
                library.LIBRARY_SPACE,
                confirm=False,
                serato_running=lambda: False,
                store=store,
            )
            saved = store.list_snapshots()
        self.assertTrue(report["preview"])
        self.assertFalse(report["written"])
        self.assertIsNone(report["snapshot_id"])
        self.assertEqual(saved, [])

    def test_confirmed_snapshot_covers_both_databases_and_the_drive(self) -> None:
        """A confirmed snapshot copies master, root, and the drive _Serato_."""
        with TempLibrary() as temp:
            root = temp.db.parent / "root.sqlite"
            root.write_bytes(temp.db.read_bytes())
            music = temp.root / "usb"
            serato = music / "_Serato_"
            crates = serato / "Subcrates"
            crates.mkdir(parents=True)
            (crates / "Gig.crate").write_bytes(b"crate")
            store = _quiet(SnapshotStore(temp.db, [DriveSpec(
                drive_id="tour",
                label="Tour",
                serato_root=serato,
                music_root=music,
                role="external",
                present=True,
            )]))
            report = serato_rollback.take_snapshot(
                library.LIBRARY_SPACE,
                confirm=True,
                serato_running=lambda: False,
                store=store,
            )
            saved = store.list_snapshots()
            folder = store._snapshot_dir(str(report["snapshot_id"]))
            manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        self.assertTrue(report["written"])
        self.assertTrue(report["complete"])
        self.assertTrue(report["master"])
        self.assertTrue(report["root"])
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0]["reason"], serato_rollback.SNAPSHOT_REASON)
        database = manifest["database"]
        self.assertIsInstance(database["master"], dict)
        self.assertIsInstance(database["root"], dict)
        drives = manifest["drives"]
        self.assertEqual(drives[0]["drive_id"], "tour")
        self.assertTrue(drives[0]["present"])
        paths = [item["path"] for item in drives[0]["files"]]
        self.assertIn("Subcrates/Gig.crate", paths)
        self.assertEqual(report["archive_url"], "https://serato.com/dj/pro/downloads/archive")
        self.assertFalse(report["uninstalls"])

    def test_symlink_root_sqlite_is_not_a_complete_snapshot(self) -> None:
        """A symlinked root.sqlite is left out, so the snapshot is incomplete."""
        with TempLibrary() as temp:
            real = temp.root / "root-real.sqlite"
            real.write_bytes(temp.db.read_bytes())
            link = temp.db.parent / "root.sqlite"
            try:
                link.symlink_to(real)
            except OSError:
                self.skipTest("symlinks are not available")
            store = _quiet(SnapshotStore(temp.db, drives=[]))
            with self.assertRaises(library.LibraryError) as caught:
                serato_rollback.take_snapshot(
                    library.LIBRARY_SPACE,
                    confirm=True,
                    serato_running=lambda: False,
                    store=store,
                )
            saved = store.list_snapshots()
            folder = store._snapshot_dir(str(saved[0]["id"]))
            manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(caught.exception.message, serato_rollback.SNAPSHOT_INCOMPLETE)
        self.assertIsNone(manifest["database"]["root"])

    def test_symlink_drive_serato_folder_is_not_a_complete_snapshot(self) -> None:
        """A drive whose _Serato_ folder is a symlink copies no crates."""
        with TempLibrary() as temp:
            music = temp.root / "usb"
            real = temp.root / "real-serato"
            crates = real / "Subcrates"
            crates.mkdir(parents=True)
            (crates / "Gig.crate").write_bytes(b"crate")
            music.mkdir()
            linked = music / "_Serato_"
            try:
                linked.symlink_to(real, target_is_directory=True)
            except OSError:
                self.skipTest("symlinks are not available")
            store = _quiet(SnapshotStore(temp.db, [DriveSpec(
                drive_id="tour",
                label="Tour",
                serato_root=linked,
                music_root=music,
                role="external",
                present=True,
            )]))
            with self.assertRaises(library.LibraryError) as caught:
                serato_rollback.take_snapshot(
                    library.LIBRARY_SPACE,
                    confirm=True,
                    serato_running=lambda: False,
                    store=store,
                )
            saved = store.list_snapshots()
            folder = store._snapshot_dir(str(saved[0]["id"]))
            manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(caught.exception.message, serato_rollback.SNAPSHOT_INCOMPLETE)
        self.assertEqual(manifest["drives"][0]["files"], [])

    def test_symlink_crate_inside_serato_is_not_a_complete_snapshot(self) -> None:
        """A symlinked crate file is skipped, so the snapshot is incomplete."""
        with TempLibrary() as temp:
            music = temp.root / "usb"
            serato = music / "_Serato_"
            crates = serato / "Subcrates"
            crates.mkdir(parents=True)
            real = crates / "Gig.crate"
            real.write_bytes(b"crate")
            link = crates / "Alias.crate"
            try:
                link.symlink_to(real)
            except OSError:
                self.skipTest("symlinks are not available")
            store = _quiet(SnapshotStore(temp.db, [DriveSpec(
                drive_id="tour",
                label="Tour",
                serato_root=serato,
                music_root=music,
                role="external",
                present=True,
            )]))
            with self.assertRaises(library.LibraryError) as caught:
                serato_rollback.take_snapshot(
                    library.LIBRARY_SPACE,
                    confirm=True,
                    serato_running=lambda: False,
                    store=store,
                )
        self.assertEqual(caught.exception.message, serato_rollback.SNAPSHOT_INCOMPLETE)

    def test_live_discovery_notices_a_symlink_serato_folder(self) -> None:
        """Discovery skips a symlink _Serato_, and the helper still refuses it."""
        with TempLibrary() as temp:
            home = temp.root / "home"
            music = home / "Music"
            real = temp.root / "real-serato"
            real.mkdir()
            music.mkdir(parents=True)
            linked = music / "_Serato_"
            try:
                linked.symlink_to(real, target_is_directory=True)
            except OSError:
                self.skipTest("symlinks are not available")
            store = _quiet(SnapshotStore(temp.db))
            with mock.patch("snapshots._using_live_library", return_value=True):
                with mock.patch("snapshots.discover_drives", return_value=[]):
                    with mock.patch("pathlib.Path.home", return_value=home):
                        self.assertTrue(serato_rollback._discovered_symlink_serato(store))
                        with self.assertRaises(library.LibraryError) as caught:
                            serato_rollback.take_snapshot(
                                library.LIBRARY_SPACE,
                                confirm=True,
                                serato_running=lambda: False,
                                store=store,
                            )
        self.assertEqual(caught.exception.message, serato_rollback.SNAPSHOT_INCOMPLETE)

    def test_snapshot_refuses_when_serato_starts_during_the_copy(self) -> None:
        """Serato is checked again after the snapshot copy."""
        with TempLibrary() as temp:
            store = _quiet(SnapshotStore(temp.db, drives=[]))
            checks = iter((False, True))
            with self.assertRaises(library.LibraryError) as caught:
                serato_rollback.take_snapshot(
                    library.LIBRARY_SPACE,
                    confirm=True,
                    serato_running=lambda: next(checks),
                    store=store,
                )
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(caught.exception.message, serato_rollback.SERATO_RUNNING)

    def test_corrupt_library_is_a_coded_read_error(self) -> None:
        """A corrupt master.sqlite does not raise a bare SQLite error."""
        with TempLibrary() as temp:
            temp.db.write_bytes(b"not a database")
            with self.assertRaises(library.LibraryError) as caught:
                serato_rollback.preview(
                    library.LIBRARY_SPACE,
                    serato_running=lambda: False,
                )
        self.assertEqual(caught.exception.message, serato_rollback.LIBRARY_UNREADABLE)
        self.assertEqual(caught.exception.status, 409)

    def test_source_never_uninstalls_or_fetches_the_archive(self) -> None:
        """The helper does not uninstall Serato or download the archive."""
        text = Path(serato_rollback.__file__).read_text(encoding="utf-8")
        self.assertNotIn("msiexec", text)
        self.assertNotIn("uninstall", text.lower().replace("uninstalls", ""))
        self.assertNotIn("urllib", text)
        self.assertNotIn("urlopen", text)
        self.assertIn("SnapshotStore.take", text)
        self.assertEqual(
            serato_rollback.ARCHIVE_URL,
            "https://serato.com/dj/pro/downloads/archive",
        )

    def test_docs_name_the_route(self) -> None:
        """Architecture and the agent notes name the helper and the route."""
        root = Path(__file__).resolve().parents[1]
        text = (root / "docs" / "architecture.md").read_text(encoding="utf-8")
        self.assertIn("`/api/serato-rollback`", text)
        agents = (root / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("`serato_rollback.py`", agents)
        self.assertIn("`/api/serato-rollback`", agents)
        self.assertEqual(agents, (root / "CLAUDE.md").read_text(encoding="utf-8"))


class RouteTests(unittest.TestCase):
    """GET and POST ``/api/serato-rollback`` against a temporary library."""

    def test_get_is_read_only_and_post_needs_confirm(self) -> None:
        """GET warns. POST without confirm writes nothing. Confirm snapshots."""
        with TempLibrary() as temp:
            httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            host, port = httpd.server_address[:2]
            base = f"http://{host}:{port}"
            try:
                with mock.patch("snapshots.serato_dj_running", return_value=False):
                    with urllib.request.urlopen(
                        f"{base}/api/serato-rollback?space=Serato%20Library",
                        timeout=10,
                    ) as response:
                        preview = json.loads(response.read().decode("utf-8"))
                    request = urllib.request.Request(
                        f"{base}/api/serato-rollback",
                        data=json.dumps({
                            "action": "snapshot",
                            "space": "Serato Library",
                        }).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with urllib.request.urlopen(request, timeout=10) as response:
                        unconfirmed = json.loads(response.read().decode("utf-8"))
                    confirm = urllib.request.Request(
                        f"{base}/api/serato-rollback",
                        data=json.dumps({
                            "action": "snapshot",
                            "confirm": True,
                            "space": "Serato Library",
                        }).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with urllib.request.urlopen(confirm, timeout=10) as response:
                        saved = json.loads(response.read().decode("utf-8"))
                with mock.patch("snapshots.serato_dj_running", return_value=True):
                    blocked = urllib.request.Request(
                        f"{base}/api/serato-rollback",
                        data=json.dumps({
                            "action": "snapshot",
                            "confirm": True,
                            "space": "Serato Library",
                        }).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with self.assertRaises(urllib.error.HTTPError) as refused:
                        urllib.request.urlopen(blocked, timeout=10)
                    body = json.loads(refused.exception.read().decode("utf-8"))
            finally:
                httpd.shutdown()
                httpd.server_close()
            saved_rows = snapshots.current_store().list_snapshots()
        self.assertTrue(preview["preview"])
        self.assertFalse(preview["written"])
        self.assertFalse(unconfirmed["written"])
        self.assertTrue(saved["written"])
        self.assertTrue(saved["complete"])
        self.assertTrue(saved["snapshot_id"])
        self.assertEqual(refused.exception.code, 409)
        self.assertEqual(body["error"], serato_rollback.SERATO_RUNNING)
        self.assertEqual(len(saved_rows), 1)
        self.assertEqual(saved_rows[0]["id"], saved["snapshot_id"])
