"""rekordbox 7.3 stick database snapshots and official restore order.

The files are synthetic. Nothing here opens a person's Serato library,
a real USB stick, or a Pioneer Application Support folder.
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import app_config
import error_codes
import stick_rekordbox
from library import LibraryError


def _write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def _stick(root: Path, *, sync: bool = True, hidden: bool = False) -> Path:
    pioneer = ".PIONEER" if hidden else "PIONEER"
    folder = root / pioneer / "rekordbox"
    _write(folder / "export.pdb", b"pdb-one")
    _write(folder / "exportExt.pdb", b"ext-one")
    _write(folder / "exportLibrary.db", b"lib-one")
    if sync:
        _write(folder / "exportSyncCore.db", b"sync-one")
        _write(folder / "exportSyncCore.db-wal", b"wal-one")
        _write(folder / "exportSyncCore.db-shm", b"shm-one")
    return root


def _stamp(folder: Path) -> dict[str, bytes]:
    found: dict[str, bytes] = {}
    if not folder.is_dir():
        return found
    for path in folder.rglob("*"):
        if path.is_file():
            found[str(path.relative_to(folder))] = path.read_bytes()
    return found


class PathTests(unittest.TestCase):
    """Windows and macOS PreMerge paths, and hidden PIONEER folders."""

    def test_mac_and_windows_premerge_paths(self) -> None:
        home = Path("/Users/dj")
        mac = stick_rekordbox.premerge_root(platform="darwin", home=home)
        self.assertEqual(
            mac,
            home / "Library/Application Support/Pioneer/rekordbox6/DeviceLibBackupPreMerge",
        )
        win = stick_rekordbox.premerge_root(
            platform="win32",
            home=Path("C:/Users/dj"),
            appdata="C:/Users/dj/AppData/Roaming",
        )
        self.assertEqual(
            win,
            Path("C:/Users/dj/AppData/Roaming") / "Pioneer/rekordbox6/DeviceLibBackupPreMerge",
        )

    def test_hidden_pioneer_folder_is_found(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            stick = _stick(Path(raw) / "stick", hidden=True)
            report = stick_rekordbox.status(str(stick), premerge=Path(raw) / "none")
            self.assertEqual(report["status"], "ready")
            names = [row["name"] for row in report["files"]]  # type: ignore[union-attr]
            self.assertEqual(names[:3], list(stick_rekordbox.EXPORT_NAMES))


class SnapshotTests(unittest.TestCase):
    """Four-file snapshot, missing sync file, unmounted drive, shortcuts."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.config = self.root / "config"
        self.config.mkdir()
        self._cfg = mock.patch.object(app_config, "config_dir", return_value=self.config)
        self._cfg.start()
        self.addCleanup(self._cfg.stop)

    def test_full_four_file_snapshot_does_not_write_the_stick(self) -> None:
        stick = _stick(self.root / "GIG")
        before = _stamp(stick)
        report = stick_rekordbox.snapshot(str(stick))
        self.assertTrue(report["written"])
        self.assertTrue(report["verified"])
        self.assertFalse(report["audio_covered"])
        copied = {row["name"] for row in report["copied"]}  # type: ignore[union-attr]
        self.assertEqual(
            copied,
            {
                "export.pdb",
                "exportExt.pdb",
                "exportLibrary.db",
                "exportSyncCore.db",
                "exportSyncCore.db-wal",
                "exportSyncCore.db-shm",
            },
        )
        self.assertEqual(_stamp(stick), before)
        saved = stick_rekordbox.snapshot_root() / stick_rekordbox.drive_key(stick.resolve())
        self.assertTrue(any(saved.rglob("export.pdb")))

    def test_stick_with_no_sync_file_still_snapshots_the_three_exports(self) -> None:
        stick = _stick(self.root / "NOSYNC", sync=False)
        report = stick_rekordbox.snapshot(str(stick))
        copied = {row["name"] for row in report["copied"]}  # type: ignore[union-attr]
        self.assertEqual(copied, set(stick_rekordbox.EXPORT_NAMES))
        self.assertFalse(report["has_sync"])

    def test_unmounted_drive_is_not_connected(self) -> None:
        missing = self.root / "unplugged"
        report = stick_rekordbox.status(str(missing), premerge=self.root / "none")
        self.assertEqual(report["status"], "not_connected")
        self.assertTrue(report["missing_drive"])
        self.assertFalse(report["written"])
        with self.assertRaises(LibraryError) as caught:
            stick_rekordbox.snapshot(str(missing))
        self.assertEqual(caught.exception.status, 409)

    def test_shortcut_stick_is_refused_and_left_alone(self) -> None:
        real = _stick(self.root / "real")
        link = self.root / "alias"
        link.symlink_to(real)
        before = _stamp(real)
        report = stick_rekordbox.status(str(link), premerge=self.root / "none")
        self.assertEqual(report["status"], "shortcut")
        with self.assertRaises(LibraryError):
            stick_rekordbox.snapshot(str(link))
        self.assertEqual(_stamp(real), before)

    def test_null_byte_and_escape_paths_are_refused(self) -> None:
        report = stick_rekordbox.status("stick\x00/PIONEER", premerge=self.root / "none")
        self.assertEqual(report["status"], "not_connected")
        self.assertFalse(report["written"])
        with self.assertRaises(LibraryError):
            stick_rekordbox.snapshot("stick\x00/PIONEER")
        escaped = stick_rekordbox.status(str(self.root / "GIG" / ".." / "GIG"), premerge=self.root / "none")
        self.assertIn(escaped["status"], {"ready", "not_connected", "no_rekordbox"})

    def test_before_write_skips_a_stick_with_no_rekordbox_files(self) -> None:
        stick = self.root / "serato-only"
        (stick / "_Serato_").mkdir(parents=True)
        self.assertEqual(stick_rekordbox.snapshot_before_write(str(stick)), "")
        self.assertFalse(stick_rekordbox.snapshot_root().exists())


class RestoreTests(unittest.TestCase):
    """Official order, cancel, PreMerge opt-in, rollback, undo, apps closed."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.config = self.root / "config"
        self.config.mkdir()
        self._cfg = mock.patch.object(app_config, "config_dir", return_value=self.config)
        self._cfg.start()
        self.addCleanup(self._cfg.stop)
        self.stick = _stick(self.root / "GIG")
        self.folder = self.stick / "PIONEER" / "rekordbox"
        stick_rekordbox.snapshot(str(self.stick))
        _write(self.folder / "export.pdb", b"pdb-new")
        _write(self.folder / "exportExt.pdb", b"ext-new")
        _write(self.folder / "exportLibrary.db", b"lib-new")
        _write(self.folder / "exportSyncCore.db", b"sync-new")

    def _restore(self, **kwargs: object) -> dict[str, object]:
        defaults: dict[str, object] = {
            "confirm": True,
            "serato_running": lambda: False,
            "rekordbox_open": lambda: False,
            "take": lambda: "lib-snap",
        }
        defaults.update(kwargs)
        return stick_rekordbox.restore(str(self.stick), **defaults)  # type: ignore[arg-type]

    def test_restore_deletes_sync_then_puts_the_three_files_back(self) -> None:
        order: list[str] = []
        real_unlink = Path.unlink
        real_replace = Path.replace

        def tracking_unlink(self_path: Path, *args: object, **kwargs: object) -> None:
            order.append(f"delete:{self_path.name}")
            real_unlink(self_path, *args, **kwargs)

        def tracking_replace(self_path: Path, target: Path) -> Path:
            order.append(f"restore:{Path(target).name}")
            return real_replace(self_path, target)

        with mock.patch.object(Path, "unlink", tracking_unlink), mock.patch.object(
            Path, "replace", tracking_replace
        ):
            report = self._restore()
        self.assertTrue(report["written"])
        self.assertTrue(report["verified"])
        self.assertEqual(report["order"], ["delete_sync", "restore_exports"])
        self.assertEqual((self.folder / "export.pdb").read_bytes(), b"pdb-one")
        self.assertEqual((self.folder / "exportExt.pdb").read_bytes(), b"ext-one")
        self.assertEqual((self.folder / "exportLibrary.db").read_bytes(), b"lib-one")
        self.assertFalse((self.folder / "exportSyncCore.db").exists())
        self.assertFalse((self.folder / "exportSyncCore.db-wal").exists())
        self.assertFalse((self.folder / "exportSyncCore.db-shm").exists())
        delete_at = next(i for i, item in enumerate(order) if item.startswith("delete:exportSyncCore"))
        restore_at = next(i for i, item in enumerate(order) if item.startswith("restore:export.pdb"))
        self.assertLess(delete_at, restore_at)
        self.assertFalse(report["audio_covered"])

    def test_cancelled_restore_leaves_the_stick(self) -> None:
        before = _stamp(self.stick)
        report = stick_rekordbox.restore(
            str(self.stick),
            confirm=False,
            serato_running=lambda: False,
            rekordbox_open=lambda: False,
            take=lambda: "lib-snap",
        )
        self.assertTrue(report["preview"])
        self.assertFalse(report["written"])
        self.assertEqual(_stamp(self.stick), before)

    def test_premerge_is_opt_in_and_never_written(self) -> None:
        premerge = self.root / "DeviceLibBackupPreMerge"
        dated = premerge / "2026-12-01 120000"
        _write(dated / "export.pdb", b"pdb-pre")
        _write(dated / "exportExt.pdb", b"ext-pre")
        _write(dated / "exportLibrary.db", b"lib-pre")
        before = _stamp(premerge)
        status = stick_rekordbox.status(str(self.stick), premerge=premerge)
        self.assertTrue(status["premerge_available"])
        self.assertEqual(status["default_source"], "snapshot")
        self.assertFalse(status["premerge"]["default"])  # type: ignore[index]
        preview = stick_rekordbox.preview_restore(
            str(self.stick),
            source="snapshot",
            premerge=premerge,
        )
        self.assertEqual(preview["source"], "snapshot")
        report = stick_rekordbox.restore(
            str(self.stick),
            confirm=True,
            source="premerge",
            premerge_folder=dated.name,
            premerge=premerge,
            serato_running=lambda: False,
            rekordbox_open=lambda: False,
            take=lambda: "lib-snap",
        )
        self.assertTrue(report["written"])
        self.assertEqual((self.folder / "export.pdb").read_bytes(), b"pdb-pre")
        self.assertEqual(_stamp(premerge), before)

    def test_premerge_path_escape_is_refused(self) -> None:
        premerge = self.root / "DeviceLibBackupPreMerge"
        premerge.mkdir()
        outsider = self.root / "outside"
        outsider.mkdir()
        with self.assertRaises(LibraryError):
            stick_rekordbox.restore(
                str(self.stick),
                confirm=True,
                source="premerge",
                premerge_folder="../outside",
                premerge=premerge,
                serato_running=lambda: False,
                rekordbox_open=lambda: False,
                take=lambda: "lib-snap",
            )
        self.assertEqual((self.folder / "export.pdb").read_bytes(), b"pdb-new")

    def test_failed_read_back_puts_the_stick_back(self) -> None:
        before = _stamp(self.folder)
        with mock.patch.object(stick_rekordbox, "_read_back", side_effect=LibraryError(stick_rekordbox.VERIFY_FAILED, 409)):
            with self.assertRaises(LibraryError) as caught:
                self._restore()
        self.assertEqual(caught.exception.message, stick_rekordbox.VERIFY_FAILED)
        self.assertEqual(_stamp(self.folder), before)

    def _assert_restore_put_back(self, before: dict[str, bytes], outside: Path | None = None) -> None:
        self.assertEqual((self.folder / "export.pdb").read_bytes(), b"changed")
        self.assertEqual((self.folder / "exportSyncCore.db").read_bytes(), b"sync-new")
        self.assertEqual((self.folder / "exportSyncCore.db-wal").read_bytes(), before["exportSyncCore.db-wal"])
        self.assertEqual((self.folder / "exportSyncCore.db-shm").read_bytes(), before["exportSyncCore.db-shm"])
        if outside is not None:
            self.assertEqual(outside.read_bytes(), b"keep-me")

    def test_restore_partial_symlink_puts_the_sync_files_back(self) -> None:
        _write(self.folder / "export.pdb", b"changed")
        before = _stamp(self.folder)
        outside = self.root / "outside-restore"
        outside.write_bytes(b"keep-me")
        partial = self.folder / ".export.pdb.partial"
        partial.symlink_to(outside)
        with self.assertRaises(LibraryError) as caught:
            self._restore()
        self.assertEqual(caught.exception.message, stick_rekordbox.VERIFY_FAILED)
        self.assertNotIn("Nothing was written", caught.exception.message)
        self._assert_restore_put_back(before, outside)
        self.assertFalse(partial.is_symlink())

    def test_restore_broken_partial_symlink_puts_the_sync_files_back(self) -> None:
        _write(self.folder / "export.pdb", b"changed")
        before = _stamp(self.folder)
        partial = self.folder / ".export.pdb.partial"
        partial.symlink_to(self.root / "missing-outside")
        with self.assertRaises(LibraryError) as caught:
            self._restore()
        self.assertEqual(caught.exception.message, stick_rekordbox.VERIFY_FAILED)
        self.assertNotIn("Nothing was written", caught.exception.message)
        self._assert_restore_put_back(before)
        self.assertFalse((self.root / "missing-outside").exists())

    def test_restore_partial_folder_puts_the_sync_files_back(self) -> None:
        _write(self.folder / "export.pdb", b"changed")
        before = _stamp(self.folder)
        partial = self.folder / ".export.pdb.partial"
        partial.mkdir()
        with self.assertRaises(LibraryError) as caught:
            self._restore()
        self.assertEqual(caught.exception.message, stick_rekordbox.VERIFY_FAILED)
        self.assertNotIn("Nothing was written", caught.exception.message)
        self._assert_restore_put_back(before)
        self.assertTrue((self.folder / "export.pdb").is_file())
        self.assertTrue(partial.is_dir())

    def test_restore_reports_when_rollback_cannot_finish(self) -> None:
        real = stick_rekordbox._put_undo_one

        def fail_sync(folder: Path, rekordbox: Path, name: str) -> None:
            if name.startswith("exportSyncCore"):
                raise OSError("sync restore blocked")
            real(folder, rekordbox, name)

        with mock.patch.object(
            stick_rekordbox,
            "_read_back",
            side_effect=LibraryError(stick_rekordbox.VERIFY_FAILED, 409),
        ), mock.patch.object(stick_rekordbox, "_put_undo_one", side_effect=fail_sync):
            with self.assertRaises(LibraryError) as caught:
                self._restore()
        self.assertEqual(caught.exception.message, stick_rekordbox.PUT_BACK_INCOMPLETE)
        self.assertNotIn("Nothing was written", caught.exception.message)
        self.assertNotEqual(caught.exception.message, stick_rekordbox.VERIFY_FAILED)

    def test_undo_puts_the_pre_restore_bytes_back(self) -> None:
        report = self._restore()
        undo_id = str(report["undo_id"])
        stick_rekordbox.undo(
            str(self.stick),
            undo_id,
            confirm=True,
            serato_running=lambda: False,
            rekordbox_open=lambda: False,
        )
        self.assertEqual((self.folder / "export.pdb").read_bytes(), b"pdb-new")
        self.assertEqual((self.folder / "exportSyncCore.db").read_bytes(), b"sync-new")

    def test_snapshot_id_cannot_leave_the_snapshot_folder(self) -> None:
        before = _stamp(self.stick)
        with self.assertRaises(LibraryError):
            stick_rekordbox.restore(
                str(self.stick),
                confirm=True,
                snapshot_id="../outside",
                serato_running=lambda: False,
                rekordbox_open=lambda: False,
                take=lambda: "lib-snap",
            )
        self.assertEqual(_stamp(self.stick), before)

    def test_restore_refuses_while_serato_or_rekordbox_is_open(self) -> None:
        before = _stamp(self.stick)
        with self.assertRaises(LibraryError) as serato:
            self._restore(serato_running=lambda: True)
        self.assertEqual(serato.exception.status, 409)
        with self.assertRaises(LibraryError) as rekordbox:
            self._restore(rekordbox_open=lambda: True)
        self.assertEqual(rekordbox.exception.status, 409)
        self.assertEqual(_stamp(self.stick), before)

    def test_fresh_snapshot_runs_before_restore(self) -> None:
        taken: list[str] = []

        def take() -> str:
            taken.append("take")
            self.assertEqual((self.folder / "export.pdb").read_bytes(), b"pdb-new")
            return "lib-snap"

        report = self._restore(take=take)
        self.assertEqual(taken, ["take"])
        self.assertEqual(report["library_snapshot_id"], "lib-snap")

    def test_corrupt_snapshot_is_refused_before_the_stick_is_written(self) -> None:
        remembered = stick_rekordbox.status(str(self.stick))["snapshot_id"]
        folder = (
            stick_rekordbox.snapshot_root()
            / stick_rekordbox.drive_key(self.stick.resolve())
            / str(remembered)
        )
        (folder / "export.pdb").write_bytes(b"pdb-corrupt")
        before = _stamp(self.stick)
        with self.assertRaises(LibraryError) as caught:
            self._restore()
        self.assertEqual(caught.exception.message, stick_rekordbox.SNAPSHOT_INCOMPLETE)
        self.assertEqual(_stamp(self.stick), before)
        self.assertEqual((self.folder / "export.pdb").read_bytes(), b"pdb-new")

    def test_missing_manifest_is_incomplete_not_a_missing_snapshot(self) -> None:
        remembered = stick_rekordbox.status(str(self.stick))["snapshot_id"]
        folder = (
            stick_rekordbox.snapshot_root()
            / stick_rekordbox.drive_key(self.stick.resolve())
            / str(remembered)
        )
        (folder / "manifest.json").unlink()
        before = _stamp(self.stick)
        with self.assertRaises(LibraryError) as caught:
            self._restore()
        self.assertEqual(caught.exception.message, stick_rekordbox.SNAPSHOT_INCOMPLETE)
        self.assertNotEqual(caught.exception.message, stick_rekordbox.NEEDS_SNAPSHOT)
        self.assertEqual(_stamp(self.stick), before)

    def test_restore_reads_a_snapshot_when_config_dir_is_a_symlink(self) -> None:
        real = self.root / "real-config"
        real.mkdir()
        link = self.root / "config-link"
        link.symlink_to(real)
        with mock.patch.object(app_config, "config_dir", return_value=link):
            stick_rekordbox.snapshot(str(self.stick))
            preview = stick_rekordbox.preview_restore(str(self.stick))
            self.assertTrue(preview["ready"])
            report = self._restore()
        self.assertTrue(report["written"])
        self.assertEqual((self.folder / "export.pdb").read_bytes(), b"pdb-new")

    def test_same_second_snapshots_get_distinct_ids(self) -> None:
        first = stick_rekordbox.snapshot(str(self.stick))
        second = stick_rekordbox.snapshot(str(self.stick))
        self.assertNotEqual(first["snapshot_id"], second["snapshot_id"])
        root = stick_rekordbox.snapshot_root() / stick_rekordbox.drive_key(self.stick.resolve())
        self.assertTrue((root / str(first["snapshot_id"])).is_dir())
        self.assertTrue((root / str(second["snapshot_id"])).is_dir())


class SingleFormatTests(unittest.TestCase):
    """A Device Library stick with export.pdb and exportExt.pdb can restore."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.config = self.root / "config"
        self.config.mkdir()
        self._cfg = mock.patch.object(app_config, "config_dir", return_value=self.config)
        self._cfg.start()
        self.addCleanup(self._cfg.stop)
        self.stick = self.root / "DEVICE"
        folder = self.stick / "PIONEER" / "rekordbox"
        _write(folder / "export.pdb", b"pdb-one")
        _write(folder / "exportExt.pdb", b"ext-one")
        self.folder = folder

    def test_single_format_snapshot_restores_present_files_and_removes_absent(self) -> None:
        report = stick_rekordbox.snapshot(str(self.stick))
        copied = {row["name"] for row in report["copied"]}  # type: ignore[union-attr]
        self.assertEqual(copied, {"export.pdb", "exportExt.pdb"})
        saved = (
            stick_rekordbox.snapshot_root()
            / stick_rekordbox.drive_key(self.stick.resolve())
            / str(report["snapshot_id"])
        )
        manifest = json.loads((saved / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["present"], ["export.pdb", "exportExt.pdb"])
        self.assertIn("exportLibrary.db", manifest["absent"])
        _write(self.folder / "export.pdb", b"pdb-new")
        _write(self.folder / "exportExt.pdb", b"ext-new")
        _write(self.folder / "exportLibrary.db", b"lib-later")
        _write(self.folder / "exportLibrary.db-wal", b"wal-later")
        _write(self.folder / "exportLibrary.db-shm", b"shm-later")
        preview = stick_rekordbox.preview_restore(str(self.stick))
        self.assertTrue(preview["ready"])
        self.assertEqual(preview["restore_files"], ["export.pdb", "exportExt.pdb"])
        self.assertEqual(preview["remove_files"], ["exportLibrary.db"])
        restored = stick_rekordbox.restore(
            str(self.stick),
            confirm=True,
            serato_running=lambda: False,
            rekordbox_open=lambda: False,
            take=lambda: "lib-snap",
        )
        self.assertTrue(restored["written"])
        self.assertTrue(restored["verified"])
        self.assertEqual((self.folder / "export.pdb").read_bytes(), b"pdb-one")
        self.assertEqual((self.folder / "exportExt.pdb").read_bytes(), b"ext-one")
        self.assertFalse((self.folder / "exportLibrary.db").exists())
        self.assertFalse((self.folder / "exportLibrary.db-wal").exists())
        self.assertFalse((self.folder / "exportLibrary.db-shm").exists())

    def test_library_wal_is_snapshotted_and_cleared_when_absent(self) -> None:
        _write(self.folder / "exportLibrary.db", b"lib-one")
        _write(self.folder / "exportLibrary.db-wal", b"wal-one")
        _write(self.folder / "exportLibrary.db-shm", b"shm-one")
        stick_rekordbox.snapshot(str(self.stick))
        _write(self.folder / "exportLibrary.db", b"lib-new")
        _write(self.folder / "exportLibrary.db-wal", b"wal-new")
        restored = stick_rekordbox.restore(
            str(self.stick),
            confirm=True,
            serato_running=lambda: False,
            rekordbox_open=lambda: False,
            take=lambda: "lib-snap",
        )
        self.assertTrue(restored["verified"])
        self.assertEqual((self.folder / "exportLibrary.db").read_bytes(), b"lib-one")
        self.assertEqual((self.folder / "exportLibrary.db-wal").read_bytes(), b"wal-one")
        self.assertEqual((self.folder / "exportLibrary.db-shm").read_bytes(), b"shm-one")


class WiringTests(unittest.TestCase):
    """Routes, catalogs, write policy, and docs name the new path."""

    def test_error_codes_and_catalogs(self) -> None:
        root = Path(__file__).resolve().parents[1]
        english = json.loads((root / "locales" / "en.json").read_text(encoding="utf-8"))
        spanish = json.loads((root / "locales" / "es.json").read_text(encoding="utf-8"))
        self.assertEqual(
            error_codes.ERROR_CODES[stick_rekordbox.CHOOSE_STICK],
            "stick_rekordbox_source",
        )
        self.assertEqual(
            error_codes.ERROR_CODES[stick_rekordbox.SNAPSHOT_INCOMPLETE],
            "stick_rekordbox_incomplete",
        )
        self.assertEqual(
            error_codes.ERROR_CODES[stick_rekordbox.PUT_BACK_INCOMPLETE],
            "stick_rekordbox_put_back_incomplete",
        )
        self.assertEqual(
            english["error.stick_rekordbox_put_back_incomplete"],
            stick_rekordbox.PUT_BACK_INCOMPLETE,
        )
        self.assertNotEqual(
            spanish["error.stick_rekordbox_put_back_incomplete"],
            english["error.stick_rekordbox_put_back_incomplete"],
        )
        self.assertEqual(english["error.stick_rekordbox_source"], stick_rekordbox.CHOOSE_STICK)
        self.assertEqual(
            english["error.stick_rekordbox_incomplete"],
            stick_rekordbox.SNAPSHOT_INCOMPLETE,
        )
        self.assertEqual(english["stickRekordbox.audio"], stick_rekordbox._audio_note())
        self.assertNotEqual(spanish["stickRekordbox.audio"], english["stickRekordbox.audio"])
        self.assertNotEqual(
            spanish["tooltip.stickRekordboxRestore"],
            english["tooltip.stickRekordboxRestore"],
        )

    def test_docs_and_guides_name_the_route(self) -> None:
        root = Path(__file__).resolve().parents[1]
        architecture = (root / "docs" / "architecture.md").read_text(encoding="utf-8")
        agents = (root / "AGENTS.md").read_text(encoding="utf-8")
        self.assertEqual(agents, (root / "CLAUDE.md").read_text(encoding="utf-8"))
        self.assertIn("`/api/stick-rekordbox`", architecture)
        self.assertIn("`/api/stick-rekordbox`", agents)
        self.assertIn("stick_rekordbox.py", agents)
        wiki = (root / "docs" / "wiki" / "Rekordbox-Stick.md").read_text(encoding="utf-8")
        self.assertIn("Audio files are not copied or restored", wiki)
        self.assertIn("DeviceLibBackupPreMerge", wiki)

    def test_http_status_does_not_open_the_library(self) -> None:
        import threading
        import urllib.request
        from http.server import ThreadingHTTPServer
        from urllib.parse import quote, urlencode

        import library
        import server

        with tempfile.TemporaryDirectory() as raw:
            stick = _stick(Path(raw) / "stick")
            httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
            thread = threading.Thread(target=httpd.serve_forever, daemon=True)
            thread.start()
            self.addCleanup(httpd.shutdown)
            self.addCleanup(httpd.server_close)
            host, port = httpd.server_address[:2]
            old = library.MASTER
            library.MASTER = Path(raw) / "absent.sqlite"
            try:
                query = urlencode({"drive": str(stick)}, quote_via=quote)
                with urllib.request.urlopen(
                    f"http://{host}:{port}/api/stick-rekordbox?{query}",
                    timeout=10,
                ) as response:
                    self.assertEqual(response.status, 200)
                    body = json.loads(response.read().decode("utf-8"))
            finally:
                library.MASTER = old
            self.assertEqual(body["status"], "ready")
            self.assertFalse(body["audio_covered"])


class ExportWriteSyncTests(unittest.TestCase):
    """Writing export.pdb or exportLibrary.db drops leftover sync files."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.config = self.root / "config"
        self.config.mkdir()
        patch = mock.patch.dict(os.environ, {app_config.CONFIG_ENV: str(self.config)})
        patch.start()
        self.addCleanup(patch.stop)
        self.stick = _stick(self.root / "stick")
        self.folder = self.stick / "PIONEER" / "rekordbox"
        self.library = self.root / "master.sqlite"
        self.library.write_bytes(b"library-bytes")

    def _write(self, **kwargs: object) -> dict[str, object]:
        return stick_rekordbox.write_export_databases(
            str(self.stick),
            confirm=True,
            serato_running=lambda: False,
            rekordbox_open=lambda: False,
            take=lambda: "lib-snap",
            **kwargs,  # type: ignore[arg-type]
        )

    def test_write_pdb_removes_leftover_sync_and_keeps_other_exports(self) -> None:
        before_ext = (self.folder / "exportExt.pdb").read_bytes()
        before_lib = (self.folder / "exportLibrary.db").read_bytes()
        preview = stick_rekordbox.write_export_databases(
            str(self.stick),
            export_pdb=b"pdb-two",
            confirm=False,
        )
        self.assertIs(preview["preview"], True)
        self.assertIs(preview["written"], False)
        self.assertEqual((self.folder / "export.pdb").read_bytes(), b"pdb-one")
        self.assertTrue((self.folder / "exportSyncCore.db").is_file())
        result = self._write(export_pdb=b"pdb-two")
        self.assertIs(result["written"], True)
        self.assertEqual((self.folder / "export.pdb").read_bytes(), b"pdb-two")
        self.assertEqual((self.folder / "exportExt.pdb").read_bytes(), before_ext)
        self.assertEqual((self.folder / "exportLibrary.db").read_bytes(), before_lib)
        self.assertFalse((self.folder / "exportSyncCore.db").exists())
        self.assertFalse((self.folder / "exportSyncCore.db-wal").exists())
        self.assertFalse((self.folder / "exportSyncCore.db-shm").exists())
        report = " ".join(str(line) for line in result["loss_report"])
        self.assertIn("exportSyncCore.db was removed", report)
        self.assertIn("rekordbox 7.3", report)
        self.assertIn("unverified", report)
        self.assertEqual(self.library.read_bytes(), b"library-bytes")
        undo_id = str(result["undo_id"])
        undone = stick_rekordbox.undo(
            str(self.stick),
            undo_id,
            confirm=True,
            serato_running=lambda: False,
            rekordbox_open=lambda: False,
        )
        self.assertIs(undone["written"], True)
        self.assertEqual((self.folder / "export.pdb").read_bytes(), b"pdb-one")
        self.assertEqual((self.folder / "exportSyncCore.db").read_bytes(), b"sync-one")
        self.assertEqual((self.folder / "exportSyncCore.db-wal").read_bytes(), b"wal-one")
        self.assertEqual((self.folder / "exportSyncCore.db-shm").read_bytes(), b"shm-one")

    def test_write_pdb_without_a_sync_file_keeps_export_databases(self) -> None:
        stick = _stick(self.root / "plain", sync=False)
        folder = stick / "PIONEER" / "rekordbox"
        before_ext = (folder / "exportExt.pdb").read_bytes()
        before_lib = (folder / "exportLibrary.db").read_bytes()
        result = stick_rekordbox.write_export_databases(
            str(stick),
            export_pdb=b"pdb-two",
            confirm=True,
            serato_running=lambda: False,
            rekordbox_open=lambda: False,
            take=lambda: "lib-snap",
        )
        self.assertIs(result["written"], True)
        self.assertEqual(result["removed"], [])
        self.assertEqual((folder / "export.pdb").read_bytes(), b"pdb-two")
        self.assertEqual((folder / "exportExt.pdb").read_bytes(), before_ext)
        self.assertEqual((folder / "exportLibrary.db").read_bytes(), before_lib)
        self.assertFalse((folder / "exportSyncCore.db").exists())
        report = " ".join(str(line) for line in result["loss_report"])
        self.assertNotIn("was removed", report)

    def test_onelibrary_bytes_are_refused(self) -> None:
        with self.assertRaises(LibraryError) as caught:
            self._write(export_library=b"lib-two")
        self.assertEqual(caught.exception.message, stick_rekordbox.NO_ONELIBRARY)
        self.assertEqual((self.folder / "exportLibrary.db").read_bytes(), b"lib-one")
        self.assertTrue((self.folder / "exportSyncCore.db").is_file())

    def test_hidden_pioneer_and_missing_confirm_do_not_write(self) -> None:
        stick = _stick(self.root / "hidden", hidden=True)
        folder = stick / ".PIONEER" / "rekordbox"
        refused = stick_rekordbox.write_export_databases(
            str(stick),
            export_pdb=b"pdb-two",
            confirm=False,
        )
        self.assertIs(refused["written"], False)
        self.assertEqual((folder / "export.pdb").read_bytes(), b"pdb-one")
        written = stick_rekordbox.write_export_databases(
            str(stick),
            export_pdb=b"pdb-two",
            confirm=True,
            serato_running=lambda: False,
            rekordbox_open=lambda: False,
            take=lambda: "lib-snap",
        )
        self.assertIs(written["written"], True)
        self.assertEqual((folder / "export.pdb").read_bytes(), b"pdb-two")
        self.assertFalse((folder / "exportSyncCore.db").exists())

    def test_apps_open_or_missing_bytes_leave_the_stick(self) -> None:
        with self.assertRaises(LibraryError) as missing:
            stick_rekordbox.write_export_databases(
                str(self.stick),
                confirm=True,
                serato_running=lambda: False,
                rekordbox_open=lambda: False,
                take=lambda: "lib-snap",
            )
        self.assertEqual(missing.exception.message, stick_rekordbox.NEEDS_EXPORT_BYTES)
        with self.assertRaises(LibraryError) as serato:
            stick_rekordbox.write_export_databases(
                str(self.stick),
                export_pdb=b"pdb-two",
                confirm=True,
                serato_running=lambda: True,
                rekordbox_open=lambda: False,
                take=lambda: "lib-snap",
            )
        self.assertEqual(serato.exception.message, stick_rekordbox.SERATO_RUNNING)
        self.assertEqual((self.folder / "export.pdb").read_bytes(), b"pdb-one")
        self.assertTrue((self.folder / "exportSyncCore.db").is_file())

    def test_sync_shortcut_is_refused_before_the_export_changes(self) -> None:
        sync = self.folder / "exportSyncCore.db"
        sync.unlink()
        outside = self.root / "outside-sync"
        outside.write_bytes(b"secret")
        sync.symlink_to(outside)
        with self.assertRaises(LibraryError) as caught:
            self._write(export_pdb=b"pdb-two")
        self.assertEqual(caught.exception.message, stick_rekordbox.SHORTCUT)
        self.assertEqual((self.folder / "export.pdb").read_bytes(), b"pdb-one")
        self.assertEqual(outside.read_bytes(), b"secret")

    def test_partial_symlink_does_not_write_outside_the_stick(self) -> None:
        outside = self.root / "outside-pdb"
        outside.write_bytes(b"keep-me")
        partial = self.folder / ".export.pdb.partial"
        partial.symlink_to(outside)
        with self.assertRaises(LibraryError):
            self._write(export_pdb=b"pdb-two")
        self.assertEqual(outside.read_bytes(), b"keep-me")
        self.assertEqual((self.folder / "export.pdb").read_bytes(), b"pdb-one")
        self.assertTrue((self.folder / "exportSyncCore.db").is_file())
        if partial.is_symlink() or partial.exists():
            partial.unlink()
        result = self._write(export_pdb=b"pdb-two")
        outside.write_bytes(b"keep-me")
        partial.symlink_to(outside)
        undone = stick_rekordbox.undo(
            str(self.stick),
            str(result["undo_id"]),
            confirm=True,
            serato_running=lambda: False,
            rekordbox_open=lambda: False,
        )
        self.assertIs(undone["written"], True)
        self.assertEqual(outside.read_bytes(), b"keep-me")
        self.assertEqual((self.folder / "export.pdb").read_bytes(), b"pdb-one")
        self.assertEqual((self.folder / "exportSyncCore.db").read_bytes(), b"sync-one")

    def test_write_rollback_puts_sync_back_when_partial_becomes_a_symlink(self) -> None:
        outside = self.root / "outside-write-rollback"
        outside.write_bytes(b"keep-me")

        def fail_after_symlink(*_args: object, **_kwargs: object) -> None:
            partial = self.folder / ".export.pdb.partial"
            if not partial.is_symlink():
                if partial.exists():
                    partial.unlink()
                partial.symlink_to(outside)
            raise LibraryError(stick_rekordbox.EXPORT_WRITE_FAILED, 409)

        with mock.patch.object(
            stick_rekordbox,
            "_read_back_export_write",
            side_effect=fail_after_symlink,
        ):
            with self.assertRaises(LibraryError) as caught:
                self._write(export_pdb=b"pdb-two")
        self.assertEqual(caught.exception.message, stick_rekordbox.EXPORT_WRITE_FAILED)
        self.assertNotIn("Nothing was written", caught.exception.message)
        self.assertEqual(outside.read_bytes(), b"keep-me")
        self.assertEqual((self.folder / "export.pdb").read_bytes(), b"pdb-one")
        self.assertEqual((self.folder / "exportSyncCore.db").read_bytes(), b"sync-one")
        self.assertEqual((self.folder / "exportSyncCore.db-wal").read_bytes(), b"wal-one")
        self.assertEqual((self.folder / "exportSyncCore.db-shm").read_bytes(), b"shm-one")

    def test_uppercase_export_pdb_keeps_one_spelling(self) -> None:
        upper = self.folder / "EXPORT.PDB"
        (self.folder / "export.pdb").rename(upper)
        result = self._write(export_pdb=b"pdb-two")
        self.assertIs(result["written"], True)
        names = sorted(
            path.name
            for path in self.folder.iterdir()
            if path.name.casefold() == "export.pdb"
        )
        self.assertEqual(len(names), 1)
        self.assertEqual((self.folder / names[0]).read_bytes(), b"pdb-two")
        self.assertFalse((self.folder / "exportSyncCore.db").exists())
        undone = stick_rekordbox.undo(
            str(self.stick),
            str(result["undo_id"]),
            confirm=True,
            serato_running=lambda: False,
            rekordbox_open=lambda: False,
        )
        self.assertIs(undone["written"], True)
        names = sorted(
            path.name
            for path in self.folder.iterdir()
            if path.name.casefold() == "export.pdb"
        )
        self.assertEqual(len(names), 1)
        self.assertEqual((self.folder / names[0]).read_bytes(), b"pdb-one")

    def test_docs_keep_the_playlist_claim_unverified(self) -> None:
        root = Path(__file__).resolve().parents[1]
        for rel in (
            "docs/architecture.md",
            "docs/wiki/Rekordbox-Stick.md",
            "docs/guide/rekordbox-stick.md",
            "docs/wiki/USB-Stick-Presets.md",
            "docs/guide/usb-stick-presets.md",
        ):
            text = (root / rel).read_text(encoding="utf-8")
            self.assertIn("unverified", text)
            self.assertIn("exportSyncCore.db", text)


if __name__ == "__main__":
    unittest.main()
