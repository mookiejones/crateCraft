"""Lost-and-found text file on a gig USB (#378). Synthetic files only."""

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
import lost_and_found
import server
import volumes
from library import LibraryError
from tests.fixture import TempLibrary


def _touch(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class LostAndFoundTests(unittest.TestCase):
    """Opt-in write, opt-out, overwrite confirm, and stick safety."""

    def _world(self, role: str = "gig"):
        folder = tempfile.TemporaryDirectory()
        root = Path(folder.name)
        stick = root / "stick"
        stick.mkdir()
        _touch(stick / "Notes" / "todo.txt", "leave me")
        _touch(stick / "keep-root.txt", "root stays")
        export = stick / "PIONEER" / "rekordbox" / "export.pdb"
        _touch(export, "pdb-bytes")
        crate = stick / "_Serato_" / "Subcrates" / "Openers.crate"
        _touch(crate, "crate-bytes")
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
            mock.patch("lost_and_found.volumes.volume_of", side_effect=volume_of),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(folder.cleanup)
        drive_roles.set_role(str(stick), role, "GIG")
        return stick, config, export, crate

    def _preview(self, stick: Path, **overrides: object) -> dict[str, object]:
        body = {
            "opt_in": True,
            "name": "Alex Rivera",
            "phone": "555-0100",
            "other": "",
        }
        body.update(overrides)
        return lost_and_found.preview(
            stick,
            opt_in=body["opt_in"] is True,
            name=str(body["name"]),
            phone=str(body["phone"]),
            other=str(body["other"]),
        )

    def test_opt_in_writes_the_text_file(self) -> None:
        stick, _config, export, crate = self._world()
        plan = self._preview(stick)
        self.assertIs(plan["preview"], True)
        self.assertIs(plan["written"], False)
        self.assertFalse((stick / lost_and_found.FILE_NAME).exists())
        written = lost_and_found.apply(
            stick,
            opt_in=True,
            name="Alex Rivera",
            phone="555-0100",
            other="",
            confirm=True,
            confirm_overwrite=False,
            fingerprint=str(plan["fingerprint"]),
        )
        dest = stick / lost_and_found.FILE_NAME
        self.assertIs(written["written"], True)
        self.assertTrue(dest.is_file())
        raw = dest.read_bytes()
        self.assertNotIn(b"\r", raw)
        text = raw.decode("utf-8")
        self.assertIn("Alex Rivera", text)
        self.assertIn("555-0100", text)
        self.assertEqual(export.read_text(encoding="utf-8"), "pdb-bytes")
        self.assertEqual(crate.read_text(encoding="utf-8"), "crate-bytes")
        self.assertEqual((stick / "keep-root.txt").read_text(encoding="utf-8"), "root stays")
        self.assertIs(written["library_written"], False)
        self.assertIs(written["export_written"], False)

    def test_opt_out_writes_nothing(self) -> None:
        stick, _config, export, crate = self._world()
        plan = self._preview(stick, opt_in=False)
        self.assertIs(plan["would_write"], False)
        report = lost_and_found.apply(
            stick,
            opt_in=False,
            name="Alex Rivera",
            phone="555-0100",
            other="",
            confirm=True,
            confirm_overwrite=False,
            fingerprint=str(plan["fingerprint"]),
        )
        self.assertIs(report["written"], False)
        self.assertFalse((stick / lost_and_found.FILE_NAME).exists())
        self.assertEqual(export.read_text(encoding="utf-8"), "pdb-bytes")
        self.assertEqual(crate.read_text(encoding="utf-8"), "crate-bytes")

    def test_existing_file_needs_overwrite_confirm(self) -> None:
        stick, _config, _export, _crate = self._world()
        dest = stick / lost_and_found.FILE_NAME
        dest.write_text("old contact\n", encoding="utf-8")
        plan = self._preview(stick)
        self.assertIs(plan["exists"], True)
        with self.assertRaises(LibraryError) as raised:
            lost_and_found.apply(
                stick,
                opt_in=True,
                name="Alex Rivera",
                phone="555-0100",
                other="",
                confirm=True,
                confirm_overwrite=False,
                fingerprint=str(plan["fingerprint"]),
            )
        self.assertEqual(raised.exception.status, 409)
        self.assertEqual(dest.read_text(encoding="utf-8"), "old contact\n")
        written = lost_and_found.apply(
            stick,
            opt_in=True,
            name="Alex Rivera",
            phone="555-0100",
            other="",
            confirm=True,
            confirm_overwrite=True,
            fingerprint=str(plan["fingerprint"]),
        )
        self.assertIs(written["written"], True)
        self.assertIn("Alex Rivera", dest.read_text(encoding="utf-8"))

    def test_apply_without_confirm_is_preview(self) -> None:
        stick, _config, _export, _crate = self._world()
        report = lost_and_found.action({
            "action": "apply",
            "stick": str(stick),
            "opt_in": True,
            "name": "Alex Rivera",
            "phone": "555-0100",
            "confirm": False,
        })
        self.assertIs(report["preview"], True)
        self.assertFalse((stick / lost_and_found.FILE_NAME).exists())

    def test_empty_contact_is_refused(self) -> None:
        stick, _config, _export, _crate = self._world()
        plan = self._preview(stick, name="", phone="", other="")
        with self.assertRaises(LibraryError) as raised:
            lost_and_found.apply(
                stick,
                opt_in=True,
                name="",
                phone="",
                other="",
                confirm=True,
                confirm_overwrite=False,
                fingerprint=str(plan["fingerprint"]),
            )
        self.assertEqual(raised.exception.status, 400)
        self.assertFalse((stick / lost_and_found.FILE_NAME).exists())

    def test_other_contact_alone_is_enough(self) -> None:
        stick, _config, _export, _crate = self._world()
        plan = self._preview(stick, name="", phone="", other="alex@example.test")
        written = lost_and_found.apply(
            stick,
            opt_in=True,
            name="",
            phone="",
            other="alex@example.test",
            confirm=True,
            confirm_overwrite=False,
            fingerprint=str(plan["fingerprint"]),
        )
        self.assertIs(written["written"], True)
        self.assertIn("alex@example.test", (stick / lost_and_found.FILE_NAME).read_text(encoding="utf-8"))

    def test_archive_is_refused(self) -> None:
        stick, _config, _export, _crate = self._world(role="archive")
        with self.assertRaises(LibraryError) as raised:
            self._preview(stick)
        self.assertEqual(raised.exception.status, 400)
        self.assertFalse((stick / lost_and_found.FILE_NAME).exists())

    def test_unmounted_stick_is_refused(self) -> None:
        stick, _config, _export, _crate = self._world()
        missing = stick / "gone"
        drive_roles.set_role(str(missing), "gig", "GONE")
        with self.assertRaises(LibraryError) as raised:
            lost_and_found.preview(
                missing,
                opt_in=True,
                name="Alex Rivera",
                phone="555-0100",
                other="",
            )
        self.assertEqual(raised.exception.status, 400)

    def test_symlink_file_is_refused(self) -> None:
        stick, _config, _export, _crate = self._world()
        target = stick / "secret.txt"
        target.write_text("secret\n", encoding="utf-8")
        dest = stick / lost_and_found.FILE_NAME
        dest.symlink_to(target)
        with self.assertRaises(LibraryError) as raised:
            self._preview(stick)
        self.assertEqual(raised.exception.status, 400)
        self.assertEqual(target.read_text(encoding="utf-8"), "secret\n")

    def test_library_file_is_not_opened_or_written(self) -> None:
        stick, _config, _export, _crate = self._world()
        with TempLibrary() as temp:
            before = Path(temp.db).read_bytes()
            plan = self._preview(stick)
            lost_and_found.apply(
                stick,
                opt_in=True,
                name="Alex Rivera",
                phone="555-0100",
                other="",
                confirm=True,
                confirm_overwrite=False,
                fingerprint=str(plan["fingerprint"]),
            )
            self.assertEqual(Path(temp.db).read_bytes(), before)
            self.assertEqual(library.MASTER, temp.db)

    def test_windows_style_root_stays_inside_the_stick(self) -> None:
        stick, _config, _export, _crate = self._world()
        plan = self._preview(stick)
        dest = (stick / lost_and_found.FILE_NAME).resolve()
        self.assertEqual(dest.parent, stick.resolve())
        self.assertEqual(plan["file_name"], "LOST AND FOUND.txt")
        self.assertNotIn("..", str(plan["file_name"]))

    def test_snapshot_runs_when_serato_crates_exist(self) -> None:
        stick, config, _export, crate = self._world()
        plan = self._preview(stick)
        lost_and_found.apply(
            stick,
            opt_in=True,
            name="Alex Rivera",
            phone="555-0100",
            other="",
            confirm=True,
            confirm_overwrite=False,
            fingerprint=str(plan["fingerprint"]),
        )
        snaps = list((config / "stick-snapshots").glob("*"))
        self.assertTrue(snaps)
        copied = list(snaps[0].rglob("Openers.crate"))
        self.assertTrue(copied)
        self.assertEqual(copied[0].read_text(encoding="utf-8"), "crate-bytes")
        self.assertEqual(crate.read_text(encoding="utf-8"), "crate-bytes")

    def test_bundled_write_skips_a_second_snapshot(self) -> None:
        stick, config, export, _crate = self._world()
        plan = self._preview(stick)
        lost_and_found.apply(
            stick,
            opt_in=True,
            name="Alex Rivera",
            phone="555-0100",
            other="",
            confirm=True,
            confirm_overwrite=False,
            fingerprint=str(plan["fingerprint"]),
            already_snapshotted=True,
        )
        self.assertFalse((config / "stick-snapshots").exists())
        self.assertTrue((stick / lost_and_found.FILE_NAME).is_file())
        self.assertEqual(export.read_text(encoding="utf-8"), "pdb-bytes")

    def test_undo_puts_the_previous_file_back(self) -> None:
        stick, _config, _export, _crate = self._world()
        dest = stick / lost_and_found.FILE_NAME
        dest.write_text("old contact\n", encoding="utf-8")
        plan = self._preview(stick)
        written = lost_and_found.apply(
            stick,
            opt_in=True,
            name="Alex Rivera",
            phone="555-0100",
            other="",
            confirm=True,
            confirm_overwrite=True,
            fingerprint=str(plan["fingerprint"]),
        )
        lost_and_found.undo(stick, str(written["snapshot_id"]), confirm=True)
        self.assertEqual(dest.read_text(encoding="utf-8"), "old contact\n")

    def test_partial_symlink_does_not_write_outside(self) -> None:
        stick, _config, _export, _crate = self._world()
        outside = stick.parent / "outside-partial.txt"
        outside.write_text("keep outside\n", encoding="utf-8")
        partial = stick / (lost_and_found.FILE_NAME + ".partial")
        partial.symlink_to(outside)
        plan = self._preview(stick)
        with self.assertRaises(LibraryError) as raised:
            lost_and_found.apply(
                stick,
                opt_in=True,
                name="Alex Rivera",
                phone="555-0100",
                other="",
                confirm=True,
                confirm_overwrite=False,
                fingerprint=str(plan["fingerprint"]),
            )
        self.assertEqual(raised.exception.status, 400)
        self.assertEqual(outside.read_text(encoding="utf-8"), "keep outside\n")
        dest = stick / lost_and_found.FILE_NAME
        self.assertFalse(dest.exists())
        self.assertFalse(dest.is_symlink())

    def test_symlinked_folder_inside_the_stick_is_refused(self) -> None:
        stick, _config, _export, _crate = self._world()
        outside = stick.parent / "outside-folder"
        outside.mkdir()
        (outside / "sub").mkdir()
        (stick / "link").symlink_to(outside)
        with self.assertRaises(LibraryError) as raised:
            lost_and_found.preview(
                stick / "link" / "sub",
                opt_in=True,
                name="Alex Rivera",
                phone="555-0100",
                other="",
            )
        self.assertEqual(raised.exception.status, 400)
        self.assertFalse((outside / "sub" / lost_and_found.FILE_NAME).exists())
        self.assertFalse((stick / lost_and_found.FILE_NAME).exists())

    def test_non_utf8_existing_file_can_be_previewed(self) -> None:
        stick, _config, _export, _crate = self._world()
        dest = stick / lost_and_found.FILE_NAME
        dest.write_bytes(b"\xff\xfe not utf-8\n")
        plan = self._preview(stick)
        self.assertIs(plan["exists"], True)
        self.assertTrue(plan["fingerprint"])
        written = lost_and_found.apply(
            stick,
            opt_in=True,
            name="Alex Rivera",
            phone="555-0100",
            other="",
            confirm=True,
            confirm_overwrite=True,
            fingerprint=str(plan["fingerprint"]),
        )
        self.assertIs(written["written"], True)
        self.assertIn("Alex Rivera", dest.read_text(encoding="utf-8"))

    def test_blank_contact_preview_has_no_header(self) -> None:
        stick, _config, _export, _crate = self._world()
        plan = self._preview(stick, name="", phone="", other="")
        self.assertIs(plan["would_write"], False)
        self.assertEqual(plan["text"], "")

    def test_rollback_does_not_follow_a_replaced_symlink(self) -> None:
        stick, config, _export, _crate = self._world()
        dest = stick / lost_and_found.FILE_NAME
        dest.write_text("old contact\n", encoding="utf-8")
        journal = lost_and_found._Journal(stick)
        journal.remember(dest)
        dest.write_text("new contact\n", encoding="utf-8")
        outside = stick.parent / "outside-rollback.txt"
        outside.write_text("keep rollback\n", encoding="utf-8")
        dest.unlink()
        dest.symlink_to(outside)
        journal.rollback()
        self.assertEqual(outside.read_text(encoding="utf-8"), "keep rollback\n")
        self.assertFalse(dest.is_symlink())
        self.assertEqual(dest.read_text(encoding="utf-8"), "old contact\n")
        self.assertTrue((config / lost_and_found.JOURNAL_NAME).is_dir())

    def test_stale_fingerprint_writes_nothing(self) -> None:
        stick, _config, _export, _crate = self._world()
        with self.assertRaises(LibraryError) as raised:
            lost_and_found.apply(
                stick,
                opt_in=True,
                name="Alex Rivera",
                phone="555-0100",
                other="",
                confirm=True,
                confirm_overwrite=False,
                fingerprint="nope",
            )
        self.assertEqual(raised.exception.status, 409)
        self.assertFalse((stick / lost_and_found.FILE_NAME).exists())


class LostAndFoundRouteTests(unittest.TestCase):
    """GET and POST /api/lost-and-found."""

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

    def test_get_lists_drives_without_writing(self) -> None:
        status, body = self._call("/api/lost-and-found")
        self.assertEqual(status, 200)
        self.assertIs(body["written"], False)
        self.assertEqual(body["file_name"], "LOST AND FOUND.txt")
        self.assertIn("connected", body)

    def test_unknown_action_is_400(self) -> None:
        status, body = self._call("/api/lost-and-found", {"action": "format"})
        self.assertEqual(status, 400)
        self.assertIn("error", body)

    def test_docs_name_the_route(self) -> None:
        root = Path(__file__).resolve().parents[1]
        architecture = (root / "docs" / "architecture.md").read_text(encoding="utf-8")
        agents = (root / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("`/api/lost-and-found`", architecture)
        self.assertIn("`/api/lost-and-found`", agents)
        self.assertIn("lost_and_found.py", agents)
