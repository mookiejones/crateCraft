"""Stick clutter cleanup stays off and lists files before deleting."""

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
import server
import stick_cleanup
import volumes
from library import LibraryError


APPLEDOUBLE = b"\x00\x05\x16\x07apple"


def _touch(path: Path, text: str = "x") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _appledouble(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(APPLEDOUBLE)


class StickCleanupTests(unittest.TestCase):
    def _world(self, role: str = "gig"):
        folder = tempfile.TemporaryDirectory()
        root = Path(folder.name)
        stick = root / "stick"
        stick.mkdir()
        _touch(stick / ".DS_Store", "finder")
        _appledouble(stick / "Music" / "._song.mp3")
        _touch(stick / "Thumbs.db", "thumbs")
        _touch(stick / "Music" / "song.mp3", "audio")
        _touch(stick / "PIONEER" / "rekordbox" / "export.pdb", "pdb")
        config = root / "config"
        config.mkdir()
        real = volumes.volume_of

        def volume_of(path: str) -> volumes.Volume | None:
            text = str(path)
            if text == str(stick) or text.startswith(str(stick) + os.sep):
                return volumes.Volume("GIG", str(stick), "posix")
            return real(path)

        patches = [
            mock.patch.dict(os.environ, {app_config.CONFIG_ENV: str(config)}),
            mock.patch("volumes.volume_of", side_effect=volume_of),
            mock.patch("snapshots.serato_dj_running", return_value=False),
            mock.patch("other_dj.apps_open", return_value=[]),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(folder.cleanup)
        drive_roles.set_role(str(stick), role, "GIG")
        return stick

    def test_preview_lists_clutter_and_does_not_delete(self) -> None:
        stick = self._world()
        plan = stick_cleanup.preview(stick, cleanup=False)
        names = {row["rel"] for row in plan["files"]}
        self.assertEqual(names, {".DS_Store", "Music/._song.mp3", "Thumbs.db"})
        self.assertFalse(plan["written"])
        self.assertFalse(plan["cleanup"])
        self.assertTrue((stick / ".DS_Store").is_file())
        self.assertTrue((stick / "Music" / "song.mp3").is_file())
        self.assertTrue((stick / "PIONEER" / "rekordbox" / "export.pdb").is_file())

    def test_apply_without_opt_in_or_confirm_deletes_nothing(self) -> None:
        stick = self._world()
        plan = stick_cleanup.preview(stick, cleanup=True)
        off = stick_cleanup.apply(
            stick, cleanup=False, confirm=True, fingerprint=str(plan["fingerprint"])
        )
        self.assertFalse(off["written"])
        self.assertTrue((stick / ".DS_Store").is_file())
        preview = stick_cleanup.apply(
            stick, cleanup=True, confirm=False, fingerprint=str(plan["fingerprint"])
        )
        self.assertTrue(preview["preview"])
        self.assertFalse(preview["written"])
        self.assertTrue((stick / "Thumbs.db").is_file())

    def test_confirmed_cleanup_deletes_only_listed_clutter(self) -> None:
        stick = self._world()
        plan = stick_cleanup.preview(stick, cleanup=True)
        written = stick_cleanup.apply(
            stick,
            cleanup=True,
            confirm=True,
            fingerprint=str(plan["fingerprint"]),
        )
        self.assertTrue(written["written"])
        self.assertFalse((stick / ".DS_Store").exists())
        self.assertFalse((stick / "Thumbs.db").exists())
        self.assertFalse((stick / "Music" / "._song.mp3").exists())
        self.assertTrue((stick / "Music" / "song.mp3").is_file())
        self.assertEqual(
            (stick / "PIONEER" / "rekordbox" / "export.pdb").read_text(encoding="utf-8"),
            "pdb",
        )
        restored = stick_cleanup.undo(stick, str(written["snapshot_id"]), confirm=True)
        self.assertTrue(restored["written"])
        self.assertTrue((stick / ".DS_Store").is_file())

    def test_archive_and_stale_fingerprint_refuse(self) -> None:
        stick = self._world(role="archive")
        with self.assertRaises(LibraryError):
            stick_cleanup.preview(stick, cleanup=False)
        gig = self._world()
        plan = stick_cleanup.preview(gig, cleanup=True)
        _touch(gig / "extra" / ".DS_Store", "later")
        with self.assertRaises(LibraryError):
            stick_cleanup.apply(
                gig, cleanup=True, confirm=True, fingerprint=str(plan["fingerprint"])
            )
        self.assertTrue((gig / ".DS_Store").is_file())

    def test_raw_filesystem_prefix_is_required_before_directory_read(self) -> None:
        stick = self._world()
        raw = os.path.abspath(str(stick))
        self.assertEqual(stick_cleanup._raw_under_fs(raw), raw)
        self.assertTrue(raw.startswith(stick_cleanup._fs_prefix(raw)))
        self.assertIsNone(stick_cleanup._raw_under_fs("stick"))
        plan = stick_cleanup.preview(stick, cleanup=False)
        self.assertFalse(plan["written"])
        self.assertTrue((stick / ".DS_Store").is_file())

    def test_relative_and_parent_paths_are_refused(self) -> None:
        stick = self._world()
        with self.assertRaises(LibraryError):
            stick_cleanup.preview(Path("stick"), cleanup=False)
        escaped = stick / ".." / "stick"
        plan = stick_cleanup.preview(escaped, cleanup=False)
        self.assertFalse(plan["written"])
        self.assertTrue((stick / ".DS_Store").is_file())

    def test_symlink_stick_is_refused(self) -> None:
        stick = self._world()
        link = stick.parent / "stick-link"
        link.symlink_to(stick)
        with self.assertRaises(LibraryError):
            stick_cleanup.preview(link, cleanup=False)
        self.assertTrue((stick / ".DS_Store").is_file())

    def test_listing_fingerprint_allows_later_opt_in(self) -> None:
        stick = self._world()
        listed = stick_cleanup.listing(str(stick))
        written = stick_cleanup.apply(
            stick,
            cleanup=True,
            confirm=True,
            fingerprint=str(listed["fingerprint"]),
        )
        self.assertTrue(written["written"])
        self.assertFalse((stick / ".DS_Store").exists())
        self.assertTrue((stick / "PIONEER" / "rekordbox" / "export.pdb").is_file())

    def test_plain_dot_underscore_file_is_not_clutter(self) -> None:
        stick = self._world()
        fake = stick / "Music" / "._my_mix.mp3"
        _touch(fake, "not appledouble")
        plan = stick_cleanup.preview(stick, cleanup=False)
        names = {row["rel"] for row in plan["files"]}
        self.assertNotIn("Music/._my_mix.mp3", names)
        written = stick_cleanup.apply(
            stick,
            cleanup=True,
            confirm=True,
            fingerprint=str(plan["fingerprint"]),
        )
        self.assertTrue(written["written"])
        self.assertTrue(fake.is_file())
        self.assertEqual(fake.read_text(encoding="utf-8"), "not appledouble")

    def test_running_apps_refuse_cleanup(self) -> None:
        stick = self._world()
        plan = stick_cleanup.preview(stick, cleanup=False)
        with mock.patch("snapshots.serato_dj_running", return_value=True):
            with self.assertRaises(LibraryError):
                stick_cleanup.apply(
                    stick,
                    cleanup=True,
                    confirm=True,
                    fingerprint=str(plan["fingerprint"]),
                )
        self.assertTrue((stick / ".DS_Store").is_file())
        with mock.patch("other_dj.apps_open", return_value=["rekordbox"]):
            with self.assertRaises(LibraryError):
                stick_cleanup.apply(
                    stick,
                    cleanup=True,
                    confirm=True,
                    fingerprint=str(plan["fingerprint"]),
                )
        self.assertTrue((stick / "Thumbs.db").is_file())

    def test_symlink_swap_does_not_delete_export(self) -> None:
        stick = self._world()
        plan = stick_cleanup.preview(stick, cleanup=False)
        real_scan = stick_cleanup._scan

        def swapping_scan(root: Path) -> list[dict[str, object]]:
            files = real_scan(root)
            clutter = stick / ".DS_Store"
            if clutter.is_file() and not clutter.is_symlink():
                clutter.unlink()
                clutter.symlink_to(stick / "PIONEER" / "rekordbox" / "export.pdb")
            return files

        with mock.patch("stick_cleanup._scan", side_effect=swapping_scan):
            with self.assertRaises(LibraryError):
                stick_cleanup.apply(
                    stick,
                    cleanup=True,
                    confirm=True,
                    fingerprint=str(plan["fingerprint"]),
                )
        self.assertEqual(
            (stick / "PIONEER" / "rekordbox" / "export.pdb").read_text(encoding="utf-8"),
            "pdb",
        )
        self.assertTrue((stick / "Thumbs.db").is_file())

    def test_symlink_clutter_is_not_listed_or_followed(self) -> None:
        stick = self._world()
        target = stick / "Music" / "song.mp3"
        link = stick / "Music" / "._link.mp3"
        link.symlink_to(target)
        plan = stick_cleanup.preview(stick, cleanup=False)
        names = {row["rel"] for row in plan["files"]}
        self.assertNotIn("Music/._link.mp3", names)
        self.assertTrue(target.is_file())

    def test_routes_and_docs(self) -> None:
        stick = self._world()
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        host, port = httpd.server_address[:2]
        try:
            with urllib.request.urlopen(
                f"http://{host}:{port}/api/stick-cleanup?drive={stick}",
                timeout=10,
            ) as response:
                body = json.loads(response.read().decode("utf-8"))
            request = urllib.request.Request(
                f"http://{host}:{port}/api/stick-cleanup",
                data=json.dumps({
                    "action": "apply",
                    "drive": str(stick),
                    "cleanup": False,
                    "confirm": True,
                    "fingerprint": body["fingerprint"],
                }).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(request, timeout=10) as response:
                applied = json.loads(response.read().decode("utf-8"))
        finally:
            httpd.shutdown()
            httpd.server_close()
        self.assertFalse(body["written"])
        self.assertGreaterEqual(body["count"], 3)
        self.assertFalse(applied["written"])
        self.assertTrue((stick / ".DS_Store").is_file())
        root = Path(__file__).resolve().parents[1]
        agents = (root / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("`stick_cleanup.py`", agents)
        self.assertIn("`/api/stick-cleanup`", agents)
        self.assertEqual(agents, (root / "CLAUDE.md").read_text(encoding="utf-8"))
        architecture = (root / "docs" / "architecture.md").read_text(encoding="utf-8")
        self.assertIn("`/api/stick-cleanup`", architecture)
