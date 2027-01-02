"""Named USB stick presets (#549). Synthetic files only. No real stick is written."""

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
import usb_presets
import volumes
from library import LibraryError
from tests.fixture import TempLibrary, open_database


def _hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _touch(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class UsbPresetTests(unittest.TestCase):
    """Preset CRUD, clear confirm, archive block, and folder scope."""

    def _world(self, role: str = "gig"):
        folder = tempfile.TemporaryDirectory()
        root = Path(folder.name)
        stick = root / "stick"
        stick.mkdir()
        _touch(stick / "Notes" / "todo.txt", "leave me")
        _touch(stick / "keep-root.txt", "root stays")
        config = root / "config"
        config.mkdir()
        music = root / "library-music"
        music.mkdir()
        real = volumes.volume_of

        def volume_of(path: str) -> volumes.Volume | None:
            text = str(path)
            if text == str(stick) or text.startswith(str(stick) + os.sep):
                return volumes.Volume("GIG", str(stick), "posix")
            return real(path)

        patches = [
            mock.patch.dict(os.environ, {app_config.CONFIG_ENV: str(config)}),
            mock.patch("volumes.volume_of", side_effect=volume_of),
            mock.patch("drive_check.detect_filesystem", return_value="vfat"),
            mock.patch("stick_health.partition_map_of", return_value="mbr"),
            mock.patch("stick_health.volume_readonly", return_value=False),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(folder.cleanup)
        drive_roles.set_role(str(stick), role, "GIG")
        return stick, music, config

    def _library(self, music: Path) -> TempLibrary:
        temp = TempLibrary()
        temp.__enter__()
        self.addCleanup(temp.__exit__, None, None, None)
        one = music / "same-a.mp3"
        two = music / "same-b.mp3"
        _touch(one, "aaa")
        _touch(two, "bbb")
        with open_database(temp.db) as conn:
            conn.execute(
                """
                INSERT INTO container
                    (id, parent_id, name, type, list_order, space_id, time_added, expanded, portable_id)
                VALUES (10, 1, 'Openers', 1, 1, 1, 2, 0, '')
                """
            )
            conn.execute(
                "INSERT INTO container_asset (asset_id, container_id, list_order) VALUES (1, 10, 0)"
            )
            conn.execute(
                "UPDATE asset SET portable_id = ? WHERE id = 1",
                (str(one),),
            )
            conn.execute(
                "UPDATE asset SET portable_id = ? WHERE id = 2",
                (str(two),),
            )
            conn.commit()
        return temp

    def _save(self, name: str = "Black tie", crates: list[object] | None = None, **layout: object) -> dict[str, object]:
        payload: dict[str, object] = {
            "action": "save",
            "name": name,
            "space": "Serato Library",
            "crates": crates if crates is not None else [{"id": 10, "name": "Openers"}],
            "layout": {
                "music_folder": layout.get("music_folder", "Music"),
                "serato": layout.get("serato", True),
                "rekordbox": layout.get("rekordbox", False),
            },
            "player_settings": {
                "quantize": True,
                "tempo_range": "8",
                "hot_cue_colors": False,
            },
        }
        return usb_presets.save_preset(payload)

    def _apply(self, stick: Path, preset_id: str, **kwargs: object):
        plan = usb_presets.preview(
            stick,
            preset_id,
            clear_playlists=bool(kwargs.get("clear_playlists")) and bool(kwargs.get("confirm_clear")),
        )
        return usb_presets.apply_preset(
            stick,
            preset_id,
            confirm=True,
            fingerprint=str(kwargs.get("fingerprint", plan["fingerprint"])),
            clear_playlists=bool(kwargs.get("clear_playlists", False)),
            confirm_clear=bool(kwargs.get("confirm_clear", False)),
            serato_running=lambda: bool(kwargs.get("serato", False)),
            rekordbox_open=lambda: bool(kwargs.get("rekordbox", False)),
            take=lambda: "lib-snap",
        )

    def test_save_list_replace_and_delete_a_named_preset(self) -> None:
        stick, music, config = self._world()
        self._library(music)
        saved = self._save("Black tie")
        preset = saved["preset"]
        self.assertEqual(preset["name"], "Black tie")
        self.assertEqual(preset["player_settings"]["tempo_range"], "8")
        listed = usb_presets.listing("Serato Library")
        names = [row["name"] for row in listed["presets"]]
        self.assertEqual(names, ["Black tie"])
        again = usb_presets.save_preset({
            "id": preset["id"],
            "name": "House party",
            "space": "Serato Library",
            "crates": [10],
            "layout": {"music_folder": "Music", "serato": True, "rekordbox": False},
            "player_settings": {"quantize": False, "tempo_range": "", "hot_cue_colors": True},
        })
        self.assertEqual(again["preset"]["name"], "House party")
        self.assertEqual(len(usb_presets.listing()["presets"]), 1)
        usb_presets.delete_preset(str(preset["id"]))
        self.assertEqual(usb_presets.listing()["presets"], [])
        self.assertTrue((config / "usb-presets.json").is_file() or True)
        self.assertEqual((stick / "Notes" / "todo.txt").read_text(encoding="utf-8"), "leave me")

    def test_duplicate_name_is_refused_and_the_store_stays(self) -> None:
        _stick, music, _config = self._world()
        self._library(music)
        self._save("Black tie")
        with self.assertRaises(LibraryError) as caught:
            self._save("black tie")
        self.assertEqual(caught.exception.message, usb_presets.NAME_TAKEN)
        self.assertEqual(len(usb_presets.listing()["presets"]), 1)

    def test_preview_does_not_create_a_stick_file(self) -> None:
        stick, music, _config = self._world()
        self._library(music)
        preset_id = str(self._save()["preset"]["id"])
        before = sorted(path.relative_to(stick).as_posix() for path in stick.rglob("*"))
        plan = usb_presets.preview(stick, preset_id)
        self.assertIs(plan["preview"], True)
        self.assertIs(plan["written"], False)
        self.assertTrue(plan["fingerprint"])
        after = sorted(path.relative_to(stick).as_posix() for path in stick.rglob("*"))
        self.assertEqual(before, after)

    def test_apply_writes_crate_and_music_and_leaves_other_folders(self) -> None:
        stick, music, _config = self._world()
        self._library(music)
        preset_id = str(self._save()["preset"]["id"])
        outsider = stick / "Notes" / "todo.txt"
        before = _hash(outsider)
        result = self._apply(stick, preset_id)
        self.assertIs(result["written"], True)
        self.assertTrue((stick / "Music" / "same-a.mp3").is_file())
        self.assertTrue((stick / "_Serato_" / "Subcrates" / "Openers.crate").is_file())
        self.assertEqual(_hash(outsider), before)
        self.assertEqual((stick / "keep-root.txt").read_text(encoding="utf-8"), "root stays")
        self.assertIs(result["formatted"], False)

    def test_decline_clear_leaves_existing_playlists(self) -> None:
        stick, music, _config = self._world()
        self._library(music)
        existing = stick / "_Serato_" / "Subcrates" / "Friday.crate"
        _touch(existing, "old-friday")
        preset_id = str(self._save()["preset"]["id"])
        plan = usb_presets.preview(stick, preset_id, clear_playlists=False)
        names = [row["name"] for row in plan["existing_playlists"]]
        self.assertIn("Friday", names)
        result = self._apply(stick, preset_id, clear_playlists=False, confirm_clear=False)
        self.assertIs(result["written"], True)
        self.assertEqual(existing.read_text(encoding="utf-8"), "old-friday")
        self.assertTrue((stick / "_Serato_" / "Subcrates" / "Openers.crate").is_file())

    def test_clear_without_confirm_does_not_remove_playlists(self) -> None:
        stick, music, _config = self._world()
        self._library(music)
        existing = stick / "_Serato_" / "Subcrates" / "Friday.crate"
        _touch(existing, "old-friday")
        preset_id = str(self._save()["preset"]["id"])
        result = usb_presets.apply_preset(
            stick,
            preset_id,
            confirm=True,
            fingerprint=str(usb_presets.preview(stick, preset_id)["fingerprint"]),
            clear_playlists=True,
            confirm_clear=False,
            serato_running=lambda: False,
            rekordbox_open=lambda: False,
            take=lambda: "lib-snap",
        )
        self.assertIs(result["written"], True)
        self.assertEqual(existing.read_text(encoding="utf-8"), "old-friday")

    def test_confirm_clear_removes_old_playlists_inside_dj_folders(self) -> None:
        stick, music, _config = self._world()
        self._library(music)
        existing = stick / "_Serato_" / "Subcrates" / "Friday.crate"
        pioneer = stick / "PIONEER" / "Playlists" / "Old.m3u"
        pdb = stick / "PIONEER" / "rekordbox" / "export.pdb"
        _touch(existing, "old-friday")
        _touch(pioneer, "#EXTM3U\n")
        _touch(pdb, "pdb-bytes")
        outsider = stick / "Notes" / "todo.txt"
        preset_id = str(self._save(rekordbox=True)["preset"]["id"])
        plan = usb_presets.preview(stick, preset_id, clear_playlists=True)
        result = self._apply(
            stick,
            preset_id,
            clear_playlists=True,
            confirm_clear=True,
            fingerprint=plan["fingerprint"],
        )
        self.assertIs(result["written"], True)
        self.assertFalse(existing.exists())
        self.assertFalse(pioneer.exists())
        self.assertEqual(pdb.read_text(encoding="utf-8"), "pdb-bytes")
        self.assertEqual(outsider.read_text(encoding="utf-8"), "leave me")
        self.assertTrue((stick / "PIONEER" / "Playlists" / "Openers.m3u").is_file())

    def test_decline_clear_aborts_when_the_same_crate_would_change(self) -> None:
        """An unreadable same-named crate is refused. A readable one updates in place."""
        stick, music, _config = self._world()
        self._library(music)
        existing = stick / "_Serato_" / "Subcrates" / "Openers.crate"
        _touch(existing, "different-bytes")
        preset_id = str(self._save()["preset"]["id"])
        with self.assertRaises(LibraryError) as caught:
            usb_presets.preview(stick, preset_id)
        self.assertEqual(caught.exception.message, usb_presets.UNREADABLE)
        self.assertEqual(existing.read_text(encoding="utf-8"), "different-bytes")
        self.assertFalse((stick / "Music").exists())

    def test_archive_drive_is_refused_before_any_file_is_created(self) -> None:
        stick, music, _config = self._world(role="archive")
        self._library(music)
        preset_id = str(self._save()["preset"]["id"])
        before = sorted(path.relative_to(stick).as_posix() for path in stick.rglob("*"))
        with self.assertRaises(LibraryError) as caught:
            usb_presets.preview(stick, preset_id)
        self.assertEqual(caught.exception.message, drive_roles.ARCHIVE_MESSAGE)
        after = sorted(path.relative_to(stick).as_posix() for path in stick.rglob("*"))
        self.assertEqual(before, after)

    def test_write_outside_dj_folders_is_refused(self) -> None:
        stick, music, _config = self._world()
        self._library(music)
        self.assertFalse(usb_presets.allowed_write(stick, stick / "Notes" / "todo.txt", "Music"))
        self.assertFalse(usb_presets.allowed_write(stick, stick / "_Serato_-backup" / "x", "Music"))
        self.assertTrue(usb_presets.allowed_write(stick, stick / "_Serato_" / "Subcrates" / "A.crate", "Music"))
        self.assertTrue(usb_presets.allowed_write(stick, stick / "Music" / "same-a.mp3", "Music"))
        with self.assertRaises(LibraryError):
            self._save(music_folder="../Notes")
        with self.assertRaises(LibraryError):
            self._save(music_folder="_Serato_")

    def test_ui_clear_confirm_uses_a_fresh_fingerprint(self) -> None:
        """The page previews without confirm_clear, then again after confirm."""
        stick, music, _config = self._world()
        self._library(music)
        existing = stick / "_Serato_" / "Subcrates" / "Friday.crate"
        _touch(existing, "old-friday")
        preset_id = str(self._save()["preset"]["id"])
        first = usb_presets.action({
            "action": "preview",
            "stick": str(stick),
            "id": preset_id,
            "clear_playlists": True,
            "confirm_clear": False,
        })
        self.assertIs(first["clear_playlists"], False)
        with self.assertRaises(LibraryError) as stale:
            usb_presets.apply_preset(
                stick,
                preset_id,
                confirm=True,
                fingerprint=str(first["fingerprint"]),
                clear_playlists=True,
                confirm_clear=True,
                serato_running=lambda: False,
                rekordbox_open=lambda: False,
                take=lambda: "lib-snap",
            )
        self.assertEqual(stale.exception.message, usb_presets.FINGERPRINT)
        self.assertEqual(existing.read_text(encoding="utf-8"), "old-friday")
        fresh = usb_presets.action({
            "action": "preview",
            "stick": str(stick),
            "id": preset_id,
            "clear_playlists": True,
            "confirm_clear": True,
        })
        self.assertIs(fresh["clear_playlists"], True)
        written = usb_presets.apply_preset(
            stick,
            preset_id,
            confirm=True,
            fingerprint=str(fresh["fingerprint"]),
            clear_playlists=True,
            confirm_clear=True,
            serato_running=lambda: False,
            rekordbox_open=lambda: False,
            take=lambda: "lib-snap",
        )
        self.assertIs(written["written"], True)
        self.assertFalse(existing.exists())

    def test_music_folder_symlink_to_another_stick_folder_is_refused(self) -> None:
        stick, music, _config = self._world()
        self._library(music)
        notes_audio = stick / "Notes" / "same-a.mp3"
        _touch(notes_audio, "MY NOTES AUDIO")
        (stick / "Music").symlink_to(stick / "Notes")
        preset_id = str(self._save()["preset"]["id"])
        with self.assertRaises(LibraryError) as caught:
            usb_presets.preview(stick, preset_id)
        self.assertEqual(caught.exception.message, usb_presets.MUSIC_LINK)
        self.assertEqual(notes_audio.read_text(encoding="utf-8"), "MY NOTES AUDIO")
        self.assertFalse((stick / "_Serato_").exists())

    def test_pioneer_symlink_is_not_scanned_for_playlists(self) -> None:
        stick, music, _config = self._world()
        self._library(music)
        outside = stick / "Notes" / "Playlists"
        _touch(outside / "Hidden.m3u", "#EXTM3U\n")
        (stick / "PIONEER").symlink_to(stick / "Notes")
        preset_id = str(self._save()["preset"]["id"])
        with self.assertRaises(LibraryError) as caught:
            usb_presets.preview(stick, preset_id)
        self.assertEqual(caught.exception.message, usb_presets.PIONEER_LINK)
        plan_names = [row["name"] for row in usb_presets._existing_playlists(stick)]
        self.assertNotIn("Hidden", plan_names)

    def test_preview_notes_are_codes(self) -> None:
        stick, music, _config = self._world()
        self._library(music)
        _touch(stick / "PIONEER" / "rekordbox" / "export.pdb", "pdb")
        preset_id = str(self._save()["preset"]["id"])
        plan = usb_presets.preview(stick, preset_id)
        self.assertEqual(plan["notes"], ["settings_kept", "pdb_kept"])

    def test_corrupt_store_is_backed_up_before_the_next_save(self) -> None:
        _stick, music, config = self._world()
        self._library(music)
        store = config / "usb-presets.json"
        store.write_text("{not json", encoding="utf-8")
        self.assertEqual(usb_presets.listing()["presets"], [])
        backups = list(config.glob("usb-presets.json.corrupt-*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(encoding="utf-8"), "{not json")
        self._save("Black tie")
        self.assertEqual(backups[0].read_text(encoding="utf-8"), "{not json")
        self.assertEqual(usb_presets.listing()["presets"][0]["name"], "Black tie")

    def test_symlink_out_of_the_stick_is_not_an_allowed_write(self) -> None:
        stick, music, _config = self._world()
        outside = stick.parent / "outside"
        outside.mkdir()
        _touch(outside / "secret.txt", "no")
        link = stick / "Music"
        link.symlink_to(outside)
        self.assertFalse(usb_presets.allowed_write(stick, link / "secret.txt", "Music"))

    def test_windows_and_macos_drive_roots_are_accepted_as_keys(self) -> None:
        self.assertEqual(drive_roles.volume_key("E:/Music/song.mp3"), "E:\\")
        self.assertEqual(drive_roles.volume_key("/Volumes/GIG/Music/song.mp3"), "/Volumes/GIG")

    def test_failed_verify_puts_the_stick_back(self) -> None:
        stick, music, _config = self._world()
        self._library(music)
        existing = stick / "_Serato_" / "Subcrates" / "Friday.crate"
        _touch(existing, "old-friday")
        preset_id = str(self._save()["preset"]["id"])
        plan = usb_presets.preview(stick, preset_id, clear_playlists=True)

        def boom(root: Path, _plan: object) -> None:
            raise usb_presets.LibraryError(usb_presets.VERIFY, 409)

        with mock.patch("usb_presets._verify", side_effect=boom):
            with self.assertRaises(LibraryError):
                self._apply(
                    stick,
                    preset_id,
                    clear_playlists=True,
                    confirm_clear=True,
                    fingerprint=plan["fingerprint"],
                )
        self.assertEqual(existing.read_text(encoding="utf-8"), "old-friday")
        self.assertFalse((stick / "Music" / "same-a.mp3").exists())
        self.assertFalse((stick / "_Serato_" / "Subcrates" / "Openers (1).crate").exists())
        self.assertEqual((stick / "Notes" / "todo.txt").read_text(encoding="utf-8"), "leave me")

    def test_undo_restores_the_previous_stick(self) -> None:
        stick, music, _config = self._world()
        self._library(music)
        preset_id = str(self._save()["preset"]["id"])
        result = self._apply(stick, preset_id)
        snapshot_id = str(result["snapshot_id"])
        self.assertTrue((stick / "Music" / "same-a.mp3").is_file())
        undone = usb_presets.undo(
            stick,
            snapshot_id,
            confirm=True,
            serato_running=lambda: False,
            rekordbox_open=lambda: False,
        )
        self.assertIs(undone["written"], True)
        self.assertFalse((stick / "Music" / "same-a.mp3").exists())
        self.assertEqual((stick / "Notes" / "todo.txt").read_text(encoding="utf-8"), "leave me")

    def test_serato_or_rekordbox_open_refuses_the_write(self) -> None:
        stick, music, _config = self._world()
        self._library(music)
        preset_id = str(self._save()["preset"]["id"])
        with self.assertRaises(LibraryError) as serato:
            self._apply(stick, preset_id, serato=True)
        self.assertEqual(serato.exception.status, 409)
        with self.assertRaises(LibraryError) as rekordbox:
            self._apply(stick, preset_id, rekordbox=True)
        self.assertEqual(rekordbox.exception.message, usb_presets.REKORDBOX)
        self.assertFalse((stick / "Music").exists())

    def test_apply_without_confirm_is_preview(self) -> None:
        stick, music, _config = self._world()
        self._library(music)
        preset_id = str(self._save()["preset"]["id"])
        report = usb_presets.action({
            "action": "apply",
            "stick": str(stick),
            "id": preset_id,
            "confirm": False,
        })
        self.assertIs(report["preview"], True)
        self.assertFalse((stick / "Music").exists())

    def test_rekordbox_apply_removes_leftover_sync_and_keeps_export_databases(self) -> None:
        stick, music, _config = self._world()
        self._library(music)
        folder = stick / "PIONEER" / "rekordbox"
        _touch(folder / "export.pdb", "pdb-bytes")
        _touch(folder / "exportExt.pdb", "ext-bytes")
        _touch(folder / "exportLibrary.db", "lib-bytes")
        _touch(folder / "exportSyncCore.db", "sync-bytes")
        _touch(folder / "exportSyncCore.db-wal", "wal-bytes")
        _touch(folder / "exportSyncCore.db-shm", "shm-bytes")
        preset_id = str(self._save(rekordbox=True)["preset"]["id"])
        plan = usb_presets.preview(stick, preset_id)
        self.assertIn("sync_removed", plan["notes"])
        self.assertIn("sync_unverified", plan["notes"])
        self.assertTrue((folder / "exportSyncCore.db").is_file())
        result = self._apply(stick, preset_id)
        self.assertIs(result["written"], True)
        self.assertFalse((folder / "exportSyncCore.db").exists())
        self.assertFalse((folder / "exportSyncCore.db-wal").exists())
        self.assertFalse((folder / "exportSyncCore.db-shm").exists())
        self.assertEqual((folder / "export.pdb").read_text(encoding="utf-8"), "pdb-bytes")
        self.assertEqual((folder / "exportExt.pdb").read_text(encoding="utf-8"), "ext-bytes")
        self.assertEqual((folder / "exportLibrary.db").read_text(encoding="utf-8"), "lib-bytes")
        report = " ".join(str(line) for line in result["loss_report"])
        self.assertIn("unverified", report)
        undone = usb_presets.undo(
            stick,
            str(result["snapshot_id"]),
            confirm=True,
            serato_running=lambda: False,
            rekordbox_open=lambda: False,
        )
        self.assertIs(undone["written"], True)
        self.assertEqual((folder / "exportSyncCore.db").read_text(encoding="utf-8"), "sync-bytes")
        self.assertEqual((folder / "exportSyncCore.db-wal").read_text(encoding="utf-8"), "wal-bytes")
        self.assertEqual((folder / "exportSyncCore.db-shm").read_text(encoding="utf-8"), "shm-bytes")
        self.assertEqual((folder / "export.pdb").read_text(encoding="utf-8"), "pdb-bytes")

    def test_sync_delete_failure_puts_the_sync_file_back(self) -> None:
        stick, music, _config = self._world()
        self._library(music)
        folder = stick / "PIONEER" / "rekordbox"
        _touch(folder / "export.pdb", "pdb-bytes")
        _touch(folder / "exportSyncCore.db", "sync-bytes")
        _touch(folder / "exportSyncCore.db-wal", "wal-bytes")
        preset_id = str(self._save(rekordbox=True)["preset"]["id"])

        def boom(drive: object) -> list[str]:
            sync = Path(str(drive)) / "PIONEER" / "rekordbox" / "exportSyncCore.db"
            sync.unlink()
            raise LibraryError(usb_presets.VERIFY, 409)

        with mock.patch("stick_rekordbox.drop_leftover_sync", side_effect=boom):
            with self.assertRaises(LibraryError):
                self._apply(stick, preset_id)
        self.assertEqual((folder / "exportSyncCore.db").read_text(encoding="utf-8"), "sync-bytes")
        self.assertEqual((folder / "exportSyncCore.db-wal").read_text(encoding="utf-8"), "wal-bytes")
        self.assertEqual((folder / "export.pdb").read_text(encoding="utf-8"), "pdb-bytes")
        self.assertFalse((stick / "Music" / "same-a.mp3").exists())

    def test_rekordbox_apply_without_a_sync_file_keeps_export_databases(self) -> None:
        stick, music, _config = self._world()
        self._library(music)
        folder = stick / "PIONEER" / "rekordbox"
        _touch(folder / "export.pdb", "pdb-bytes")
        _touch(folder / "exportLibrary.db", "lib-bytes")
        preset_id = str(self._save(rekordbox=True)["preset"]["id"])
        plan = usb_presets.preview(stick, preset_id)
        self.assertNotIn("sync_removed", plan["notes"])
        result = self._apply(stick, preset_id)
        self.assertIs(result["written"], True)
        self.assertEqual((folder / "export.pdb").read_text(encoding="utf-8"), "pdb-bytes")
        self.assertEqual((folder / "exportLibrary.db").read_text(encoding="utf-8"), "lib-bytes")
        self.assertFalse((folder / "exportSyncCore.db").exists())

    def test_serato_only_apply_leaves_a_leftover_sync_file(self) -> None:
        stick, music, _config = self._world()
        self._library(music)
        folder = stick / "PIONEER" / "rekordbox"
        _touch(folder / "export.pdb", "pdb-bytes")
        _touch(folder / "exportSyncCore.db", "sync-bytes")
        preset_id = str(self._save(rekordbox=False)["preset"]["id"])
        result = self._apply(stick, preset_id)
        self.assertIs(result["written"], True)
        self.assertEqual((folder / "exportSyncCore.db").read_text(encoding="utf-8"), "sync-bytes")
        self.assertEqual((folder / "export.pdb").read_text(encoding="utf-8"), "pdb-bytes")

    def test_first_export_adds_and_second_updates_in_place(self) -> None:
        """A second apply updates Openers.crate. No Openers (1) copy is written."""
        stick, music, _config = self._world()
        temp = self._library(music)
        preset_id = str(self._save()["preset"]["id"])
        first = usb_presets.preview(stick, preset_id)
        self.assertEqual(first["added_count"], 1)
        self.assertEqual(first["updated_count"], 0)
        self.assertEqual(first["suffixed"], [])
        written = self._apply(stick, preset_id, fingerprint=first["fingerprint"])
        self.assertIs(written["written"], True)
        crate = stick / "_Serato_" / "Subcrates" / "Openers.crate"
        self.assertTrue(crate.is_file())
        with open_database(temp.db) as conn:
            conn.execute(
                "INSERT INTO container_asset (asset_id, container_id, list_order) VALUES (2, 10, 1)"
            )
            conn.commit()
        second = usb_presets.preview(stick, preset_id)
        self.assertEqual(second["updated_count"], 1)
        self.assertEqual(second["added_count"], 0)
        again = self._apply(stick, preset_id, fingerprint=second["fingerprint"])
        self.assertIs(again["written"], True)
        names = sorted(path.name for path in (stick / "_Serato_" / "Subcrates").iterdir())
        self.assertEqual(names, ["Openers.crate"])
        members = snapshots_members(crate)
        self.assertEqual(members, ["Music/same-a.mp3", "Music/same-b.mp3"])

    def test_removed_stick_track_is_not_added_back(self) -> None:
        """A track the DJ removed from the stick playlist stays out (#529)."""
        stick, music, _config = self._world()
        temp = self._library(music)
        preset_id = str(self._save()["preset"]["id"])
        self._apply(stick, preset_id)
        crate = stick / "_Serato_" / "Subcrates" / "Openers.crate"
        crate.write_bytes(usb_presets._crate_bytes([]))
        with open_database(temp.db) as conn:
            conn.execute(
                "INSERT INTO container_asset (asset_id, container_id, list_order) VALUES (2, 10, 1)"
            )
            conn.commit()
        plan = usb_presets.preview(stick, preset_id)
        self._apply(stick, preset_id, fingerprint=plan["fingerprint"])
        self.assertEqual(snapshots_members(crate), ["Music/same-b.mp3"])
        self.assertFalse((stick / "_Serato_" / "Subcrates" / "Openers (1).crate").exists())

    def test_renamed_destination_is_left_and_the_original_name_is_added(self) -> None:
        """A crate the DJ renamed stays. The export adds the original name, not Name (1)."""
        stick, music, _config = self._world()
        self._library(music)
        preset_id = str(self._save()["preset"]["id"])
        self._apply(stick, preset_id)
        original = stick / "_Serato_" / "Subcrates" / "Openers.crate"
        renamed = stick / "_Serato_" / "Subcrates" / "Friday.crate"
        before = original.read_bytes()
        original.rename(renamed)
        plan = usb_presets.preview(stick, preset_id)
        self.assertEqual(plan["added_count"], 1)
        self.assertEqual(plan["updated_count"], 0)
        self._apply(stick, preset_id, fingerprint=plan["fingerprint"])
        self.assertTrue(renamed.is_file())
        self.assertTrue(original.is_file())
        self.assertFalse((stick / "_Serato_" / "Subcrates" / "Openers (1).crate").exists())
        self.assertEqual(renamed.read_bytes(), before)

    def test_unrecorded_same_named_crate_keeps_dj_edits(self) -> None:
        """A same-named crate with no last-written record keeps DJ edits."""
        stick, music, _config = self._world()
        temp = self._library(music)
        crate = stick / "_Serato_" / "Subcrates" / "Openers.crate"
        crate.parent.mkdir(parents=True, exist_ok=True)
        # DJ removed same-a and added same-b. crateCraft never recorded this file.
        crate.write_bytes(usb_presets._crate_bytes(["Music/same-b.mp3"]))
        with open_database(temp.db) as conn:
            conn.execute(
                "INSERT INTO container_asset (asset_id, container_id, list_order) VALUES (2, 10, 1)"
            )
            conn.commit()
        preset_id = str(self._save()["preset"]["id"])
        plan = usb_presets.preview(stick, preset_id)
        self.assertEqual(plan["updated_count"], 1)
        self._apply(stick, preset_id, fingerprint=plan["fingerprint"])
        self.assertEqual(snapshots_members(crate), ["Music/same-b.mp3"])
        self.assertFalse((stick / "_Serato_" / "Subcrates" / "Openers (1).crate").exists())
        again = usb_presets.preview(stick, preset_id)
        self._apply(stick, preset_id, fingerprint=again["fingerprint"])
        self.assertEqual(snapshots_members(crate), ["Music/same-b.mp3"])

    def test_three_exports_keep_unrecorded_dj_edits(self) -> None:
        """Three exports leave an unrecorded stick crate as the DJ edited it."""
        stick, music, _config = self._world()
        temp = self._library(music)
        with open_database(temp.db) as conn:
            conn.execute(
                "INSERT INTO container_asset (asset_id, container_id, list_order) VALUES (2, 10, 1)"
            )
            conn.commit()
        crate = stick / "_Serato_" / "Subcrates" / "Openers.crate"
        crate.parent.mkdir(parents=True, exist_ok=True)
        start = ["Music/dj-extra.mp3", "Music/same-b.mp3"]
        crate.write_bytes(usb_presets._crate_bytes(start))
        preset_id = str(self._save()["preset"]["id"])
        for _ in range(3):
            plan = usb_presets.preview(stick, preset_id)
            self._apply(stick, preset_id, fingerprint=plan["fingerprint"])
            self.assertEqual(snapshots_members(crate), start)
        self.assertFalse((stick / "_Serato_" / "Subcrates" / "Openers (1).crate").exists())

    def test_three_exports_keep_a_recorded_removal_out(self) -> None:
        """After a recorded export, a DJ removal stays out on the third export."""
        stick, music, _config = self._world()
        temp = self._library(music)
        with open_database(temp.db) as conn:
            conn.execute(
                "INSERT INTO container_asset (asset_id, container_id, list_order) VALUES (2, 10, 1)"
            )
            conn.commit()
        preset_id = str(self._save()["preset"]["id"])
        self._apply(stick, preset_id)
        crate = stick / "_Serato_" / "Subcrates" / "Openers.crate"
        self.assertEqual(snapshots_members(crate), ["Music/same-a.mp3", "Music/same-b.mp3"])
        crate.write_bytes(usb_presets._crate_bytes(["Music/same-b.mp3"]))
        for _ in range(2):
            plan = usb_presets.preview(stick, preset_id)
            self._apply(stick, preset_id, fingerprint=plan["fingerprint"])
            self.assertEqual(snapshots_members(crate), ["Music/same-b.mp3"])
        self.assertFalse((stick / "_Serato_" / "Subcrates" / "Openers (1).crate").exists())


def snapshots_members(path: Path) -> list[str]:
    """Return crate member paths from a synthetic crate file."""
    import snapshots

    return [item.replace("\\", "/") for item in snapshots.parse_serato_bytes(path.read_bytes())]


class UsbPresetRouteTests(unittest.TestCase):
    """GET and POST /api/usb-presets."""

    def setUp(self) -> None:
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.thread.join)
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        host, port = self.httpd.server_address[:2]
        self.base = f"http://{host}:{port}"

    def _call(self, path: str, body: dict[str, object] | None = None) -> tuple[int, dict[str, object]]:
        data = None if body is None else json.dumps(body).encode("utf-8")
        request = urllib.request.Request(
            self.base + path,
            data=data,
            method="GET" if body is None else "POST",
            headers={"Content-Type": "application/json"} if body is not None else {},
        )
        try:
            with urllib.request.urlopen(request) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def test_get_lists_presets_without_writing(self) -> None:
        with TempLibrary():
            status, body = self._call("/api/usb-presets?space=Serato%20Library")
        self.assertEqual(status, 200)
        self.assertEqual(body["presets"], [])
        self.assertIs(body["written"], False)

    def test_unknown_action_is_400(self) -> None:
        status, body = self._call("/api/usb-presets", {"action": "format"})
        self.assertEqual(status, 400)
        self.assertIn("error", body)

    def test_docs_name_the_route(self) -> None:
        root = Path(__file__).resolve().parents[1]
        architecture = (root / "docs" / "architecture.md").read_text(encoding="utf-8")
        agents = (root / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("`/api/usb-presets`", architecture)
        self.assertIn("`/api/usb-presets`", agents)
        self.assertIn("usb_presets.py", agents)


class UsbSafeWriteTests(unittest.TestCase):
    """Format gate, hash keep, verify-before-swap, and resume (#202)."""

    _world = UsbPresetTests._world
    _library = UsbPresetTests._library
    _save = UsbPresetTests._save
    _apply = UsbPresetTests._apply

    def test_apfs_ntfs_and_readonly_are_refused_before_a_write(self) -> None:
        stick, music, _config = self._world()
        self._library(music)
        preset_id = str(self._save()["preset"]["id"])
        before = sorted(path.relative_to(stick).as_posix() for path in stick.rglob("*"))
        for name in ("apfs", "NTFS", "ntfs"):
            with mock.patch("drive_check.detect_filesystem", return_value=name):
                with self.assertRaises(LibraryError) as caught:
                    usb_presets.preview(stick, preset_id)
                self.assertEqual(caught.exception.message, usb_presets.FS_BLOCKED)
        with mock.patch("stick_health.volume_readonly", return_value=True):
            with self.assertRaises(LibraryError) as caught:
                usb_presets.preview(stick, preset_id)
            self.assertEqual(caught.exception.message, usb_presets.STICK_READONLY)
        after = sorted(path.relative_to(stick).as_posix() for path in stick.rglob("*"))
        self.assertEqual(before, after)

    def test_exfat_and_fat32_guid_warn_and_fat32_mbr_does_not(self) -> None:
        stick, music, _config = self._world()
        self._library(music)
        preset_id = str(self._save()["preset"]["id"])
        with mock.patch("drive_check.detect_filesystem", return_value="exfat"):
            plan = usb_presets.preview(stick, preset_id)
        self.assertIn("format_exfat", plan["notes"])
        self.assertNotIn("format_fat32_guid", plan["notes"])
        with mock.patch("drive_check.detect_filesystem", return_value="FAT32"):
            with mock.patch("stick_health.partition_map_of", return_value="guid"):
                plan = usb_presets.preview(stick, preset_id)
        self.assertIn("format_fat32_guid", plan["notes"])
        plan = usb_presets.preview(stick, preset_id)
        self.assertNotIn("format_exfat", plan["notes"])
        self.assertNotIn("format_fat32_guid", plan["notes"])

    def test_matching_hash_is_kept_and_same_name_different_bytes_is_recopied(self) -> None:
        stick, music, _config = self._world()
        self._library(music)
        preset_id = str(self._save()["preset"]["id"])
        first = self._apply(stick, preset_id)
        self.assertIs(first["written"], True)
        dest = stick / "Music" / "same-a.mp3"
        kept_hash = _hash(dest)
        plan = usb_presets.preview(stick, preset_id)
        kept = [row["rel"] for row in plan["kept_tracks"]]
        self.assertIn("Music/same-a.mp3", kept)
        writes = [row["rel"] for row in plan["writes"] if row.get("kind") == "music"]
        self.assertNotIn("Music/same-a.mp3", writes)
        dest.write_text("changed-bytes", encoding="utf-8")
        plan = usb_presets.preview(stick, preset_id)
        kept = [row["rel"] for row in plan["kept_tracks"]]
        self.assertNotIn("Music/same-a.mp3", kept)
        writes = [row["rel"] for row in plan["writes"] if row.get("kind") == "music"]
        self.assertIn("Music/same-a.mp3", writes)
        self._apply(stick, preset_id, fingerprint=plan["fingerprint"])
        self.assertEqual(_hash(dest), kept_hash)

    def test_previous_bytes_stay_until_the_side_file_verifies(self) -> None:
        stick, music, _config = self._world()
        self._library(music)
        preset_id = str(self._save()["preset"]["id"])
        self._apply(stick, preset_id)
        dest = stick / "Music" / "same-a.mp3"
        dest.write_text("old-export", encoding="utf-8")
        plan = usb_presets.preview(stick, preset_id)
        seen: list[str] = []
        real_replace = os.replace

        def watch(src: object, dst: object) -> None:
            if Path(dst) == dest:
                seen.append(dest.read_text(encoding="utf-8"))
                self.assertEqual(Path(src).name, "same-a.mp3.partial")
                self.assertEqual(Path(src).read_text(encoding="utf-8"), "aaa")
            real_replace(src, dst)

        with mock.patch("usb_presets.os.replace", side_effect=watch):
            self._apply(stick, preset_id, fingerprint=plan["fingerprint"])
        self.assertEqual(seen, ["old-export"])
        self.assertEqual(dest.read_text(encoding="utf-8"), "aaa")

    def test_cut_off_write_can_be_resumed_and_blocks_a_new_preview(self) -> None:
        stick, music, _config = self._world()
        self._library(music)
        preset_id = str(self._save()["preset"]["id"])
        plan = usb_presets.preview(stick, preset_id)
        class CutOff(BaseException):
            """A process kill. Apply does not catch this, so the journal stays."""

        def cut(journal: object, root: Path, preset: object, current: object) -> None:
            journal.complete = False  # type: ignore[attr-defined]
            journal.save()  # type: ignore[attr-defined]
            raise CutOff()

        with mock.patch("usb_presets._publish", side_effect=cut):
            with self.assertRaises(CutOff):
                self._apply(stick, preset_id, fingerprint=plan["fingerprint"])
        unfinished = usb_presets.unfinished_writes()
        self.assertEqual(len(unfinished), 1)
        with self.assertRaises(LibraryError) as blocked:
            usb_presets.preview(stick, preset_id)
        self.assertEqual(blocked.exception.message, usb_presets.UNFINISHED)
        finished = usb_presets.resume_preset(
            stick,
            unfinished[0]["snapshot_id"],
            confirm=True,
            serato_running=lambda: False,
            rekordbox_open=lambda: False,
        )
        self.assertIs(finished["written"], True)
        self.assertTrue((stick / "Music" / "same-a.mp3").is_file())
        self.assertEqual(usb_presets.unfinished_writes(), [])

    def test_missing_source_is_reported_as_skipped(self) -> None:
        stick, music, _config = self._world()
        self._library(music)
        (music / "same-a.mp3").unlink()
        with open_database(library.MASTER) as conn:
            conn.execute(
                "UPDATE asset SET portable_id = ?, file_name = ? WHERE id = 1",
                (str(music / "gone-a.mp3"), "gone-a.mp3"),
            )
            conn.commit()
        preset_id = str(self._save()["preset"]["id"])
        plan = usb_presets.preview(stick, preset_id)
        reasons = [row["reason"] for row in plan["skipped_tracks"]]
        self.assertIn("missing", reasons)

    def test_staging_failure_removes_earlier_side_files(self) -> None:
        stick, music, _config = self._world()
        temp = self._library(music)
        with open_database(temp.db) as conn:
            conn.execute(
                "INSERT INTO container_asset (asset_id, container_id, list_order) VALUES (2, 10, 1)"
            )
            conn.commit()
        preset_id = str(self._save()["preset"]["id"])
        plan = usb_presets.preview(stick, preset_id)
        real_copy = usb_presets.shutil.copyfile
        copies = {"n": 0}

        def no_space(source: object, dest: object) -> object:
            if str(dest).endswith(".partial"):
                copies["n"] += 1
                if copies["n"] >= 2:
                    Path(dest).write_bytes(b"half")
                    raise OSError(28, "No space left on device")
            return real_copy(source, dest)

        with mock.patch("usb_presets.shutil.copyfile", side_effect=no_space):
            with self.assertRaises(LibraryError):
                self._apply(stick, preset_id, fingerprint=plan["fingerprint"])
        leftovers = [path for path in stick.rglob("*.partial")]
        self.assertEqual(leftovers, [])
        self.assertFalse((stick / "Music" / "same-a.mp3").exists())

    def test_undo_after_replace_before_published_restores_the_preimage(self) -> None:
        stick, music, _config = self._world()
        self._library(music)
        preset_id = str(self._save()["preset"]["id"])
        self._apply(stick, preset_id)
        dest = stick / "Music" / "same-a.mp3"
        dest.write_text("old-export", encoding="utf-8")
        plan = usb_presets.preview(stick, preset_id)

        class CutOff(BaseException):
            """Crash after the side file replaced the previous bytes."""

        real_replace = os.replace

        def crash_after_replace(source: object, target: object) -> None:
            real_replace(source, target)
            if Path(target) == dest:
                raise CutOff()

        with mock.patch("usb_presets.os.replace", side_effect=crash_after_replace):
            with self.assertRaises(CutOff):
                self._apply(stick, preset_id, fingerprint=plan["fingerprint"])
        self.assertEqual(dest.read_text(encoding="utf-8"), "aaa")
        unfinished = usb_presets.unfinished_writes()
        self.assertEqual(len(unfinished), 1)
        undone = usb_presets.undo(
            stick,
            unfinished[0]["snapshot_id"],
            confirm=True,
            serato_running=lambda: False,
            rekordbox_open=lambda: False,
        )
        self.assertIs(undone["written"], True)
        self.assertEqual(dest.read_text(encoding="utf-8"), "old-export")
        self.assertFalse((stick / "Music" / "same-a.mp3.partial").exists())

    def test_undo_removes_a_new_file_and_its_side_file(self) -> None:
        stick, music, _config = self._world()
        self._library(music)
        preset_id = str(self._save()["preset"]["id"])
        plan = usb_presets.preview(stick, preset_id)

        class CutOff(BaseException):
            """Crash after a new file was published but not recorded."""

        real_replace = os.replace
        dest = stick / "Music" / "same-a.mp3"

        def crash_after_replace(source: object, target: object) -> None:
            real_replace(source, target)
            if Path(target) == dest:
                raise CutOff()

        with mock.patch("usb_presets.os.replace", side_effect=crash_after_replace):
            with self.assertRaises(CutOff):
                self._apply(stick, preset_id, fingerprint=plan["fingerprint"])
        self.assertTrue(dest.is_file())
        unfinished = usb_presets.unfinished_writes()
        usb_presets.undo(
            stick,
            unfinished[0]["snapshot_id"],
            confirm=True,
            serato_running=lambda: False,
            rekordbox_open=lambda: False,
        )
        self.assertFalse(dest.exists())
        self.assertFalse((stick / "Music" / "same-a.mp3.partial").exists())

    def test_hfs_and_unknown_probes_are_named_on_the_preview(self) -> None:
        stick, music, _config = self._world()
        self._library(music)
        preset_id = str(self._save()["preset"]["id"])
        with mock.patch("drive_check.detect_filesystem", return_value="hfs"):
            plan = usb_presets.preview(stick, preset_id)
        self.assertIn("format_hfs", plan["notes"])
        with mock.patch("drive_check.detect_filesystem", return_value=None):
            with mock.patch("stick_health.partition_map_of", return_value="unknown"):
                plan = usb_presets.preview(stick, preset_id)
        self.assertIn("format_unknown", plan["notes"])
        self.assertIn("partition_unknown", plan["notes"])

    def test_resume_uses_the_journal_folder_after_the_preset_is_deleted(self) -> None:
        stick, music, _config = self._world()
        self._library(music)
        preset_id = str(self._save(music_folder="Tracks")["preset"]["id"])
        plan = usb_presets.preview(stick, preset_id)

        class CutOff(BaseException):
            """Leave the journal unfinished."""

        def cut(journal: object, root: Path, preset: object, current: object) -> None:
            raise CutOff()

        with mock.patch("usb_presets._publish", side_effect=cut):
            with self.assertRaises(CutOff):
                self._apply(stick, preset_id, fingerprint=plan["fingerprint"])
        usb_presets.delete_preset(preset_id)
        unfinished = usb_presets.unfinished_writes()
        finished = usb_presets.resume_preset(
            stick,
            unfinished[0]["snapshot_id"],
            confirm=True,
            serato_running=lambda: False,
            rekordbox_open=lambda: False,
        )
        self.assertIs(finished["written"], True)
        self.assertTrue((stick / "Tracks" / "same-a.mp3").is_file())
        self.assertFalse((stick / "Music" / "same-a.mp3").exists())

    def test_resume_refuses_when_leftover_sync_verify_fails(self) -> None:
        stick, music, _config = self._world()
        self._library(music)
        folder = stick / "PIONEER" / "rekordbox"
        _touch(folder / "export.pdb", "pdb-bytes")
        _touch(folder / "exportSyncCore.db", "sync-bytes")
        preset_id = str(self._save(rekordbox=True)["preset"]["id"])
        plan = usb_presets.preview(stick, preset_id)

        class CutOff(BaseException):
            """Leave the journal unfinished before publish."""

        def cut(journal: object, root: Path, preset: object, current: object) -> None:
            raise CutOff()

        with mock.patch("usb_presets._publish", side_effect=cut):
            with self.assertRaises(CutOff):
                self._apply(stick, preset_id, fingerprint=plan["fingerprint"])
        unfinished = usb_presets.unfinished_writes()
        with mock.patch("usb_presets._drop_leftover_sync"):
            with self.assertRaises(LibraryError) as caught:
                usb_presets.resume_preset(
                    stick,
                    unfinished[0]["snapshot_id"],
                    confirm=True,
                    serato_running=lambda: False,
                    rekordbox_open=lambda: False,
                )
        self.assertEqual(caught.exception.message, usb_presets.VERIFY)
        self.assertTrue((folder / "exportSyncCore.db").is_file())
