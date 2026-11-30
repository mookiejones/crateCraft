"""Smart-crate Live Update: a read-only list and a confirmed toggle (#504).

The library is a temporary fixture. Nothing here opens a live Serato
library or writes a file inside a Serato folder outside that fixture.
"""

from __future__ import annotations

import json
import os
import plistlib
import shutil
import sqlite3
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from collections.abc import Iterator
from contextlib import closing, contextmanager
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import library
import live_update
import server
import smart_presets
import snapshots
from library import LibraryError, SeratoOpen
from tests.fixture import TempLibrary, open_database

SPACE = library.LIBRARY_SPACE
ON = (
    '{"spaces":["Serato Library"],"conjunction":"AND","live_updates":true,'
    '"rules":[{"type":"STRING","attribute":"genre","operation":"IS","version":1,'
    '"value":"House","extra":"kept as is"}],"mystery":"kept as is"}'
)
OFF = (
    '{"conjunction":"OR","live_updates":false,"rules":[{"attribute":"bpm"}],"unknown":"bytes"}'
)
MISSING_KEY = '{"conjunction":"AND","rules":[{"attribute":"genre"}]}'
NOT_A_BOOL = '{"conjunction":"AND","live_updates":"yes","rules":[]}'
BROKEN = "not-json"


def _add_smart(
    conn: sqlite3.Connection,
    crate_id: int,
    name: str,
    rules: str | None,
    *,
    parent: int = 1,
    portable: str = "",
) -> None:
    """Insert one type-2 crate and an optional rules row.

    Args:
        conn: Open fixture connection.
        crate_id: Container id.
        name: Stored name.
        rules: Rules text, or None for no row.
        parent: Parent container id. The fixture root is 1.
        portable: ``portable_id``.
    """
    conn.execute(
        """
        INSERT INTO container
            (id, parent_id, name, type, list_order, space_id, time_added, expanded, portable_id)
        VALUES (?, ?, ?, 2, ?, 1, 1, 0, ?)
        """,
        (crate_id, parent, name, crate_id, portable),
    )
    if rules is not None:
        conn.execute(
            "INSERT INTO smart_crate_rules (container_id, version, rules) VALUES (?, 1, ?)",
            (crate_id, rules),
        )


def _rules(path: Path, crate_id: int) -> str | None:
    """Return one rules string.

    Args:
        path: Database file.
        crate_id: Container id.

    Returns:
        The rules text, or None when the row is missing.
    """
    with closing(sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True)) as conn:
        row = conn.execute(
            "SELECT rules FROM smart_crate_rules WHERE container_id = ?",
            (crate_id,),
        ).fetchone()
    return None if row is None else str(row[0])


def _flag(path: Path, crate_id: int) -> object:
    """Return the parsed Live Update flag.

    Args:
        path: Database file.
        crate_id: Container id.

    Returns:
        The ``live_updates`` value, or None when the row or key is missing.
    """
    text = _rules(path, crate_id)
    if text is None:
        return None
    parsed = json.loads(text)
    if not isinstance(parsed, dict):
        return None
    return parsed.get("live_updates", None)


def _many_rules(count: int, live: bool) -> str:
    """Build rules JSON with ``count`` leaves.

    Args:
        count: How many rule objects to store.
        live: Live Update flag.

    Returns:
        Compact JSON.
    """
    rules = [{"attribute": "genre", "value": str(index)} for index in range(count)]
    return json.dumps(
        {"conjunction": "AND", "live_updates": live, "rules": rules, "mystery": "kept"},
        separators=(",", ":"),
    )


@contextmanager
def _install(
    root: Path,
    version: str,
    build: str,
    *,
    protect: str | None = None,
) -> Iterator[None]:
    """Point version detection at a plist in the temporary library.

    Args:
        root: Directory that receives the plist.
        version: ``CFBundleShortVersionString``.
        build: ``CFBundleVersion``.
        protect: ``off`` or ``on`` writes ``library_protect``. None leaves
            Protect Library unread.

    Yields:
        None.
    """
    info = root / "Info.plist"
    with info.open("wb") as handle:
        plistlib.dump(
            {"CFBundleShortVersionString": version, "CFBundleVersion": build},
            handle,
        )
    env = {"CRATECRAFT_APP_INFO": str(info)}
    if protect is not None:
        prefs = root / "Preferences.plist"
        with prefs.open("wb") as handle:
            plistlib.dump({"library_protect": 0 if protect == "off" else 1}, handle)
        env["CRATECRAFT_PREFERENCES"] = str(prefs)
    with mock.patch.dict(os.environ, env):
        yield


def _user_version(path: Path, version: int) -> None:
    """Store ``PRAGMA user_version`` in a database header.

    Args:
        path: Database file.
        version: Header user version.
    """
    with closing(sqlite3.connect(path)) as conn:
        conn.execute(f"PRAGMA user_version = {int(version)}")


class ScanTests(unittest.TestCase):
    """The list is read-only and does not invent a flag."""

    def test_lists_flag_rules_matches_and_heavy(self) -> None:
        """On, off, and unknown stay distinct. Heavy needs Live Update on.

        Returns:
            None.
        """
        with TempLibrary() as temp:
            with open_database(temp.db) as conn:
                conn.execute(
                    """
                    INSERT INTO container
                        (id, parent_id, name, type, list_order, space_id, time_added, expanded, portable_id)
                    VALUES (4, 1, 'Friday', 1, 4, 1, 1, 0, '')
                    """
                )
                _add_smart(conn, 8, "Warmup", _many_rules(8, True), parent=4, portable=r"Music\Night.mp3")
                _add_smart(conn, 9, "Quiet", OFF)
                _add_smart(conn, 10, "Café", MISSING_KEY)
                _add_smart(conn, 11, "Late", None)
                _add_smart(conn, 12, "Odd", NOT_A_BOOL)
                _add_smart(conn, 13, "Broken", BROKEN)
                _add_smart(conn, 14, "Big off", _many_rules(8, False))
                conn.execute(
                    """
                    INSERT INTO container_asset (id, asset_id, container_id, list_order)
                    VALUES (1, 1, 9, 0), (2, 2, 9, 1)
                    """
                )
            before = {path.name for path in temp.root.iterdir()}
            stamp = temp.db.stat().st_mtime_ns
            report = live_update.scan(temp.db, SPACE)
            self.assertEqual(temp.db.stat().st_mtime_ns, stamp)
            self.assertEqual({path.name for path in temp.root.iterdir()}, before)
        crates = {int(item["id"]): item for item in report["crates"]}  # type: ignore[index]
        self.assertEqual(report["checked"], 7)
        self.assertEqual(report["heavy"], 1)
        self.assertEqual(report["heavy_rules"], 8)
        self.assertEqual(report["heavy_matches"], 1000)
        self.assertFalse(report["preview"])
        self.assertFalse(report["written"])
        warmup = crates[8]
        self.assertEqual(warmup["live_updates"], True)
        self.assertEqual(warmup["rule_count"], 8)
        self.assertEqual(warmup["match_count"], 0)
        self.assertTrue(warmup["heavy"])
        self.assertTrue(warmup["toggleable"])
        self.assertEqual(warmup["path"], "Friday / Warmup")
        self.assertEqual(crates[9]["live_updates"], False)
        self.assertEqual(crates[9]["rule_count"], 1)
        self.assertEqual(crates[9]["match_count"], 2)
        self.assertFalse(crates[9]["heavy"])
        self.assertIsNone(crates[10]["live_updates"])
        self.assertEqual(crates[10]["name"], "Café")
        self.assertFalse(crates[10]["toggleable"])
        self.assertIsNone(crates[11]["live_updates"])
        self.assertIsNone(crates[11]["rule_count"])
        self.assertIsNone(crates[12]["live_updates"])
        self.assertIsNone(crates[13]["live_updates"])
        self.assertIsNone(crates[13]["rule_count"])
        self.assertFalse(crates[14]["heavy"])
        self.assertNotIn("rules_text", warmup)

    def test_large_match_set_is_heavy_only_while_live(self) -> None:
        """1,000 stored matches with Live Update on is heavy. 999 is not.

        Returns:
            None.
        """
        with TempLibrary() as temp:
            with open_database(temp.db) as conn:
                _add_smart(conn, 8, "Heavy", ON)
                _add_smart(conn, 9, "Under", ON)
                conn.executemany(
                    "INSERT INTO container_asset (id, asset_id, container_id, list_order) VALUES (?, 1, ?, 0)",
                    [(index, 8) for index in range(1, 1001)] + [(1000 + index, 9) for index in range(1, 1000)],
                )
            report = live_update.scan(temp.db, SPACE)
        by_id = {int(item["id"]): item for item in report["crates"]}  # type: ignore[index]
        self.assertEqual(by_id[8]["match_count"], 1000)
        self.assertTrue(by_id[8]["heavy"])
        self.assertEqual(by_id[9]["match_count"], 999)
        self.assertFalse(by_id[9]["heavy"])

    def test_missing_table_is_unknown_and_an_empty_library_is_empty(self) -> None:
        """No rules table is unknown. No smart crates is an empty list.

        Returns:
            None.
        """
        with TempLibrary() as temp:
            empty = live_update.scan(temp.db, SPACE)
            self.assertEqual(empty["crates"], [])
            self.assertEqual(empty["checked"], 0)
            with open_database(temp.db) as conn:
                _add_smart(conn, 8, "Warmup", ON)
                conn.execute("DROP TABLE smart_crate_rules")
            report = live_update.scan(temp.db, SPACE)
        self.assertIsNone(report["crates"][0]["live_updates"])  # type: ignore[index]
        self.assertFalse(report["crates"][0]["toggleable"])  # type: ignore[index]
        self.assertIsNone(report["crates"][0]["rule_count"])  # type: ignore[index]

    def test_symlink_scan_does_not_change_the_target(self) -> None:
        """A symlinked database is read from a copy.

        Returns:
            None.
        """
        with TempLibrary() as temp:
            with open_database(temp.db) as conn:
                _add_smart(conn, 8, "Warmup", ON)
            link = temp.root / "linked.sqlite"
            link.symlink_to(temp.db)
            stamp = temp.db.stat().st_mtime_ns
            report = live_update.scan(link, SPACE)
            self.assertEqual(temp.db.stat().st_mtime_ns, stamp)
            self.assertFalse(link.with_name("linked.sqlite-wal").exists())
        self.assertEqual(report["crates"][0]["live_updates"], True)  # type: ignore[index]

    def test_unknown_space_and_missing_library(self) -> None:
        """A bad space and a missing database are refused.

        Returns:
            None.
        """
        with TempLibrary() as temp, tempfile.TemporaryDirectory() as raw:
            with self.assertRaises(LibraryError):
                live_update.scan(temp.db, "Nope")
            with self.assertRaises(LibraryError) as caught:
                live_update.scan(Path(raw) / "master.sqlite", SPACE)
        self.assertEqual(caught.exception.status, 404)


class ToggleTests(unittest.TestCase):
    """A confirmed toggle writes only a known flag and can be undone."""

    def setUp(self) -> None:
        """Keep the write-check files in a throwaway directory."""
        self._config = tempfile.TemporaryDirectory()
        self._env = mock.patch.dict(os.environ, {"CRATECRAFT_CONFIG_DIR": self._config.name})
        self._env.start()

    def tearDown(self) -> None:
        """Drop the throwaway settings directory."""
        self._env.stop()
        self._config.cleanup()

    def test_turns_off_one_crate_and_keeps_the_other_fields(self) -> None:
        """The selected flag flips. Neighbors and extra JSON stay put.

        Returns:
            None.
        """
        with TempLibrary() as temp, _install(temp.root, "4.0.10", "4010213"):
            with open_database(temp.db) as conn:
                _add_smart(conn, 8, "Warmup", ON)
                _add_smart(conn, 9, "Quiet", OFF)
                _add_smart(conn, 10, "Unknown", MISSING_KEY)
                conn.execute(
                    """
                    INSERT INTO container_asset (id, asset_id, container_id, list_order)
                    VALUES (1, 1, 9, 0)
                    """
                )
            held = live_update.action(
                {"action": "apply", "space": SPACE, "ids": [8, 10], "live_updates": False, "confirm": False}
            )
            self.assertTrue(held["preview"])
            self.assertFalse(held["written"])
            self.assertEqual(_flag(temp.db, 8), True)
            result = live_update.apply(SPACE, [8, 10], False)
            self.assertTrue(result["written"])
            self.assertEqual(result["changed"], 1)
            self.assertIsNotNone(result["snapshot_id"])
            stored = json.loads(_rules(temp.db, 8) or "")
            self.assertFalse(stored["live_updates"])
            self.assertEqual(stored["mystery"], "kept as is")
            self.assertEqual(stored["rules"][0]["extra"], "kept as is")
            self.assertEqual(_rules(temp.db, 9), OFF)
            self.assertEqual(_rules(temp.db, 10), MISSING_KEY)
            with closing(sqlite3.connect(f"file:{temp.db}?mode=ro&immutable=1", uri=True)) as conn:
                member = conn.execute(
                    "SELECT asset_id, container_id, list_order FROM container_asset"
                ).fetchall()
            self.assertEqual(member, [(1, 9, 0)])
            again = live_update.apply(SPACE, [8], False)
            self.assertFalse(again["written"])
            undone = live_update.undo(result["snapshot_id"])
            self.assertTrue(undone["written"])
            self.assertTrue(_flag(temp.db, 8))

    def test_turns_on_when_asked_and_skips_a_crate_already_on(self) -> None:
        """Off becomes on. A crate that is already on is not rewritten.

        Returns:
            None.
        """
        with TempLibrary() as temp, _install(temp.root, "4.0.10", "4010213"):
            with open_database(temp.db) as conn:
                _add_smart(conn, 8, "Quiet", OFF)
                _add_smart(conn, 9, "Warmup", ON)
            before = _rules(temp.db, 9)
            result = live_update.apply(SPACE, [8, 9], True)
            self.assertEqual(result["changed"], 1)
            self.assertTrue(_flag(temp.db, 8))
            self.assertEqual(_rules(temp.db, 9), before)

    def test_failed_read_back_rolls_the_snapshot_back(self) -> None:
        """A flag that does not stick puts the rules back.

        Returns:
            None.
        """
        with TempLibrary() as temp, _install(temp.root, "4.0.10", "4010213"):
            with open_database(temp.db) as conn:
                _add_smart(conn, 8, "Warmup", ON)
                _add_smart(conn, 9, "Quiet", OFF)

            def noop(conn: sqlite3.Connection, crate_id: int, rules: str) -> None:
                return None

            with mock.patch("live_update._put_rules", side_effect=noop):
                with self.assertRaises(LibraryError) as caught:
                    live_update.apply(SPACE, [8], False)
            self.assertIn("put back", caught.exception.message)
            self.assertIn(live_update.FLAG_DID_NOT_STICK, caught.exception.message)
            self.assertEqual(_rules(temp.db, 8), ON)
            self.assertEqual(_rules(temp.db, 9), OFF)

    def test_serato_open_refuses_before_a_write(self) -> None:
        """A live Serato lock leaves the flag as it was.

        Returns:
            None.
        """
        with TempLibrary() as temp, _install(temp.root, "4.0.10", "4010213"):
            with open_database(temp.db) as conn:
                _add_smart(conn, 8, "Warmup", ON)
                conn.execute(
                    "INSERT INTO lock (owner_process_id, owner_process_name) VALUES (99, 'Serato DJ Pro')"
                )
            before = temp.db.read_bytes()
            with mock.patch("library._process_is_serato", return_value=True):
                with self.assertRaises(SeratoOpen):
                    live_update.apply(SPACE, [8], False)
            self.assertEqual(temp.db.read_bytes(), before)

    def test_unprobed_serato_5_1_does_not_write(self) -> None:
        """5.1.0 stays read-only until the recorded probe allows it.

        Returns:
            None.
        """
        with TempLibrary() as temp:
            with open_database(temp.db) as conn:
                _add_smart(conn, 8, "Warmup", ON)
            with _install(temp.root, "5.1.0", "51025", protect="off"):
                with mock.patch("snapshots.KNOWN_UNPROBED_VERSIONS", frozenset({"5.1.0"})):
                    report = live_update.scan(temp.db, SPACE)
                    self.assertEqual(report["crates"][0]["live_updates"], True)  # type: ignore[index]
                    with self.assertRaises(LibraryError) as blocked:
                        live_update.apply(SPACE, [8], False)
                self.assertEqual(blocked.exception.status, 409)
                self.assertTrue(_flag(temp.db, 8))
                _user_version(temp.db, 203)
                result = live_update.apply(SPACE, [8], False)
            self.assertTrue(result["written"])
            self.assertFalse(_flag(temp.db, 8))

    def test_empty_selection_and_bad_body_do_not_write(self) -> None:
        """An empty id list writes nothing. A bad body is refused.

        Returns:
            None.
        """
        with TempLibrary() as temp, _install(temp.root, "4.0.10", "4010213"):
            with open_database(temp.db) as conn:
                _add_smart(conn, 8, "Warmup", ON)
            before = temp.db.read_bytes()
            empty = live_update.apply(SPACE, [], False)
            self.assertFalse(empty["written"])
            self.assertEqual(temp.db.read_bytes(), before)
            with self.assertRaises(LibraryError) as caught:
                live_update.action({"action": "apply", "space": SPACE, "confirm": True, "live_updates": False})
            self.assertEqual(caught.exception.status, 400)
            with self.assertRaises(LibraryError):
                live_update.action(
                    {"action": "apply", "space": SPACE, "confirm": True, "ids": ["8"], "live_updates": False}
                )
            with self.assertRaises(LibraryError):
                live_update.action(
                    {"action": "apply", "space": SPACE, "confirm": True, "ids": [8], "live_updates": "off"}
                )
            with self.assertRaises(LibraryError):
                live_update.action({"action": "undo", "confirm": True})
            self.assertEqual(temp.db.read_bytes(), before)

    def test_drive_copy_flag_flips_with_the_library(self) -> None:
        """The main drive database gets the same flag when it already has one.

        Returns:
            None.
        """
        with TempLibrary() as temp, _install(temp.root, "4.0.10", "4010213"):
            with open_database(temp.db) as conn:
                _add_smart(conn, 8, "Warmup", ON)
                conn.execute(
                    """
                    INSERT INTO location_container (container_id, location_id, external_container_id)
                    VALUES (8, 3, 8)
                    """
                )
            shutil.copyfile(temp.db, temp.root / "root.sqlite")
            result = live_update.apply(SPACE, [8], False)
            self.assertTrue(result["written"])
            self.assertFalse(_flag(temp.db, 8))
            self.assertFalse(_flag(temp.root / "root.sqlite", 8))
            mirror = json.loads(_rules(temp.root / "root.sqlite", 8) or "")
            self.assertEqual(mirror["mystery"], "kept as is")

    def test_route_reads_and_a_confirmed_post_writes(self) -> None:
        """GET is the scan. POST without confirm does not write.

        Returns:
            None.
        """
        with TempLibrary() as temp, _install(temp.root, "4.0.10", "4010213"):
            with open_database(temp.db) as conn:
                _add_smart(conn, 8, "Warmup", ON)
            httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
            thread = threading.Thread(target=httpd.serve_forever, daemon=True)
            thread.start()
            host, port = httpd.server_address[:2]
            base = f"http://{host}:{port}/api/live-update"
            try:
                with urllib.request.urlopen(base + "?space=Serato%20Library", timeout=5) as response:
                    body = json.loads(response.read().decode("utf-8"))
                preview_request = urllib.request.Request(
                    base,
                    data=json.dumps(
                        {"action": "preview", "space": SPACE, "ids": [8]}
                    ).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(preview_request, timeout=5) as response:
                    preview = json.loads(response.read().decode("utf-8"))
                self.assertTrue(_flag(temp.db, 8))
                apply_request = urllib.request.Request(
                    base,
                    data=json.dumps(
                        {
                            "action": "apply",
                            "space": SPACE,
                            "ids": [8],
                            "live_updates": False,
                            "confirm": True,
                        }
                    ).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(apply_request, timeout=10) as response:
                    applied = json.loads(response.read().decode("utf-8"))
                self.assertFalse(_flag(temp.db, 8))
                with self.assertRaises(urllib.error.HTTPError) as caught:
                    urllib.request.urlopen(base + "?space=Nope", timeout=5)
                caught.exception.close()
            finally:
                httpd.shutdown()
                httpd.server_close()
                thread.join(timeout=5)
        self.assertEqual(caught.exception.code, 400)
        self.assertEqual(body["crates"][0]["id"], 8)
        self.assertTrue(preview["preview"])
        self.assertFalse(preview["written"])
        self.assertTrue(applied["written"])


class PresetDefaultTests(unittest.TestCase):
    """Smart crates this app writes start with Live Update off."""

    def setUp(self) -> None:
        """Keep preset records and write checks in a throwaway directory."""
        self._config = tempfile.TemporaryDirectory()
        self._env = mock.patch.dict(os.environ, {"CRATECRAFT_CONFIG_DIR": self._config.name})
        self._env.start()

    def tearDown(self) -> None:
        """Drop the throwaway settings directory."""
        self._env.stop()
        self._config.cleanup()

    def test_native_preset_defaults_off_and_can_be_turned_on(self) -> None:
        """A BPM preset is off unless that crate asks for Live Update.

        Returns:
            None.
        """
        with TempLibrary() as temp, _install(temp.root, "4.0.10", "4010213"):
            off = smart_presets.create(SPACE, {"kind": "bpm", "bpm": 120, "range": 3})
            on = smart_presets.create(
                SPACE,
                {"kind": "bpm", "bpm": 128, "range": 3, "live_updates": True},
                name="Fast",
            )
            self.assertTrue(off["native"])
            self.assertFalse(_flag(temp.db, int(off["id"])))  # type: ignore[arg-type]
            self.assertTrue(on["native"])
            self.assertTrue(_flag(temp.db, int(on["id"])))  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
