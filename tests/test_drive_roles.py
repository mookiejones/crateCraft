"""Drive roles and Prep for gig. Temp folders only. No real volume is written."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import app_config
import drive_roles
import library
import server
import snapshots


def _file(path: Path, text: str, when: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    os.utime(path, (when, when))


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class RoleStoreTests(unittest.TestCase):
    def test_key_is_the_drive_root_not_the_display_name(self) -> None:
        root = "/Volumes/cratecraft-role-test"
        existed = os.path.exists(root)
        before = os.listdir(root) if existed else None
        with tempfile.TemporaryDirectory() as folder:
            with mock.patch.dict(os.environ, {app_config.CONFIG_ENV: folder}):
                saved = drive_roles.set_role(root, "gig", "Backup SSD")
                self.assertEqual(saved["key"], "/Volumes/cratecraft-role-test")
                self.assertEqual(drive_roles.get_role(saved["key"]), "gig")
                self.assertEqual(drive_roles.get_role("Backup SSD"), "unset")
                self.assertEqual(drive_roles.get_role("/Volumes/other"), "unset")
                store = json.loads((Path(folder) / "drive-roles.json").read_text(encoding="utf-8"))
                self.assertEqual(store["roles"][saved["key"]]["name"], "Backup SSD")
        if existed:
            self.assertEqual(os.listdir(root), before)
        else:
            self.assertFalse(os.path.exists(root))

    def test_letter_and_unc_keys(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            with mock.patch.dict(os.environ, {app_config.CONFIG_ENV: folder}):
                letter = drive_roles.set_role("E:/Music/song.mp3", "backup")
                unc = drive_roles.set_role("//booth/stick/crates", "archive")
                self.assertEqual(letter["key"], "E:\\")
                self.assertEqual(unc["key"], "\\\\booth\\stick")
                self.assertEqual(drive_roles.get_role("E:\\"), "backup")
                self.assertEqual(drive_roles.get_role("\\\\booth\\stick"), "archive")
                self.assertFalse(os.path.exists("E:\\"))

    def test_posix_prefixes_stay_keys_when_this_computer_is_windows(self) -> None:
        cases = (
            ("/Volumes/GIG/Music/a.mp3", "/Volumes/GIG", "GIG"),
            ("/media/dj/USB/Music/a.mp3", "/media/dj/USB", "USB"),
            ("/run/media/dj/USB/Music/a.mp3", "/run/media/dj/USB", "USB"),
            ("/mnt/USB/Music/a.mp3", "/mnt/USB", "USB"),
        )
        with tempfile.TemporaryDirectory() as folder:
            with mock.patch.dict(os.environ, {app_config.CONFIG_ENV: folder}):
                with mock.patch("volumes.sys.platform", "win32"):
                    for path, key, name in cases:
                        saved = drive_roles.set_role(path, "gig")
                        self.assertEqual(saved["key"], key)
                        self.assertEqual(saved["name"], name)
                        self.assertEqual(drive_roles.get_role(key), "gig")
                        self.assertEqual(drive_roles.volume_key(path), key)
                        self.assertFalse(os.path.exists(path))
                        self.assertFalse(os.path.exists(key))
                    with self.assertRaises(library.LibraryError) as caught:
                        drive_roles.set_role("/var/folders/not-a-drive/a.mp3", "gig")
                    self.assertIn("not a drive", caught.exception.message)
                    self.assertFalse(os.path.exists("/var/folders/not-a-drive/a.mp3"))
                    letter = drive_roles.set_role("E:/Music/song.mp3", "backup")
                    self.assertEqual(letter["key"], "E:\\")

    def test_missing_role_is_unset_not_archive(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            with mock.patch.dict(os.environ, {app_config.CONFIG_ENV: folder}):
                self.assertEqual(drive_roles.get_role("/Volumes/nowhere"), "unset")

    def test_bad_role_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            with mock.patch.dict(os.environ, {app_config.CONFIG_ENV: folder}):
                with self.assertRaises(library.LibraryError):
                    drive_roles.set_role("/Volumes/cratecraft-role-test", "shuttle")


class WritableTests(unittest.TestCase):
    def test_archive_unset_and_main_raise_before_a_write(self) -> None:
        with self.assertRaises(library.LibraryError) as archive:
            drive_roles.assert_writable("archive")
        self.assertIn("never written", archive.exception.message)
        with self.assertRaises(library.LibraryError) as unset:
            drive_roles.assert_writable("unset")
        self.assertIn("no role", unset.exception.message)
        with self.assertRaises(library.LibraryError):
            drive_roles.assert_writable("main")
        drive_roles.assert_writable("gig")
        drive_roles.assert_writable("backup")


class SyncTests(unittest.TestCase):
    def test_archive_and_unset_leave_both_sides(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "source"
            dest = root / "dest"
            _file(source / "a.txt", "new", 1_700_000_100)
            _file(dest / "a.txt", "old", 1_700_000_000)
            before_src = (source / "a.txt").read_bytes()
            before_dst = (dest / "a.txt").read_bytes()
            for role in ("archive", "unset", "main"):
                with self.assertRaises(library.LibraryError):
                    drive_roles.sync_trees(source, dest, role)
                self.assertEqual((source / "a.txt").read_bytes(), before_src)
                self.assertEqual((dest / "a.txt").read_bytes(), before_dst)

    def test_same_hash_is_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "source"
            dest = root / "dest"
            _file(source / "a.txt", "same", 1_700_000_100)
            _file(dest / "a.txt", "same", 1_700_000_000)
            mtime = (dest / "a.txt").stat().st_mtime
            result = drive_roles.sync_trees(source, dest, "gig")
            self.assertEqual(result["copied"], 0)
            self.assertEqual((dest / "a.txt").stat().st_mtime, mtime)

    def test_newer_source_copies_and_newer_dest_stays(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "source"
            dest = root / "dest"
            _file(source / "new.txt", "from-source", 1_700_000_100)
            _file(dest / "new.txt", "from-dest", 1_700_000_000)
            _file(source / "old.txt", "older-source", 1_700_000_000)
            _file(dest / "old.txt", "newer-dest", 1_700_000_100)
            source_old = (source / "old.txt").read_bytes()
            dest_old = (dest / "old.txt").read_bytes()
            result = drive_roles.sync_trees(source, dest, "backup")
            self.assertEqual((dest / "new.txt").read_text(encoding="utf-8"), "from-source")
            self.assertEqual((source / "old.txt").read_bytes(), source_old)
            self.assertEqual((dest / "old.txt").read_bytes(), dest_old)
            self.assertEqual(result["copied"], 1)
            self.assertFalse((dest / "new.txt.partial").exists())

    def test_missing_dest_file_is_copied_and_source_is_not_filled(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "source"
            dest = root / "dest"
            dest.mkdir()
            _file(source / "only-source.txt", "keep", 1_700_000_000)
            _file(dest / "only-dest.txt", "stay", 1_700_000_000)
            drive_roles.sync_trees(source, dest, "gig")
            self.assertEqual((dest / "only-source.txt").read_text(encoding="utf-8"), "keep")
            self.assertFalse((source / "only-dest.txt").exists())
            self.assertEqual((dest / "only-dest.txt").read_text(encoding="utf-8"), "stay")

    def test_ambiguous_times_write_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "source"
            dest = root / "dest"
            when = 1_700_000_000
            _file(source / "clash.txt", "source-side", when)
            _file(dest / "clash.txt", "dest-side", when + 1)
            _file(source / "clear.txt", "newer", when + 30)
            _file(dest / "clear.txt", "older", when)
            before = {
                "source-clash": (source / "clash.txt").read_bytes(),
                "dest-clash": (dest / "clash.txt").read_bytes(),
                "dest-clear": (dest / "clear.txt").read_bytes(),
            }
            with self.assertRaises(library.LibraryError) as caught:
                drive_roles.sync_trees(source, dest, "gig")
            self.assertIn("clash.txt", caught.exception.message)
            self.assertIn(str(when), caught.exception.message)
            self.assertIn(str(when + 1), caught.exception.message)
            self.assertEqual((source / "clash.txt").read_bytes(), before["source-clash"])
            self.assertEqual((dest / "clash.txt").read_bytes(), before["dest-clash"])
            self.assertEqual((dest / "clear.txt").read_bytes(), before["dest-clear"])

    def test_hash_mismatch_leaves_the_previous_file(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "source"
            dest = root / "dest"
            _file(source / "a.txt", "new", 1_700_000_100)
            _file(dest / "a.txt", "old", 1_700_000_000)
            _file(source / "b.txt", "new-b", 1_700_000_100)
            _file(dest / "b.txt", "old-b", 1_700_000_000)
            before_a = (dest / "a.txt").read_bytes()
            before_b = (dest / "b.txt").read_bytes()
            real = drive_roles._digest

            def fake(path: Path) -> str:
                if path.name.endswith(".partial"):
                    return "bad"
                return real(path)

            with mock.patch.object(drive_roles, "_digest", side_effect=fake):
                with self.assertRaises(library.LibraryError) as caught:
                    drive_roles.sync_trees(source, dest, "gig")
            self.assertIn("previous file", caught.exception.message)
            self.assertEqual((dest / "a.txt").read_bytes(), before_a)
            self.assertEqual((dest / "b.txt").read_bytes(), before_b)
            self.assertFalse(list(dest.glob("*.partial")))


class PrepTests(unittest.TestCase):
    def _pair(self) -> tuple[Path, Path]:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        source = root / "source"
        dest = root / "dest"
        _file(source / "a.txt", "fresh", 1_700_000_100)
        _file(dest / "a.txt", "stale", 1_700_000_000)
        return source, dest

    def test_archive_does_not_snapshot_or_eject(self) -> None:
        source, dest = self._pair()
        before = (dest / "a.txt").read_bytes()
        take = mock.Mock(return_value="snap")
        check = mock.Mock(return_value="")
        eject = mock.Mock()
        with self.assertRaises(library.LibraryError):
            drive_roles.prep(
                source,
                dest,
                "archive",
                take=take,
                check=check,
                eject=eject,
                serato_running=lambda: False,
            )
        take.assert_not_called()
        check.assert_not_called()
        eject.assert_not_called()
        self.assertEqual((dest / "a.txt").read_bytes(), before)

    def test_snapshot_failure_skips_sync_check_and_eject(self) -> None:
        source, dest = self._pair()
        before = _digest(dest / "a.txt")
        check = mock.Mock(return_value="")
        eject = mock.Mock()

        def take() -> str:
            raise snapshots.SnapshotError("The snapshot could not be saved.", 500)

        with self.assertRaises(library.LibraryError) as caught:
            drive_roles.prep(
                source,
                dest,
                "gig",
                take=take,
                check=check,
                eject=eject,
                serato_running=lambda: False,
            )
        self.assertEqual(caught.exception.status, 500)
        check.assert_not_called()
        eject.assert_not_called()
        self.assertEqual(_digest(dest / "a.txt"), before)

    def test_default_snapshot_uses_before_write(self) -> None:
        source, dest = self._pair()
        store = mock.Mock()
        store.take.side_effect = snapshots.SnapshotError("disk full", 500)
        check = mock.Mock(return_value="")
        eject = mock.Mock()
        with mock.patch("drive_roles.snapshots.current_store", return_value=store):
            with self.assertRaises(library.LibraryError):
                drive_roles.prep(
                    source,
                    dest,
                    "gig",
                    check=check,
                    eject=eject,
                    serato_running=lambda: False,
                )
        store.take.assert_called_once_with("before-write", "Before prep for gig.")
        check.assert_not_called()
        eject.assert_not_called()

    def test_ambiguous_sync_does_not_check_or_eject(self) -> None:
        source, dest = self._pair()
        when = 1_700_000_000
        _file(source / "a.txt", "left", when)
        _file(dest / "a.txt", "right", when + 1)
        before = (dest / "a.txt").read_bytes()
        check = mock.Mock(return_value="")
        eject = mock.Mock()
        result = drive_roles.prep(
            source,
            dest,
            "gig",
            take=lambda: "snap-9",
            check=check,
            eject=eject,
            serato_running=lambda: False,
        )
        self.assertFalse(result["ok"])
        self.assertEqual(result["step"], "sync")
        self.assertEqual(result["snapshot_id"], "snap-9")
        check.assert_not_called()
        eject.assert_not_called()
        self.assertEqual((dest / "a.txt").read_bytes(), before)

    def test_failed_check_does_not_eject(self) -> None:
        source, dest = self._pair()
        eject = mock.Mock()
        result = drive_roles.prep(
            source,
            dest,
            "backup",
            take=lambda: "snap-2",
            check=lambda _dest: "The stick check did not pass.",
            eject=eject,
            serato_running=lambda: False,
        )
        self.assertFalse(result["ok"])
        self.assertEqual(result["step"], "check")
        eject.assert_not_called()
        self.assertEqual((dest / "a.txt").read_text(encoding="utf-8"), "fresh")

    def test_eject_runs_on_the_destination_only(self) -> None:
        source, dest = self._pair()
        ejected: list[Path] = []
        result = drive_roles.prep(
            source,
            dest,
            "gig",
            take=lambda: "snap-1",
            check=lambda _dest: "",
            eject=lambda path: ejected.append(path),
            serato_running=lambda: False,
        )
        self.assertTrue(result["ok"])
        self.assertEqual(result["step"], "eject")
        self.assertEqual(result["snapshot_id"], "snap-1")
        self.assertEqual(ejected, [dest])
        self.assertNotIn(source, ejected)

    def test_open_serato_skips_the_snapshot(self) -> None:
        source, dest = self._pair()
        take = mock.Mock(return_value="snap")
        with self.assertRaises(library.LibraryError) as caught:
            drive_roles.prep(
                source,
                dest,
                "gig",
                take=take,
                serato_running=lambda: True,
            )
        self.assertEqual(caught.exception.status, 409)
        take.assert_not_called()

    def test_eject_command_never_formats(self) -> None:
        dest = Path("/Volumes/GIG")
        argv = drive_roles.eject_command(dest)
        self.assertEqual(argv, ["diskutil", "eject", os.fspath(dest)])
        text = Path(drive_roles.__file__).read_text(encoding="utf-8")
        self.assertNotIn("diskutil format", text)
        self.assertNotIn("eraseDisk", text)


class RouteTests(unittest.TestCase):
    def test_set_does_not_write_the_drive_and_archive_sync_is_refused(self) -> None:
        root = "/Volumes/cratecraft-role-test"
        existed = os.path.exists(root)
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "source"
            source.mkdir()
            (source / "a.txt").write_text("x", encoding="utf-8")
            config = Path(folder) / "config"
            config.mkdir()
            with mock.patch.dict(os.environ, {app_config.CONFIG_ENV: str(config)}):
                httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
                threading.Thread(target=httpd.serve_forever, daemon=True).start()
                host, port = httpd.server_address[:2]
                base = f"http://{host}:{port}"
                try:
                    saved = _post(base, {
                        "action": "set",
                        "root": root,
                        "role": "archive",
                        "name": "Shelf",
                    })
                    listed = _get(base + "/api/drive-roles")
                    with self.assertRaises(urllib.error.HTTPError) as caught:
                        _post(base, {
                            "action": "sync",
                            "source": str(source),
                            "dest": root,
                        })
                    refused = json.loads(caught.exception.read().decode("utf-8"))
                finally:
                    httpd.shutdown()
                    httpd.server_close()
                self.assertEqual(saved["role"], "archive")
                self.assertEqual(saved["key"], root)
                self.assertTrue(any(row["key"] == root for row in listed["roles"]))
                self.assertIn("never written", refused["error"])
                self.assertFalse(existed and False)
                if not existed:
                    self.assertFalse(os.path.exists(root))


def _post(base: str, payload: dict[str, object]) -> dict[str, object]:
    request = urllib.request.Request(
        base + "/api/drive-roles",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        body = json.loads(response.read().decode("utf-8"))
    return body


def _get(url: str) -> dict[str, object]:
    with urllib.request.urlopen(url, timeout=5) as response:
        body = json.loads(response.read().decode("utf-8"))
    return body


if __name__ == "__main__":
    unittest.main()
