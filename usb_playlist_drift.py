"""Read-only USB playlist drift check (#561).

Compares Device Library playlists in ``export.pdb`` with OneLibrary
playlists in ``exportLibrary.db`` on a stick. The check never writes the
stick, the Serato library, or audio. A playlist that exists in only one
library, or whose tracks differ, is named. The suggested fix is to plug
the stick into rekordbox 7.3 before the gig. crateCraft does not merge
the two libraries.

The #14 hunch — whether a crateCraft export ever lands both libraries
on a stick without rekordbox — stays unverified. This module does not
probe a live rekordbox install.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import hashlib
import hmac
import os
import sqlite3
import struct
import sys
import unicodedata
from contextlib import closing
from pathlib import Path

import export_pdb
import library
import stick_health

PAGE_SIZE = export_pdb.PAGE_SIZE
TABLE_TRACKS = 0
TABLE_PLAYLIST_TREE = 7
TABLE_PLAYLIST_ENTRIES = 8
_INDEX_FLAG = 0x40
_SQLITE_HEADER = b"SQLite format 3\x00"
_KDF_ITER = 256_000
_HMAC_KDF_ITER = 2
_RESERVE = 80
_IV_LEN = 16
_HMAC_LEN = 64
_SALT_LEN = 16
# Documented OneLibrary passphrase from public reverse-engineering notes.
# Used only to read. Never written back to a stick.
_LIBRARY_PASSPHRASE = "r8gddnr4k847830ar6cqzbkk0el6qytmb3trbbx805jm74vez64i5o8fnrqryqls"
FIX = "Plug this stick into rekordbox 7.3 before the gig."
EXPORT_HUNCH = (
    "Whether crateCraft's export path ever lands both libraries on a stick "
    "without rekordbox is unverified."
)
_WAL_MAGIC_LE = 0x377F0682
_WAL_MAGIC_BE = 0x377F0683


class DriftError(Exception):
    """A stick path or library file the check cannot use.

    Attributes:
        message: Sentence for the JSON error body.
        status: HTTP status. Missing drive is 400.
    """

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status = status


def check(drive: str) -> dict[str, object]:
    """Compare playlists on one stick. Read-only.

    Args:
        drive: Absolute stick directory.

    Returns:
        The report. ``writes`` is always false. ``fix`` tells the DJ to
        plug the stick into rekordbox 7.3. ``export_hunch`` stays
        unverified. ``unchanged`` is true when hashes and mtimes of the
        library files match the values taken before the read.

    Raises:
        DriftError: The path is blank, relative, or not a directory.
        library.LibraryError: Same path refusals, for the HTTP handler.
    """
    root = _drive_root(drive)
    before = _snapshot(root)
    pdb_path = _find_named(root, ("PIONEER", "rekordbox", "export.pdb"))
    lib_path = _find_named(root, ("PIONEER", "rekordbox", "exportLibrary.db"))
    pdb_status, pdb_playlists = _read_pdb(pdb_path)
    lib_status, lib_playlists = _read_onelibrary(lib_path)
    findings = _compare(pdb_playlists, lib_playlists, pdb_status, lib_status)
    after = _snapshot(root)
    unchanged = before == after
    in_sync = (
        pdb_status == "checked"
        and lib_status == "checked"
        and not findings
        and unchanged
    )
    return {
        "writes": False,
        "stick": drive.strip(),
        "device_library": pdb_status,
        "onelibrary": lib_status,
        "in_sync": in_sync,
        "findings": findings,
        "fix": FIX,
        "export_hunch": EXPORT_HUNCH,
        "export_hunch_verified": False,
        "unchanged": unchanged,
        "merge": False,
        "onelibrary_players": list(stick_health.ONELIBRARY_PLAYERS),
        "onelibrary_players_verified": False,
        "convert_step": True,
    }


def read_playlists_pdb(data: bytes) -> list[dict[str, object]]:
    """Return playlists from one Device Library file image.

    Args:
        data: Whole ``export.pdb`` bytes.

    Returns:
        Playlists with ``name``, ``path``, and ordered ``tracks``.

    Raises:
        ValueError: The file is truncated or a page cannot be parsed.
    """
    tables = _pdb_tables(data)
    tracks = _pdb_tracks(data, tables.get(TABLE_TRACKS))
    tree = _pdb_tree(data, tables.get(TABLE_PLAYLIST_TREE))
    entries = _pdb_entries(data, tables.get(TABLE_PLAYLIST_ENTRIES))
    return _assemble_pdb(tree, entries, tracks)


def read_playlists_onelibrary(data: bytes, wal: bytes | None = None) -> list[dict[str, object]]:
    """Return playlists from one OneLibrary image.

    A plain SQLite file is opened as-is. Any other header is treated as
    the encrypted OneLibrary layout and decrypted in memory.

    Args:
        data: Whole ``exportLibrary.db`` bytes.
        wal: Optional write-ahead log bytes. Applied in memory when present.

    Returns:
        Playlists with ``name``, ``path``, and ordered ``tracks``.

    Raises:
        ValueError: The file cannot be decrypted or queried.
    """
    image = data
    log = wal
    if not data.startswith(_SQLITE_HEADER):
        image = decrypt_library(data)
        if wal:
            log = _decrypt_wal(wal, data[:_SALT_LEN])
    if log:
        image = _apply_wal(image, log)
    return _query_onelibrary(_rollback_header(image))


def decrypt_library(data: bytes, passphrase: str = _LIBRARY_PASSPHRASE) -> bytes:
    """Decrypt one encrypted OneLibrary image to plain SQLite bytes.

    Args:
        data: Encrypted file bytes. The first 16 bytes are the salt.
        passphrase: Database passphrase.

    Returns:
        A SQLite image that starts with ``SQLite format 3``.

    Raises:
        ValueError: The file is too short, a page HMAC fails, or AES fails.
    """
    if len(data) < PAGE_SIZE or len(data) % PAGE_SIZE:
        raise ValueError("That OneLibrary file is not a whole number of pages.")
    salt = data[:_SALT_LEN]
    key, mac_key = _derive_keys(passphrase, salt)
    out = bytearray()
    pages = len(data) // PAGE_SIZE
    for index in range(pages):
        page = data[index * PAGE_SIZE:(index + 1) * PAGE_SIZE]
        out.extend(_decrypt_page(page, index + 1, key, mac_key, first=index == 0))
    plain = bytes(out)
    if not plain.startswith(_SQLITE_HEADER):
        raise ValueError("That OneLibrary file could not be read.")
    return plain


def encrypt_library(plain: bytes, passphrase: str = _LIBRARY_PASSPHRASE, salt: bytes | None = None) -> bytes:
    """Encrypt a plain SQLite image the way OneLibrary stores it.

    Tests use this to build a synthetic encrypted fixture. The running
    check never calls it and never writes a stick.

    Args:
        plain: SQLite bytes whose length is a multiple of the page size.
        passphrase: Database passphrase.
        salt: 16-byte salt. None picks a fixed test salt.

    Returns:
        Encrypted bytes of the same length.

    Raises:
        ValueError: The image is not a whole number of pages.
    """
    if len(plain) < PAGE_SIZE or len(plain) % PAGE_SIZE or not plain.startswith(_SQLITE_HEADER):
        raise ValueError("That SQLite image cannot be encrypted.")
    salt_bytes = salt if salt is not None else b"crateCraftSalt!!"
    if len(salt_bytes) != _SALT_LEN:
        raise ValueError("The salt must be 16 bytes.")
    key, mac_key = _derive_keys(passphrase, salt_bytes)
    out = bytearray()
    pages = len(plain) // PAGE_SIZE
    for index in range(pages):
        page = plain[index * PAGE_SIZE:(index + 1) * PAGE_SIZE]
        out.extend(_encrypt_page(page, index + 1, key, mac_key, salt_bytes if index == 0 else None))
    return bytes(out)


def _drive_root(drive: str) -> str:
    """Return the stick directory, or refuse a path that is not a drive."""
    text = drive.strip()
    if not text:
        raise library.LibraryError("Choose a stick to compare.")
    if "\x00" in text or not os.path.isabs(text):
        raise library.LibraryError("That drive is not connected.")
    try:
        normalized = os.path.normpath(os.path.realpath(text))
    except (OSError, ValueError) as exc:
        raise library.LibraryError("That drive is not connected.") from exc
    prefix = (os.path.splitdrive(normalized)[0] + "\\") if os.name == "nt" else os.path.abspath(os.sep)
    if not prefix or not normalized.startswith(prefix):
        raise library.LibraryError("That drive is not connected.")
    try:
        present = os.path.isdir(normalized)
    except OSError as exc:
        raise library.LibraryError("That drive is not connected.") from exc
    if not present:
        raise library.LibraryError("That drive is not connected.")
    return normalized


def _find_named(root: str, parts: tuple[str, ...]) -> str | None:
    """Find a relative path under ``root``, ignoring ASCII case.

    FAT sticks are case-insensitive. Each step must stay inside ``root``.
    """
    current = root
    for part in parts:
        try:
            names = os.listdir(current)
        except OSError:
            return None
        match = next((name for name in names if name.casefold() == part.casefold()), None)
        if match is None:
            return None
        candidate = os.path.normpath(os.path.join(current, match))
        if candidate != root and not candidate.startswith(root + os.sep):
            return None
        current = candidate
    return current if os.path.isfile(current) else None


def _snapshot(root: str) -> dict[str, tuple[str, int, int]]:
    """Hash and mtime of the two library files and their WAL sidecars."""
    rows: dict[str, tuple[str, int, int]] = {}
    folder = _find_dir(root, ("PIONEER", "rekordbox"))
    if folder is None:
        return rows
    try:
        names = os.listdir(folder)
    except OSError:
        return rows
    wanted = {
        "export.pdb",
        "exportlibrary.db",
        "exportlibrary.db-wal",
        "exportlibrary.db-shm",
    }
    for name in names:
        if name.casefold() not in wanted:
            continue
        path = os.path.join(folder, name)
        if not os.path.isfile(path):
            continue
        try:
            data = Path(path).read_bytes()
            stat = os.stat(path)
        except OSError:
            rows[name.casefold()] = ("unreadable", -1, -1)
            continue
        rows[name.casefold()] = (hashlib.sha256(data).hexdigest(), int(stat.st_mtime_ns), int(stat.st_size))
    return rows


def _find_dir(root: str, parts: tuple[str, ...]) -> str | None:
    current = root
    for part in parts:
        try:
            names = os.listdir(current)
        except OSError:
            return None
        match = next((name for name in names if name.casefold() == part.casefold()), None)
        if match is None:
            return None
        candidate = os.path.normpath(os.path.join(current, match))
        if candidate != root and not candidate.startswith(root + os.sep):
            return None
        current = candidate
    return current if os.path.isdir(current) else None


def _read_pdb(path: str | None) -> tuple[str, list[dict[str, object]]]:
    if path is None:
        return "missing", []
    try:
        data = Path(path).read_bytes()
        return "checked", read_playlists_pdb(data)
    except (OSError, ValueError, struct.error):
        return "unreadable", []


def _read_onelibrary(path: str | None) -> tuple[str, list[dict[str, object]]]:
    if path is None:
        return "missing", []
    wal_path = _sidecar(path, "-wal")
    try:
        data = Path(path).read_bytes()
        wal = Path(wal_path).read_bytes() if wal_path and os.path.isfile(wal_path) else None
        if wal == b"":
            wal = None
        return "checked", read_playlists_onelibrary(data, wal)
    except (OSError, ValueError, sqlite3.Error, struct.error):
        return "unreadable", []


def _compare(
    pdb_playlists: list[dict[str, object]],
    lib_playlists: list[dict[str, object]],
    pdb_status: str,
    lib_status: str,
) -> list[dict[str, object]]:
    findings: list[dict[str, object]] = []
    if pdb_status != "checked" or lib_status != "checked":
        if pdb_status != "checked":
            findings.append({
                "kind": "unreadable" if pdb_status == "unreadable" else "missing_library",
                "library": "export.pdb",
                "name": "",
                "detail": pdb_status,
            })
        if lib_status != "checked":
            findings.append({
                "kind": "unreadable" if lib_status == "unreadable" else "missing_library",
                "library": "exportLibrary.db",
                "name": "",
                "detail": lib_status,
            })
        if pdb_status != "checked" and lib_status != "checked":
            return findings
    pdb_groups = _group_playlists(pdb_playlists if pdb_status == "checked" else [])
    lib_groups = _group_playlists(lib_playlists if lib_status == "checked" else [])
    keys = list(dict.fromkeys([*pdb_groups, *lib_groups]))
    for key in keys:
        findings.extend(_compare_group(pdb_groups.get(key, []), lib_groups.get(key, [])))
    return findings


def _group_playlists(rows: list[dict[str, object]]) -> dict[str, list[dict[str, object]]]:
    """Keep every playlist that shares a path. A dict would drop duplicates."""
    grouped: dict[str, list[dict[str, object]]] = {}
    for row in rows:
        grouped.setdefault(_playlist_key(row), []).append(row)
    return grouped


def _compare_group(
    left: list[dict[str, object]],
    right: list[dict[str, object]],
) -> list[dict[str, object]]:
    """Compare two same-path playlist lists as multisets of track lists."""
    used = [False] * len(right)
    unmatched_left: list[dict[str, object]] = []
    for row in left:
        matched = False
        for index, other in enumerate(right):
            if used[index]:
                continue
            if list(row["tracks"]) == list(other["tracks"]):
                used[index] = True
                matched = True
                break
        if not matched:
            unmatched_left.append(row)
    unmatched_right = [right[index] for index, taken in enumerate(used) if not taken]
    findings: list[dict[str, object]] = []
    paired = min(len(unmatched_left), len(unmatched_right))
    for index in range(paired):
        row = unmatched_left[index]
        other = unmatched_right[index]
        findings.append({
            "kind": "tracks_differ",
            "name": row["name"],
            "path": row["path"],
            "device_tracks": row["tracks"],
            "onelibrary_tracks": other["tracks"],
        })
    for row in unmatched_left[paired:]:
        findings.append({
            "kind": "only_device",
            "name": row["name"],
            "path": row["path"],
            "device_tracks": row["tracks"],
            "onelibrary_tracks": [],
        })
    for row in unmatched_right[paired:]:
        findings.append({
            "kind": "only_onelibrary",
            "name": row["name"],
            "path": row["path"],
            "device_tracks": [],
            "onelibrary_tracks": row["tracks"],
        })
    return findings


def _playlist_key(row: dict[str, object]) -> str:
    path = str(row.get("path") or row.get("name") or "")
    return unicodedata.normalize("NFC", path).casefold()


def _pdb_tables(data: bytes) -> dict[int, tuple[int, int]]:
    if len(data) < PAGE_SIZE or len(data) % PAGE_SIZE:
        raise ValueError("That export.pdb file is not a whole number of pages.")
    page_size = struct.unpack_from("<I", data, 4)[0]
    if page_size != PAGE_SIZE:
        raise ValueError("That export.pdb page size is not 4096.")
    count = struct.unpack_from("<I", data, 8)[0]
    if count > 64:
        raise ValueError("That export.pdb header lists too many tables.")
    tables: dict[int, tuple[int, int]] = {}
    offset = 0x1C
    for _ in range(count):
        if offset + 16 > PAGE_SIZE:
            raise ValueError("That export.pdb table list does not fit.")
        kind, _empty, first, last = struct.unpack_from("<IIII", data, offset)
        tables[kind] = (first, last)
        offset += 16
    return tables


def _pdb_pages(data: bytes, span: tuple[int, int] | None) -> list[bytes]:
    if span is None:
        return []
    first, last = span
    pages = len(data) // PAGE_SIZE
    if first <= 0 or last < first or last >= pages:
        raise ValueError("That export.pdb table points outside the file.")
    found: list[bytes] = []
    index = first
    seen: set[int] = set()
    while True:
        if index in seen or index <= 0 or index >= pages:
            raise ValueError("That export.pdb table page list is broken.")
        seen.add(index)
        page = data[index * PAGE_SIZE:(index + 1) * PAGE_SIZE]
        found.append(page)
        if index == last:
            break
        nxt = struct.unpack_from("<I", page, 12)[0]
        index = nxt
        if len(seen) > pages:
            raise ValueError("That export.pdb table page list is broken.")
    return found


def _pdb_rows(data: bytes, span: tuple[int, int] | None) -> list[tuple[bytes, bytes]]:
    rows: list[tuple[bytes, bytes]] = []
    for page in _pdb_pages(data, span):
        flags = page[0x1B]
        if flags & _INDEX_FLAG:
            continue
        parsed = export_pdb.parse_page(page)
        for row in parsed.rows:
            rows.append((page, row))
    return rows


def _pdb_tracks(data: bytes, span: tuple[int, int] | None) -> dict[int, str]:
    tracks: dict[int, str] = {}
    for page, row in _pdb_rows(data, span):
        if len(row) < 0x88:
            continue
        track_id = struct.unpack_from("<I", row, 0x48)[0]
        offset = struct.unpack_from("<H", row, 0x5E + 20 * 2)[0]
        path = _device_sql_string(row, offset)
        tracks[track_id] = _norm_track(path)
    return tracks


def _pdb_tree(data: bytes, span: tuple[int, int] | None) -> dict[int, dict[str, object]]:
    tree: dict[int, dict[str, object]] = {}
    for _page, row in _pdb_rows(data, span):
        if len(row) < 0x15:
            continue
        parent_id, _unused, _sort, ident, is_folder = struct.unpack_from("<IIIII", row, 0)
        name = _device_sql_string(row, 0x14)
        tree[ident] = {
            "id": ident,
            "parent_id": parent_id,
            "folder": is_folder != 0,
            "name": name,
        }
    return tree


def _pdb_entries(data: bytes, span: tuple[int, int] | None) -> dict[int, list[tuple[int, int]]]:
    grouped: dict[int, list[tuple[int, int]]] = {}
    for _page, row in _pdb_rows(data, span):
        if len(row) < 12:
            continue
        entry_index, track_id, playlist_id = struct.unpack_from("<III", row, 0)
        grouped.setdefault(playlist_id, []).append((entry_index, track_id))
    for playlist_id, items in grouped.items():
        items.sort(key=lambda item: item[0])
        grouped[playlist_id] = items
    return grouped


def _assemble_pdb(
    tree: dict[int, dict[str, object]],
    entries: dict[int, list[tuple[int, int]]],
    tracks: dict[int, str],
) -> list[dict[str, object]]:
    playlists: list[dict[str, object]] = []
    for ident, node in tree.items():
        if node["folder"]:
            continue
        path = _tree_path(tree, ident)
        ordered = [tracks.get(track_id, f"id:{track_id}") for _index, track_id in entries.get(ident, [])]
        playlists.append({"name": node["name"], "path": path, "tracks": ordered})
    playlists.sort(key=lambda row: str(row["path"]).casefold())
    return playlists


def _tree_path(tree: dict[int, dict[str, object]], ident: int) -> str:
    names: list[str] = []
    seen: set[int] = set()
    current = ident
    while current and current not in seen:
        seen.add(current)
        node = tree.get(current)
        if node is None:
            break
        names.append(str(node["name"]))
        parent = node["parent_id"]
        current = int(parent) if isinstance(parent, int) else 0
    names.reverse()
    return "/".join(names)


def _device_sql_string(row: bytes, offset: int) -> str:
    if offset < 0 or offset >= len(row):
        return ""
    kind = row[offset]
    if kind & 0x01:
        length = kind >> 1
        payload = row[offset + 1:offset + length]
        return payload.decode("ascii", "replace")
    if offset + 4 > len(row):
        return ""
    length = struct.unpack_from("<H", row, offset + 1)[0]
    start = offset + 4
    end = offset + length
    if end > len(row) or start > end:
        return ""
    payload = row[start:end]
    if kind & 0x10:
        if payload.startswith(b"\x00"):
            payload = payload[1:]
        return payload.decode("utf-16-le", "replace").rstrip("\x00")
    return payload.decode("utf-8", "replace").rstrip("\x00")


def _norm_track(path: str) -> str:
    text = unicodedata.normalize("NFC", path.replace("\\", "/")).strip()
    return text.casefold()


def _sidecar(path: str, suffix: str) -> str | None:
    """Find ``path + suffix`` beside the database, ignoring ASCII case."""
    folder = os.path.dirname(path)
    wanted = (os.path.basename(path) + suffix).casefold()
    try:
        names = os.listdir(folder)
    except OSError:
        return None
    for name in names:
        if name.casefold() == wanted:
            candidate = os.path.join(folder, name)
            if os.path.isfile(candidate):
                return candidate
    return None


def _rollback_header(image: bytes) -> bytes:
    """Return a copy whose header is rollback-journal mode.

    ``sqlite3.Connection.deserialize`` refuses a WAL-mode image
    (header bytes 18 and 19 are 2). WAL frames are already applied
    in memory, so the bytes can be read as a rollback-journal database.
    """
    if len(image) < 20:
        return image
    if image[18] == 1 and image[19] == 1:
        return image
    fixed = bytearray(image)
    fixed[18] = 1
    fixed[19] = 1
    return bytes(fixed)


def _query_onelibrary(image: bytes) -> list[dict[str, object]]:
    with closing(sqlite3.connect(":memory:")) as conn:
        conn.deserialize(image)
        conn.row_factory = sqlite3.Row
        try:
            nodes = list(conn.execute(
                "SELECT playlist_id, sequenceNo, name, attribute, playlist_id_parent FROM playlist"
            ))
            links = list(conn.execute(
                "SELECT playlist_id, content_id, sequenceNo FROM playlist_content"
            ))
            contents = {
                int(row["content_id"]): _norm_track(str(row["path"] or row["fileName"] or ""))
                for row in conn.execute("SELECT content_id, path, fileName FROM content")
            }
        except sqlite3.Error as exc:
            raise ValueError("That OneLibrary file could not be read.") from exc
    tree: dict[int, dict[str, object]] = {}
    for row in nodes:
        ident = int(row["playlist_id"])
        parent = row["playlist_id_parent"]
        tree[ident] = {
            "id": ident,
            "parent_id": int(parent) if parent not in (None, "") else 0,
            "folder": int(row["attribute"] or 0) != 0,
            "name": str(row["name"] or ""),
            "sequence": int(row["sequenceNo"] or 0),
        }
    grouped: dict[int, list[tuple[int, int]]] = {}
    for row in links:
        grouped.setdefault(int(row["playlist_id"]), []).append(
            (int(row["sequenceNo"] or 0), int(row["content_id"]))
        )
    playlists: list[dict[str, object]] = []
    for ident, node in tree.items():
        if node["folder"]:
            continue
        items = grouped.get(ident, [])
        items.sort(key=lambda item: item[0])
        tracks = [contents.get(content_id, f"id:{content_id}") for _seq, content_id in items]
        playlists.append({
            "name": node["name"],
            "path": _tree_path(tree, ident),
            "tracks": tracks,
        })
    playlists.sort(key=lambda row: str(row["path"]).casefold())
    return playlists


def _derive_keys(passphrase: str, salt: bytes) -> tuple[bytes, bytes]:
    key = hashlib.pbkdf2_hmac("sha512", passphrase.encode("utf-8"), salt, _KDF_ITER, dklen=32)
    mac_salt = bytes(byte ^ 0x3A for byte in salt)
    mac_key = hashlib.pbkdf2_hmac("sha512", key, mac_salt, _HMAC_KDF_ITER, dklen=32)
    return key, mac_key


def _decrypt_page(page: bytes, number: int, key: bytes, mac_key: bytes, *, first: bool) -> bytes:
    start = _SALT_LEN if first else 0
    body = page[start:PAGE_SIZE - _RESERVE]
    iv = page[PAGE_SIZE - _RESERVE:PAGE_SIZE - _RESERVE + _IV_LEN]
    mac = page[PAGE_SIZE - _HMAC_LEN:]
    expect = hmac.new(mac_key, body + iv + struct.pack("<I", number), "sha512").digest()
    if not hmac.compare_digest(mac, expect):
        raise ValueError("That OneLibrary page could not be read.")
    plain = _aes_cbc(key, iv, body, decrypt=True)
    if first:
        packed = _SQLITE_HEADER + plain + iv + mac
    else:
        packed = plain + iv + mac
    if len(packed) != PAGE_SIZE:
        raise ValueError("Decrypted page length drifted.")
    return packed


def _encrypt_page(page: bytes, number: int, key: bytes, mac_key: bytes, salt: bytes | None) -> bytes:
    first = salt is not None
    start = _SALT_LEN if first else 0
    payload = page[start:PAGE_SIZE - _RESERVE]
    iv = hashlib.sha256(b"iv" + struct.pack("<I", number) + payload[:16]).digest()[:_IV_LEN]
    body = _aes_cbc(key, iv, payload, decrypt=False)
    mac = hmac.new(mac_key, body + iv + struct.pack("<I", number), "sha512").digest()
    prefix = salt if first else b""
    packed = prefix + body + iv + mac
    if len(packed) != PAGE_SIZE:
        raise ValueError("Encrypted page length drifted.")
    return packed


def _decrypt_wal(wal: bytes, salt: bytes) -> bytes:
    if len(wal) < 32:
        raise ValueError("That OneLibrary write-ahead log is truncated.")
    key, mac_key = _derive_keys(_LIBRARY_PASSPHRASE, salt)
    magic, _version, page_size = struct.unpack_from(">III", wal, 0)
    if magic == _WAL_MAGIC_LE:
        magic, _version, page_size = struct.unpack_from("<III", wal, 0)
    if magic not in (_WAL_MAGIC_LE, _WAL_MAGIC_BE) or page_size != PAGE_SIZE:
        # Header integers are stored in the host byte order of the writer.
        # Try the other endianness when the first read is nonsense.
        magic_be, _v, size_be = struct.unpack_from(">III", wal, 0)
        magic_le, _v2, size_le = struct.unpack_from("<III", wal, 0)
        if magic_be in (_WAL_MAGIC_LE, _WAL_MAGIC_BE) and size_be == PAGE_SIZE:
            page_size = size_be
        elif magic_le in (_WAL_MAGIC_LE, _WAL_MAGIC_BE) and size_le == PAGE_SIZE:
            page_size = size_le
        else:
            raise ValueError("That OneLibrary write-ahead log could not be read.")
    frame = 24 + PAGE_SIZE
    if (len(wal) - 32) % frame:
        raise ValueError("That OneLibrary write-ahead log is truncated.")
    out = bytearray(wal[:32])
    offset = 32
    number = 1
    while offset + frame <= len(wal):
        header = wal[offset:offset + 24]
        page = wal[offset + 24:offset + 24 + PAGE_SIZE]
        page_no = struct.unpack_from(">I", header, 0)[0]
        plain = _decrypt_page(page, page_no if page_no else number, key, mac_key, first=page_no == 1)
        if page_no == 1:
            # WAL stores the full page; restore reserve bytes as zeros after decrypt of page 1.
            plain = plain + bytes(PAGE_SIZE - len(plain))
        out.extend(header)
        out.extend(plain[:PAGE_SIZE])
        offset += frame
        number += 1
    return bytes(out)


def _apply_wal(image: bytes, wal: bytes) -> bytes:
    if len(wal) < 32:
        return image
    frame = 24 + PAGE_SIZE
    if (len(wal) - 32) % frame:
        raise ValueError("That OneLibrary write-ahead log is truncated.")
    pages = {index: image[index * PAGE_SIZE:(index + 1) * PAGE_SIZE] for index in range(len(image) // PAGE_SIZE)}
    offset = 32
    last_commit = 0
    frames: list[tuple[int, bytes, int]] = []
    while offset + frame <= len(wal):
        header = wal[offset:offset + 24]
        page_no = struct.unpack_from(">I", header, 0)[0]
        commit = struct.unpack_from(">I", header, 4)[0]
        payload = wal[offset + 24:offset + 24 + PAGE_SIZE]
        frames.append((page_no, payload, commit))
        if commit:
            last_commit = len(frames)
        offset += frame
    if last_commit == 0:
        return image
    for page_no, payload, _commit in frames[:last_commit]:
        if page_no <= 0:
            continue
        pages[page_no - 1] = payload
    highest = max(pages) + 1
    out = bytearray()
    for index in range(highest):
        out.extend(pages.get(index, bytes(PAGE_SIZE)))
    return bytes(out)


_LIBCRYPTO = None
_LIBCRYPTO_READY = False

# FIPS-197 AES S-box and inverse S-box. Used only when no safe libcrypto loads.
_AES_SBOX = bytes((
    0x63, 0x7C, 0x77, 0x7B, 0xF2, 0x6B, 0x6F, 0xC5, 0x30, 0x01, 0x67, 0x2B, 0xFE, 0xD7, 0xAB, 0x76,
    0xCA, 0x82, 0xC9, 0x7D, 0xFA, 0x59, 0x47, 0xF0, 0xAD, 0xD4, 0xA2, 0xAF, 0x9C, 0xA4, 0x72, 0xC0,
    0xB7, 0xFD, 0x93, 0x26, 0x36, 0x3F, 0xF7, 0xCC, 0x34, 0xA5, 0xE5, 0xF1, 0x71, 0xD8, 0x31, 0x15,
    0x04, 0xC7, 0x23, 0xC3, 0x18, 0x96, 0x05, 0x9A, 0x07, 0x12, 0x80, 0xE2, 0xEB, 0x27, 0xB2, 0x75,
    0x09, 0x83, 0x2C, 0x1A, 0x1B, 0x6E, 0x5A, 0xA0, 0x52, 0x3B, 0xD6, 0xB3, 0x29, 0xE3, 0x2F, 0x84,
    0x53, 0xD1, 0x00, 0xED, 0x20, 0xFC, 0xB1, 0x5B, 0x6A, 0xCB, 0xBE, 0x39, 0x4A, 0x4C, 0x58, 0xCF,
    0xD0, 0xEF, 0xAA, 0xFB, 0x43, 0x4D, 0x33, 0x85, 0x45, 0xF9, 0x02, 0x7F, 0x50, 0x3C, 0x9F, 0xA8,
    0x51, 0xA3, 0x40, 0x8F, 0x92, 0x9D, 0x38, 0xF5, 0xBC, 0xB6, 0xDA, 0x21, 0x10, 0xFF, 0xF3, 0xD2,
    0xCD, 0x0C, 0x13, 0xEC, 0x5F, 0x97, 0x44, 0x17, 0xC4, 0xA7, 0x7E, 0x3D, 0x64, 0x5D, 0x19, 0x73,
    0x60, 0x81, 0x4F, 0xDC, 0x22, 0x2A, 0x90, 0x88, 0x46, 0xEE, 0xB8, 0x14, 0xDE, 0x5E, 0x0B, 0xDB,
    0xE0, 0x32, 0x3A, 0x0A, 0x49, 0x06, 0x24, 0x5C, 0xC2, 0xD3, 0xAC, 0x62, 0x91, 0x95, 0xE4, 0x79,
    0xE7, 0xC8, 0x37, 0x6D, 0x8D, 0xD5, 0x4E, 0xA9, 0x6C, 0x56, 0xF4, 0xEA, 0x65, 0x7A, 0xAE, 0x08,
    0xBA, 0x78, 0x25, 0x2E, 0x1C, 0xA6, 0xB4, 0xC6, 0xE8, 0xDD, 0x74, 0x1F, 0x4B, 0xBD, 0x8B, 0x8A,
    0x70, 0x3E, 0xB5, 0x66, 0x48, 0x03, 0xF6, 0x0E, 0x61, 0x35, 0x57, 0xB9, 0x86, 0xC1, 0x1D, 0x9E,
    0xE1, 0xF8, 0x98, 0x11, 0x69, 0xD9, 0x8E, 0x94, 0x9B, 0x1E, 0x87, 0xE9, 0xCE, 0x55, 0x28, 0xDF,
    0x8C, 0xA1, 0x89, 0x0D, 0xBF, 0xE6, 0x42, 0x68, 0x41, 0x99, 0x2D, 0x0F, 0xB0, 0x54, 0xBB, 0x16,
))
_AES_INV_SBOX = bytes((
    0x52, 0x09, 0x6A, 0xD5, 0x30, 0x36, 0xA5, 0x38, 0xBF, 0x40, 0xA3, 0x9E, 0x81, 0xF3, 0xD7, 0xFB,
    0x7C, 0xE3, 0x39, 0x82, 0x9B, 0x2F, 0xFF, 0x87, 0x34, 0x8E, 0x43, 0x44, 0xC4, 0xDE, 0xE9, 0xCB,
    0x54, 0x7B, 0x94, 0x32, 0xA6, 0xC2, 0x23, 0x3D, 0xEE, 0x4C, 0x95, 0x0B, 0x42, 0xFA, 0xC3, 0x4E,
    0x08, 0x2E, 0xA1, 0x66, 0x28, 0xD9, 0x24, 0xB2, 0x76, 0x5B, 0xA2, 0x49, 0x6D, 0x8B, 0xD1, 0x25,
    0x72, 0xF8, 0xF6, 0x64, 0x86, 0x68, 0x98, 0x16, 0xD4, 0xA4, 0x5C, 0xCC, 0x5D, 0x65, 0xB6, 0x92,
    0x6C, 0x70, 0x48, 0x50, 0xFD, 0xED, 0xB9, 0xDA, 0x5E, 0x15, 0x46, 0x57, 0xA7, 0x8D, 0x9D, 0x84,
    0x90, 0xD8, 0xAB, 0x00, 0x8C, 0xBC, 0xD3, 0x0A, 0xF7, 0xE4, 0x58, 0x05, 0xB8, 0xB3, 0x45, 0x06,
    0xD0, 0x2C, 0x1E, 0x8F, 0xCA, 0x3F, 0x0F, 0x02, 0xC1, 0xAF, 0xBD, 0x03, 0x01, 0x13, 0x8A, 0x6B,
    0x3A, 0x91, 0x11, 0x41, 0x4F, 0x67, 0xDC, 0xEA, 0x97, 0xF2, 0xCF, 0xCE, 0xF0, 0xB4, 0xE6, 0x73,
    0x96, 0xAC, 0x74, 0x22, 0xE7, 0xAD, 0x35, 0x85, 0xE2, 0xF9, 0x37, 0xE8, 0x1C, 0x75, 0xDF, 0x6E,
    0x47, 0xF1, 0x1A, 0x71, 0x1D, 0x29, 0xC5, 0x89, 0x6F, 0xB7, 0x62, 0x0E, 0xAA, 0x18, 0xBE, 0x1B,
    0xFC, 0x56, 0x3E, 0x4B, 0xC6, 0xD2, 0x79, 0x20, 0x9A, 0xDB, 0xC0, 0xFE, 0x78, 0xCD, 0x5A, 0xF4,
    0x1F, 0xDD, 0xA8, 0x33, 0x88, 0x07, 0xC7, 0x31, 0xB1, 0x12, 0x10, 0x59, 0x27, 0x80, 0xEC, 0x5F,
    0x60, 0x51, 0x7F, 0xA9, 0x19, 0xB5, 0x4A, 0x0D, 0x2D, 0xE5, 0x7A, 0x9F, 0x93, 0xC9, 0x9C, 0xEF,
    0xA0, 0xE0, 0x3B, 0x4D, 0xAE, 0x2A, 0xF5, 0xB0, 0xC8, 0xEB, 0xBB, 0x3C, 0x83, 0x53, 0x99, 0x61,
    0x17, 0x2B, 0x04, 0x7E, 0xBA, 0x77, 0xD6, 0x26, 0xE1, 0x69, 0x14, 0x63, 0x55, 0x21, 0x0C, 0x7D,
))
_AES_RCON = (0x00, 0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36)


def _darwin_crypto_candidates() -> list[str]:
    """Return macOS libcrypto paths that are safe to load beside Python.

    ``find_library("crypto")`` resolves to the system ``libcrypto.dylib``.
    Loading that library aborts the Python process on current macOS.
    """
    roots: list[Path] = []
    for module_name in ("_ssl", "_hashlib"):
        try:
            module = __import__(module_name)
        except ImportError:
            continue
        filename = getattr(module, "__file__", None)
        if filename:
            roots.append(Path(filename).resolve().parent)
    roots.extend((
        Path(sys.base_prefix) / "lib",
        Path(sys.prefix) / "lib",
        Path("/opt/homebrew/opt/openssl@3/lib"),
        Path("/opt/homebrew/opt/openssl/lib"),
        Path("/usr/local/opt/openssl@3/lib"),
        Path("/usr/local/opt/openssl/lib"),
    ))
    found: list[str] = []
    seen: set[str] = set()
    for root in roots:
        for name in ("libcrypto.3.dylib", "libcrypto.dylib"):
            path = root / name
            text = str(path)
            if text in seen or not path.is_file():
                continue
            seen.add(text)
            found.append(text)
    return found


def _crypto_library_names(platform: str | None = None) -> list[str]:
    """Return libcrypto names to try, without a macOS system library."""
    system = sys.platform if platform is None else platform
    if system == "darwin":
        return _darwin_crypto_candidates()
    names: list[str] = []
    found = ctypes.util.find_library("crypto")
    if found:
        names.append(found)
    names.extend((
        "libcrypto.so.3",
        "libcrypto.so.1.1",
        "libcrypto.dylib",
        "libcrypto-3-x64.dll",
        "libcrypto-3.dll",
        "libeay32.dll",
    ))
    return names


def _bind_crypto(lib: ctypes.CDLL) -> None:
    """Give every libcrypto ctypes call an explicit signature."""
    lib.EVP_CIPHER_CTX_new.restype = ctypes.c_void_p
    lib.EVP_CIPHER_CTX_new.argtypes = []
    lib.EVP_CIPHER_CTX_free.restype = None
    lib.EVP_CIPHER_CTX_free.argtypes = [ctypes.c_void_p]
    lib.EVP_CIPHER_CTX_set_padding.restype = ctypes.c_int
    lib.EVP_CIPHER_CTX_set_padding.argtypes = [ctypes.c_void_p, ctypes.c_int]
    lib.EVP_aes_256_cbc.restype = ctypes.c_void_p
    lib.EVP_aes_256_cbc.argtypes = []
    for name in ("EVP_EncryptInit_ex", "EVP_DecryptInit_ex"):
        fn = getattr(lib, name)
        fn.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_void_p,
        ]
        fn.restype = ctypes.c_int
    for name in ("EVP_EncryptUpdate", "EVP_DecryptUpdate"):
        fn = getattr(lib, name)
        fn.argtypes = [
            ctypes.c_void_p,
            ctypes.c_char_p,
            ctypes.POINTER(ctypes.c_int),
            ctypes.c_char_p,
            ctypes.c_int,
        ]
        fn.restype = ctypes.c_int
    for name in ("EVP_EncryptFinal_ex", "EVP_DecryptFinal_ex"):
        fn = getattr(lib, name)
        fn.argtypes = [
            ctypes.c_void_p,
            ctypes.c_char_p,
            ctypes.POINTER(ctypes.c_int),
        ]
        fn.restype = ctypes.c_int


def _crypto():
    """Load a safe libcrypto once. Return None when AES should stay in Python."""
    global _LIBCRYPTO, _LIBCRYPTO_READY
    if _LIBCRYPTO_READY:
        return _LIBCRYPTO
    for name in _crypto_library_names():
        try:
            lib = ctypes.CDLL(name)
        except OSError:
            continue
        _bind_crypto(lib)
        _LIBCRYPTO = lib
        _LIBCRYPTO_READY = True
        return lib
    _LIBCRYPTO = None
    _LIBCRYPTO_READY = True
    return None


def _xtime(value: int) -> int:
    value <<= 1
    if value & 0x100:
        value ^= 0x11B
    return value & 0xFF


def _aes_expand(key: bytes) -> list[bytes]:
    words = [int.from_bytes(key[index:index + 4], "big") for index in range(0, 32, 4)]
    rcon_at = 1
    while len(words) < 60:
        temp = words[-1]
        if len(words) % 8 == 0:
            temp = (
                (_AES_SBOX[(temp >> 16) & 0xFF] << 24)
                | (_AES_SBOX[(temp >> 8) & 0xFF] << 16)
                | (_AES_SBOX[temp & 0xFF] << 8)
                | _AES_SBOX[(temp >> 24) & 0xFF]
            ) ^ (_AES_RCON[rcon_at] << 24)
            rcon_at += 1
        elif len(words) % 8 == 4:
            temp = (
                (_AES_SBOX[(temp >> 24) & 0xFF] << 24)
                | (_AES_SBOX[(temp >> 16) & 0xFF] << 16)
                | (_AES_SBOX[(temp >> 8) & 0xFF] << 8)
                | _AES_SBOX[temp & 0xFF]
            )
        words.append(words[-8] ^ temp)
    return [
        b"".join(word.to_bytes(4, "big") for word in words[index:index + 4])
        for index in range(0, 60, 4)
    ]


def _aes_add_round_key(state: bytearray, round_key: bytes) -> None:
    for index in range(16):
        state[index] ^= round_key[index]


def _aes_encrypt_block(block: bytes, rounds: list[bytes]) -> bytes:
    state = bytearray(block)
    _aes_add_round_key(state, rounds[0])
    for round_key in rounds[1:-1]:
        state = bytearray(_AES_SBOX[value] for value in state)
        state = bytearray((
            state[0], state[5], state[10], state[15],
            state[4], state[9], state[14], state[3],
            state[8], state[13], state[2], state[7],
            state[12], state[1], state[6], state[11],
        ))
        mixed = bytearray(16)
        for column in range(4):
            offset = column * 4
            a, b, c, d = state[offset:offset + 4]
            mixed[offset] = _xtime(a) ^ _xtime(b) ^ b ^ c ^ d
            mixed[offset + 1] = a ^ _xtime(b) ^ _xtime(c) ^ c ^ d
            mixed[offset + 2] = a ^ b ^ _xtime(c) ^ _xtime(d) ^ d
            mixed[offset + 3] = _xtime(a) ^ a ^ b ^ c ^ _xtime(d)
        state = mixed
        _aes_add_round_key(state, round_key)
    state = bytearray(_AES_SBOX[value] for value in state)
    state = bytearray((
        state[0], state[5], state[10], state[15],
        state[4], state[9], state[14], state[3],
        state[8], state[13], state[2], state[7],
        state[12], state[1], state[6], state[11],
    ))
    _aes_add_round_key(state, rounds[-1])
    return bytes(state)


def _aes_decrypt_block(block: bytes, rounds: list[bytes]) -> bytes:
    state = bytearray(block)
    _aes_add_round_key(state, rounds[-1])
    for round_key in reversed(rounds[1:-1]):
        state = bytearray((
            state[0], state[13], state[10], state[7],
            state[4], state[1], state[14], state[11],
            state[8], state[5], state[2], state[15],
            state[12], state[9], state[6], state[3],
        ))
        state = bytearray(_AES_INV_SBOX[value] for value in state)
        _aes_add_round_key(state, round_key)
        mixed = bytearray(16)
        for column in range(4):
            offset = column * 4
            a, b, c, d = state[offset:offset + 4]
            mixed[offset] = _mul(a, 14) ^ _mul(b, 11) ^ _mul(c, 13) ^ _mul(d, 9)
            mixed[offset + 1] = _mul(a, 9) ^ _mul(b, 14) ^ _mul(c, 11) ^ _mul(d, 13)
            mixed[offset + 2] = _mul(a, 13) ^ _mul(b, 9) ^ _mul(c, 14) ^ _mul(d, 11)
            mixed[offset + 3] = _mul(a, 11) ^ _mul(b, 13) ^ _mul(c, 9) ^ _mul(d, 14)
        state = mixed
    state = bytearray((
        state[0], state[13], state[10], state[7],
        state[4], state[1], state[14], state[11],
        state[8], state[5], state[2], state[15],
        state[12], state[9], state[6], state[3],
    ))
    state = bytearray(_AES_INV_SBOX[value] for value in state)
    _aes_add_round_key(state, rounds[0])
    return bytes(state)


def _mul(value: int, factor: int) -> int:
    result = 0
    while factor:
        if factor & 1:
            result ^= value
        value = _xtime(value)
        factor >>= 1
    return result


def _aes_cbc_python(key: bytes, iv: bytes, data: bytes, *, decrypt: bool) -> bytes:
    rounds = _aes_expand(key)
    out = bytearray()
    previous = iv
    for offset in range(0, len(data), 16):
        block = data[offset:offset + 16]
        if decrypt:
            plain = _aes_decrypt_block(block, rounds)
            out.extend(left ^ right for left, right in zip(plain, previous))
            previous = block
        else:
            mixed = bytes(left ^ right for left, right in zip(block, previous))
            cipher = _aes_encrypt_block(mixed, rounds)
            out.extend(cipher)
            previous = cipher
    return bytes(out)


def _aes_cbc(key: bytes, iv: bytes, data: bytes, *, decrypt: bool) -> bytes:
    if len(key) != 32 or len(iv) != 16 or len(data) % 16:
        raise ValueError("AES input is the wrong length.")
    lib = _crypto()
    if lib is None:
        return _aes_cbc_python(key, iv, data, decrypt=decrypt)
    ctx = lib.EVP_CIPHER_CTX_new()
    if not ctx:
        raise ValueError("AES could not start.")
    try:
        init = lib.EVP_DecryptInit_ex if decrypt else lib.EVP_EncryptInit_ex
        update = lib.EVP_DecryptUpdate if decrypt else lib.EVP_EncryptUpdate
        final = lib.EVP_DecryptFinal_ex if decrypt else lib.EVP_EncryptFinal_ex
        key_buf = ctypes.create_string_buffer(key, len(key))
        iv_buf = ctypes.create_string_buffer(iv, len(iv))
        data_buf = ctypes.create_string_buffer(data, len(data))
        if init(ctx, lib.EVP_aes_256_cbc(), None, key_buf, iv_buf) != 1:
            raise ValueError("AES could not start.")
        if lib.EVP_CIPHER_CTX_set_padding(ctx, 0) != 1:
            raise ValueError("AES could not start.")
        out = ctypes.create_string_buffer(len(data) + 16)
        out_len = ctypes.c_int(0)
        if update(ctx, out, ctypes.byref(out_len), data_buf, len(data)) != 1:
            raise ValueError("AES failed.")
        total = out_len.value
        tail = ctypes.create_string_buffer(16)
        if final(ctx, tail, ctypes.byref(out_len)) != 1:
            raise ValueError("AES failed.")
        return out.raw[:total] + tail.raw[:out_len.value]
    finally:
        lib.EVP_CIPHER_CTX_free(ctx)


def main(argv: list[str] | None = None) -> int:
    """Print the drift report for one stick.

    Args:
        argv: Arguments after the program name. One absolute drive path.

    Returns:
        0 when the libraries match, 1 when they drift or cannot be read,
        2 when the path is refused.
    """
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print("Usage: python3 usb_playlist_drift.py DRIVE", file=sys.stderr)
        return 2
    try:
        report = check(args[0])
    except library.LibraryError as exc:
        print(exc.message if hasattr(exc, "message") else str(exc), file=sys.stderr)
        return 2
    import json
    print(json.dumps(report, indent=2))
    return 0 if report["in_sync"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
