"""Carry-over table and OneLibrary player warning on the Rekordbox export."""

from __future__ import annotations

import json
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import rekordbox
import server
import stick_health
from tests.fixture import TempLibrary

ROOT = Path(__file__).resolve().parents[1]
NOTE = (ROOT / "docs" / "onelibrary.md").read_text(encoding="utf-8")


class CarryOverTableTests(unittest.TestCase):
    def test_table_names_carried_partial_and_left_out_rows(self) -> None:
        rows = {row["id"]: row["carries"] for row in rekordbox.carry_over_table()}
        self.assertEqual(rows["crates"], "yes")
        self.assertEqual(rows["hot_cues"], "yes")
        self.assertEqual(rows["memory_cues"], "partial")
        self.assertEqual(rows["beatgrid"], "partial")
        self.assertEqual(rows["flips"], "no")
        self.assertEqual(rows["stems"], "no")
        self.assertEqual(rows["smart_rules"], "no")
        self.assertEqual(rows["usb"], "no")
        self.assertEqual(rows["streaming"], "no")
        self.assertEqual(rows["cloud"], "no")

    def test_memory_cues_off_does_not_carry_memory_cues(self) -> None:
        rows = {
            row["id"]: row["carries"]
            for row in rekordbox.carry_over_table(memory_cues=False, hot_loops=True)
        }
        self.assertEqual(rows["memory_cues"], "no")
        self.assertEqual(rows["hot_cues"], "yes")

    def test_onelibrary_players_match_the_research_note(self) -> None:
        warning = rekordbox.onelibrary_warning()
        self.assertEqual(warning["players"], list(stick_health.ONELIBRARY_PLAYERS))
        self.assertFalse(warning["verified"])
        self.assertTrue(warning["convert"])
        self.assertFalse(warning["writes_onelibrary"])
        for name in warning["players"]:
            self.assertIn(name, NOTE)
        self.assertIn("crateCraft does not write OneLibrary today", NOTE)

    def test_report_json_includes_the_table_and_the_players(self) -> None:
        with TempLibrary():
            httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            host, port = httpd.server_address[:2]
            url = (
                f"http://{host}:{port}/api/export.rekordbox.xml"
                "?space=Serato%20Library&crate=all&report=1&memory=0"
            )
            try:
                with urllib.request.urlopen(url, timeout=10) as response:
                    body = json.loads(response.read().decode("utf-8"))
            finally:
                httpd.shutdown()
                httpd.server_close()
        rows = {row["id"]: row["carries"] for row in body["carry_over"]}
        self.assertEqual(rows["usb"], "no")
        self.assertEqual(rows["memory_cues"], "no")
        self.assertEqual(
            body["onelibrary"]["players"],
            list(stick_health.ONELIBRARY_PLAYERS),
        )
        self.assertFalse(body["onelibrary"]["verified"])
        self.assertIsInstance(body["report"], list)
