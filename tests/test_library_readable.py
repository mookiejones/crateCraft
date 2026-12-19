"""Parse check after an outside change, and restore of the last good snapshot.

The files are synthetic. The check must not rewrite the live library.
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

import library
import library_readable
import server
import snapshots
from snapshots import DriveSpec, SnapshotStore
from tests.fixture import TempLibrary
from tests.test_untrusted_input import _crate, _database_v2

HOUSE = "House.crate"
TRACK = "/Music/A.mp3"


def _stamp(folder: Path) -> dict[str, tuple[str, int]]:
    """Hash and mtime every file under ``folder``.

    Args:
        folder: Directory to walk.

    Returns:
        Relative path to ``(sha256, mtime_ns)``.
    """
    stamp: dict[str, tuple[str, int]] = {}
    for dirpath, dirnames, filenames in os.walk(folder, followlinks=False):
        dirnames[:] = [name for name in dirnames if name != "Backups"]
        current = Path(dirpath)
        for name in filenames:
            path = current / name
            if path.is_symlink() or not path.is_file():
                continue
            rel = path.relative_to(folder).as_posix()
            stamp[rel] = (hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns)
    return stamp


def _quiet(store: SnapshotStore) -> SnapshotStore:
    """Ignore a real Serato process.

    Args:
        store: Store under test.

    Returns:
        The same store.
    """
    store.serato_running = lambda: False
    store.process_names = lambda: []
    return store


def _drive(temp: TempLibrary) -> tuple[Path, SnapshotStore, snapshots.DriveSpec]:
    """Plant one ``_Serato_`` folder beside the temporary library.

    Args:
        temp: Open temporary library.

    Returns:
        The ``_Serato_`` folder, a quiet store, and the drive spec.
    """
    serato = temp.root / "_Serato_"
    (serato / "Subcrates").mkdir(parents=True)
    spec = DriveSpec(
        drive_id="tour",
        label="Tour",
        serato_root=serato,
        music_root=temp.root,
        role="external",
        present=True,
    )
    store = _quiet(SnapshotStore(temp.db, [spec]))
    return serato, store, spec


def _beatgrid_file(path: Path, payload: bytes) -> None:
    """Write a tiny ID3 file with one Serato BeatGrid frame.

    Args:
        path: File to create.
        payload: BeatGrid bytes.
    """
    description = b"Serato BeatGrid\x00"
    body = bytes([0]) + b"application/octet-stream\x00\x00" + description + payload
    frame = b"GEOB" + len(body).to_bytes(4, "big") + b"\x00\x00" + body
    size = len(frame)
    synchsafe = bytes((
        (size >> 21) & 0x7F,
        (size >> 14) & 0x7F,
        (size >> 7) & 0x7F,
        size & 0x7F,
    ))
    path.write_bytes(b"ID3" + bytes([3, 0, 0]) + synchsafe + frame)


class LibraryReadableTests(unittest.TestCase):
    """Read-only parse check and restore rules for #562."""

    def test_malformed_crate_is_named_once(self) -> None:
        """A cut-off crate is one problem named House."""
        with TempLibrary() as temp:
            serato, store, spec = _drive(temp)
            crate = serato / "Subcrates" / HOUSE
            crate.write_bytes(_crate([TRACK])[:-3])
            report = library_readable.check(temp.db, drives=[spec], store=store)
            names = [row["name"] for row in report["problems"]]
            self.assertEqual(names, ["House"])
            self.assertEqual(report["problems"][0]["kind"], "crate")
            self.assertFalse(report["written"])

    def test_malformed_database_v2_is_named(self) -> None:
        """A cut-off database V2 is named and the file is not rewritten."""
        with TempLibrary() as temp:
            serato, store, spec = _drive(temp)
            database = serato / "database V2"
            database.write_bytes(_database_v2([TRACK])[:-3])
            before = database.read_bytes()
            report = library_readable.check(temp.db, drives=[spec], store=store)
            self.assertEqual(
                [(row["kind"], row["name"]) for row in report["problems"]],
                [("database", "database V2")],
            )
            self.assertEqual(database.read_bytes(), before)

    def test_bad_tag_sample_names_the_track(self) -> None:
        """A BeatGrid this parser cannot read is named on that track."""
        with TempLibrary() as temp:
            serato, store, spec = _drive(temp)
            audio = temp.root / "bad.mp3"
            _beatgrid_file(audio, b"\x02short")
            import sqlite3
            from contextlib import closing

            with closing(sqlite3.connect(temp.db)) as conn:
                conn.execute(
                    "UPDATE asset SET portable_id = ?, name = ? WHERE id = 1",
                    (str(audio), "Opener"),
                )
                conn.commit()
            report = library_readable.check(temp.db, drives=[spec], store=store)
            tags = [row for row in report["problems"] if row["kind"] == "tag"]
            self.assertEqual(len(tags), 1)
            self.assertEqual(tags[0]["name"], "Opener")
            self.assertEqual(tags[0]["issue"], "beatgrid")
            self.assertGreaterEqual(report["sampled_tags"], 1)

    def test_relative_portable_id_is_sampled(self) -> None:
        """A Serato path stored relative to home is sampled and flagged."""
        with TempLibrary() as temp:
            serato, store, spec = _drive(temp)
            home = temp.root / "home"
            audio = home / "Music" / "bad.mp3"
            audio.parent.mkdir(parents=True)
            _beatgrid_file(audio, b"\x02short")
            import sqlite3
            from contextlib import closing
            from unittest import mock

            with closing(sqlite3.connect(temp.db)) as conn:
                conn.execute(
                    "UPDATE asset SET portable_id = ?, name = ? WHERE id = 1",
                    ("Music/bad.mp3", "Relative"),
                )
                conn.commit()
            with mock.patch.object(library.Path, "home", return_value=home):
                report = library_readable.check(temp.db, drives=[spec], store=store)
            tags = [row for row in report["problems"] if row["kind"] == "tag"]
            self.assertEqual(len(tags), 1)
            self.assertEqual(tags[0]["name"], "Relative")
            self.assertEqual(tags[0]["issue"], "beatgrid")
            self.assertGreaterEqual(report["sampled_tags"], 1)

    def test_same_crate_name_on_two_drives_is_listed_twice(self) -> None:
        """Two broken crates with one name stay two problems."""
        with TempLibrary() as temp:
            _serato, store, spec = _drive(temp)
            other = temp.root / "Stick" / "_Serato_"
            (other / "Subcrates").mkdir(parents=True)
            broken = _crate([TRACK])[:-3]
            (spec.serato_root / "Subcrates" / HOUSE).write_bytes(broken)
            (other / "Subcrates" / HOUSE).write_bytes(broken)
            second = DriveSpec(
                drive_id="stick",
                label="Stick",
                serato_root=other,
                music_root=other.parent,
                role="external",
                present=True,
            )
            report = library_readable.check(temp.db, drives=[spec, second], store=store)
            crates = [row for row in report["problems"] if row["kind"] == "crate"]
            self.assertEqual(len(crates), 2)
            self.assertEqual({row["name"] for row in crates}, {"House"})
            self.assertEqual(len({row.get("drive") for row in crates}), 2)

    def test_clean_library_has_no_flags_and_leaves_files(self) -> None:
        """A library that parses produces no flags and the live files stay."""
        with TempLibrary() as temp:
            serato, store, spec = _drive(temp)
            (serato / "Subcrates" / HOUSE).write_bytes(_crate([TRACK]))
            (serato / "database V2").write_bytes(_database_v2([TRACK]))
            before = _stamp(temp.root)
            report = library_readable.check(temp.db, drives=[spec], store=store)
            self.assertEqual(report["problems"], [])
            self.assertEqual(_stamp(temp.root), before)
            self.assertFalse(report["written"])

    def test_no_good_snapshot_says_so_and_does_not_write(self) -> None:
        """With no snapshot, restore writes nothing and names salvage."""
        with TempLibrary() as temp:
            serato, store, spec = _drive(temp)
            crate = serato / "Subcrates" / HOUSE
            crate.write_bytes(_crate([TRACK])[:-3])
            before = crate.read_bytes()
            report = library_readable.check(temp.db, drives=[spec], store=store)
            self.assertIsNone(report["good_snapshot"])
            self.assertEqual(report["no_snapshot"], library_readable.NO_SNAPSHOT)
            self.assertIn("Salvage", str(report["salvage"]))
            with self.assertRaises(library.LibraryError) as caught:
                library_readable.action(
                    {"action": "restore", "confirm": True},
                    temp.db,
                    drives=[spec],
                    store=store,
                )
            self.assertEqual(caught.exception.message, library_readable.NO_SNAPSHOT)
            self.assertEqual(crate.read_bytes(), before)

    def test_restore_uses_the_last_good_snapshot_and_rolls_back(self) -> None:
        """Restore puts the good crate back, and a failed read-back rolls back."""
        with TempLibrary() as temp:
            serato, store, spec = _drive(temp)
            crate = serato / "Subcrates" / HOUSE
            good = _crate([TRACK])
            crate.write_bytes(good)
            saved = store.take("manual", "Before the outside change.")
            broken = good[:-3]
            crate.write_bytes(broken)
            report = library_readable.check(temp.db, drives=[spec], store=store)
            self.assertEqual(report["good_snapshot"]["id"], saved["id"])
            preview = library_readable.action(
                {"action": "restore"},
                temp.db,
                drives=[spec],
                store=store,
            )
            self.assertFalse(preview["written"])
            self.assertEqual(crate.read_bytes(), broken)
            result = library_readable.action(
                {"action": "restore", "confirm": True, "snapshot_id": saved["id"]},
                temp.db,
                drives=[spec],
                store=store,
            )
            self.assertTrue(result["written"])
            self.assertEqual(crate.read_bytes(), good)
            self.assertTrue(result.get("undo_snapshot"))

            crate.write_bytes(broken)

            def corrupt() -> None:
                data = bytearray(crate.read_bytes())
                data[-1] ^= 0xFF
                crate.write_bytes(bytes(data))

            store.restore_fault = snapshots.RestoreFault(after_apply=corrupt)
            with self.assertRaises(library.LibraryError):
                library_readable.action(
                    {"action": "restore", "confirm": True},
                    temp.db,
                    drives=[spec],
                    store=store,
                )
            self.assertEqual(crate.read_bytes(), broken)

    def test_restore_keeps_a_broken_crate_added_after_the_snapshot(self) -> None:
        """Default restore keeps a crate added after the snapshot.

        The snapshot crate is put back. A broken crate that was not in
        that snapshot stays, and the next parse check still names it.
        """
        with TempLibrary() as temp:
            serato, store, spec = _drive(temp)
            crate = serato / "Subcrates" / HOUSE
            good = _crate([TRACK])
            crate.write_bytes(good)
            saved = store.take("manual", "Before the outside change.")
            crate.write_bytes(good[:-3])
            added = serato / "Subcrates" / "Later.crate"
            added.write_bytes(_crate(["/Music/B.mp3"])[:-3])
            later = added.stat().st_mtime + 5
            os.utime(added, (later, later))
            result = library_readable.action(
                {"action": "restore", "confirm": True, "snapshot_id": saved["id"]},
                temp.db,
                drives=[spec],
                store=store,
            )
            self.assertEqual(crate.read_bytes(), good)
            self.assertTrue(added.is_file())
            names = [row["name"] for row in result["problems"] if row["kind"] == "crate"]
            self.assertEqual(names, ["Later"])

    def test_docs_name_the_route(self) -> None:
        """The route and the module are named in the agent notes."""
        root = Path(__file__).resolve().parents[1]
        agents = (root / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("`library_readable.py`", agents)
        self.assertIn("`/api/library-readable`", agents)
        self.assertEqual(agents, (root / "CLAUDE.md").read_text(encoding="utf-8"))
        self.assertIn("`/api/library-readable`", (root / "docs" / "architecture.md").read_text(encoding="utf-8"))


class LibraryReadableHttpTests(unittest.TestCase):
    """GET and POST ``/api/library-readable`` on a temporary library."""

    def test_get_is_read_only_and_post_without_confirm_does_not_write(self) -> None:
        """The routes return the parse report and write nothing without confirm."""
        with TempLibrary() as temp:
            serato = temp.root / "_Serato_" / "Subcrates"
            serato.mkdir(parents=True)
            crate = serato / HOUSE
            broken = _crate([TRACK])[:-3]
            crate.write_bytes(broken)
            httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
            thread = threading.Thread(target=httpd.serve_forever, daemon=True)
            thread.start()
            host, port = httpd.server_address
            base = f"http://{host}:{port}"
            try:
                with urllib.request.urlopen(base + "/api/library-readable?space=Serato%20Library") as response:
                    body = json.loads(response.read().decode("utf-8"))
                    self.assertEqual(response.status, 200)
                self.assertEqual(body["problems"][0]["name"], "House")
                self.assertFalse(body["written"])
                request = urllib.request.Request(
                    base + "/api/library-readable",
                    data=json.dumps({"action": "restore"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                )
                with urllib.request.urlopen(request) as response:
                    preview = json.loads(response.read().decode("utf-8"))
                    self.assertEqual(response.status, 200)
                self.assertFalse(preview["written"])
                self.assertEqual(crate.read_bytes(), broken)
            finally:
                httpd.shutdown()
                httpd.server_close()
                thread.join(timeout=3)


if __name__ == "__main__":
    unittest.main()
