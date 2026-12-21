"""USB playlist drift check. Synthetic sticks only. The stick is not written."""

from __future__ import annotations

import ctypes
import ctypes.util
import hashlib
import json
import os
import sqlite3
import struct
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import app_config
import export_pdb
import library
import server
import usb_playlist_drift
from tests.fixture import TempLibrary


def _sha_tree(root: Path) -> dict[str, tuple[str, int]]:
    rows: dict[str, tuple[str, int]] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for name in sorted(filenames):
            path = Path(dirpath) / name
            stat = path.stat()
            rows[str(path.relative_to(root))] = (
                hashlib.sha256(path.read_bytes()).hexdigest(),
                int(stat.st_mtime_ns),
            )
    return rows


def _short_ascii(text: str) -> bytes:
    raw = text.encode("ascii")
    return bytes([((len(raw) + 1) << 1) | 1]) + raw


def _tree_row(parent: int, sort: int, ident: int, folder: int, name: str) -> bytes:
    return struct.pack("<IIIII", parent, 0, sort, ident, folder) + _short_ascii(name)


def _entry_row(index: int, track: int, playlist: int) -> bytes:
    return struct.pack("<III", index, track, playlist)


def _track_row(track_id: int, path: str) -> bytes:
    row = bytearray(0x88)
    struct.pack_into("<H", row, 0, 0x24)
    struct.pack_into("<I", row, 0x48, track_id)
    struct.pack_into("<H", row, 0x5E + 20 * 2, 0x88)
    row.extend(_short_ascii(path))
    return bytes(row)


def _index_page(table: int, page_index: int, next_page: int) -> bytes:
    page = bytearray(export_pdb.PAGE_SIZE)
    struct.pack_into("<IIII", page, 0, 0, page_index, table, next_page)
    page[0x1B] = 0x64
    return bytes(page)


def build_pdb(playlists: list[tuple[str, list[str]]]) -> bytes:
    """Build a synthetic export.pdb with the named playlists and track paths."""
    tracks: list[str] = []
    for _name, paths in playlists:
        for path in paths:
            if path not in tracks:
                tracks.append(path)
    track_rows = [_track_row(index + 1, path) for index, path in enumerate(tracks)]
    tree_rows = [
        _tree_row(0, index + 1, index + 1, 0, name)
        for index, (name, _paths) in enumerate(playlists)
    ]
    entry_rows: list[bytes] = []
    for playlist_id, (_name, paths) in enumerate(playlists, start=1):
        for order, path in enumerate(paths, start=1):
            entry_rows.append(_entry_row(order, tracks.index(path) + 1, playlist_id))
    pages: list[bytes | None] = [None]

    def add_table(table: int, rows: list[bytes]) -> tuple[int, int]:
        index_no = len(pages)
        data_no = index_no + 1
        pages.append(_index_page(table, index_no, data_no))
        pages.append(export_pdb.build_page(table, rows, page_index=data_no))
        return index_no, data_no

    spans = [
        (0, *add_table(0, track_rows or [_track_row(1, "/Contents/empty.mp3")])),
        (7, *add_table(7, tree_rows or [_tree_row(0, 1, 1, 0, "Empty")])),
        (8, *add_table(8, entry_rows)),
    ]
    header = bytearray(export_pdb.PAGE_SIZE)
    struct.pack_into("<I", header, 4, export_pdb.PAGE_SIZE)
    struct.pack_into("<I", header, 8, 3)
    offset = 0x1C
    for kind, first, last in spans:
        struct.pack_into("<IIII", header, offset, kind, 0, first, last)
        offset += 16
    pages[0] = bytes(header)
    return b"".join(page if page is not None else b"" for page in pages)


def _sqlite_with_reserve(path: Path) -> None:
    """Create an empty SQLite file whose pages reserve 80 bytes."""
    lib = ctypes.CDLL(ctypes.util.find_library("sqlite3"))
    lib.sqlite3_open.argtypes = [ctypes.c_char_p, ctypes.POINTER(ctypes.c_void_p)]
    lib.sqlite3_file_control.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int, ctypes.c_void_p]
    lib.sqlite3_exec.argtypes = [
        ctypes.c_void_p, ctypes.c_char_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_char_p)
    ]
    lib.sqlite3_close.argtypes = [ctypes.c_void_p]
    db = ctypes.c_void_p()
    if lib.sqlite3_open(os.fsencode(path), ctypes.byref(db)) != 0:
        raise RuntimeError("sqlite open failed")
    reserved = ctypes.c_int(80)
    lib.sqlite3_file_control(db, None, 38, ctypes.byref(reserved))
    lib.sqlite3_exec(db, b"PRAGMA page_size=4096; VACUUM;", None, None, None)
    lib.sqlite3_close(db)


def build_onelibrary(
    path: Path,
    playlists: list[tuple[str, list[str]]],
    *,
    encrypted: bool,
    wal_mode: bool = False,
    keep_wal: bool = False,
) -> None:
    """Write a synthetic exportLibrary.db. Encrypted files use the OneLibrary layout."""
    if encrypted:
        _sqlite_with_reserve(path)
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA page_size=4096")
    if wal_mode:
        conn.execute("PRAGMA journal_mode=WAL")
        if keep_wal:
            conn.execute("PRAGMA wal_autocheckpoint=0")
    conn.execute(
        "CREATE TABLE playlist(playlist_id integer primary key, sequenceNo integer, "
        "name varchar, image_id integer, attribute integer, playlist_id_parent integer)"
    )
    conn.execute(
        "CREATE TABLE playlist_content(playlist_id integer, content_id integer, sequenceNo integer)"
    )
    conn.execute("CREATE TABLE content(content_id integer primary key, path varchar, fileName varchar)")
    content_ids: dict[str, int] = {}
    next_id = 1
    for playlist_id, (name, tracks) in enumerate(playlists, start=1):
        conn.execute(
            "INSERT INTO playlist VALUES (?, ?, ?, 0, 0, 0)",
            (playlist_id, playlist_id, name),
        )
        for order, track in enumerate(tracks, start=1):
            if track not in content_ids:
                content_ids[track] = next_id
                conn.execute(
                    "INSERT INTO content VALUES (?, ?, ?)",
                    (next_id, track, Path(track).name),
                )
                next_id += 1
            conn.execute(
                "INSERT INTO playlist_content VALUES (?, ?, ?)",
                (playlist_id, content_ids[track], order),
            )
    conn.commit()
    if keep_wal:
        # Last close checkpoints WAL. Copy the live files while the writer is open.
        live = path.read_bytes()
        wal_file = Path(str(path) + "-wal")
        wal_bytes = wal_file.read_bytes() if wal_file.is_file() else b""
        conn.close()
        path.write_bytes(live)
        if wal_bytes:
            wal_file.write_bytes(wal_bytes)
    else:
        conn.close()
    if encrypted:
        raw = path.read_bytes()
        if len(raw) % usb_playlist_drift.PAGE_SIZE:
            raw += bytes(usb_playlist_drift.PAGE_SIZE - (len(raw) % usb_playlist_drift.PAGE_SIZE))
        path.write_bytes(usb_playlist_drift.encrypt_library(raw))


def write_stick(
    root: Path,
    pdb: list[tuple[str, list[str]]] | None,
    library_rows: list[tuple[str, list[str]]] | None,
    *,
    encrypted: bool = True,
    folder: str = "PIONEER/rekordbox",
    wal_mode: bool = False,
    keep_wal: bool = False,
) -> None:
    dest = root.joinpath(*folder.split("/"))
    dest.mkdir(parents=True, exist_ok=True)
    if pdb is not None:
        (dest / "export.pdb").write_bytes(build_pdb(pdb))
    if library_rows is not None:
        build_onelibrary(
            dest / "exportLibrary.db",
            library_rows,
            encrypted=encrypted,
            wal_mode=wal_mode,
            keep_wal=keep_wal,
        )


class PlaylistDriftTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.stick = Path(self.temp.name) / "GIG STICK"
        self.stick.mkdir()

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_matching_stick_is_in_sync_and_unchanged(self) -> None:
        rows = [("Friday", ["/Contents/a.mp3", "/Contents/b.mp3"])]
        write_stick(self.stick, rows, rows)
        before = _sha_tree(self.stick)
        report = usb_playlist_drift.check(str(self.stick))
        self.assertTrue(report["in_sync"])
        self.assertEqual(report["findings"], [])
        self.assertFalse(report["writes"])
        self.assertFalse(report["merge"])
        self.assertTrue(report["unchanged"])
        self.assertEqual(report["fix"], usb_playlist_drift.FIX)
        self.assertFalse(report["export_hunch_verified"])
        self.assertIn("unverified", str(report["export_hunch"]))
        self.assertEqual(_sha_tree(self.stick), before)

    def test_playlist_only_in_one_library_is_named(self) -> None:
        write_stick(
            self.stick,
            [("Friday", ["/Contents/a.mp3"]), ("Saturday", ["/Contents/b.mp3"])],
            [("Friday", ["/Contents/a.mp3"]), ("Sunday", ["/Contents/c.mp3"])],
        )
        report = usb_playlist_drift.check(str(self.stick))
        kinds = {(row["kind"], row["name"]) for row in report["findings"]}
        self.assertEqual(kinds, {("only_device", "Saturday"), ("only_onelibrary", "Sunday")})
        self.assertFalse(report["in_sync"])
        self.assertIn("rekordbox 7.3", str(report["fix"]))

    def test_duplicate_playlist_names_with_different_tracks_are_not_in_sync(self) -> None:
        write_stick(
            self.stick,
            [("Friday", ["/Contents/a.mp3"]), ("Friday", ["/Contents/b.mp3"])],
            [("Friday", ["/Contents/b.mp3"]), ("Friday", ["/Contents/b.mp3"])],
        )
        report = usb_playlist_drift.check(str(self.stick))
        self.assertFalse(report["in_sync"])
        self.assertTrue(report["findings"])
        kinds = {row["kind"] for row in report["findings"]}
        self.assertTrue(kinds & {"tracks_differ", "only_device", "only_onelibrary"})
        device_tracks = [
            tuple(row.get("device_tracks") or [])
            for row in report["findings"]
            if row.get("name") == "Friday"
        ]
        self.assertTrue(any("/contents/a.mp3" in tracks for tracks in device_tracks))

    def test_duplicate_playlist_count_mismatch_is_not_in_sync(self) -> None:
        write_stick(
            self.stick,
            [("Friday", ["/Contents/a.mp3"]), ("Friday", ["/Contents/b.mp3"])],
            [("Friday", ["/Contents/b.mp3"])],
        )
        report = usb_playlist_drift.check(str(self.stick))
        self.assertFalse(report["in_sync"])
        kinds = {(row["kind"], row["name"]) for row in report["findings"]}
        self.assertIn(("only_device", "Friday"), kinds)
        leftover = next(row for row in report["findings"] if row["kind"] == "only_device")
        self.assertEqual(leftover["device_tracks"], ["/contents/a.mp3"])

    def test_wal_mode_onelibrary_is_read(self) -> None:
        rows = [("Friday", ["/Contents/a.mp3"])]
        write_stick(self.stick, rows, rows, encrypted=False, wal_mode=True)
        header = (self.stick / "PIONEER" / "rekordbox" / "exportLibrary.db").read_bytes()
        self.assertEqual(header[18:20], b"\x02\x02")
        report = usb_playlist_drift.check(str(self.stick))
        self.assertEqual(report["onelibrary"], "checked")
        self.assertTrue(report["in_sync"])
        self.assertEqual(report["findings"], [])

    def test_wal_mode_with_pending_frames_is_read(self) -> None:
        rows = [("Friday", ["/Contents/a.mp3"])]
        write_stick(self.stick, rows, rows, encrypted=False, wal_mode=True, keep_wal=True)
        wal = self.stick / "PIONEER" / "rekordbox" / "exportLibrary.db-wal"
        self.assertTrue(wal.is_file())
        self.assertGreater(wal.stat().st_size, 32)
        report = usb_playlist_drift.check(str(self.stick))
        self.assertEqual(report["onelibrary"], "checked")
        self.assertTrue(report["in_sync"])

    def test_encrypted_wal_mode_onelibrary_is_read(self) -> None:
        rows = [("Friday", ["/Contents/a.mp3"])]
        write_stick(self.stick, rows, rows, encrypted=True, wal_mode=True)
        report = usb_playlist_drift.check(str(self.stick))
        self.assertEqual(report["onelibrary"], "checked")
        self.assertTrue(report["in_sync"])

    def test_same_name_with_different_tracks_is_named(self) -> None:
        write_stick(
            self.stick,
            [("Friday", ["/Contents/a.mp3", "/Contents/b.mp3"])],
            [("Friday", ["/Contents/a.mp3", "/Contents/c.mp3"])],
        )
        report = usb_playlist_drift.check(str(self.stick))
        self.assertEqual(len(report["findings"]), 1)
        finding = report["findings"][0]
        self.assertEqual(finding["kind"], "tracks_differ")
        self.assertEqual(finding["name"], "Friday")
        self.assertEqual(finding["device_tracks"], ["/contents/a.mp3", "/contents/b.mp3"])
        self.assertEqual(finding["onelibrary_tracks"], ["/contents/a.mp3", "/contents/c.mp3"])

    def test_plain_sqlite_onelibrary_is_read(self) -> None:
        rows = [("Friday", ["/Contents/a.mp3"])]
        write_stick(self.stick, rows, rows, encrypted=False)
        report = usb_playlist_drift.check(str(self.stick))
        self.assertTrue(report["in_sync"])

    def test_missing_and_unreadable_libraries_are_not_a_pass(self) -> None:
        write_stick(self.stick, [("Friday", ["/Contents/a.mp3"])], None)
        missing = usb_playlist_drift.check(str(self.stick))
        self.assertFalse(missing["in_sync"])
        self.assertEqual(missing["onelibrary"], "missing")
        dest = self.stick / "PIONEER" / "rekordbox"
        (dest / "exportLibrary.db").write_bytes(b"not a database")
        (dest / "export.pdb").write_bytes(b"short")
        broken = usb_playlist_drift.check(str(self.stick))
        self.assertEqual(broken["device_library"], "unreadable")
        self.assertEqual(broken["onelibrary"], "unreadable")
        self.assertFalse(broken["in_sync"])

    def test_case_insensitive_pioneer_folder_and_spaces_in_the_path(self) -> None:
        rows = [("Friday", ["/Contents/a.mp3"])]
        write_stick(self.stick, rows, rows, folder="pioneer/Rekordbox")
        report = usb_playlist_drift.check(str(self.stick))
        self.assertTrue(report["in_sync"])

    def test_windows_and_mac_style_absolute_paths_are_accepted_when_present(self) -> None:
        rows = [("Friday", ["/Contents/a.mp3"])]
        write_stick(self.stick, rows, rows)
        report = usb_playlist_drift.check(str(self.stick.resolve()))
        self.assertTrue(report["unchanged"])
        with self.assertRaises(library.LibraryError):
            usb_playlist_drift.check("relative/stick")
        with self.assertRaises(library.LibraryError):
            usb_playlist_drift.check(str(self.stick / "missing"))

    def test_blank_path_is_refused(self) -> None:
        with self.assertRaises(library.LibraryError):
            usb_playlist_drift.check("  ")

    def test_aes_matches_the_published_vector(self) -> None:
        key = bytes.fromhex("000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f")
        plain = bytes.fromhex("00112233445566778899aabbccddeeff")
        encrypted = usb_playlist_drift._aes_cbc(key, bytes(16), plain, decrypt=False)
        self.assertEqual(encrypted.hex(), "8ea2b7ca516745bfeafc49904b496089")


class RouteTests(unittest.TestCase):
    def test_get_is_read_only_and_does_not_need_the_library(self) -> None:
        fixture = TempLibrary().__enter__()
        config = tempfile.TemporaryDirectory()
        env = mock.patch.dict(os.environ, {app_config.CONFIG_ENV: config.name})
        env.start()
        stick = Path(config.name) / "stick"
        stick.mkdir()
        rows = [("Friday", ["/Contents/a.mp3"])]
        write_stick(stick, rows, rows)
        before = _sha_tree(stick)
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        host, port = httpd.server_address[:2]
        base = f"http://{host}:{port}"
        try:
            with urllib.request.urlopen(
                f"{base}/api/usb-playlist-drift?drive={urllib.request.quote(str(stick))}",
                timeout=20,
            ) as response:
                body = json.loads(response.read().decode("utf-8"))
            with self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(f"{base}/api/usb-playlist-drift?drive=", timeout=10)
            refused = json.loads(caught.exception.read().decode("utf-8"))
            after = _sha_tree(stick)
        finally:
            httpd.shutdown()
            httpd.server_close()
            env.stop()
            config.cleanup()
            fixture.__exit__(None, None, None)
        self.assertTrue(body["in_sync"])
        self.assertFalse(body["writes"])
        self.assertEqual(after, before)
        self.assertIn("error", refused)


if __name__ == "__main__":
    unittest.main()
