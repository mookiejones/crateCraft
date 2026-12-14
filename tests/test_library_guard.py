"""Launch guard: empty or moved library, newest snapshot, nearby folders.

The checks read a header and a snapshot manifest. When the library looks
empty, they also count tracks and still write nothing. Other statuses do
not open the live database. Restore and choosing a folder stay behind
confirm.
"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import library
import library_guard
import server
import snapshots
from tests.fixture import build_database

MAGIC = library_guard.SQLITE_MAGIC


def _offline_path() -> tuple[Path, str]:
    """Return a library path this operating system treats as unplugged.

    Returns:
        The path and the volume name the report should show.
    """
    if sys.platform == "win32":
        used = {item[:2].upper() for item in os.listdrives()}
        for letter in "ZYXWVUTSRQPONMLKJIHGFED":
            name = f"{letter}:"
            if name not in used:
                return Path(f"{letter}:\\Library\\master.sqlite"), name
        raise unittest.SkipTest("no free drive letter")
    name = "cratecraft-missing-609"
    return Path(f"/Volumes/{name}/Library/master.sqlite"), name


def _other_style_path() -> Path:
    """Return a path shape this operating system does not treat as offline.

    Returns:
        A Windows drive path on macOS, or a ``/Volumes`` path on Windows.
    """
    if sys.platform == "win32":
        return Path("/Volumes/cratecraft-missing-609/Library/master.sqlite")
    return Path("Z:\\Library\\master.sqlite")


def _header(path: Path, size: int) -> None:
    """Write a library file with a real header and an exact length.

    Args:
        path: Destination. Parent folders are created.
        size: Byte length. Zero writes an empty file.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    if size <= 0:
        path.write_bytes(b"")
        return
    blob = bytearray(size)
    blob[: min(16, size)] = MAGIC[:size]
    path.write_bytes(bytes(blob))


def _sqlite(path: Path, pad: int) -> None:
    """Replace ``path`` with a small SQLite file holding ``pad`` bytes.

    Args:
        path: Destination database.
        pad: Blob length stored in one row.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() or path.is_symlink():
        path.unlink()
    conn = sqlite3.connect(path)
    try:
        conn.execute("PRAGMA journal_mode=DELETE")
        conn.execute("CREATE TABLE pad (blob BLOB)")
        conn.execute("INSERT INTO pad (blob) VALUES (?)", (b"x" * pad,))
        conn.commit()
    finally:
        conn.close()
    for suffix in ("-wal", "-shm", "-journal"):
        side = Path(str(path) + suffix)
        if side.exists():
            side.unlink()


def _plant(folder: Path, names: list[str]) -> None:
    """Write empty crate files under ``folder``.

    Args:
        folder: ``_Serato_`` directory.
        names: Relative file names. Parent folders are created.
    """
    for name in names:
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"crate")


def _spec(folder: Path, role: str, drive_id: str) -> snapshots.DriveSpec:
    """Build one drive record that does not parse crate files as audio.

    Args:
        folder: ``_Serato_`` directory.
        role: ``internal`` or ``external``.
        drive_id: Stable id stored on the snapshot.

    Returns:
        A drive whose music root is empty so crate bytes stay unread as audio.
    """
    return snapshots.DriveSpec(
        drive_id=drive_id,
        label=role,
        serato_root=folder,
        music_root=None,
        role=role,
        present=True,
    )


def _take(master: Path, drives: list[snapshots.DriveSpec], *, even: bool = False) -> tuple[snapshots.SnapshotStore, int, dict]:
    """Save one snapshot and return its reported database size.

    Args:
        master: Library file to snapshot.
        drives: Drive list. Passed through so discovery does not scan Music.
        even: When true, grow the file until the backup size is even and
            at least 8 KiB.

    Returns:
        The store, the manifest database size, and the manifest.
    """
    pad = 9000 if even else 64
    limit = 12 if even else 1
    store: snapshots.SnapshotStore | None = None
    size = 0
    manifest: dict | None = None
    for _ in range(limit):
        _sqlite(master, pad)
        if store is None:
            store = snapshots.SnapshotStore(master, drives=drives, recover=False)
            store.serato_running = lambda: False
            store.process_names = lambda: []
        store.take("manual", "guard test")
        loaded = store._latest_manifest()
        if not isinstance(loaded, dict):
            raise AssertionError("snapshot manifest missing")
        manifest = loaded
        master_info = loaded["database"]["master"]
        size = int(master_info["size"])
        if not even or (size >= library_guard.MIN_DB and size % 2 == 0):
            return store, size, loaded
        pad += 500
    raise AssertionError(f"backup size stayed odd or small: {size}")


def _touch(folder: Path, created: str, delta: float) -> None:
    """Set a folder mtime relative to a snapshot timestamp.

    Args:
        folder: Live ``_Serato_`` folder.
        created: Manifest ``created`` text.
        delta: Seconds added to that timestamp. Zero matches it.
    """
    parsed = datetime.strptime(created, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=timezone.utc)
    ns = int(round((parsed.timestamp() + delta) * 1_000_000_000))
    os.utime(folder, ns=(ns, ns))


def _facts(size: int, snap_id: str = "snap") -> dict[str, object]:
    """Return a snapshot summary a patched report can reuse.

    Args:
        size: Database size used for the different-library check.
        snap_id: Snapshot id.

    Returns:
        The object ``_snapshot_facts`` returns.
    """
    return {
        "id": snap_id,
        "created": "2000-01-01T00:00:00.000000Z",
        "label": "old",
        "database_size": size,
        "crate_count": 0,
    }


class GuardTests(unittest.TestCase):
    """Compare a temporary library with snapshots and nearby folders."""

    def setUp(self) -> None:
        """Point the live crate folder and the library file at a temp tree.

        Returns:
            None.
        """
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.home = self.root / "search"
        self.home.mkdir()
        self.serato = self.root / "live" / "_Serato_"
        self.serato.mkdir(parents=True)
        self.master = self.root / "Library" / "master.sqlite"
        self.master.parent.mkdir()
        self._old_home = os.environ.get("CRATECRAFT_HOME_SERATO")
        self._old_config = os.environ.get("CRATECRAFT_CONFIG_DIR")
        self._old_master = library.MASTER
        os.environ["CRATECRAFT_HOME_SERATO"] = str(self.serato)
        library.MASTER = str(self.master)

    def tearDown(self) -> None:
        """Restore the process library path and the isolation environment.

        Returns:
            None.
        """
        snapshots._stores.pop(str(self.master.resolve()), None)
        library.MASTER = self._old_master
        if self._old_home is None:
            os.environ.pop("CRATECRAFT_HOME_SERATO", None)
        else:
            os.environ["CRATECRAFT_HOME_SERATO"] = self._old_home
        if self._old_config is None:
            os.environ.pop("CRATECRAFT_CONFIG_DIR", None)
        else:
            os.environ["CRATECRAFT_CONFIG_DIR"] = self._old_config
        self.tmp.cleanup()

    def report(self, master: Path | None = None) -> dict[str, object]:
        """Run the guard against the temp search root only.

        Args:
            master: Library file. Defaults to this test's file.

        Returns:
            The report. Volume tops are not scanned.
        """
        return library_guard.report(self.master if master is None else master, home=self.home, volumes=[])

    def act(self, payload: object, master: Path | None = None) -> dict[str, object]:
        """Run one guard action against the temp search root.

        Args:
            payload: Restore or use-folder body.
            master: Library file. Defaults to this test's file.

        Returns:
            The action result.
        """
        return library_guard.action(
            payload,
            self.master if master is None else master,
            home=self.home,
            volumes=[],
        )

    def test_looks_different_bounds(self) -> None:
        """A missing file and an exact double are the same library.

        Returns:
            None. A missing file counted as different, or an exact double
            refused, fails this test.
        """
        self.assertFalse(library_guard.looks_different(None, 10))
        self.assertTrue(library_guard.looks_different(0, 10))
        self.assertFalse(library_guard.looks_different(20, 10))
        self.assertTrue(library_guard.looks_different(21, 10))
        self.assertFalse(library_guard.looks_different(10, 0))
        self.assertFalse(library_guard.looks_different(5, 10))
        self.assertTrue(library_guard.looks_different(10, 21))

    def test_listed_crate_count_names_and_roles(self) -> None:
        """Count internal crate names once, and ignore ``database V2``.

        Returns:
            None. Counting both spellings, summing an empty internal drive
            with external crates, or treating ``Internal`` as internal fails.
        """
        mixed = [{
            "role": "internal",
            "files": [
                {"path": "Subcrates\\Night.crate"},
                {"path": "Subcrates/Day.scrate"},
                {"path": "database V2"},
                {"path": "Subcrates/night.crate"},
            ],
        }, {
            "role": "external",
            "files": [{"path": "Other.crate"}],
        }]
        self.assertEqual(library_guard.listed_crate_count(mixed), 2)
        capital = [
            {"role": "Internal", "files": []},
            {"role": "external", "files": [{"path": "A.crate"}, {"path": "B.crate"}]},
        ]
        self.assertEqual(library_guard.listed_crate_count(capital), 2)
        empty_internal = [
            {"role": "internal", "files": []},
            {"role": "external", "files": [{"path": f"{i}.crate"} for i in range(20)]},
        ]
        self.assertEqual(library_guard.listed_crate_count(empty_internal), 0)
        junk = ["nope", {"role": "external", "files": [{"path": "A.crate"}, None, {"no": 1}]}]
        self.assertEqual(library_guard.listed_crate_count(junk), 1)
        self.assertEqual(library_guard.listed_crate_count({"files": []}), 0)

    def test_offline_names_the_drive_and_skips_the_store(self) -> None:
        """An unplugged library drive is named and is not opened.

        Returns:
            None. A missing volume that is scanned, or a boot-volume path
            reported offline, fails this test.
        """
        path, name = _offline_path()
        with patch("snapshots.SnapshotStore", side_effect=AssertionError("store")):
            body = self.report(path)
        self.assertEqual(body["status"], "offline")
        self.assertEqual(body["message"], f"The drive {name} is not connected.")
        live = body["live"]
        self.assertIsInstance(live, dict)
        self.assertEqual(live["database_size"], 0)
        self.assertEqual(live["crate_count"], 0)
        self.assertIsNone(live["serato_mtime"])
        self.assertEqual(live["offline_drive"], name)
        self.assertIsNone(body["snapshot"])
        self.assertEqual(body["hits"], [])
        self.assertFalse(body["written"])

    def test_other_path_style_is_not_offline(self) -> None:
        """The other platform's path shape is not an unplugged drive.

        Returns:
            None.
        """
        body = self.report(_other_style_path())
        self.assertNotEqual(body["status"], "offline")

    def test_boot_volume_missing_file_is_no_snapshot(self) -> None:
        """A missing file on the boot volume is not an unplugged drive.

        Returns:
            None. Reporting that file offline fails this test.
        """
        body = self.report(self.master)
        self.assertEqual(body["status"], "no_snapshot")
        self.assertEqual(body["message"], library_guard.NO_SNAPSHOT)
        self.assertEqual(body["hits"], [])

    def test_bad_header_is_unreadable_even_with_a_snapshot(self) -> None:
        """An empty file or a bad header is unreadable, not empty.

        Returns:
            None. Calling that file empty because a snapshot exists fails.
        """
        _take(self.master, [_spec(self.serato, "internal", "main")])
        _header(self.master, 0)
        empty = self.report()
        self.assertEqual(empty["status"], "unreadable")
        self.assertEqual(empty["hits"], [])
        self.assertEqual(empty["live"]["database_size"], 0)
        self.master.write_bytes(b"not a database!!!!")
        bad = self.report()
        self.assertEqual(bad["status"], "unreadable")
        self.assertEqual(bad["hits"], [])
        self.assertGreater(bad["live"]["database_size"], 0)

    def test_directory_and_symlink_master_are_unreadable(self) -> None:
        """A directory or a shortcut library file is unreadable.

        Returns:
            None. Following the shortcut to a valid file fails this test.
        """
        self.master.mkdir()
        folder = self.report()
        self.assertEqual(folder["status"], "unreadable")
        self.master.rmdir()
        real = self.root / "real.sqlite"
        _header(real, 4096)
        self.master.symlink_to(real)
        linked = self.report()
        self.assertEqual(linked["status"], "unreadable")
        self.assertEqual(linked["live"]["database_size"], 0)
        self.assertEqual(linked["hits"], [])

    def test_missing_file_with_snapshot_is_empty_and_without_is_not(self) -> None:
        """A missing file is empty only when a snapshot exists.

        Returns:
            None. Searching while there is no snapshot, or calling a missing
            file fine, fails this test.
        """
        nearby = self.home / "Music" / "_Serato_"
        nearby.mkdir(parents=True)
        (nearby / "Night.crate").write_bytes(b"crate")
        absent = self.report()
        self.assertEqual(absent["status"], "no_snapshot")
        self.assertEqual(absent["hits"], [])
        _take(self.master, [_spec(self.serato, "internal", "main")])
        self.master.unlink()
        gone = self.report()
        self.assertEqual(gone["status"], "empty")
        self.assertEqual(gone["message"], library_guard.EMPTY)
        self.assertEqual(gone["live"]["database_size"], 0)

    def test_report_does_not_open_sqlite_or_change_bytes(self) -> None:
        """The check leaves the library file and does not create side files.

        Returns:
            None. A ``-wal`` file or a changed library fails this test.
        """
        _header(self.master, 200)
        before = self.master.read_bytes()
        body = self.report()
        self.assertEqual(body["status"], "no_snapshot")
        self.assertEqual(self.master.read_bytes(), before)
        self.assertFalse(Path(str(self.master) + "-wal").exists())
        self.assertFalse(Path(str(self.master) + "-shm").exists())
        self.assertFalse((self.master.parent / "Backups" / "snapshots").exists())

    def test_store_oserror_is_no_snapshot(self) -> None:
        """A snapshot store that cannot open is no snapshot, not a crash.

        Returns:
            None.
        """
        _header(self.master, 200)
        with patch("snapshots.SnapshotStore", side_effect=OSError("disk")):
            body = self.report()
        self.assertEqual(body["status"], "no_snapshot")

    def test_bool_size_is_zero_and_small_snapshot_does_not_flag(self) -> None:
        """A boolean size is zero, and a snapshot under 8 KiB does not flag.

        Returns:
            None. Treating ``True`` as 1, or flagging a 100-byte file against
            a 1000-byte snapshot, fails this test.
        """
        _header(self.master, 100)
        _plant(self.serato, ["A.crate", "B.crate"])
        crafted = {
            "id": "snap-min",
            "created": "2000-01-01T00:00:00.000000Z",
            "reason": "old",
            "label": "",
            "database": {"master": {"size": 1000}},
            "drives": [],
        }
        with patch.object(snapshots.SnapshotStore, "_latest_manifest", return_value=crafted):
            small = self.report()
        self.assertEqual(small["status"], "ok")
        self.assertEqual(small["snapshot"]["database_size"], 1000)
        crafted["database"]["master"]["size"] = True
        with patch.object(snapshots.SnapshotStore, "_latest_manifest", return_value=crafted):
            flagged = self.report()
        self.assertEqual(flagged["snapshot"]["database_size"], 0)
        self.assertEqual(flagged["status"], "ok")

    def test_internal_crates_ignore_external_and_half_bounds(self) -> None:
        """Internal crates set the half check. An empty internal record wins.

        Returns:
            None. Adding the external 20, or flagging an exact half, fails.
        """
        _plant(self.serato, [f"I{i}.crate" for i in range(4)])
        ext = self.root / "ext" / "_Serato_"
        ext.mkdir(parents=True)
        _plant(ext, [f"E{i}.crate" for i in range(20)])
        _store, _size, manifest = _take(self.master, [
            _spec(self.serato, "internal", "main"),
            _spec(ext, "external", "stick"),
        ])
        _touch(self.serato, str(manifest["created"]), -10)
        both = self.report()
        self.assertEqual(both["snapshot"]["crate_count"], 4)
        self.assertEqual(both["live"]["crate_count"], 4)
        self.assertEqual(both["status"], "ok")
        for name in ("I2.crate", "I3.crate"):
            (self.serato / name).unlink()
        half = self.report()
        self.assertEqual(half["live"]["crate_count"], 2)
        self.assertEqual(half["status"], "ok")
        (self.serato / "I1.crate").unlink()
        under = self.report()
        self.assertEqual(under["live"]["crate_count"], 1)
        self.assertEqual(under["status"], "empty")

    def test_two_of_five_crates_is_under_half(self) -> None:
        """Two crates of five is under half. Two of four is not.

        Returns:
            None. Using integer division, so two of five stays ok, fails.
        """
        _plant(self.serato, [f"N{i}.crate" for i in range(5)])
        _store, _size, manifest = _take(self.master, [_spec(self.serato, "internal", "main")])
        _touch(self.serato, str(manifest["created"]), -10)
        for name in ("N2.crate", "N3.crate", "N4.crate"):
            (self.serato / name).unlink()
        body = self.report()
        self.assertEqual(body["snapshot"]["crate_count"], 5)
        self.assertEqual(body["live"]["crate_count"], 2)
        self.assertEqual(body["status"], "empty")

    def test_empty_internal_record_does_not_add_external_crates(self) -> None:
        """An internal drive with no files hides external crate files.

        Returns:
            None. Summing the external 20 and then flagging two live crates fails.
        """
        ext = self.root / "ext" / "_Serato_"
        ext.mkdir(parents=True)
        _plant(ext, [f"E{i}.crate" for i in range(20)])
        _store, _size, manifest = _take(self.master, [
            _spec(self.serato, "internal", "main"),
            _spec(ext, "external", "stick"),
        ])
        _plant(self.serato, ["A.crate", "B.crate"])
        _touch(self.serato, str(manifest["created"]), -10)
        body = self.report()
        self.assertEqual(body["snapshot"]["crate_count"], 0)
        self.assertEqual(body["live"]["crate_count"], 2)
        self.assertEqual(body["status"], "ok")

    def test_database_v2_is_not_a_crate_and_scrate_is(self) -> None:
        """``database V2`` is not a crate. A smart crate is.

        Returns:
            None. Counting ``database V2`` as a second crate, so a fresh
            folder stays ok, fails. Ignoring ``.scrate`` also fails.
        """
        _plant(self.serato, ["Night.crate", "database V2"])
        _store, _size, manifest = _take(self.master, [_spec(self.serato, "internal", "main")])
        self.assertEqual(library_guard.listed_crate_count(manifest["drives"]), 1)
        for path in self.serato.iterdir():
            path.unlink()
        _plant(self.serato, ["Night.crate", "database V2"])
        _touch(self.serato, str(manifest["created"]), 2)
        live = self.report()
        self.assertEqual(live["live"]["crate_count"], 1)
        self.assertEqual(live["status"], "empty")
        for path in self.serato.iterdir():
            path.unlink()
        _plant(self.serato, ["A.scrate", "B.scrate"])
        _touch(self.serato, str(manifest["created"]), 2)
        smart = self.report()
        self.assertEqual(smart["live"]["crate_count"], 2)
        self.assertEqual(smart["status"], "ok")

    def test_size_exact_half_is_ok_and_one_byte_under_is_empty(self) -> None:
        """A database at exactly half the snapshot is kept.

        Returns:
            None. Flagging the exact half, or keeping one byte under it, fails.
        """
        _plant(self.serato, [f"N{i}.crate" for i in range(4)])
        _store, size, _manifest = _take(
            self.master,
            [_spec(self.serato, "internal", "main")],
            even=True,
        )
        _header(self.master, size // 2)
        same = self.report()
        self.assertEqual(same["live"]["database_size"], size // 2)
        self.assertEqual(same["status"], "ok")
        _header(self.master, size // 2 - 1)
        under = self.report()
        self.assertEqual(under["status"], "empty")

    def test_fresh_folder_with_under_two_crates_is_empty(self) -> None:
        """A newer folder with under two crates is empty. An equal time is not.

        Returns:
            None. Flagging an equal mtime, or ignoring a newer folder, fails.
        """
        _store, _size, manifest = _take(self.master, [_spec(self.serato, "internal", "main")])
        created = str(manifest["created"])
        _touch(self.serato, created, 2)
        newer = self.report()
        self.assertEqual(newer["live"]["crate_count"], 0)
        self.assertEqual(newer["status"], "empty")
        _touch(self.serato, created, 0)
        same = self.report()
        self.assertEqual(same["status"], "ok")
        os.environ["CRATECRAFT_HOME_SERATO"] = str(self.root / "missing-serato")
        gone = self.report()
        self.assertIsNone(gone["live"]["serato_mtime"])
        self.assertEqual(gone["live"]["crate_count"], 0)
        self.assertEqual(gone["status"], "ok")

    def test_equal_nanosecond_is_not_newer_and_one_nanosecond_is(self) -> None:
        """An equal nanosecond stamp is kept. One nanosecond later is empty.

        Returns:
            None. Treating float seconds as newer, or ignoring one nanosecond,
            fails. Two or more crates stay ok.
        """
        created = "2020-06-01T12:00:00.123456Z"
        facts = {
            "crate_count": 0,
            "database_size": 100,
            "created": created,
        }
        created_ns = library_guard._created_ns(created)
        self.assertIsNotNone(created_ns)
        assert created_ns is not None
        self.assertFalse(library_guard._sharp_drop(facts, 100, 0, created_ns))
        self.assertTrue(library_guard._sharp_drop(facts, 100, 0, created_ns + 1))
        self.assertFalse(library_guard._sharp_drop(facts, 100, 2, created_ns + 1))
        self.assertFalse(library_guard._sharp_drop(facts, 100, 0, None))

    def test_ignored_folders_and_shortcuts_are_not_crates(self) -> None:
        """Export Backups, Lexicon, and shortcuts do not count as crates.

        Returns:
            None. Counting those files as two or more, so a fresh folder
            stays ok, fails this test.
        """
        _store, _size, manifest = _take(self.master, [_spec(self.serato, "internal", "main")])
        _plant(self.serato / "Export Backups", ["A.crate", "B.crate"])
        _plant(self.serato / "Lexicon", ["C.crate", "D.crate"])
        target = self.root / "real-crate"
        target.write_bytes(b"crate")
        (self.serato / "Link-a.crate").symlink_to(target)
        (self.serato / "Link-b.crate").symlink_to(target)
        outside = self.root / "outside"
        _plant(outside, ["E.crate", "F.crate"])
        (self.serato / "Linked").symlink_to(outside, target_is_directory=True)
        _touch(self.serato, str(manifest["created"]), 2)
        body = self.report()
        self.assertEqual(body["live"]["crate_count"], 0)
        self.assertEqual(body["status"], "empty")

    def test_search_cap_depth_and_shortcuts(self) -> None:
        """Search stops at 20, depth 3, and does not follow a shortcut.

        Returns:
            None. Returning the 21st folder, a depth-4 folder, or a shortcut
            folder fails this test.
        """
        for index in range(25):
            (self.home / f"box{index:02d}" / "_Serato_").mkdir(parents=True)
        with patch("library_guard._snapshot_facts", return_value=_facts(100)):
            capped = self.report(self.root / "missing" / "master.sqlite")
        self.assertEqual(capped["status"], "empty")
        self.assertEqual(len(capped["hits"]), 20)
        for index in range(25):
            found = self.home / f"box{index:02d}"
            if found.exists():
                for child in found.iterdir():
                    child.rmdir()
                found.rmdir()
        (self.home / "a" / "b" / "_Serato_").mkdir(parents=True)
        (self.home / "a" / "b" / "c" / "_Serato_").mkdir(parents=True)
        with patch("library_guard._snapshot_facts", return_value=_facts(100)):
            depth = self.report(self.root / "missing" / "master.sqlite")
        paths = [hit["path"] for hit in depth["hits"]]
        self.assertIn(str((self.home / "a" / "b" / "_Serato_").resolve()), paths)
        self.assertNotIn(str((self.home / "a" / "b" / "c" / "_Serato_").resolve()), paths)
        (self.home / "a" / "b" / "c" / "_Serato_").rmdir()
        (self.home / "a" / "b" / "c").rmdir()
        (self.home / "a" / "b" / "_Serato_").rmdir()
        (self.home / "a" / "b").rmdir()
        (self.home / "a").rmdir()
        real = self.root / "outside" / "_Serato_"
        real.mkdir(parents=True)
        (self.home / "linked").symlink_to(self.root / "outside", target_is_directory=True)
        (self.home / "_Serato_").symlink_to(real, target_is_directory=True)
        kept = self.home / "ok" / "_Serato_"
        kept.mkdir(parents=True)
        with patch("library_guard._snapshot_facts", return_value=_facts(100)):
            links = self.report(self.root / "missing" / "master.sqlite")
        link_paths = [hit["path"] for hit in links["hits"]]
        self.assertEqual(link_paths, [str(kept.resolve())])

    def test_search_skips_live_folder_and_does_not_recurse(self) -> None:
        """The live folder is skipped, and a found folder is not walked into.

        Returns:
            None. Listing the live folder, or a ``_Serato_`` inside another,
            fails this test.
        """
        live = self.home / "Music" / "_Serato_"
        live.mkdir(parents=True)
        other = self.home / "other" / "_Serato_"
        other.mkdir(parents=True)
        os.environ["CRATECRAFT_HOME_SERATO"] = str(live)
        with patch("library_guard._snapshot_facts", return_value=_facts(100)):
            skipped = self.report(self.root / "missing" / "master.sqlite")
        self.assertEqual([hit["path"] for hit in skipped["hits"]], [str(other.resolve())])
        os.environ["CRATECRAFT_HOME_SERATO"] = str(self.serato)
        for folder in (live, other):
            folder.rmdir()
            folder.parent.rmdir()
        outer = self.home / "_Serato_"
        (outer / "Sub" / "_Serato_").mkdir(parents=True)
        with patch("library_guard._snapshot_facts", return_value=_facts(100)):
            once = self.report(self.root / "missing" / "master.sqlite")
        self.assertEqual([hit["path"] for hit in once["hits"]], [str(outer.resolve())])

    def test_hit_sizes_mark_a_different_library(self) -> None:
        """A missing or linked file is not a different library. A zero-byte file is.

        Returns:
            None. An exact double marked different, or a zero-byte file
            marked the same, fails this test.
        """
        missing = self.home / "missing" / "_Serato_"
        missing.mkdir(parents=True)
        empty = self.home / "empty" / "_Serato_"
        empty.mkdir(parents=True)
        (empty / "master.sqlite").write_bytes(b"")
        linked = self.home / "linked" / "_Serato_"
        linked.mkdir(parents=True)
        real = self.root / "real.sqlite"
        _header(real, 100)
        (linked / "master.sqlite").symlink_to(real)
        exact = self.home / "exact" / "_Serato_"
        exact.mkdir(parents=True)
        (exact / "master.sqlite").write_bytes(b"x" * 200)
        over = self.home / "over" / "_Serato_"
        over.mkdir(parents=True)
        (over / "master.sqlite").write_bytes(b"x" * 201)
        with patch("library_guard._snapshot_facts", return_value=_facts(100)):
            body = self.report(self.root / "missing" / "master.sqlite")
        by_path = {hit["path"]: hit for hit in body["hits"]}
        self.assertEqual(by_path[str(missing.resolve())]["size"], 0)
        self.assertFalse(by_path[str(missing.resolve())]["different_library"])
        self.assertEqual(by_path[str(empty.resolve())]["size"], 0)
        self.assertTrue(by_path[str(empty.resolve())]["different_library"])
        self.assertEqual(by_path[str(linked.resolve())]["size"], 0)
        self.assertFalse(by_path[str(linked.resolve())]["different_library"])
        self.assertFalse(by_path[str(exact.resolve())]["different_library"])
        self.assertTrue(by_path[str(over.resolve())]["different_library"])

    def test_confirm_false_writes_nothing(self) -> None:
        """Confirm must be boolean true. Other values do not restore.

        Returns:
            None. Restoring for ``1`` or ``"true"`` fails this test.
        """
        _header(self.master, 200)
        with patch.object(snapshots.SnapshotStore, "restore", side_effect=AssertionError("restored")):
            for confirm in (False, 1, "true"):
                body = self.act({"action": "restore", "confirm": confirm, "snapshot_id": "older"})
                self.assertFalse(body["written"])
                self.assertEqual(body["message"], library_guard.NEEDS_CONFIRM)
                self.assertEqual(body["status"], "no_snapshot")

    def test_restore_refuses_healthy_older_and_offline(self) -> None:
        """Restore runs only for the newest snapshot of an empty library.

        Returns:
            None. Restoring a healthy library, an older id, or an unplugged
            drive fails this test.
        """
        _plant(self.serato, [f"N{i}.crate" for i in range(4)])
        _store, _size, manifest = _take(self.master, [_spec(self.serato, "internal", "main")])
        _touch(self.serato, str(manifest["created"]), -10)
        with patch.object(snapshots.SnapshotStore, "restore", side_effect=AssertionError("restored")):
            with self.assertRaises(library.LibraryError) as healthy:
                self.act({"action": "restore", "confirm": True, "snapshot_id": manifest["id"]})
            self.assertEqual(healthy.exception.message, library_guard.UNAVAILABLE)
            with self.assertRaises(library.LibraryError) as older:
                self.act({"action": "restore", "confirm": True, "snapshot_id": "older"})
            self.assertEqual(older.exception.message, library_guard.NOT_LATEST)
        path, _name = _offline_path()
        with patch("snapshots.SnapshotStore", side_effect=AssertionError("store")):
            with self.assertRaises(library.LibraryError) as offline:
                self.act({"action": "restore", "confirm": True, "snapshot_id": "any"}, path)
            self.assertEqual(offline.exception.message, library_guard.UNAVAILABLE)
            refused = self.act({"action": "restore", "confirm": False, "snapshot_id": "any"}, path)
        self.assertEqual(refused["status"], "offline")
        self.assertEqual(refused["message"], library_guard.NEEDS_CONFIRM)
        self.assertFalse(refused["written"])

    def test_restore_confirm_calls_restore_once(self) -> None:
        """Confirm on an empty library restores the newest snapshot once.

        Returns:
            None. Skipping restore, or calling it twice, fails this test.
        """
        _store, _size, manifest = _take(self.master, [_spec(self.serato, "internal", "main")])
        self.master.unlink()
        calls: list[str] = []

        def fake(store: snapshots.SnapshotStore, snapshot_id: str) -> dict[str, object]:
            calls.append(snapshot_id)
            if store is None:
                raise AssertionError("store")
            return {"ok": True, "restored": snapshot_id}

        with patch.object(snapshots.SnapshotStore, "restore", fake):
            body = self.act({"action": "restore", "confirm": True, "snapshot_id": manifest["id"]})
        self.assertEqual(calls, [manifest["id"]])
        self.assertTrue(body["written"])
        self.assertEqual(body["restored"], manifest["id"])

    def test_restore_error_and_non_dict_result(self) -> None:
        """A snapshot error stays a library error. A bare result still records the write.

        Returns:
            None.
        """
        _store, _size, manifest = _take(self.master, [_spec(self.serato, "internal", "main")])
        self.master.unlink()
        with patch.object(
            snapshots.SnapshotStore,
            "restore",
            side_effect=snapshots.SnapshotError("put back", 409),
        ):
            with self.assertRaises(library.LibraryError) as caught:
                self.act({"action": "restore", "confirm": True, "snapshot_id": manifest["id"]})
        self.assertEqual(caught.exception.message, "put back")
        self.assertEqual(caught.exception.status, 409)
        with patch.object(snapshots.SnapshotStore, "restore", return_value=None):
            body = self.act({"action": "restore", "confirm": True, "snapshot_id": manifest["id"]})
        self.assertEqual(body["ok"], True)
        self.assertTrue(body["written"])

    def test_use_folder_shape_is_checked_before_confirm(self) -> None:
        """A bad folder is refused even when confirm is false.

        Returns:
            None. Remembering a relative path, a shortcut, or the wrong
            name fails this test.
        """
        file_named = self.root / "_Serato_"
        file_named.write_bytes(b"nope")
        real = self.root / "real-dir"
        real.mkdir()
        linked = self.root / "link-dir"
        linked.symlink_to(real, target_is_directory=True)
        samples = [
            "crates/_Serato_",
            "",
            "bad\x00path",
            str(self.home),
            str(file_named),
            str(linked),
            None,
        ]
        for path in samples:
            for confirm in (False, True):
                with self.assertRaises(library.LibraryError) as caught:
                    self.act({"action": "use-folder", "confirm": confirm, "path": path})
                self.assertEqual(caught.exception.message, library_guard.UNAVAILABLE)

    def test_use_folder_requires_this_library(self) -> None:
        """Choosing a folder remembers only a same-sized library file.

        Returns:
            None. Remembering a folder with no file, a shortcut file, or a
            different library fails this test.
        """
        folder = self.root / "pick" / "_Serato_"
        folder.mkdir(parents=True)
        with patch("app_config.remember_library", side_effect=AssertionError("remembered")):
            preview = self.act({"action": "use-folder", "confirm": False, "path": str(folder)})
            self.assertFalse(preview["written"])
            self.assertEqual(preview["message"], library_guard.NEEDS_CONFIRM)
            with self.assertRaises(library.LibraryError) as missing:
                self.act({"action": "use-folder", "confirm": True, "path": str(folder)})
            self.assertEqual(missing.exception.message, library_guard.NO_DATABASE)
            target = self.root / "other.sqlite"
            _header(target, 50)
            (folder / "master.sqlite").symlink_to(target)
            with self.assertRaises(library.LibraryError) as linked:
                self.act({"action": "use-folder", "confirm": True, "path": str(folder)})
            self.assertEqual(linked.exception.message, library_guard.NO_DATABASE)
            (folder / "master.sqlite").unlink()
            (folder / "master.sqlite").write_bytes(b"")
            with patch("library_guard._snapshot_facts", return_value=_facts(100)):
                with self.assertRaises(library.LibraryError) as different:
                    self.act({"action": "use-folder", "confirm": True, "path": str(folder)})
            self.assertEqual(different.exception.message, library_guard.DIFFERENT)

    def test_use_folder_remembers_a_matching_file(self) -> None:
        """Confirm stores the library path beside settings and nowhere else.

        Returns:
            None. A write into the previous config directory fails this test.
        """
        folder = self.root / "pick" / "_SERATO_"
        folder.mkdir(parents=True)
        library_file = folder / "master.sqlite"
        library_file.write_bytes(b"x" * 80)
        old_dir = Path(self._old_config) if self._old_config else None
        old_choice = old_dir / "library.json" if old_dir is not None else None
        before = old_choice.read_bytes() if old_choice is not None and old_choice.is_file() else None
        new_dir = self.root / "cfg"
        os.environ["CRATECRAFT_CONFIG_DIR"] = str(new_dir)
        with patch("library_guard._snapshot_facts", return_value=_facts(80)):
            body = self.act({"action": "use-folder", "confirm": True, "path": str(folder)})
        self.assertTrue(body["written"])
        self.assertEqual(body["status"], "ok")
        self.assertEqual(body["path"], str(library_file.resolve()))
        stored = json.loads((new_dir / "library.json").read_text(encoding="utf-8"))
        self.assertEqual(stored["path"], str(library_file.resolve()))
        after = old_choice.read_bytes() if old_choice is not None and old_choice.is_file() else None
        self.assertEqual(after, before)

    def test_unknown_action_is_unavailable(self) -> None:
        """An unknown action is refused.

        Returns:
            None.
        """
        with self.assertRaises(library.LibraryError) as caught:
            self.act({"action": "delete"})
        self.assertEqual(caught.exception.message, library_guard.UNAVAILABLE)
        with self.assertRaises(library.LibraryError) as raw:
            self.act(["restore"])
        self.assertEqual(raw.exception.message, library_guard.UNAVAILABLE)

    def test_empty_real_library_blocks_until_overlap_confirm(self) -> None:
        """A wiped Serato library needs the second confirm. A pad file does not.

        Returns:
            None. Restoring without boolean true, or calling restore with
            the flag when the confirm is a number, fails this test.
        """
        build_database(self.master)
        store = snapshots.SnapshotStore(self.master, drives=[], recover=False)
        store.serato_running = lambda: False
        saved = store.take("manual", "Two library tracks.")
        snapshot_id = saved["id"]
        self.master.unlink()
        body = self.report(self.master)
        self.assertEqual(body["status"], "empty")
        self.assertEqual(body["overlap_matched"], 0)
        self.assertEqual(body["overlap_total"], 2)
        self.assertEqual(body["overlap_level"], "none")
        self.assertEqual(
            body["overlap_note"],
            "0 of 2 snapshot tracks are in this library",
        )
        calls: list[tuple[str, bool]] = []

        def fake(
            restore_store: snapshots.SnapshotStore,
            asked: str,
            overlap_confirm: bool = False,
        ) -> dict[str, object]:
            if restore_store is None:
                raise AssertionError("store")
            calls.append((asked, overlap_confirm))
            return {"ok": True}

        with patch.object(snapshots.SnapshotStore, "restore", fake):
            with self.assertRaises(library.LibraryError) as blocked:
                self.act({
                    "action": "restore",
                    "confirm": True,
                    "snapshot_id": snapshot_id,
                })
            self.assertEqual(blocked.exception.message, snapshots.OVERLAP_FOREIGN)
            self.assertEqual(calls, [])
            with self.assertRaises(library.LibraryError) as number:
                self.act({
                    "action": "restore",
                    "confirm": True,
                    "snapshot_id": snapshot_id,
                    "overlap_confirm": 1,
                })
            self.assertEqual(number.exception.message, snapshots.OVERLAP_FOREIGN)
            self.assertEqual(calls, [])
            preview = self.act({
                "action": "restore",
                "confirm": False,
                "snapshot_id": snapshot_id,
            })
            self.assertFalse(preview["written"])
            self.assertEqual(preview["overlap_level"], "none")
            self.assertEqual(calls, [])
            restored = self.act({
                "action": "restore",
                "confirm": True,
                "snapshot_id": snapshot_id,
                "overlap_confirm": True,
            })
        self.assertEqual(calls, [(snapshot_id, True)])
        self.assertTrue(restored["written"])


class HttpTests(unittest.TestCase):
    """GET and POST ``/api/library-guard`` on a temporary library."""

    def setUp(self) -> None:
        """Start one local server and point the library at a temp file.

        Returns:
            None.
        """
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.serato = self.root / "live" / "_Serato_"
        self.serato.mkdir(parents=True)
        self.master = self.root / "Library" / "master.sqlite"
        self.master.parent.mkdir()
        self._old_home = os.environ.get("CRATECRAFT_HOME_SERATO")
        self._old_master = library.MASTER
        os.environ["CRATECRAFT_HOME_SERATO"] = str(self.root / "missing-serato")
        library.MASTER = str(self.master)
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        host, port = self.httpd.server_address
        self.base = f"http://{host}:{port}"

    def tearDown(self) -> None:
        """Stop the server and restore the process library.

        Returns:
            None.
        """
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=3)
        snapshots._stores.pop(str(self.master.resolve()), None)
        library.MASTER = self._old_master
        if self._old_home is None:
            os.environ.pop("CRATECRAFT_HOME_SERATO", None)
        else:
            os.environ["CRATECRAFT_HOME_SERATO"] = self._old_home
        self.tmp.cleanup()

    def request(self, path: str, payload: dict | None = None) -> tuple[int, dict]:
        """Send one JSON request.

        Args:
            path: Absolute path.
            payload: JSON object to POST. None sends a GET.

        Returns:
            The status and the JSON object.
        """
        data = None
        headers: dict[str, str] = {}
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base + path, data=data, headers=headers)
        try:
            with urllib.request.urlopen(req) as response:
                body = response.read()
                status = response.status
        except urllib.error.HTTPError as exc:
            body = exc.read()
            status = exc.code
            exc.close()
        parsed = json.loads(body.decode("utf-8"))
        if not isinstance(parsed, dict):
            raise AssertionError("expected a JSON object")
        return status, parsed

    def test_get_missing_is_no_snapshot_and_bad_path_is_unavailable(self) -> None:
        """A missing library is a report. A relative folder is refused.

        Returns:
            None. A 404 for a missing file, or a write for confirm false, fails.
        """
        status, body = self.request("/api/library-guard")
        self.assertEqual(status, 200)
        self.assertEqual(body["status"], "no_snapshot")
        self.assertFalse(Path(str(self.master) + "-wal").exists())
        _header(self.master, 0)
        status, unread = self.request("/api/library-guard")
        self.assertEqual(status, 200)
        self.assertEqual(unread["status"], "unreadable")
        with patch("snapshots.own_writes", side_effect=AssertionError("locked")):
            with patch.object(snapshots.SnapshotStore, "restore", side_effect=AssertionError("restored")):
                status, refused = self.request("/api/library-guard", {
                    "action": "use-folder",
                    "confirm": False,
                    "path": "crates/_Serato_",
                })
        self.assertEqual(status, 400)
        self.assertEqual(refused["error"], library_guard.UNAVAILABLE)
        self.assertEqual(refused["code"], "action_unavailable")

    def test_post_confirm_restores_inside_own_writes(self) -> None:
        """Confirm restore runs inside the server write lock.

        Returns:
            None. A restore outside that lock, or a confirm that skips it, fails.
        """
        _store, _size, manifest = _take(self.master, [])
        snap_id = str(manifest["id"])
        self.master.unlink()
        calls: list[str] = []

        def fake(_store_obj: snapshots.SnapshotStore, snapshot_id: str) -> dict[str, bool]:
            live = snapshots.current_store()
            if live._depth <= 0:
                raise AssertionError("outside own_writes")
            calls.append(snapshot_id)
            return {"ok": True}

        with patch("library_guard._search", return_value=[]):
            with patch.object(snapshots.SnapshotStore, "restore", fake):
                held, preview = self.request("/api/library-guard", {
                    "action": "restore",
                    "confirm": False,
                    "snapshot_id": snap_id,
                })
                self.assertEqual(held, 200)
                self.assertFalse(preview["written"])
                self.assertEqual(preview["message"], library_guard.NEEDS_CONFIRM)
                self.assertEqual(calls, [])
                status, body = self.request("/api/library-guard", {
                    "action": "restore",
                    "confirm": True,
                    "snapshot_id": snap_id,
                })
        self.assertEqual(status, 200)
        self.assertEqual(calls, [snap_id])
        self.assertTrue(body["written"])
