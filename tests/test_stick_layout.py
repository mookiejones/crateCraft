"""Rebuild a blank stick from the last good layout (#203). Synthetic files only."""

from __future__ import annotations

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
import never_export
import server
import stick_layout
import usb_presets
import volumes
from library import LibraryError
from tests.fixture import TempLibrary, open_database


def _touch(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class StickLayoutTests(unittest.TestCase):
    """Record a layout after export, preview missing tracks, rebuild, and undo."""

    def _world(self, role: str = "gig"):
        folder = tempfile.TemporaryDirectory()
        root = Path(folder.name)
        stick = root / "stick"
        stick.mkdir()
        blank = root / "blank"
        blank.mkdir()
        _touch(stick / "Notes" / "todo.txt", "leave me")
        config = root / "config"
        config.mkdir()
        music = root / "library-music"
        music.mkdir()
        real = volumes.volume_of

        def volume_of(path: str) -> volumes.Volume | None:
            text = str(path)
            for candidate, name in ((stick, "GIG"), (blank, "BLANK")):
                if text == str(candidate) or text.startswith(str(candidate) + os.sep):
                    return volumes.Volume(name, str(candidate), "posix")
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
        drive_roles.set_role(str(blank), "gig", "BLANK")
        return stick, blank, music, config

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
                "INSERT INTO container_asset (asset_id, container_id, list_order) VALUES (2, 10, 1)"
            )
            conn.execute("UPDATE asset SET portable_id = ? WHERE id = 1", (str(one),))
            conn.execute("UPDATE asset SET portable_id = ? WHERE id = 2", (str(two),))
            conn.commit()
        return temp

    def _save(self) -> str:
        saved = usb_presets.save_preset({
            "name": "Black tie",
            "space": "Serato Library",
            "crates": [{"id": 10, "name": "Openers"}],
            "layout": {"music_folder": "Music", "serato": True, "rekordbox": False},
            "player_settings": {"quantize": True, "tempo_range": "8", "hot_cue_colors": False},
        })
        return str(saved["preset"]["id"])

    def _apply_preset(self, stick: Path, preset_id: str) -> dict[str, object]:
        plan = usb_presets.preview(stick, preset_id)
        return usb_presets.apply_preset(
            stick,
            preset_id,
            confirm=True,
            fingerprint=str(plan["fingerprint"]),
            serato_running=lambda: False,
            rekordbox_open=lambda: False,
            take=lambda: "lib-snap",
        )

    def test_successful_export_records_the_layout_beside_settings(self) -> None:
        stick, _blank, music, config = self._world()
        self._library(music)
        preset_id = self._save()
        self.assertEqual(stick_layout.listing()["layouts"], [])
        written = self._apply_preset(stick, preset_id)
        self.assertIs(written["written"], True)
        store = config / "last-good-layouts.json"
        self.assertTrue(store.is_file())
        self.assertFalse((stick / "last-good-layouts.json").exists())
        listed = stick_layout.listing()["layouts"]
        self.assertEqual(len(listed), 1)
        row = listed[0]
        self.assertEqual(row["preset_name"], "Black tie")
        self.assertEqual(row["track_count"], 2)
        self.assertTrue(row["crates"])
        self.assertTrue(row["playlists"])
        payload = json.loads(store.read_text(encoding="utf-8"))
        saved = payload["layouts"][0]
        self.assertEqual(saved["preset"]["id"], preset_id)
        self.assertEqual(len(saved["tracks"]), 2)
        self.assertIn("filesystem", saved)

    def test_failed_export_does_not_record_a_layout(self) -> None:
        stick, _blank, music, config = self._world()
        self._library(music)
        preset_id = self._save()

        def boom(root: Path, _plan: object) -> None:
            raise usb_presets.LibraryError(usb_presets.VERIFY, 409)

        with mock.patch("usb_presets._verify", side_effect=boom):
            with self.assertRaises(LibraryError):
                self._apply_preset(stick, preset_id)
        self.assertFalse((config / "last-good-layouts.json").exists())
        self.assertEqual(stick_layout.listing()["layouts"], [])
        self.assertFalse((stick / "Music" / "same-a.mp3").exists())

    def test_preview_lists_writes_and_missing_local_tracks(self) -> None:
        stick, blank, music, _config = self._world()
        self._library(music)
        preset_id = self._save()
        self._apply_preset(stick, preset_id)
        layout_id = str(stick_layout.listing()["layouts"][0]["id"])
        (music / "same-b.mp3").unlink()
        plan = stick_layout.preview(blank, layout_id)
        self.assertIs(plan["preview"], True)
        self.assertIs(plan["written"], False)
        self.assertTrue(plan["blank"])
        self.assertEqual(plan["missing_count"], 1)
        self.assertEqual(len(plan["missing"]), 1)
        missing = plan["missing"][0]
        self.assertEqual(missing["id"], "2")
        self.assertTrue("same-b" in missing["title"] or missing["title"])
        writes = [row["rel"] for row in plan["writes"]]
        self.assertTrue(any(rel.endswith("same-a.mp3") for rel in writes))
        self.assertFalse(any(rel.endswith("same-b.mp3") for rel in writes))
        self.assertFalse((blank / "Music").exists())
        self.assertFalse((blank / "_Serato_").exists())

    def test_rebuild_writes_the_blank_stick_through_the_export_path(self) -> None:
        stick, blank, music, _config = self._world()
        self._library(music)
        preset_id = self._save()
        self._apply_preset(stick, preset_id)
        layout_id = str(stick_layout.listing()["layouts"][0]["id"])
        plan = stick_layout.preview(blank, layout_id)
        result = stick_layout.apply_layout(
            blank,
            layout_id,
            confirm=True,
            fingerprint=str(plan["fingerprint"]),
            serato_running=lambda: False,
            rekordbox_open=lambda: False,
            take=lambda: "lib-snap",
        )
        self.assertIs(result["written"], True)
        self.assertTrue((blank / "Music" / "same-a.mp3").is_file())
        self.assertTrue((blank / "Music" / "same-b.mp3").is_file())
        self.assertTrue((blank / "_Serato_" / "Subcrates" / "Openers.crate").is_file())
        self.assertEqual((blank / "Music" / "same-a.mp3").read_text(encoding="utf-8"), "aaa")
        self.assertFalse((blank / "Notes").exists())
        self.assertEqual(len(stick_layout.listing()["layouts"]), 1)

    def test_rebuild_refuses_ntfs_before_writing(self) -> None:
        stick, blank, music, _config = self._world()
        self._library(music)
        self._apply_preset(stick, self._save())
        layout_id = str(stick_layout.listing()["layouts"][0]["id"])
        with mock.patch("drive_check.detect_filesystem", return_value="ntfs"):
            with self.assertRaises(LibraryError) as raised:
                stick_layout.preview(blank, layout_id)
        self.assertEqual(raised.exception.message, usb_presets.FS_BLOCKED)
        self.assertFalse((blank / "Music").exists())

    def test_missing_track_is_counted_once(self) -> None:
        stick, blank, music, _config = self._world()
        self._library(music)
        self._apply_preset(stick, self._save())
        layout_id = str(stick_layout.listing()["layouts"][0]["id"])
        (music / "same-b.mp3").unlink()
        plan = stick_layout.preview(blank, layout_id)
        self.assertEqual(plan["missing_count"], 1)
        self.assertEqual(len(plan["missing"]), 1)
        self.assertEqual(plan["missing"][0]["id"], "2")
        sources = [row["source"] for row in plan["missing"]]
        self.assertEqual(len(sources), len(set(sources)))

    def test_deleted_never_export_track_is_not_missing(self) -> None:
        stick, blank, music, _config = self._world()
        self._library(music)
        self._apply_preset(stick, self._save())
        layout_id = str(stick_layout.listing()["layouts"][0]["id"])
        never_export.update(
            {"action": "add", "kind": "folder", "path": str(music / "same-b.mp3")},
            "Serato Library",
        )
        (music / "same-b.mp3").unlink()
        plan = stick_layout.preview(blank, layout_id)
        self.assertEqual(plan["missing_count"], 0)
        self.assertEqual(plan["missing"], [])
        writes = [row["rel"] for row in plan["writes"]]
        self.assertTrue(any(rel.endswith("same-a.mp3") for rel in writes))
        self.assertFalse(any("same-b" in rel for rel in writes))

    def test_rebuild_and_undo_leave_the_saved_layouts(self) -> None:
        stick, blank, music, config = self._world()
        self._library(music)
        self._apply_preset(stick, self._save())
        store = config / "last-good-layouts.json"
        before = store.read_text(encoding="utf-8")
        layout_id = str(stick_layout.listing()["layouts"][0]["id"])
        (music / "same-b.mp3").unlink()
        plan = stick_layout.preview(blank, layout_id)
        written = stick_layout.apply_layout(
            blank,
            layout_id,
            confirm=True,
            fingerprint=str(plan["fingerprint"]),
            serato_running=lambda: False,
            rekordbox_open=lambda: False,
            take=lambda: "lib-snap",
        )
        self.assertIs(written["written"], True)
        self.assertEqual(store.read_text(encoding="utf-8"), before)
        self.assertEqual(len(stick_layout.listing()["layouts"]), 1)
        undone = stick_layout.undo(
            blank,
            str(written["snapshot_id"]),
            confirm=True,
            serato_running=lambda: False,
            rekordbox_open=lambda: False,
        )
        self.assertIs(undone["written"], True)
        self.assertEqual(store.read_text(encoding="utf-8"), before)
        self.assertEqual(len(stick_layout.listing()["layouts"]), 1)

    def test_library_folder_target_is_refused(self) -> None:
        stick, _blank, music, _config = self._world()
        temp = self._library(music)
        self._apply_preset(stick, self._save())
        layout_id = str(stick_layout.listing()["layouts"][0]["id"])
        library_dir = Path(library.MASTER).resolve(strict=False).parent
        self.assertEqual(library_dir, temp.root.resolve(strict=False))
        inside = library_dir / "inside-stick"
        inside.mkdir()
        parent = library_dir.parent
        real = volumes.volume_of

        def volume_of(path: str) -> volumes.Volume | None:
            text = str(path)
            for candidate, name in (
                (library_dir, "LIB"),
                (inside, "INSIDE"),
                (parent, "PARENT"),
            ):
                if text == str(candidate) or text.startswith(str(candidate) + os.sep):
                    return volumes.Volume(name, str(candidate), "posix")
            return real(path)

        with mock.patch("volumes.volume_of", side_effect=volume_of):
            drive_roles.set_role(str(library_dir), "gig", "LIB")
            drive_roles.set_role(str(inside), "gig", "INSIDE")
            drive_roles.set_role(str(parent), "gig", "PARENT")
            for target in (library_dir, inside, parent):
                with self.subTest(target=str(target)):
                    with self.assertRaises(LibraryError) as caught:
                        stick_layout.preview(target, layout_id)
                    self.assertEqual(caught.exception.message, usb_presets.LIBRARY_TARGET)
                    self.assertFalse((target / "Music" / "same-a.mp3").exists())

    def test_empty_crate_is_not_written_when_every_track_is_missing(self) -> None:
        stick, blank, music, _config = self._world()
        self._library(music)
        self._apply_preset(stick, self._save())
        layout_id = str(stick_layout.listing()["layouts"][0]["id"])
        (music / "same-a.mp3").unlink()
        (music / "same-b.mp3").unlink()
        plan = stick_layout.preview(blank, layout_id)
        writes = [row["rel"] for row in plan["writes"]]
        self.assertFalse(any(rel.endswith("Openers.crate") for rel in writes))
        self.assertEqual(plan["missing_count"], 2)
        result = stick_layout.apply_layout(
            blank,
            layout_id,
            confirm=True,
            fingerprint=str(plan["fingerprint"]),
            serato_running=lambda: False,
            rekordbox_open=lambda: False,
            take=lambda: "lib-snap",
        )
        self.assertIs(result["written"], False)
        self.assertFalse((blank / "_Serato_").exists())
        self.assertFalse((blank / "Music").exists())

    def test_listing_does_not_write_a_corrupt_backup(self) -> None:
        _stick, _blank, music, config = self._world()
        self._library(music)
        store = config / "last-good-layouts.json"
        store.write_text("{not json", encoding="utf-8")
        listed = stick_layout.listing()
        self.assertEqual(listed["layouts"], [])
        self.assertEqual(store.read_text(encoding="utf-8"), "{not json")
        self.assertEqual(list(config.glob("last-good-layouts.json.corrupt-*")), [])

    def test_apply_without_confirm_does_not_write(self) -> None:
        stick, blank, music, _config = self._world()
        self._library(music)
        self._apply_preset(stick, self._save())
        layout_id = str(stick_layout.listing()["layouts"][0]["id"])
        report = stick_layout.action({
            "action": "apply",
            "stick": str(blank),
            "id": layout_id,
            "confirm": False,
        })
        self.assertIs(report["preview"], True)
        self.assertIs(report["written"], False)
        self.assertFalse((blank / "Music").exists())

    def test_failed_rebuild_puts_the_blank_stick_back(self) -> None:
        stick, blank, music, _config = self._world()
        self._library(music)
        self._apply_preset(stick, self._save())
        layout_id = str(stick_layout.listing()["layouts"][0]["id"])
        plan = stick_layout.preview(blank, layout_id)

        def boom(root: Path, _plan: object) -> None:
            raise usb_presets.LibraryError(usb_presets.VERIFY, 409)

        with mock.patch("usb_presets._verify", side_effect=boom):
            with self.assertRaises(LibraryError):
                stick_layout.apply_layout(
                    blank,
                    layout_id,
                    confirm=True,
                    fingerprint=str(plan["fingerprint"]),
                    serato_running=lambda: False,
                    rekordbox_open=lambda: False,
                    take=lambda: "lib-snap",
                )
        self.assertFalse((blank / "Music" / "same-a.mp3").exists())
        self.assertFalse((blank / "_Serato_").exists())

    def test_undo_restores_the_blank_stick(self) -> None:
        stick, blank, music, _config = self._world()
        self._library(music)
        self._apply_preset(stick, self._save())
        layout_id = str(stick_layout.listing()["layouts"][0]["id"])
        plan = stick_layout.preview(blank, layout_id)
        written = stick_layout.apply_layout(
            blank,
            layout_id,
            confirm=True,
            fingerprint=str(plan["fingerprint"]),
            serato_running=lambda: False,
            rekordbox_open=lambda: False,
            take=lambda: "lib-snap",
        )
        undone = stick_layout.undo(
            blank,
            str(written["snapshot_id"]),
            confirm=True,
            serato_running=lambda: False,
            rekordbox_open=lambda: False,
        )
        self.assertIs(undone["written"], True)
        self.assertFalse((blank / "Music" / "same-a.mp3").exists())

    def test_archive_stick_is_refused_and_unchanged(self) -> None:
        stick, blank, music, _config = self._world()
        self._library(music)
        self._apply_preset(stick, self._save())
        layout_id = str(stick_layout.listing()["layouts"][0]["id"])
        drive_roles.set_role(str(blank), "archive", "BLANK")
        with self.assertRaises(LibraryError):
            stick_layout.preview(blank, layout_id)
        self.assertFalse((blank / "Music").exists())

    def test_rebuild_works_after_the_named_preset_is_deleted(self) -> None:
        stick, blank, music, _config = self._world()
        self._library(music)
        preset_id = self._save()
        self._apply_preset(stick, preset_id)
        usb_presets.delete_preset(preset_id)
        layout_id = str(stick_layout.listing()["layouts"][0]["id"])
        plan = stick_layout.preview(blank, layout_id)
        result = stick_layout.apply_layout(
            blank,
            layout_id,
            confirm=True,
            fingerprint=str(plan["fingerprint"]),
            serato_running=lambda: False,
            rekordbox_open=lambda: False,
            take=lambda: "lib-snap",
        )
        self.assertIs(result["written"], True)
        self.assertTrue((blank / "Music" / "same-a.mp3").is_file())

    def test_unknown_layout_is_404(self) -> None:
        _stick, blank, music, _config = self._world()
        self._library(music)
        with self.assertRaises(LibraryError) as caught:
            stick_layout.preview(blank, "missing-layout")
        self.assertEqual(caught.exception.status, 404)
        self.assertEqual(caught.exception.message, stick_layout.LAYOUT_MISSING)


class StickLayoutRouteTests(unittest.TestCase):
    """GET and POST /api/stick-layout."""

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

    def test_get_lists_layouts_without_writing(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        config = Path(folder.name)
        with mock.patch.dict(os.environ, {app_config.CONFIG_ENV: str(config)}):
            status, body = self._call("/api/stick-layout")
        self.assertEqual(status, 200)
        self.assertEqual(body["layouts"], [])
        self.assertIs(body["written"], False)

    def test_unknown_action_is_400(self) -> None:
        status, body = self._call("/api/stick-layout", {"action": "format"})
        self.assertEqual(status, 400)
        self.assertIn("error", body)

    def test_docs_name_the_route(self) -> None:
        root = Path(__file__).resolve().parents[1]
        architecture = (root / "docs" / "architecture.md").read_text(encoding="utf-8")
        agents = (root / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("`/api/stick-layout`", architecture)
        self.assertIn("`/api/stick-layout`", agents)
        self.assertIn("stick_layout.py", agents)
        self.assertIn("last-good-layouts.json", agents)
