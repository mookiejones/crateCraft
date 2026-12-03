"""Shared loss codes. The export return stays a pair of xml and sentences."""

from __future__ import annotations

import json
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer

import drive_check
import loss_codes
import rekordbox
import server
from tests.fixture import TempLibrary


class ExportCodeTests(unittest.TestCase):
    def test_only_loss_report_situations_emit_codes(self) -> None:
        self.assertEqual(loss_codes.export_codes(), [])
        self.assertEqual(
            loss_codes.export_codes(missing_file=2),
            [loss_codes.FILE_MISSING],
        )
        self.assertEqual(
            loss_codes.export_codes(unreadable_names=["a.mp3"]),
            [loss_codes.FILE_MISSING],
        )
        self.assertEqual(
            loss_codes.export_codes(unicode_names=["ñ.mp3"], invalid_names=["a"]),
            [loss_codes.FORMAT_UNSUPPORTED],
        )
        self.assertEqual(
            loss_codes.export_codes(missing_file=1, invalid_names=["a\x00b"]),
            [loss_codes.FILE_MISSING, loss_codes.FORMAT_UNSUPPORTED],
        )
        for code in (
            loss_codes.SOURCE_OFFLINE,
            loss_codes.ADDED_AFTER_EXPORT,
            loss_codes.NOT_ON_STICK,
        ):
            self.assertIn(code, loss_codes.CODES)
            self.assertNotIn(code, loss_codes.export_codes(missing_file=1, invalid_names=["x"]))

    def test_unsafe_name_is_the_illegal_set_and_a_trailing_dot_or_space(self) -> None:
        self.assertTrue(loss_codes.name_unsupported(r"E:\Music\bad?.mp3"))
        self.assertTrue(loss_codes.name_unsupported("/Volumes/GIG/Music/song.mp3 "))
        self.assertTrue(loss_codes.name_unsupported("/Volumes/GIG/Music/song."))
        self.assertFalse(loss_codes.name_unsupported(r"E:\Music\song.mp3"))
        self.assertFalse(loss_codes.name_unsupported("/Volumes/GIG/Music/song.mp3"))
        self.assertFalse(loss_codes.name_unsupported("Music/song.mp3"))

    def test_fat_size_uses_the_drive_check_limit(self) -> None:
        huge = drive_check.FAT32_MAX_BYTES + 1
        self.assertTrue(loss_codes.size_unsupported(huge, "fat32"))
        self.assertTrue(loss_codes.size_unsupported(huge, "vfat"))
        self.assertFalse(loss_codes.size_unsupported(drive_check.FAT32_MAX_BYTES, "FAT32"))
        self.assertFalse(loss_codes.size_unsupported(huge, "exfat"))
        self.assertFalse(loss_codes.size_unsupported(huge, "apfs"))
        self.assertFalse(loss_codes.size_unsupported(huge, None))
        self.assertFalse(loss_codes.size_unsupported(None, "fat32"))

    def test_export_still_returns_sentences_and_can_fill_codes(self) -> None:
        with TempLibrary():
            bare = rekordbox.export_rekordbox("Serato Library", None)
            self.assertEqual(len(bare), 2)
            self.assertIsInstance(bare[1], list)
            self.assertTrue(all(isinstance(line, str) for line in bare[1]))
            codes: list[str] = []
            xml_text, report = rekordbox.export_rekordbox(
                "Serato Library", None, codes_out=codes
            )
            self.assertTrue(xml_text.startswith("<?xml"))
            self.assertIsInstance(report, list)
            self.assertIn(loss_codes.FILE_MISSING, codes)


class ExportRouteTests(unittest.TestCase):
    def test_report_json_includes_loss_codes(self) -> None:
        with TempLibrary():
            httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            host, port = httpd.server_address[:2]
            url = (
                f"http://{host}:{port}/api/export.rekordbox.xml"
                "?space=Serato%20Library&crate=all&report=1"
            )
            try:
                with urllib.request.urlopen(url, timeout=10) as response:
                    body = json.loads(response.read().decode("utf-8"))
            finally:
                httpd.shutdown()
                httpd.server_close()
        self.assertIsInstance(body["report"], list)
        self.assertTrue(all(isinstance(line, str) for line in body["report"]))
        self.assertIn(loss_codes.FILE_MISSING, body["loss_codes"])
        self.assertNotIn(loss_codes.SOURCE_OFFLINE, body["loss_codes"])
        self.assertNotIn(loss_codes.NOT_ON_STICK, body["loss_codes"])
        self.assertNotIn(loss_codes.ADDED_AFTER_EXPORT, body["loss_codes"])
