"""Global Never export list (#651).

Rules live in ``never-export.json`` beside settings. Exports and
refreshable copy crates leave matching tracks out. The library file is
not rewritten.
"""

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
from typing import cast
from unittest import mock

import app_config
import error_codes
import library
import local_mirrors
import never_export
import rekordbox
import server
import smart_presets
from tests.fixture import TempLibrary, open_database

SPACE = library.LIBRARY_SPACE


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _m3u_names(playlist: str) -> list[str]:
    """Return file names of playlist entries, ignoring comment lines.

    M3U paths use the platform separator, so Windows writes
    ``Music\\same-a.mp3`` under the home folder. The file name is the
    same on every system.
    """
    names: list[str] = []
    for line in playlist.splitlines():
        if not line or line.startswith("#"):
            continue
        names.append(Path(line.replace("\\", "/")).name)
    return names


def _crate(name: str, assets: list[int]) -> dict[str, object]:
    made = library.crate_action({"action": "create", "name": name, "assets": assets})
    crate_id = int(cast(int, made["id"]))
    from contextlib import closing

    with closing(library.read_conn()) as conn:
        row = conn.execute(
            "SELECT time_added FROM container WHERE id = ?",
            (crate_id,),
        ).fetchone()
    made["time_added"] = None if row is None else row["time_added"]
    return made


def _add_spelling(database: Path, asset_id: int, portable_id: str) -> None:
    """Insert another library row for a file that is already stored.

    Args:
        database: Temporary ``master.sqlite``.
        asset_id: New asset id.
        portable_id: The other stored spelling.
    """
    with open_database(database) as conn:
        conn.execute(
            """
            INSERT INTO asset
                (id, name, artist, album, bpm, key, length_ms, color, is_missing,
                 file_name, portable_id, location_id, time_added, dj_play_count)
            VALUES (?, 'Same', 'Artist', 'Album', 120, '1A', 180000, 16711680, 0,
                    'same-a.mp3', ?, 1, 12, 0)
            """,
            (asset_id, portable_id),
        )
        conn.execute(
            "INSERT INTO space_asset (id, asset_id, space_id) VALUES (?, ?, 1)",
            (asset_id, asset_id),
        )


def _crate_rule(made: dict[str, object], name: str) -> dict[str, object]:
    added = made.get("time_added")
    return {
        "action": "add",
        "kind": "crate",
        "crate_id": int(cast(int, made["id"])),
        "added": added if isinstance(added, int) else None,
        "name": name,
    }


class NeverExportStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self._config = tempfile.TemporaryDirectory()
        self._env = mock.patch.dict(os.environ, {app_config.CONFIG_ENV: self._config.name})
        self._env.start()
        self.library_dir = Path(self._config.name) / "Library"
        self.library_dir.mkdir()
        self.master = self.library_dir / "master.sqlite"
        self.master.write_bytes(b"not a real database")
        self._old = library.MASTER
        library.MASTER = str(self.master)

    def tearDown(self) -> None:
        library.MASTER = self._old
        self._env.stop()
        self._config.cleanup()

    def test_add_persists_beside_settings(self) -> None:
        never_export.update(
            {"action": "add", "kind": "folder", "path": "Music/Incoming"},
            SPACE,
        )
        path = never_export.store_path()
        self.assertEqual(path.parent, app_config.config_dir())
        self.assertEqual(path.name, "never-export.json")
        self.assertFalse((self.library_dir / "never-export.json").exists())
        rules = never_export.rules_for(SPACE)
        self.assertEqual(len(rules), 1)
        self.assertEqual(rules[0]["kind"], "folder")
        self.assertEqual(rules[0]["path"], "Music/Incoming")

    def test_error_sentences_have_codes(self) -> None:
        self.assertEqual(error_codes.code_for(never_export.SAVE_FAILED), "never_export_not_saved")
        self.assertEqual(error_codes.code_for(never_export.TOO_MANY), "never_export_too_many")
        self.assertEqual(error_codes.code_for(never_export.KIND_BAD), "never_export_kind")
        self.assertEqual(error_codes.code_for(never_export.FOLDER_BAD), "never_export_folder")
        self.assertEqual(error_codes.code_for(never_export.TAG_BAD), "never_export_tag")


class NeverExportExportTests(unittest.TestCase):
    def test_excluded_crate_stays_out_of_rekordbox_and_m3u(self) -> None:
        with TempLibrary() as temp:
            incoming = _crate("Incoming", [1])
            crate_id = int(cast(int, incoming["id"]))
            added = incoming.get("added")
            never_export.update(_crate_rule(incoming, "Incoming"), SPACE)
            before = _digest(temp.db)
            xml_text, report = rekordbox.export_rekordbox(SPACE, None)
            playlist = library.export_m3u(SPACE, None)
            self.assertEqual(_digest(temp.db), before)
            self.assertNotIn("same-a.mp3", xml_text)
            self.assertIn("same-b.mp3", xml_text)
            self.assertTrue(any("Never export" in line for line in report))
            self.assertTrue(any("crate Incoming" in line for line in report))
            self.assertEqual(_m3u_names(playlist), ["same-b.mp3"])
            self.assertIn("# omitted, never export (crate Incoming):", playlist)
            self.assertNotIn("same-a.mp3", _m3u_names(playlist))
            from contextlib import closing

            with closing(library.read_conn()) as conn:
                members = [
                    int(row[0])
                    for row in conn.execute(
                        """
                        SELECT ca.asset_id FROM container_asset ca
                        JOIN location_container lc ON lc.id = ca.location_container_id
                        WHERE lc.container_id = ?
                        """,
                        (crate_id,),
                    )
                ]
            self.assertEqual(members, [1])

    def test_excluded_tag_is_left_out(self) -> None:
        with TempLibrary() as temp:
            with open_database(temp.db) as conn:
                conn.execute("UPDATE asset SET genre = 'Do-Not-Play' WHERE id = 2")
            never_export.update(
                {"action": "add", "kind": "tag", "field": "genre", "value": "Do-Not-Play"},
                SPACE,
            )
            before = _digest(temp.db)
            xml_text, report = rekordbox.export_rekordbox(SPACE, None)
            self.assertEqual(_digest(temp.db), before)
            self.assertIn("same-a.mp3", xml_text)
            self.assertNotIn("same-b.mp3", xml_text)
            self.assertTrue(any("tag genre Do-Not-Play" in line for line in report))

    def test_one_export_override_includes_the_tracks(self) -> None:
        with TempLibrary() as temp:
            incoming = _crate("Incoming", [1])
            never_export.update(_crate_rule(incoming, "Incoming"), SPACE)
            xml_text, report = rekordbox.export_rekordbox(SPACE, None, never_export=False)
            playlist = library.export_m3u(SPACE, None, never_export=False)
            self.assertIn("same-a.mp3", xml_text)
            self.assertTrue(any("turned off for this export" in line for line in report))
            self.assertEqual(_m3u_names(playlist), ["same-a.mp3", "same-b.mp3"])
            self.assertIn("# never export list turned off for this export", playlist)

    def test_deleted_excluded_crate_is_reported(self) -> None:
        with TempLibrary() as temp:
            incoming = _crate("Incoming", [1])
            crate_id = int(cast(int, incoming["id"]))
            never_export.update(_crate_rule(incoming, "Incoming"), SPACE)
            library.crate_action({"action": "delete", "id": crate_id})
            before = _digest(temp.db)
            xml_text, report = rekordbox.export_rekordbox(SPACE, None)
            self.assertEqual(_digest(temp.db), before)
            self.assertIn("same-a.mp3", xml_text)
            self.assertTrue(any("Incoming" in line and "missing" in line for line in report))
            listed = never_export.report(SPACE)
            stale = listed["stale"]
            self.assertTrue(isinstance(stale, list) and stale)
            self.assertEqual(stale[0]["reason"], "deleted")

    def test_local_copy_leaves_never_export_tracks_out(self) -> None:
        with TempLibrary() as temp:
            source = _crate("Friday", [1, 2])
            incoming = _crate("Incoming", [1])
            never_export.update(_crate_rule(incoming, "Incoming"), SPACE)
            before_source = _digest(temp.db)
            preview = local_mirrors.preview(temp.db, SPACE, int(cast(int, source["id"])))
            self.assertEqual(_digest(temp.db), before_source)
            excluded = preview["never_export"]["excluded"]  # type: ignore[index]
            self.assertEqual([item["id"] for item in excluded], [1])
            # Asset 2 is local; asset 1 is excluded, so the crate looks already local
            # only when every remaining track is local. Here one local track remains.
            self.assertEqual(preview["local_count"], 1)

    def test_refreshable_copy_crate_drops_never_export_tracks(self) -> None:
        with TempLibrary() as temp:
            with open_database(temp.db) as conn:
                conn.execute("UPDATE asset SET genre = 'House' WHERE id IN (1, 2)")
                conn.execute("UPDATE asset SET comments = 'Archived' WHERE id = 1")
            never_export.update(
                {"action": "add", "kind": "tag", "field": "comments", "value": "Archived"},
                SPACE,
            )
            source = _crate("House", [1, 2])
            preview = smart_presets.preview(
                SPACE,
                {"kind": "genre", "genre": "House", "crate": int(cast(int, source["id"]))},
            )
            self.assertEqual(preview["count"], 1)
            self.assertEqual(preview["ids"], [2])
            excluded = preview["never_export"]["excluded"]  # type: ignore[index]
            self.assertEqual([item["id"] for item in excluded], [1])

    def test_second_spelling_stays_out_of_gig_exports(self) -> None:
        with TempLibrary() as temp:
            _add_spelling(temp.db, 3, "./Music/same-a.mp3")
            blocked = _crate("Do Not Play", [1])
            gig = _crate("Gig", [2, 3])
            never_export.update(_crate_rule(blocked, "Do Not Play"), SPACE)
            before = _digest(temp.db)
            xml_text, report = rekordbox.export_rekordbox(SPACE, int(cast(int, gig["id"])))
            playlist = library.export_m3u(SPACE, int(cast(int, gig["id"])))
            self.assertEqual(_digest(temp.db), before)
            self.assertNotIn("same-a.mp3", xml_text)
            self.assertIn("same-b.mp3", xml_text)
            self.assertTrue(any(line.startswith("Left out (crate Do Not Play)") for line in report))
            self.assertEqual(_m3u_names(playlist), ["same-b.mp3"])
            self.assertIn("# omitted, never export (crate Do Not Play):", playlist)

    def test_tag_rule_catches_the_other_spelling(self) -> None:
        with TempLibrary() as temp:
            _add_spelling(temp.db, 3, "./Music/same-a.mp3")
            with open_database(temp.db) as conn:
                conn.execute("UPDATE asset SET genre = 'Nope' WHERE id = 1")
            gig = _crate("Gig", [3])
            never_export.update(
                {"action": "add", "kind": "tag", "field": "genre", "value": "Nope"},
                SPACE,
            )
            xml_text, report = rekordbox.export_rekordbox(SPACE, int(cast(int, gig["id"])))
            self.assertNotIn("same-a.mp3", xml_text)
            self.assertTrue(any("tag genre Nope" in line for line in report))

    def test_copy_crate_drops_the_other_spelling(self) -> None:
        with TempLibrary() as temp:
            _add_spelling(temp.db, 3, "./Music/same-a.mp3")
            with open_database(temp.db) as conn:
                conn.execute("UPDATE asset SET genre = 'House' WHERE id IN (1, 2, 3)")
                conn.execute("UPDATE asset SET comments = 'Archived' WHERE id = 1")
            never_export.update(
                {"action": "add", "kind": "tag", "field": "comments", "value": "Archived"},
                SPACE,
            )
            source = _crate("House", [2, 3])
            preview = smart_presets.preview(
                SPACE,
                {"kind": "genre", "genre": "House", "crate": int(cast(int, source["id"]))},
            )
            self.assertEqual(preview["ids"], [2])
            excluded = preview["never_export"]["excluded"]  # type: ignore[index]
            self.assertEqual([item["id"] for item in excluded], [3])

    def test_folder_rule_matches_dot_segments(self) -> None:
        with TempLibrary() as temp:
            with open_database(temp.db) as conn:
                conn.execute(
                    "UPDATE asset SET portable_id = './Music/Incoming/same-a.mp3' WHERE id = 1"
                )
                conn.execute(
                    "UPDATE asset SET portable_id = 'Music/./Incoming/same-b.mp3' WHERE id = 2"
                )
            never_export.update(
                {"action": "add", "kind": "folder", "path": "Music/Incoming"},
                SPACE,
            )
            xml_text, report = rekordbox.export_rekordbox(SPACE, None)
            playlist = library.export_m3u(SPACE, None)
            self.assertNotIn("same-a.mp3", xml_text)
            self.assertNotIn("same-b.mp3", xml_text)
            self.assertTrue(any("folder Music/Incoming" in line for line in report))
            self.assertFalse(any("matches no track" in line for line in report))
            self.assertEqual(_m3u_names(playlist), [])
            self.assertIn("# omitted, never export (folder Music/Incoming):", playlist)

    def test_parent_segment_can_leave_the_folder(self) -> None:
        with TempLibrary() as temp:
            with open_database(temp.db) as conn:
                conn.execute(
                    "UPDATE asset SET portable_id = 'Music/Incoming/../same-b.mp3' WHERE id = 2"
                )
            never_export.update(
                {"action": "add", "kind": "folder", "path": "Music/Incoming"},
                SPACE,
            )
            xml_text, report = rekordbox.export_rekordbox(SPACE, None)
            self.assertIn("same-b.mp3", xml_text)
            self.assertTrue(any("matches no track" in line for line in report))

    def test_folder_case_folds_on_mac_and_windows(self) -> None:
        with mock.patch("never_export.sys.platform", "darwin"):
            self.assertTrue(never_export._under_folder("Music/incoming/same-a.mp3", "Music/Incoming"))
        with mock.patch("never_export.sys.platform", "linux"):
            self.assertFalse(never_export._under_folder("Music/incoming/same-a.mp3", "Music/Incoming"))

    def test_usb_preset_leaves_the_other_spelling_out(self) -> None:
        import drive_roles
        import usb_presets
        import volumes

        config = tempfile.TemporaryDirectory()
        self.addCleanup(config.cleanup)
        env = mock.patch.dict(os.environ, {app_config.CONFIG_ENV: config.name})
        env.start()
        self.addCleanup(env.stop)
        with TempLibrary() as temp:
            music = temp.root / "Music"
            music.mkdir()
            (music / "same-a.mp3").write_text("aaa", encoding="utf-8")
            (music / "same-b.mp3").write_text("bbb", encoding="utf-8")
            stick_dir = tempfile.TemporaryDirectory()
            self.addCleanup(stick_dir.cleanup)
            stick = Path(stick_dir.name) / "stick"
            stick.mkdir()
            _add_spelling(temp.db, 3, str(music / "same-a.mp3"))
            with open_database(temp.db) as conn:
                conn.execute(
                    "UPDATE asset SET portable_id = ? WHERE id = 1",
                    (str(music / "same-a.mp3"),),
                )
                conn.execute(
                    "UPDATE asset SET portable_id = ? WHERE id = 2",
                    (str(music / "same-b.mp3"),),
                )
            blocked = _crate("Do Not Play", [1])
            gig = _crate("Gig", [2, 3])
            never_export.update(_crate_rule(blocked, "Do Not Play"), SPACE)
            real = volumes.volume_of

            def volume_of(path: str) -> volumes.Volume | None:
                text = str(path)
                if text == str(stick) or text.startswith(str(stick) + os.sep):
                    return volumes.Volume("GIG", str(stick), "posix")
                return real(path)

            with mock.patch("volumes.volume_of", side_effect=volume_of), mock.patch(
                "drive_check.detect_filesystem", return_value="vfat"
            ), mock.patch("stick_health.partition_map_of", return_value="mbr"), mock.patch(
                "stick_health.volume_readonly", return_value=False
            ):
                drive_roles.set_role(str(stick), "gig", "GIG")
                saved = usb_presets.save_preset({
                    "action": "save",
                    "name": "Gig stick",
                    "space": SPACE,
                    "crates": [{"id": int(cast(int, gig["id"])), "name": "Gig"}],
                    "layout": {"music_folder": "Music", "serato": True, "rekordbox": True},
                    "player_settings": {
                        "quantize": True,
                        "tempo_range": "8",
                        "hot_cue_colors": False,
                    },
                })
                preset_id = str(saved["presets"][0]["id"])  # type: ignore[index]
                plan = usb_presets.preview(stick, preset_id)
            excluded = plan["never_export"]["excluded"]  # type: ignore[index]
            self.assertEqual([item["id"] for item in excluded], [3])
            writes = " ".join(str(row.get("rel") or "") for row in plan["writes"])  # type: ignore[union-attr]
            self.assertNotIn("same-a.mp3", writes)
            self.assertIn("same-b.mp3", writes)
            self.assertFalse((stick / "Music" / "same-a.mp3").exists())

    def test_usb_reexport_strips_never_export_without_a_record(self) -> None:
        stick, crate, playlist, preset_id = self._usb_openers()
        import last_written
        import usb_presets

        self._usb_apply(stick, preset_id)
        self.assertIn("Music/same-a.mp3", self._crate_members(crate))
        self.assertIn("Music/same-a.mp3", playlist.read_text(encoding="utf-8"))
        never_export.update(
            {"action": "add", "kind": "tag", "field": "genre", "value": "Nope"},
            SPACE,
        )
        last_written.store_path().unlink()
        plan = usb_presets.preview(stick, preset_id)
        excluded = plan["never_export"]["excluded"]  # type: ignore[index]
        self.assertEqual([item["id"] for item in excluded], [1])
        self._usb_apply(stick, preset_id, fingerprint=str(plan["fingerprint"]))
        self.assertEqual(self._crate_members(crate), ["Music/same-b.mp3"])
        text = playlist.read_text(encoding="utf-8")
        self.assertNotIn("same-a.mp3", text)
        self.assertIn("Music/same-b.mp3", text)

    def test_usb_reexport_strips_a_hand_added_never_export_track(self) -> None:
        stick, crate, playlist, preset_id = self._usb_openers()
        import usb_presets

        self._usb_apply(stick, preset_id)
        never_export.update(
            {"action": "add", "kind": "tag", "field": "genre", "value": "Nope"},
            SPACE,
        )
        plan = usb_presets.preview(stick, preset_id)
        self._usb_apply(stick, preset_id, fingerprint=str(plan["fingerprint"]))
        self.assertEqual(self._crate_members(crate), ["Music/same-b.mp3"])
        crate.write_bytes(usb_presets._crate_bytes(["Music/same-b.mp3", "Music/same-a.mp3"]))
        playlist.write_text(
            "#EXTM3U\nMusic/same-b.mp3\nMusic/same-a.mp3\n",
            encoding="utf-8",
        )
        again = usb_presets.preview(stick, preset_id)
        excluded = again["never_export"]["excluded"]  # type: ignore[index]
        self.assertEqual([item["id"] for item in excluded], [1])
        self._usb_apply(stick, preset_id, fingerprint=str(again["fingerprint"]))
        self.assertEqual(self._crate_members(crate), ["Music/same-b.mp3"])
        text = playlist.read_text(encoding="utf-8")
        self.assertNotIn("same-a.mp3", text)
        self.assertIn("Music/same-b.mp3", text)

    def test_usb_reexport_keeps_a_same_named_track_in_another_folder(self) -> None:
        stick, crate, playlist, preset_id = self._usb_openers()
        import usb_presets

        self._usb_apply(stick, preset_id)
        never_export.update(
            {"action": "add", "kind": "tag", "field": "genre", "value": "Nope"},
            SPACE,
        )
        plan = usb_presets.preview(stick, preset_id)
        self._usb_apply(stick, preset_id, fingerprint=str(plan["fingerprint"]))
        crate.write_bytes(
            usb_presets._crate_bytes(
                ["Music/same-b.mp3", "Music/same-a.mp3", "Other/same-a.mp3"]
            )
        )
        playlist.write_text(
            "#EXTM3U\nMusic/same-b.mp3\nMusic/same-a.mp3\nOther/same-a.mp3\n",
            encoding="utf-8",
        )
        again = usb_presets.preview(stick, preset_id)
        self._usb_apply(stick, preset_id, fingerprint=str(again["fingerprint"]))
        self.assertEqual(
            self._crate_members(crate),
            ["Music/same-b.mp3", "Other/same-a.mp3"],
        )
        lines = [
            line
            for line in playlist.read_text(encoding="utf-8").splitlines()
            if line and not line.startswith("#")
        ]
        self.assertEqual(lines, ["Music/same-b.mp3", "Other/same-a.mp3"])

    def _usb_openers(self) -> tuple[Path, Path, Path, str]:
        import drive_roles
        import usb_presets
        import volumes

        config = tempfile.TemporaryDirectory()
        self.addCleanup(config.cleanup)
        env = mock.patch.dict(os.environ, {app_config.CONFIG_ENV: config.name})
        env.start()
        self.addCleanup(env.stop)
        temp = TempLibrary()
        temp.__enter__()
        self.addCleanup(temp.__exit__, None, None, None)
        music = temp.root / "library-music"
        music.mkdir()
        (music / "same-a.mp3").write_text("aaa", encoding="utf-8")
        (music / "same-b.mp3").write_text("bbb", encoding="utf-8")
        stick_dir = tempfile.TemporaryDirectory()
        self.addCleanup(stick_dir.cleanup)
        stick = Path(stick_dir.name) / "stick"
        stick.mkdir()
        with open_database(temp.db) as conn:
            conn.execute(
                "UPDATE asset SET portable_id = ?, genre = 'Nope' WHERE id = 1",
                (str(music / "same-a.mp3"),),
            )
            conn.execute(
                "UPDATE asset SET portable_id = ? WHERE id = 2",
                (str(music / "same-b.mp3"),),
            )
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
        real = volumes.volume_of

        def volume_of(path: str) -> volumes.Volume | None:
            text = str(path)
            if text == str(stick) or text.startswith(str(stick) + os.sep):
                return volumes.Volume("GIG", str(stick), "posix")
            return real(path)

        patch = mock.patch("volumes.volume_of", side_effect=volume_of)
        patch.start()
        self.addCleanup(patch.stop)
        for target, value in (
            ("drive_check.detect_filesystem", "vfat"),
            ("stick_health.partition_map_of", "mbr"),
            ("stick_health.volume_readonly", False),
        ):
            extra = mock.patch(target, return_value=value)
            extra.start()
            self.addCleanup(extra.stop)
        drive_roles.set_role(str(stick), "gig", "GIG")
        saved = usb_presets.save_preset({
            "action": "save",
            "name": "Openers stick",
            "space": SPACE,
            "crates": [{"id": 10, "name": "Openers"}],
            "layout": {"music_folder": "Music", "serato": True, "rekordbox": True},
            "player_settings": {
                "quantize": True,
                "tempo_range": "8",
                "hot_cue_colors": False,
            },
        })
        preset_id = str(saved["presets"][0]["id"])  # type: ignore[index]
        crate = stick / "_Serato_" / "Subcrates" / "Openers.crate"
        playlist = stick / "PIONEER" / "Playlists" / "Openers.m3u"
        return stick, crate, playlist, preset_id

    def _usb_apply(self, stick: Path, preset_id: str, fingerprint: str | None = None) -> None:
        import usb_presets

        plan = usb_presets.preview(stick, preset_id)
        usb_presets.apply_preset(
            stick,
            preset_id,
            confirm=True,
            fingerprint=fingerprint or str(plan["fingerprint"]),
            serato_running=lambda: False,
            rekordbox_open=lambda: False,
            take=lambda: "lib-snap",
        )

    def _crate_members(self, path: Path) -> list[str]:
        import snapshots

        return [item.replace("\\", "/") for item in snapshots.parse_serato_bytes(path.read_bytes())]


class NeverExportRouteTests(unittest.TestCase):
    def test_routes_add_and_remove_without_writing_the_library(self) -> None:
        config = tempfile.TemporaryDirectory()
        env = mock.patch.dict(os.environ, {app_config.CONFIG_ENV: config.name})
        env.start()
        missing = Path(config.name) / "missing" / "master.sqlite"
        old = library.MASTER
        library.MASTER = str(missing)
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        host, port = httpd.server_address[:2]
        base = f"http://{host}:{port}"

        def post(body: dict[str, object]) -> dict[str, object]:
            request = urllib.request.Request(
                f"{base}/api/never-export",
                data=json.dumps(body).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(request, timeout=10) as response:
                return json.loads(response.read().decode("utf-8"))

        try:
            added = post({
                "action": "add",
                "space": SPACE,
                "kind": "tag",
                "field": "grouping",
                "value": "Archived",
            })
            with urllib.request.urlopen(
                f"{base}/api/never-export?space=Serato%20Library", timeout=10
            ) as response:
                listed = json.loads(response.read().decode("utf-8"))
            rule_id = added["rules"][0]["id"]
            removed = post({"action": "remove", "space": SPACE, "id": rule_id})
            with self.assertRaises(urllib.error.HTTPError) as refused:
                post({"action": "add", "space": "Nowhere", "kind": "folder", "path": "x"})
            with self.assertRaises(urllib.error.HTTPError) as invalid:
                post({"action": "rename", "space": SPACE})
        finally:
            httpd.shutdown()
            httpd.server_close()
            library.MASTER = old
            env.stop()
            config.cleanup()
        self.assertEqual(listed["rules"][0]["value"], "Archived")
        self.assertEqual(removed["rules"], [])
        self.assertEqual(refused.exception.code, 400)
        self.assertEqual(invalid.exception.code, 400)
        self.assertFalse(missing.exists())

    def test_docs_name_the_route(self) -> None:
        root = Path(__file__).resolve().parents[1]
        text = (root / "docs" / "architecture.md").read_text(encoding="utf-8")
        self.assertIn("`/api/never-export`", text)
        agents = (root / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("`never_export.py`", agents)
        self.assertIn("`/api/never-export`", agents)
        self.assertEqual(agents, (root / "CLAUDE.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
