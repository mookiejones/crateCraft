"""One-way backup-laptop sync (#519).

The cases use a temporary library and a temporary drive. They do not open
a live Serato library or a real volume.
"""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

import app_config
import app_env
import drive_roles
import laptop_sync
import library
from library import LibraryError
from tests.fixture import TempLibrary, open_database
from tests.test_server import ApiTests as ServerApiTests


def _audio(path: Path, body: bytes = b"audio-bytes") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body)


def _point(temp: TempLibrary, asset_id: int, portable: str) -> None:
    with open_database(temp.db) as conn:
        conn.execute("UPDATE asset SET portable_id = ? WHERE id = ?", (portable, asset_id))


class CodeTests(unittest.TestCase):
    """Error sentences stay tied to the locale codes."""

    def test_sentences_match_the_codes(self) -> None:
        import error_codes

        pairs = {
            laptop_sync.CHOOSE_DRIVE: "laptop_choose_drive",
            laptop_sync.NOT_BACKUP: "laptop_not_backup",
            laptop_sync.NO_SPACE_DRIVE: "laptop_no_space_drive",
            laptop_sync.NO_SPACE_MAC: "laptop_no_space_mac",
            laptop_sync.ONE_WAY_PUBLISH: "laptop_one_way_publish",
            laptop_sync.ONE_WAY_PULL: "laptop_one_way_pull",
            laptop_sync.ARCHIVE: "drive_archive",
            laptop_sync.SERATO: "drive_serato_running",
            laptop_sync.FINGERPRINT: "stage_fingerprint",
            laptop_sync.NO_LIBRARY: "no_library",
            laptop_sync.LOCATION_WARNING: "laptop_location",
        }
        for sentence, code in pairs.items():
            self.assertEqual(error_codes.ERROR_CODES[sentence], code)


class RewriteTests(unittest.TestCase):
    """Path rewriting is only the /Users/<name> prefix."""

    def test_rewrites_a_different_account_and_leaves_other_paths(self) -> None:
        self.assertEqual(
            laptop_sync.rewrite_users_path("/Users/alice/Music/a.mp3", "alice", "bob"),
            "/Users/bob/Music/a.mp3",
        )
        self.assertIsNone(laptop_sync.rewrite_users_path("/Users/alice/Music/a.mp3", "alice", "alice"))
        self.assertIsNone(laptop_sync.rewrite_users_path("/Users/alice-extra/Music/a.mp3", "alice", "bob"))
        self.assertIsNone(laptop_sync.rewrite_users_path("/Volumes/GIG/Music/a.mp3", "alice", "bob"))
        self.assertIsNone(laptop_sync.rewrite_users_path("Music/a.mp3", "alice", "bob"))
        self.assertIsNone(
            laptop_sync.rewrite_users_path("C:\\Users\\alice\\Music\\a.mp3", "alice", "bob"),
        )
        self.assertIsNone(laptop_sync.rewrite_users_path("/Users/alice/../etc/passwd", "alice", "bob"))

    def test_receive_target_stays_inside_home(self) -> None:
        home = Path("/tmp/homes/bob")
        stored, dest = laptop_sync.receive_target("/Users/alice/Music/a.mp3", "alice", home)  # type: ignore[misc]
        self.assertEqual(stored, "/Users/bob/Music/a.mp3")
        self.assertEqual(dest, home / "Music" / "a.mp3")
        self.assertIsNone(laptop_sync.receive_target("/Volumes/GIG/a.mp3", "alice", home))
        self.assertIsNone(laptop_sync.receive_target("/Users/alice/../../tmp/a.mp3", "alice", home))

    def test_awake_command_is_caffeinate_only_on_mac(self) -> None:
        with mock.patch("laptop_sync.sys.platform", "darwin"):
            self.assertEqual(laptop_sync.awake_argv(), ["caffeinate", "-i", "-m"])
        with mock.patch("laptop_sync.sys.platform", "linux"):
            self.assertIsNone(laptop_sync.awake_argv())
        started: list[list[str]] = []

        def fake_popen(argv: list[str], **_kwargs: object) -> mock.Mock:
            started.append(list(argv))
            proc = mock.Mock()
            proc.wait.return_value = 0
            return proc

        with mock.patch("laptop_sync.sys.platform", "darwin"), mock.patch(
            "laptop_sync.subprocess.Popen", side_effect=fake_popen
        ):
            with laptop_sync.keep_awake() as awake:
                self.assertTrue(awake)
        self.assertEqual(started, [["caffeinate", "-i", "-m"]])


class PublishTests(unittest.TestCase):
    """A bad copy does not replace the previous file."""

    def test_partial_mismatch_leaves_the_previous_bytes(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            src = root / "src.bin"
            dest = root / "dest.bin"
            src.write_bytes(b"new-bytes")
            dest.write_bytes(b"old-bytes")
            with mock.patch("laptop_sync._hash_file", return_value="0" * 64):
                with self.assertRaises(LibraryError):
                    laptop_sync._publish(src, dest, verify=False)
            self.assertEqual(dest.read_bytes(), b"old-bytes")
            self.assertFalse((root / "dest.bin.partial").exists())

    def test_verify_reread_puts_the_previous_file_back(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            src = root / "src.bin"
            dest = root / "dest.bin"
            src.write_bytes(b"new-bytes")
            dest.write_bytes(b"old-bytes")
            real = laptop_sync._hash_file

            def fake(path: Path) -> str | None:
                if path == dest:
                    return "f" * 64
                return real(path)

            with mock.patch("laptop_sync._hash_file", side_effect=fake):
                with self.assertRaises(LibraryError):
                    laptop_sync._publish(src, dest, verify=True)
            self.assertEqual(dest.read_bytes(), b"old-bytes")
            self.assertFalse((root / "dest.bin.previous").exists())


class SyncTests(unittest.TestCase):
    """Preview, confirm, one-way, trash, space, and a readable library."""

    def setUp(self) -> None:
        self._config = tempfile.TemporaryDirectory()
        self._trash = tempfile.TemporaryDirectory()
        self._env = mock.patch.dict(
            os.environ,
            {
                app_config.CONFIG_ENV: self._config.name,
                app_env.name("TRASH"): self._trash.name,
            },
        )
        self._env.start()
        self._running = mock.patch("snapshots.serato_dj_running", return_value=False)
        self._running.start()
        self._block = mock.patch("snapshots.write_block_message", return_value=None)
        self._block.start()
        self._awake: list[str] = []

        def started() -> None:
            self._awake.append("start")
            return None

        self._start = mock.patch("laptop_sync._start_awake", side_effect=started)
        self._start.start()

    def tearDown(self) -> None:
        self._start.stop()
        self._block.stop()
        self._running.stop()
        self._env.stop()
        self._trash.cleanup()
        self._config.cleanup()

    def _drive(self, role: str = "backup") -> tuple[tempfile.TemporaryDirectory[str], Path]:
        folder = tempfile.TemporaryDirectory()
        drive = Path(folder.name) / "drive"
        drive.mkdir()
        return folder, drive

    def _bind(self, drive: Path, role: str) -> tuple[mock._patch, mock._patch]:
        state = {str(drive): {"role": role, "name": drive.name}}
        key = mock.patch("drive_roles.volume_key", return_value=str(drive))
        load = mock.patch("drive_roles._load", return_value=state)
        key.start()
        load.start()
        return key, load

    def test_archive_unset_gig_and_main_write_nothing(self) -> None:
        with TempLibrary():
            for role in ("archive", "unset", "gig", "main"):
                folder, drive = self._drive()
                key, load = self._bind(drive, role if role != "unset" else "unset")
                if role == "unset":
                    load.stop()
                    load = mock.patch("drive_roles._load", return_value={})
                    load.start()
                try:
                    with self.assertRaises(LibraryError):
                        laptop_sync.run(str(drive), "to-drive", confirm=True, fingerprint="x")
                    self.assertFalse((drive / laptop_sync.SHUTTLE_DIR).exists())
                finally:
                    key.stop()
                    load.stop()
                    folder.cleanup()

    def test_real_archive_role_is_refused_before_a_folder_is_made(self) -> None:
        with TempLibrary():
            drive_roles.set_role("/Volumes/SHUTTLE", "archive")
            with self.assertRaisesRegex(LibraryError, "never written"):
                laptop_sync.open_drive("/Volumes/SHUTTLE")
            self.assertFalse(Path("/Volumes/SHUTTLE/crateCraft-shuttle").exists())

    def test_missing_drive_and_a_non_drive_are_refused(self) -> None:
        with TempLibrary():
            drive_roles.set_role("/Volumes/SHUTTLE", "backup")
            with self.assertRaisesRegex(LibraryError, "not connected"):
                laptop_sync.open_drive("/Volumes/SHUTTLE")
            with self.assertRaisesRegex(LibraryError, "not a drive"):
                laptop_sync.open_drive("Music/relative")
            self.assertFalse(Path("/Volumes/SHUTTLE/crateCraft-shuttle").exists())

    def test_symlink_drive_is_not_connected(self) -> None:
        with TempLibrary(), tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            real = root / "real"
            real.mkdir()
            link = root / "link"
            link.symlink_to(real, target_is_directory=True)
            key, load = self._bind(link, "backup")
            try:
                with self.assertRaisesRegex(LibraryError, "not connected"):
                    laptop_sync.open_drive(str(link))
            finally:
                key.stop()
                load.stop()

    def test_preview_writes_nothing_and_apply_needs_the_fingerprint(self) -> None:
        with TempLibrary() as temp, tempfile.TemporaryDirectory() as raw:
            drive = Path(raw) / "drive"
            drive.mkdir()
            audio = Path(raw) / "a.mp3"
            _audio(audio, b"track-one")
            _point(temp, 1, "/Users/alice/Music/a.mp3")
            key, load = self._bind(drive, "backup")
            try:
                with mock.patch("laptop_sync.home_dir", return_value=Path("/Users/alice")), mock.patch(
                    "laptop_sync.resolve_source", return_value=audio
                ):
                    report = laptop_sync.run(str(drive), "to-drive")
                    self.assertFalse((drive / laptop_sync.SHUTTLE_DIR).exists())
                    self.assertEqual(self._awake, [])
                    self.assertGreaterEqual(report["new_count"], 1)  # type: ignore[operator]
                    self.assertIn("drive_free_bytes", report)
                    self.assertIn("mac_free_bytes", report)
                    self.assertTrue(report["drive_ok"])
                    self.assertTrue(report["mac_ok"])
                    self.assertFalse(report["auto_mirror"])
                    self.assertEqual((report["preview"], report["written"]), (True, False))
                    before = temp.db.read_bytes()
                    with self.assertRaisesRegex(LibraryError, "Preview again"):
                        laptop_sync.run(
                            str(drive),
                            "to-drive",
                            confirm=True,
                            fingerprint="not-the-preview",
                        )
                    self.assertEqual(temp.db.read_bytes(), before)
                    self.assertFalse((drive / laptop_sync.SHUTTLE_DIR).exists())
            finally:
                key.stop()
                load.stop()

    def test_confirm_copies_checks_bytes_and_leaves_a_readable_library(self) -> None:
        with TempLibrary() as temp, tempfile.TemporaryDirectory() as raw:
            drive = Path(raw) / "drive"
            drive.mkdir()
            audio = Path(raw) / "a.mp3"
            _audio(audio, b"track-one")
            _point(temp, 1, "/Users/alice/Music/a.mp3")
            key, load = self._bind(drive, "backup")
            before = temp.db.read_bytes()
            names_before = sorted(path.name for path in temp.db.parent.iterdir())
            try:
                with mock.patch("laptop_sync.home_dir", return_value=Path("/Users/alice")), mock.patch(
                    "laptop_sync.resolve_source", return_value=audio
                ):
                    preview = laptop_sync.run(str(drive), "to-drive")
                    result = laptop_sync.run(
                        str(drive),
                        "to-drive",
                        confirm=True,
                        verify=True,
                        fingerprint=str(preview["fingerprint"]),
                    )
                self.assertEqual(self._awake, ["start"])
                self.assertTrue(result["written"])
                self.assertFalse(result["auto_mirror"])
                copied = drive / laptop_sync.SHUTTLE_DIR / "music" / "Music" / "a.mp3"
                library_copy = drive / laptop_sync.SHUTTLE_DIR / "library" / "master.sqlite"
                self.assertEqual(copied.read_bytes(), b"track-one")
                self.assertFalse(copied.with_name("a.mp3.partial").exists())
                conn = sqlite3.connect(library_copy)
                try:
                    self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
                finally:
                    conn.close()
                manifest = json.loads(
                    (drive / laptop_sync.SHUTTLE_DIR / "manifest.json").read_text(encoding="utf-8")
                )
                self.assertFalse(manifest["auto_mirror"])
                self.assertEqual(manifest["source_account"], "alice")
                self.assertEqual(temp.db.read_bytes(), before)
                self.assertEqual(sorted(path.name for path in temp.db.parent.iterdir()), names_before)
                again = laptop_sync.run(str(drive), "to-drive")
                self.assertEqual(again["new_count"], 0)
                self.assertEqual(again["changed_count"], 0)
                second = laptop_sync.run(
                    str(drive),
                    "to-drive",
                    confirm=True,
                    fingerprint=str(again["fingerprint"]),
                )
                self.assertFalse(second["written"])
            finally:
                key.stop()
                load.stop()

    def test_backup_mac_cannot_publish_and_the_source_cannot_pull(self) -> None:
        with TempLibrary() as temp, tempfile.TemporaryDirectory() as raw:
            drive = Path(raw) / "drive"
            drive.mkdir()
            audio = Path(raw) / "a.mp3"
            _audio(audio, b"track-one")
            _point(temp, 1, "/Users/alice/Music/a.mp3")
            key, load = self._bind(drive, "backup")
            try:
                with mock.patch("laptop_sync.home_dir", return_value=Path("/Users/alice")), mock.patch(
                    "laptop_sync.resolve_source", return_value=audio
                ):
                    preview = laptop_sync.run(str(drive), "to-drive")
                    laptop_sync.run(
                        str(drive),
                        "to-drive",
                        confirm=True,
                        fingerprint=str(preview["fingerprint"]),
                    )
                library_copy = drive / laptop_sync.SHUTTLE_DIR / "library" / "master.sqlite"
                unchanged = library_copy.read_bytes()
                state_path = Path(self._config.name) / laptop_sync.LOCAL_NAME
                state = json.loads(state_path.read_text(encoding="utf-8"))
                state["machine_id"] = "b" * 32
                state_path.write_text(json.dumps(state), encoding="utf-8")
                with self.assertRaisesRegex(LibraryError, "another Mac"):
                    laptop_sync.run(str(drive), "to-drive", confirm=True, fingerprint="x")
                self.assertEqual(library_copy.read_bytes(), unchanged)
                state["machine_id"] = json.loads(
                    (drive / laptop_sync.SHUTTLE_DIR / "manifest.json").read_text(encoding="utf-8")
                )["source_install"]
                state_path.write_text(json.dumps(state), encoding="utf-8")
                with self.assertRaisesRegex(LibraryError, "source"):
                    laptop_sync.run(str(drive), "to-mac")
                with open_database(temp.db) as conn:
                    stored = conn.execute("SELECT portable_id FROM asset WHERE id = 1").fetchone()[0]
                self.assertEqual(stored, "/Users/alice/Music/a.mp3")
            finally:
                key.stop()
                load.stop()

    def test_to_mac_rewrites_users_paths_and_undo_restores_them(self) -> None:
        with TempLibrary() as temp, tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            drive = root / "drive"
            drive.mkdir()
            audio = root / "a.mp3"
            _audio(audio, b"track-one")
            _point(temp, 1, "/Users/alice/Music/a.mp3")
            home = root / "bob"
            home.mkdir()
            key, load = self._bind(drive, "backup")
            try:
                with mock.patch("laptop_sync.home_dir", return_value=Path("/Users/alice")), mock.patch(
                    "laptop_sync.resolve_source", return_value=audio
                ):
                    preview = laptop_sync.run(str(drive), "to-drive")
                    laptop_sync.run(
                        str(drive),
                        "to-drive",
                        confirm=True,
                        fingerprint=str(preview["fingerprint"]),
                    )
                state_path = Path(self._config.name) / laptop_sync.LOCAL_NAME
                state = json.loads(state_path.read_text(encoding="utf-8"))
                state["machine_id"] = "c" * 32
                state_path.write_text(json.dumps(state), encoding="utf-8")
                with mock.patch("laptop_sync.home_dir", return_value=home):
                    plan = laptop_sync.run(str(drive), "to-mac")
                    self.assertGreaterEqual(plan["rewrite_count"], 1)
                    self.assertEqual(plan["rewrites"][0]["from"], "/Users/alice/Music/a.mp3")  # type: ignore[index]
                    self.assertEqual(plan["rewrites"][0]["to"], "/Users/bob/Music/a.mp3")  # type: ignore[index]
                    self.assertIn("drive_free_bytes", plan)
                    self.assertIn("mac_free_bytes", plan)
                    result = laptop_sync.run(
                        str(drive),
                        "to-mac",
                        confirm=True,
                        verify=True,
                        fingerprint=str(plan["fingerprint"]),
                    )
                    self.assertTrue(result["written"])
                    self.assertTrue(result["snapshot_id"])
                    self.assertEqual((home / "Music" / "a.mp3").read_bytes(), b"track-one")
                    with open_database(temp.db) as conn:
                        stored = conn.execute("SELECT portable_id FROM asset WHERE id = 1").fetchone()[0]
                        name = conn.execute("SELECT name FROM asset WHERE id = 1").fetchone()[0]
                    self.assertEqual(stored, "/Users/bob/Music/a.mp3")
                    self.assertEqual(name, "Same")
                    undone = laptop_sync.undo(str(result["snapshot_id"]), confirm=True)
                self.assertTrue(undone["written"])
                with open_database(temp.db) as conn:
                    stored = conn.execute("SELECT portable_id FROM asset WHERE id = 1").fetchone()[0]
                self.assertEqual(stored, "/Users/alice/Music/a.mp3")
                self.assertFalse((home / "Music" / "a.mp3").exists())
            finally:
                key.stop()
                load.stop()

    def test_same_account_parks_a_foreign_file_and_undo_puts_it_back(self) -> None:
        with TempLibrary() as temp, tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            drive = root / "drive"
            drive.mkdir()
            audio = root / "a.mp3"
            _audio(audio, b"from-drive")
            _point(temp, 1, "/Users/alice/Music/a.mp3")
            home = root / "alice"
            local = home / "Music" / "a.mp3"
            _audio(local, b"already-here")
            key, load = self._bind(drive, "backup")
            try:
                with mock.patch("laptop_sync.home_dir", return_value=Path("/Users/alice")), mock.patch(
                    "laptop_sync.resolve_source", return_value=audio
                ):
                    preview = laptop_sync.run(str(drive), "to-drive")
                    laptop_sync.run(
                        str(drive),
                        "to-drive",
                        confirm=True,
                        fingerprint=str(preview["fingerprint"]),
                    )
                state_path = Path(self._config.name) / laptop_sync.LOCAL_NAME
                state = json.loads(state_path.read_text(encoding="utf-8"))
                state["machine_id"] = "d" * 32
                state_path.write_text(json.dumps(state), encoding="utf-8")
                with mock.patch("laptop_sync.home_dir", return_value=home):
                    plan = laptop_sync.run(str(drive), "to-mac")
                    self.assertEqual(plan["rewrite_count"], 0)
                    self.assertGreaterEqual(plan["changed_count"], 1)
                    result = laptop_sync.run(
                        str(drive),
                        "to-mac",
                        confirm=True,
                        fingerprint=str(plan["fingerprint"]),
                    )
                    self.assertTrue(result["written"])
                    self.assertTrue(result["snapshot_id"])
                    self.assertEqual(local.read_bytes(), b"from-drive")
                    parked = [path for path in Path(self._trash.name).rglob("*") if path.is_file()]
                    self.assertTrue(any(path.read_bytes() == b"already-here" for path in parked))
                    laptop_sync.undo(str(result["snapshot_id"]), confirm=True)
                self.assertEqual(local.read_bytes(), b"already-here")
            finally:
                key.stop()
                load.stop()

    def test_a_failed_copy_is_listed_and_not_marked_written(self) -> None:
        with TempLibrary() as temp, tempfile.TemporaryDirectory() as raw:
            drive = Path(raw) / "drive"
            drive.mkdir()
            audio = Path(raw) / "a.mp3"
            _audio(audio, b"track-one")
            _point(temp, 1, "/Users/alice/Music/a.mp3")
            key, load = self._bind(drive, "backup")
            try:
                with mock.patch("laptop_sync.home_dir", return_value=Path("/Users/alice")), mock.patch(
                    "laptop_sync.resolve_source", return_value=audio
                ):
                    preview = laptop_sync.run(str(drive), "to-drive")
                    with mock.patch("laptop_sync._publish", side_effect=OSError("disk")):
                        result = laptop_sync.run(
                            str(drive),
                            "to-drive",
                            confirm=True,
                            fingerprint=str(preview["fingerprint"]),
                        )
                self.assertFalse(result["preview"])
                self.assertFalse(result["written"])
                self.assertGreaterEqual(result["failed_count"], 1)
                self.assertEqual(result["failed"][0]["reason"], "mismatch")
                self.assertEqual(result["failed"][0]["file"], "a.mp3")
                self.assertFalse((drive / laptop_sync.SHUTTLE_DIR / "library" / "master.sqlite").exists())
            finally:
                key.stop()
                load.stop()

    def test_trash_only_files_this_app_copied_and_not_a_referenced_path(self) -> None:
        with TempLibrary() as temp, tempfile.TemporaryDirectory() as raw:
            drive = Path(raw) / "drive"
            drive.mkdir()
            audio = Path(raw) / "a.mp3"
            _audio(audio, b"track-one")
            _point(temp, 1, "/Users/alice/Music/a.mp3")
            key, load = self._bind(drive, "backup")
            try:
                with mock.patch("laptop_sync.home_dir", return_value=Path("/Users/alice")), mock.patch(
                    "laptop_sync.resolve_source", return_value=audio
                ):
                    preview = laptop_sync.run(str(drive), "to-drive")
                    laptop_sync.run(
                        str(drive),
                        "to-drive",
                        confirm=True,
                        fingerprint=str(preview["fingerprint"]),
                    )
                shuttle = drive / laptop_sync.SHUTTLE_DIR
                manifest_path = shuttle / "manifest.json"
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                extra = shuttle / "music" / "old.mp3"
                _audio(extra, b"old-copy")
                kept = shuttle / "music" / "kept.mp3"
                _audio(kept, b"still-used")
                stranger = shuttle / "music" / "dj-file.mp3"
                _audio(stranger, b"not-ours")
                manifest["files"]["music/old.mp3"] = {
                    "rel": "music/old.mp3",
                    "portable_id": "/Users/alice/Music/old.mp3",
                    "sha256": "abc",
                    "size": 8,
                    "kind": "music",
                }
                manifest["files"]["music/kept.mp3"] = {
                    "rel": "music/kept.mp3",
                    "portable_id": "/Users/alice/Music/kept.mp3",
                    "sha256": "def",
                    "size": 9,
                    "kind": "music",
                }
                manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
                _point(temp, 2, str(kept))
                with mock.patch("laptop_sync.home_dir", return_value=Path("/Users/alice")), mock.patch(
                    "laptop_sync.resolve_source",
                    side_effect=lambda portable: audio if portable.endswith("a.mp3") else None,
                ):
                    plan = laptop_sync.run(str(drive), "to-drive")
                    self.assertGreaterEqual(plan["trash_count"], 1)
                    self.assertGreaterEqual(plan["kept_count"], 1)
                    laptop_sync.run(
                        str(drive),
                        "to-drive",
                        confirm=True,
                        fingerprint=str(plan["fingerprint"]),
                    )
                self.assertFalse(extra.exists())
                self.assertTrue(kept.is_file())
                self.assertEqual(stranger.read_bytes(), b"not-ours")
                self.assertTrue(any(path.name == "old.mp3" for path in Path(self._trash.name).rglob("*")))
            finally:
                key.stop()
                load.stop()

    def test_low_space_and_an_unreadable_check_copy_nothing(self) -> None:
        with TempLibrary() as temp, tempfile.TemporaryDirectory() as raw:
            drive = Path(raw) / "drive"
            drive.mkdir()
            audio = Path(raw) / "a.mp3"
            _audio(audio, b"track-one")
            _point(temp, 1, "/Users/alice/Music/a.mp3")
            key, load = self._bind(drive, "backup")
            try:
                with mock.patch("laptop_sync.home_dir", return_value=Path("/Users/alice")), mock.patch(
                    "laptop_sync.resolve_source", return_value=audio
                ), mock.patch("laptop_sync.shutil.disk_usage", return_value=mock.Mock(free=0)):
                    plan = laptop_sync.run(str(drive), "to-drive")
                    self.assertFalse(plan["drive_ok"])
                    self.assertIn("mac_free_bytes", plan)
                    with self.assertRaisesRegex(LibraryError, "free space on the drive"):
                        laptop_sync.run(
                            str(drive),
                            "to-drive",
                            confirm=True,
                            fingerprint=str(plan["fingerprint"]),
                        )
                    self.assertFalse((drive / laptop_sync.SHUTTLE_DIR).exists())
                with mock.patch("laptop_sync.home_dir", return_value=Path("/Users/alice")), mock.patch(
                    "laptop_sync.resolve_source", return_value=audio
                ), mock.patch("laptop_sync.shutil.disk_usage", side_effect=OSError("stat")):
                    with self.assertRaisesRegex(LibraryError, "could not be checked"):
                        laptop_sync.run(str(drive), "to-drive")
                    self.assertFalse((drive / laptop_sync.SHUTTLE_DIR).exists())
            finally:
                key.stop()
                load.stop()

    def test_cutoff_leaves_the_previous_library_readable(self) -> None:
        with TempLibrary() as temp, tempfile.TemporaryDirectory() as raw:
            drive = Path(raw) / "drive"
            drive.mkdir()
            audio = Path(raw) / "a.mp3"
            _audio(audio, b"track-one")
            _point(temp, 1, "/Users/alice/Music/a.mp3")
            key, load = self._bind(drive, "backup")
            try:
                with mock.patch("laptop_sync.home_dir", return_value=Path("/Users/alice")), mock.patch(
                    "laptop_sync.resolve_source", return_value=audio
                ):
                    preview = laptop_sync.run(str(drive), "to-drive")
                    laptop_sync.run(
                        str(drive),
                        "to-drive",
                        confirm=True,
                        fingerprint=str(preview["fingerprint"]),
                    )
                    library_copy = drive / laptop_sync.SHUTTLE_DIR / "library" / "master.sqlite"
                    previous = library_copy.read_bytes()
                    audio.write_bytes(b"track-two")
                    changed = laptop_sync.run(str(drive), "to-drive")
                    self.assertGreaterEqual(changed["changed_count"], 1)
                    with mock.patch(
                        "laptop_sync._publish_library",
                        side_effect=LibraryError(laptop_sync.LIBRARY_COPY, 500),
                    ):
                        with self.assertRaises(LibraryError):
                            laptop_sync.run(
                                str(drive),
                                "to-drive",
                                confirm=True,
                                fingerprint=str(changed["fingerprint"]),
                            )
                    self.assertEqual(library_copy.read_bytes(), previous)
                    conn = sqlite3.connect(library_copy)
                    try:
                        self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
                    finally:
                        conn.close()
            finally:
                key.stop()
                load.stop()

    def test_serato_running_refuses_the_copy(self) -> None:
        with TempLibrary() as temp, tempfile.TemporaryDirectory() as raw:
            drive = Path(raw) / "drive"
            drive.mkdir()
            key, load = self._bind(drive, "backup")
            try:
                with mock.patch("laptop_sync.home_dir", return_value=Path("/Users/alice")):
                    preview = laptop_sync.run(str(drive), "to-drive")
                self._running.stop()
                try:
                    with mock.patch("snapshots.serato_dj_running", return_value=True):
                        with self.assertRaisesRegex(LibraryError, "Quit Serato") as caught:
                            laptop_sync.run(
                                str(drive),
                                "to-drive",
                                confirm=True,
                                fingerprint=str(preview["fingerprint"]),
                            )
                        self.assertEqual(caught.exception.status, 409)
                    self.assertFalse((drive / laptop_sync.SHUTTLE_DIR).exists())
                finally:
                    self._running = mock.patch("snapshots.serato_dj_running", return_value=False)
                    self._running.start()
            finally:
                key.stop()
                load.stop()

    def test_a_shortcut_is_skipped_and_a_missing_library_writes_nothing(self) -> None:
        with TempLibrary() as temp, tempfile.TemporaryDirectory() as raw:
            drive = Path(raw) / "drive"
            drive.mkdir()
            audio = Path(raw) / "a.mp3"
            _audio(audio, b"track-one")
            link = Path(raw) / "link.mp3"
            link.symlink_to(audio)
            _point(temp, 1, "/Users/alice/Music/link.mp3")
            key, load = self._bind(drive, "backup")
            try:
                with mock.patch("laptop_sync.home_dir", return_value=Path("/Users/alice")), mock.patch(
                    "laptop_sync.resolve_source", return_value=link
                ):
                    report = laptop_sync.run(str(drive), "to-drive")
                reasons = {row["reason"] for row in report["skipped"]}  # type: ignore[union-attr]
                self.assertIn("shortcut", reasons)
                temp.db.unlink()
                with self.assertRaisesRegex(LibraryError, "No Serato library"):
                    laptop_sync.run(str(drive), "to-drive")
                self.assertFalse((drive / laptop_sync.SHUTTLE_DIR).exists())
            finally:
                key.stop()
                load.stop()

    def test_auto_mirror_manifest_is_refused(self) -> None:
        with TempLibrary(), tempfile.TemporaryDirectory() as raw:
            drive = Path(raw) / "drive"
            shuttle = drive / laptop_sync.SHUTTLE_DIR
            shuttle.mkdir(parents=True)
            (shuttle / "manifest.json").write_text(
                json.dumps({
                    "product": "crateCraft",
                    "kind": "laptop-sync",
                    "version": 1,
                    "auto_mirror": True,
                    "source_install": "a" * 32,
                    "source_account": "alice",
                    "files": {},
                }),
                encoding="utf-8",
            )
            key, load = self._bind(drive, "backup")
            try:
                with self.assertRaisesRegex(LibraryError, "one-way"):
                    laptop_sync.run(str(drive), "to-drive")
            finally:
                key.stop()
                load.stop()


class ApiSyncTests(unittest.TestCase):
    """GET is a preview. POST writes only with confirm and the fingerprint."""

    setUp = ServerApiTests.setUp
    tearDown = ServerApiTests.tearDown
    request = ServerApiTests.request

    def test_get_preview_and_post_without_confirm(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            drive = Path(raw) / "drive"
            drive.mkdir()
            config = Path(raw) / "config"
            config.mkdir()
            state = {str(drive): {"role": "backup", "name": "drive"}}
            with mock.patch.dict(os.environ, {app_config.CONFIG_ENV: str(config)}), mock.patch(
                "drive_roles.volume_key", return_value=str(drive)
            ), mock.patch("drive_roles._load", return_value=state), mock.patch(
                "snapshots.serato_dj_running", return_value=False
            ):
                quoted = urllib.parse.quote(str(drive), safe="")
                status, body = self.request(f"/api/laptop-sync?drive={quoted}")
                self.assertEqual(status, 200)
                self.assertEqual(body["preview"], True)  # type: ignore[index]
                self.assertEqual(body["written"], False)  # type: ignore[index]
                self.assertFalse(body["auto_mirror"])  # type: ignore[index]
                status, body = self.request(
                    "/api/laptop-sync",
                    {"action": "to-drive", "drive": str(drive), "confirm": False},
                )
                self.assertEqual(status, 200)
                self.assertEqual(body["written"], False)  # type: ignore[index]
                self.assertFalse((drive / laptop_sync.SHUTTLE_DIR).exists())


class CommandTests(unittest.TestCase):
    """The command prints a preview and does not copy without --confirm."""

    def test_main_prints_the_preview(self) -> None:
        with TempLibrary(), tempfile.TemporaryDirectory() as raw:
            config = Path(raw) / "config"
            config.mkdir()
            drive = Path(raw) / "drive"
            drive.mkdir()
            state = {str(drive): {"role": "backup", "name": "drive"}}
            with mock.patch.dict(os.environ, {app_config.CONFIG_ENV: str(config)}), mock.patch(
                "drive_roles.volume_key", return_value=str(drive)
            ), mock.patch("drive_roles._load", return_value=state), mock.patch(
                "snapshots.serato_dj_running", return_value=False
            ):
                code = laptop_sync.main([str(drive)])
            self.assertEqual(code, 0)
            self.assertFalse((drive / laptop_sync.SHUTTLE_DIR).exists())
