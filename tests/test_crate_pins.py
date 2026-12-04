"""Pinned crates (#545).

Pins live in ``crate-pins.json`` beside settings. Pinning never opens or
writes the Serato library, and unpinning never deletes or renames a crate.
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
from unittest import mock

import app_config
import crate_pins
import error_codes
import library
import server

SPACE = "Serato Library"


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class PinStoreTests(unittest.TestCase):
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

    def test_empty_when_nothing_is_pinned(self) -> None:
        self.assertEqual(crate_pins.report(SPACE), {"space": SPACE, "pins": []})
        self.assertFalse(crate_pins.pins_path().exists())

    def test_pin_persists_beside_settings_and_survives_a_reload(self) -> None:
        crate_pins.update({"action": "pin", "id": 7, "added": 1700, "name": "Tonight"}, SPACE)
        crate_pins.update({"action": "pin", "id": 3, "added": None, "name": "Warmup"}, SPACE)
        path = crate_pins.pins_path()
        self.assertEqual(path.parent, app_config.config_dir())
        self.assertEqual(path.name, "crate-pins.json")
        self.assertFalse((self.library_dir / "crate-pins.json").exists())
        reread = crate_pins.report(SPACE)
        self.assertEqual(
            reread["pins"],
            [
                {"id": 7, "added": 1700, "name": "Tonight"},
                {"id": 3, "added": None, "name": "Warmup"},
            ],
        )

    def test_repin_keeps_place_and_refreshes_name(self) -> None:
        crate_pins.update({"action": "pin", "id": 1, "added": 5, "name": "A"}, SPACE)
        crate_pins.update({"action": "pin", "id": 2, "added": 6, "name": "B"}, SPACE)
        body = crate_pins.update({"action": "pin", "id": 1, "added": 5, "name": "A2"}, SPACE)
        self.assertEqual([pin["id"] for pin in body["pins"]], [1, 2])
        self.assertEqual(body["pins"][0]["name"], "A2")

    def test_unpin_removes_only_that_pin(self) -> None:
        crate_pins.update({"action": "pin", "id": 1, "added": 5, "name": "A"}, SPACE)
        crate_pins.update({"action": "pin", "id": 2, "added": 6, "name": "B"}, SPACE)
        body = crate_pins.update({"action": "unpin", "id": 1}, SPACE)
        self.assertEqual([pin["id"] for pin in body["pins"]], [2])
        self.assertEqual([pin["id"] for pin in crate_pins.report(SPACE)["pins"]], [2])

    def test_unpin_of_a_stale_or_unknown_id_is_not_an_error_and_does_not_write(self) -> None:
        body = crate_pins.update({"action": "unpin", "id": 99}, SPACE)
        self.assertEqual(body["pins"], [])
        self.assertFalse(crate_pins.pins_path().exists())

    def test_pins_are_kept_per_space_and_per_library(self) -> None:
        crate_pins.update({"action": "pin", "id": 1, "added": 5, "name": "A"}, SPACE)
        crate_pins.update({"action": "pin", "id": 2, "added": 6, "name": "V"}, "Serato Video")
        self.assertEqual([pin["id"] for pin in crate_pins.report(SPACE)["pins"]], [1])
        self.assertEqual([pin["id"] for pin in crate_pins.report("Serato Video")["pins"]], [2])
        other = self.library_dir / "other" / "master.sqlite"
        other.parent.mkdir()
        library.MASTER = str(other)
        self.assertEqual(crate_pins.report(SPACE)["pins"], [])

    def test_pin_and_unpin_do_not_touch_the_library_file(self) -> None:
        before = _digest(self.master)
        crate_pins.update({"action": "pin", "id": 4, "added": 1, "name": "Set"}, SPACE)
        crate_pins.update({"action": "unpin", "id": 4}, SPACE)
        self.assertEqual(_digest(self.master), before)
        self.assertEqual(sorted(p.name for p in self.library_dir.iterdir()), ["master.sqlite"])

    def test_refuses_bad_requests_before_writing(self) -> None:
        bad: list[dict[str, object]] = [
            {"action": "delete", "id": 1},
            {"action": "pin", "id": 0},
            {"action": "pin", "id": True},
            {"action": "pin", "id": "3"},
            {"action": "pin", "id": 3, "added": "x"},
            {"action": "pin", "id": 3, "added": False},
            {"action": "pin", "id": 3, "name": 5},
            {"action": "pin", "id": 3, "name": "a\x00b"},
            {"action": "pin", "id": 3, "name": "x" * (crate_pins.NAME_LIMIT + 1)},
        ]
        for payload in bad:
            with self.subTest(payload=payload):
                with self.assertRaises(library.LibraryError) as caught:
                    crate_pins.update(payload, SPACE)
                self.assertEqual(caught.exception.message, crate_pins.INVALID)
        self.assertFalse(crate_pins.pins_path().exists())

    def test_limit_refuses_one_more_pin(self) -> None:
        for crate_id in range(1, crate_pins.PIN_LIMIT + 1):
            crate_pins.update({"action": "pin", "id": crate_id, "added": crate_id, "name": ""}, SPACE)
        with self.assertRaises(library.LibraryError) as caught:
            crate_pins.update({"action": "pin", "id": 999, "added": 1, "name": ""}, SPACE)
        self.assertEqual(caught.exception.message, crate_pins.TOO_MANY)
        self.assertEqual(len(crate_pins.report(SPACE)["pins"]), crate_pins.PIN_LIMIT)

    def test_damaged_file_reads_empty_and_bad_rows_are_skipped(self) -> None:
        path = crate_pins.pins_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{not json", encoding="utf-8")
        self.assertEqual(crate_pins.report(SPACE)["pins"], [])
        key = str(self.master.resolve())
        path.write_text(
            json.dumps(
                {
                    "libraries": {
                        key: {
                            SPACE: [
                                {"id": 5, "added": 9, "name": "Keep"},
                                {"id": 5, "added": 9, "name": "Duplicate"},
                                {"id": -1, "name": "Bad id"},
                                {"id": True, "name": "Bool id"},
                                "junk",
                                {"id": 6, "added": "soon", "name": 7},
                            ]
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        self.assertEqual(
            crate_pins.report(SPACE)["pins"],
            [{"id": 5, "added": 9, "name": "Keep"}, {"id": 6, "added": None, "name": ""}],
        )

    def test_a_failed_save_is_reported(self) -> None:
        with mock.patch.object(crate_pins.os, "replace", side_effect=OSError("disk full")):
            with self.assertRaises(library.LibraryError) as caught:
                crate_pins.update({"action": "pin", "id": 1, "added": 1, "name": "A"}, SPACE)
        self.assertEqual(caught.exception.message, crate_pins.SAVE_FAILED)
        self.assertEqual(caught.exception.status, 500)

    def test_error_sentences_have_codes(self) -> None:
        self.assertEqual(error_codes.code_for(crate_pins.SAVE_FAILED), "crate_pins_not_saved")
        self.assertEqual(error_codes.code_for(crate_pins.TOO_MANY), "crate_pins_too_many")


class PinRouteTests(unittest.TestCase):
    def test_routes_pin_and_unpin_without_creating_a_library(self) -> None:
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
                f"{base}/api/crate-pins",
                data=json.dumps(body).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(request, timeout=10) as response:
                return json.loads(response.read().decode("utf-8"))

        try:
            pinned = post({"action": "pin", "space": SPACE, "id": 12, "added": 3, "name": "Gig"})
            with urllib.request.urlopen(
                f"{base}/api/crate-pins?space=Serato%20Library", timeout=10
            ) as response:
                listed = json.loads(response.read().decode("utf-8"))
            unpinned = post({"action": "unpin", "space": SPACE, "id": 12})
            with self.assertRaises(urllib.error.HTTPError) as refused:
                post({"action": "pin", "space": "Nowhere", "id": 1})
            with self.assertRaises(urllib.error.HTTPError) as invalid:
                post({"action": "rename", "space": SPACE, "id": 1})
        finally:
            httpd.shutdown()
            httpd.server_close()
            library.MASTER = old
            env.stop()
            config.cleanup()
        self.assertEqual(pinned["pins"], [{"id": 12, "added": 3, "name": "Gig"}])
        self.assertEqual(listed["pins"], pinned["pins"])
        self.assertEqual(unpinned["pins"], [])
        self.assertEqual(refused.exception.code, 400)
        self.assertEqual(invalid.exception.code, 400)
        self.assertFalse(missing.exists())
        self.assertFalse(missing.parent.exists())

    def test_docs_name_the_route(self) -> None:
        root = Path(__file__).resolve().parents[1]
        text = (root / "docs" / "architecture.md").read_text(encoding="utf-8")
        self.assertIn("`/api/crate-pins`", text)
        agents = (root / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("`crate_pins.py`", agents)
        self.assertIn("`/api/crate-pins`", agents)
        self.assertEqual(agents, (root / "CLAUDE.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
