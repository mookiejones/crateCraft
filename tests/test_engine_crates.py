"""Engine DJ legacy crate compare and repair (#551).

The library is a temporary fixture. Legacy files sit in the suite's
``CRATECRAFT_HOME_SERATO`` folder. Nothing here opens a live Serato library.
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

import drive_crates
import engine_crates
import library
import snapshots
from library import LibraryError, SeratoOpen
from tests.fixture import TempLibrary, open_database

SPACE = library.LIBRARY_SPACE


def _home() -> Path:
    """Return the isolated home ``_Serato_`` folder.

    Returns:
        The path ``CRATECRAFT_HOME_SERATO`` names.
    """
    return Path(os.environ["CRATECRAFT_HOME_SERATO"])


def _add_crate(conn: sqlite3.Connection, crate_id: int, name: str, asset_ids: list[int]) -> None:
    """Insert one normal crate and its members.

    Args:
        conn: Open fixture connection.
        crate_id: Container id.
        name: Stored name.
        asset_ids: Members in list order. The fixture tracks already exist
            when the id is 1 or 2.
    """
    conn.execute(
        """
        INSERT INTO container
            (id, parent_id, name, type, list_order, space_id, time_added, expanded, portable_id)
        VALUES (?, 1, ?, 1, ?, 1, 1, 0, '')
        """,
        (crate_id, name, crate_id),
    )
    conn.execute(
        "INSERT INTO location_container (id, container_id, location_id) VALUES (?, ?, 1)",
        (crate_id * 10, crate_id),
    )
    for order, asset_id in enumerate(asset_ids, start=1):
        conn.execute(
            """
            INSERT INTO container_asset (id, asset_id, location_container_id, list_order)
            VALUES (?, ?, ?, ?)
            """,
            (crate_id * 100 + order, asset_id, crate_id * 10, order),
        )


def _write_crate(name: str, paths: list[str]) -> Path:
    """Write one home crate file.

    Args:
        name: Basename, such as ``Warmup.crate``.
        paths: Track paths.

    Returns:
        The file path.
    """
    folder = _home() / "Subcrates"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(drive_crates._crate_bytes(paths))  # pyright: ignore[reportPrivateUsage]
    return path


def _write_database(paths: list[str]) -> Path:
    """Write a home ``database V2`` that lists ``paths``.

    Args:
        paths: Track paths.

    Returns:
        The file path.
    """
    _home().mkdir(parents=True, exist_ok=True)
    path = _home() / "database V2"
    parts = [drive_crates._text("vrsn", drive_crates.DATABASE_VERSION)]  # pyright: ignore[reportPrivateUsage]
    for item in paths:
        parts.append(drive_crates._database_track(item))  # pyright: ignore[reportPrivateUsage]
    path.write_bytes(b"".join(parts))
    return path


class _HomeMixin:
    """Keep each case on an empty home ``_Serato_`` folder."""

    def setUp(self) -> None:
        self._reset_home()

    def tearDown(self) -> None:
        self._reset_home()

    def _reset_home(self) -> None:
        home = _home()
        if home.exists():
            shutil.rmtree(home)
        home.mkdir(parents=True)


class ScanTests(_HomeMixin, unittest.TestCase):
    """The compare is read-only and names missing, stale, and matching crates."""

    def test_missing_crate_is_listed(self) -> None:
        """A crate in the library with no ``.crate`` file is missing.

        Returns:
            None.
        """
        with TempLibrary() as temp:
            with open_database(temp.db) as conn:
                _add_crate(conn, 8, "Warmup", [1])
            before = temp.db.read_bytes()
            report = engine_crates.scan(temp.db, SPACE)
            self.assertEqual(temp.db.read_bytes(), before)
            self.assertEqual(report["checked"], 1)
            self.assertEqual(report["missing"], 1)
            crates = report["crates"]
            self.assertEqual(len(crates), 1)
            self.assertEqual(crates[0]["name"], "Warmup")
            self.assertEqual(crates[0]["status"], "missing")
            self.assertIn("unverified", report["unverified"].lower())
            self.assertFalse((_home() / "Subcrates" / "Warmup.crate").exists())

    def test_stale_crate_is_listed(self) -> None:
        """A crate file whose tracks differ from the library is stale.

        Returns:
            None.
        """
        with TempLibrary() as temp:
            with open_database(temp.db) as conn:
                _add_crate(conn, 8, "Warmup", [1, 2])
            _write_crate("Warmup.crate", ["Music/same-a.mp3"])
            _write_database(["Music/same-a.mp3", "Music/same-b.mp3"])
            report = engine_crates.scan(temp.db, SPACE)
            self.assertEqual(report["stale"], 1)
            self.assertEqual(report["crates"][0]["status"], "stale")
            self.assertEqual(report["in_sync"], 0)

    def test_matching_crate_is_in_sync(self) -> None:
        """A crate file and database V2 that match the library are not listed.

        Returns:
            None.
        """
        with TempLibrary() as temp:
            with open_database(temp.db) as conn:
                _add_crate(conn, 8, "Warmup", [1])
            _write_crate("Warmup.crate", ["Music/same-a.mp3"])
            _write_database(["Music/same-a.mp3"])
            report = engine_crates.scan(temp.db, SPACE)
            self.assertEqual(report["crates"], [])
            self.assertEqual(report["in_sync"], 1)
            self.assertEqual(report["missing"], 0)
            self.assertEqual(report["stale"], 0)
            self.assertFalse(report["database_stale"])

    def test_scan_does_not_write_legacy_files(self) -> None:
        """Check again leaves a missing Subcrates folder missing.

        Returns:
            None.
        """
        with TempLibrary() as temp:
            with open_database(temp.db) as conn:
                _add_crate(conn, 8, "Warmup", [1])
            engine_crates.scan(temp.db, SPACE)
            self.assertFalse((_home() / "Subcrates").exists())


class RepairTests(_HomeMixin, unittest.TestCase):
    """Repair writes only missing or stale files and leaves master.sqlite."""

    def test_repair_writes_missing_crate_and_reads_it_back(self) -> None:
        """A missing crate file is written from the library and read back.

        Returns:
            None.
        """
        with TempLibrary() as temp:
            with open_database(temp.db) as conn:
                _add_crate(conn, 8, "Warmup", [1, 2])
            before = temp.db.read_bytes()
            result = engine_crates.apply(SPACE)
            self.assertTrue(result["written"])
            self.assertEqual(temp.db.read_bytes(), before)
            crate = _home() / "Subcrates" / "Warmup.crate"
            self.assertEqual(
                snapshots.parse_serato_bytes(crate.read_bytes()),
                ["Music/same-a.mp3", "Music/same-b.mp3"],
            )
            again = engine_crates.scan(temp.db, SPACE)
            self.assertEqual(again["crates"], [])
            self.assertEqual(again["in_sync"], 1)

    def test_repair_rewrites_only_the_stale_crate(self) -> None:
        """A matching crate file is left byte-identical.

        Returns:
            None.
        """
        with TempLibrary() as temp:
            with open_database(temp.db) as conn:
                _add_crate(conn, 8, "Warmup", [1])
                _add_crate(conn, 9, "Peak", [2])
            kept = _write_crate("Warmup.crate", ["Music/same-a.mp3"])
            stale = _write_crate("Peak.crate", ["Music/same-a.mp3"])
            _write_database(["Music/same-a.mp3", "Music/same-b.mp3"])
            kept_bytes = kept.read_bytes()
            engine_crates.apply(SPACE)
            self.assertEqual(kept.read_bytes(), kept_bytes)
            self.assertEqual(
                snapshots.parse_serato_bytes(stale.read_bytes()),
                ["Music/same-b.mp3"],
            )

    def test_in_sync_repair_writes_nothing(self) -> None:
        """A library whose legacy files already match is not rewritten.

        Returns:
            None.
        """
        with TempLibrary() as temp:
            with open_database(temp.db) as conn:
                _add_crate(conn, 8, "Warmup", [1])
            crate = _write_crate("Warmup.crate", ["Music/same-a.mp3"])
            database = _write_database(["Music/same-a.mp3"])
            before_db = temp.db.read_bytes()
            before_crate = crate.read_bytes()
            before_v2 = database.read_bytes()
            result = engine_crates.apply(SPACE)
            self.assertFalse(result["written"])
            self.assertEqual(temp.db.read_bytes(), before_db)
            self.assertEqual(crate.read_bytes(), before_crate)
            self.assertEqual(database.read_bytes(), before_v2)

    def test_master_sqlite_is_untouched(self) -> None:
        """Repair does not change master.sqlite bytes or crate rows.

        Returns:
            None.
        """
        with TempLibrary() as temp:
            with open_database(temp.db) as conn:
                _add_crate(conn, 8, "Warmup", [1])
            before = temp.db.read_bytes()
            with closing(sqlite3.connect(f"file:{temp.db}?mode=ro", uri=True)) as conn:
                rows = conn.execute("SELECT id, name, type FROM container ORDER BY id").fetchall()
            engine_crates.apply(SPACE)
            self.assertEqual(temp.db.read_bytes(), before)
            with closing(sqlite3.connect(f"file:{temp.db}?mode=ro", uri=True)) as conn:
                after = conn.execute("SELECT id, name, type FROM container ORDER BY id").fetchall()
            self.assertEqual(after, rows)

    def test_failed_write_rolls_back(self) -> None:
        """A read-back miss puts the previous crate bytes back.

        Returns:
            None.
        """
        with TempLibrary() as temp:
            with open_database(temp.db) as conn:
                _add_crate(conn, 8, "Warmup", [1])
            crate = _write_crate("Warmup.crate", ["Music/other.mp3"])
            _write_database(["Music/same-a.mp3"])
            before_crate = crate.read_bytes()
            before_db = temp.db.read_bytes()

            def boom(_report: object) -> None:
                raise __import__("safe_write").VerifyMismatch(engine_crates.READBACK)

            with mock.patch("engine_crates._readback", side_effect=boom):
                with self.assertRaises(LibraryError) as caught:
                    engine_crates.apply(SPACE)
            self.assertIn("put back", caught.exception.message)
            self.assertIn(engine_crates.READBACK, caught.exception.message)
            self.assertEqual(crate.read_bytes(), before_crate)
            self.assertEqual(temp.db.read_bytes(), before_db)
            self.assertFalse((_home() / "Subcrates" / "Warmup.crate.cratecraft-tmp").exists())

    def test_unknown_crate_file_is_not_written(self) -> None:
        """Repair does not create a crate the library has never heard of.

        Returns:
            None.
        """
        with TempLibrary() as temp:
            with open_database(temp.db) as conn:
                _add_crate(conn, 8, "Warmup", [1])
            engine_crates.apply(SPACE)
            names = sorted(path.name for path in (_home() / "Subcrates").glob("*.crate"))
            self.assertEqual(names, ["Warmup.crate"])

    def test_preview_and_unconfirmed_apply_do_not_write(self) -> None:
        """Preview, and apply without confirm, leave the folder as it was.

        Returns:
            None.
        """
        with TempLibrary() as temp:
            with open_database(temp.db) as conn:
                _add_crate(conn, 8, "Warmup", [1])
            preview = engine_crates.action({"action": "preview", "space": SPACE})
            self.assertTrue(preview["preview"])
            self.assertFalse(preview["written"])
            skipped = engine_crates.action({"action": "apply", "space": SPACE})
            self.assertTrue(skipped["preview"])
            self.assertFalse((_home() / "Subcrates" / "Warmup.crate").exists())

    def test_serato_open_refuses_before_a_write(self) -> None:
        """A live Serato lock leaves the missing crate file missing.

        Returns:
            None.
        """
        with TempLibrary() as temp:
            with open_database(temp.db) as conn:
                _add_crate(conn, 8, "Warmup", [1])
                conn.execute(
                    "INSERT INTO lock (owner_process_id, owner_process_name) VALUES (99, 'Serato DJ Pro')"
                )
            with mock.patch("library._process_is_serato", return_value=True):
                with self.assertRaises(SeratoOpen):
                    engine_crates.apply(SPACE)
            self.assertFalse((_home() / "Subcrates" / "Warmup.crate").exists())
