#!/usr/bin/env python3
"""Flag FLAC files with no SEEKTABLE, and optionally add one in padding (#645).

The check walks FLAC metadata and does not write. A missing ``SEEKTABLE``
block is listed. The optional fix writes a seek point every 10 seconds into
the file's existing padding so size, modified time, and audio offsets stay
the same. A file with too little padding is reported and left alone.

When a stick is scanned, a file whose name starts with ``.`` is skipped,
including a macOS ``._`` AppleDouble file. The walk stops after
``tags.FLAC_BLOCK_LIMIT`` metadata blocks.

Read-only by default. Apply needs ``confirm`` true, snapshots first, writes
through a temp file, reads the result back, and can undo from that snapshot.
An archive-role drive is never written.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path

import app_config
import cloud_files
import drive_roles
import library
import stick_health
import tags
import volumes

SEEKTABLE = 3
PADDING = 1
STREAMINFO = 0
SEEK_POINT = 18
INTERVAL_SECONDS = 10
PLACEHOLDER_SAMPLE = (1 << 64) - 1

NEEDS_CONFIRM = "Confirm the seek-table write before it is saved."
NEEDS_DRIVE = "Choose a stick to scan for FLAC seek tables."
TOO_LITTLE_PADDING = "This FLAC file does not have enough padding for a seek table."
ALREADY_HAS_TABLE = "This FLAC file already has a seek table."
NOT_FLAC = "This file is not a FLAC file."
UNREADABLE = "This FLAC file could not be read."
AUDIO_CHANGED = "The audio frames changed, so the file was put back."
DID_NOT_STICK = "The seek table did not stick. The file was put back."
ARCHIVE_MESSAGE = drive_roles.ARCHIVE_MESSAGE
NOTHING_TO_WRITE = "No FLAC file in this list can take a seek table."
UNDO_STALE = "The file is no longer the one this write saved. Nothing was put back."
NEEDS_PREVIEW = "Preview the seek-table write before it is saved."
PREVIEW_STALE = "The seek-table preview changed. Review it again. Nothing was written."
UNDO_STORE = "flac-seek-undo.json"

_BLOCK_SIZES = {0b0001: 192}
for _code in range(0b0010, 0b0110):
    _BLOCK_SIZES[_code] = 576 * (2 ** (_code - 2))
for _code in range(0b1000, 0b10000):
    _BLOCK_SIZES[_code] = 256 * (2 ** (_code - 8))


def skip_stick_name(name: str) -> bool:
    """Return True when a stick file name should not be treated as a track.

    Args:
        name: Directory entry name, not a path.

    Returns:
        True when the name starts with ``.``, including ``._`` AppleDouble
        files.
    """
    return name.startswith(".")


def inspect_flac(path: Path, root: str | None = None) -> dict[str, object]:
    """Read one FLAC file and say whether it has a seek table.

    The file is opened ``rb`` and is not written. A cloud placeholder is
    not opened. The path must stay inside ``root`` when a root is given,
    otherwise inside the file's own folder after ``realpath``.

    Args:
        path: File to read.
        root: Stick or library folder the file must stay inside.

    Returns:
        ``has_seektable``, ``padding``, ``can_fix``, ``reason``,
        ``audio_offset``, ``size``, and ``mtime_ns``. ``reason`` is empty
        when the file already has a table or can take one.
    """
    safe = _contained_file(path, root)
    if safe is None:
        return _unread("unreadable")
    path = safe
    try:
        if cloud_files.is_placeholder(path):
            return _unread("cloud")
        stat = path.stat()
    except OSError:
        return _unread("unreadable")
    if not path.is_file():
        return _unread("unreadable")
    try:
        parsed = _read_metadata(path, stat.st_size, root)
    except OSError:
        return _unread("unreadable")
    if parsed is None:
        return _unread("unreadable")
    blocks, audio_offset, stream = parsed
    has_table = any(block_type == SEEKTABLE for _last, block_type, _data in blocks)
    padding = _padding_bytes(blocks)
    can_fix = False
    reason = ""
    if has_table:
        reason = ""
    elif stream is None:
        reason = "unreadable"
    else:
        table = _seek_table_bytes(path, audio_offset, stream, root)
        if table is None:
            reason = "unreadable"
        elif padding < 4 + len(table):
            reason = "padding"
        else:
            can_fix = True
    return {
        "has_seektable": has_table,
        "padding": padding,
        "can_fix": can_fix,
        "reason": reason,
        "audio_offset": audio_offset,
        "size": stat.st_size,
        "mtime_ns": stat.st_mtime_ns,
        "opened": True,
    }


def scan(
    database: Path,
    space: str,
    crate_id: int | None = None,
    drive: str | None = None,
) -> dict[str, object]:
    """List FLAC files that have no SEEKTABLE. Writes nothing.

    Args:
        database: ``master.sqlite``. Opened read-only. Ignored when
            ``drive`` is set.
        space: Space name.
        crate_id: Crate id, or None for the whole space.
        drive: Optional stick root. When set, the stick is walked and
            names starting with ``.`` are skipped.

    Returns:
        ``files`` that lack a seek table, plus counts. Each file names
        whether a padding write can add a table.

    Raises:
        library.LibraryError: Unknown space, a crate not in the space, or
            a stick path that cannot be read.
    """
    if drive:
        rows = _stick_rows(drive)
        scope = "stick"
    else:
        rows = _library_rows(database, space, crate_id)
        scope = "library" if crate_id is None else "crate"
    missing: list[dict[str, object]] = []
    checked = 0
    skipped = 0
    too_little = 0
    for row in rows:
        path = row["path"]
        if not isinstance(path, Path):
            skipped += 1
            continue
        root = row.get("root")
        root_text = root if isinstance(root, str) else None
        info = inspect_flac(path, root_text)
        if info.get("opened") is not True:
            skipped += 1
            continue
        checked += 1
        if info.get("has_seektable") is True:
            continue
        if info.get("reason") == "padding":
            too_little += 1
        missing.append({
            "id": row.get("id"),
            "name": row.get("name") or path.name,
            "artist": row.get("artist") or "",
            "file": path.name,
            "rel": _relative_name(path, root_text),
            "fingerprint": _file_hash(path, root_text),
            "can_fix": bool(info.get("can_fix")),
            "reason": info.get("reason") or "",
            "padding": info.get("padding"),
        })
    return {
        "scope": scope,
        "crate": crate_id,
        "drive": drive or "",
        "checked": checked,
        "skipped": skipped,
        "missing": len(missing),
        "too_little_padding": too_little,
        "files": missing,
        "read_only": True,
    }


def preview(
    database: Path,
    space: str,
    crate_id: int | None = None,
    drive: str | None = None,
) -> dict[str, object]:
    """Describe the seek-table write without changing a file.

    Args:
        database: ``master.sqlite``.
        space: Space name.
        crate_id: Crate id, or None for the whole space.
        drive: Optional stick root.

    Returns:
        The scan plus ``preview`` true and the files that would be written.
    """
    report = scan(database, space, crate_id, drive)
    writable = [row for row in report["files"] if isinstance(row, dict) and row.get("can_fix")]
    report["preview"] = True
    report["writable"] = writable
    report["read_only"] = True
    return report


def apply(
    database: Path,
    space: str,
    crate_id: int | None = None,
    drive: str | None = None,
    expected: object = None,
) -> dict[str, object]:
    """Write a 10-second seek table into padding after a snapshot.

    Args:
        database: ``master.sqlite``.
        space: Space name.
        crate_id: Crate id, or None for the whole space.
        drive: Optional stick root.
        expected: Previewed writable files, each with a fingerprint.
            Apply writes only those files, and only when each fingerprint
            still matches.

    Returns:
        ``written``, ``snapshot_id``, and the files that were updated.

    Raises:
        library.LibraryError: Nothing can be written, the preview is
            missing or stale, the drive is an archive, Serato is open, or
            a read-back failed and the files were put back.
        library.SeratoOpen: Serato still has the library open.
    """
    import safe_write

    chosen = _expected_files(expected)
    paths = _paths_for_expected(database, space, crate_id, drive, chosen)
    if drive:
        _refuse_archive(drive)
        _refuse_apps_open()
    for path, _root in paths:
        _refuse_archive_file(path)
    written: list[str] = []

    def body(_conn: object, session: object) -> dict[str, object]:
        snapshot_id = getattr(session, "snapshot_id", None)
        saved: list[dict[str, object]] = []
        for path, root in paths:
            before_mtime = path.stat().st_mtime_ns
            _write_one(path, root)
            written.append(path.name)
            digest = _file_hash(path, root)
            saved.append({
                "path": os.fspath(path),
                "root": root or "",
                "sha256": digest or "",
                "mtime_ns": before_mtime,
            })
        if isinstance(snapshot_id, str) and snapshot_id:
            _remember_undo(snapshot_id, saved)
        return {
            "ok": True,
            "written": True,
            "preview": False,
            "files": written,
            "count": len(written),
            "snapshot_id": snapshot_id,
        }

    extra = [path for path, _root in paths]
    result = safe_write.run("flac_seek", "FLAC seek tables", body, extra_files=extra)
    if isinstance(result, dict):
        return result
    return {"ok": True, "written": True, "files": written, "count": len(written)}


def undo(snapshot_id: str) -> dict[str, object]:
    """Put the pre-write FLAC bytes back.

    Args:
        snapshot_id: Id returned from a successful apply.

    Returns:
        ``written`` true and ``undone`` set to the snapshot id.

    Raises:
        library.LibraryError: The snapshot is missing, a file changed
            after the write, or Serato blocks the restore.
        library.SeratoOpen: Serato still holds the library.
    """
    import safe_write

    record = _undo_record(snapshot_id)
    files = record.get("files")
    if not isinstance(files, list) or not files:
        raise library.LibraryError(UNDO_STALE, 409)
    for item in files:
        if not isinstance(item, dict):
            raise library.LibraryError(UNDO_STALE, 409)
        raw = item.get("path")
        digest = item.get("sha256")
        root = item.get("root")
        if not isinstance(raw, str) or not isinstance(digest, str) or not digest:
            raise library.LibraryError(UNDO_STALE, 409)
        root_text = root if isinstance(root, str) and root else None
        current = _file_hash(Path(raw), root_text)
        if current != digest:
            raise library.LibraryError(UNDO_STALE, 409)
    safe_write.undo_preimage(snapshot_id, operation="flac_seek", target="FLAC seek tables")
    for item in files:
        if not isinstance(item, dict):
            continue
        raw = item.get("path")
        mtime_ns = item.get("mtime_ns")
        root = item.get("root")
        if not isinstance(raw, str) or not isinstance(mtime_ns, int):
            continue
        root_text = root if isinstance(root, str) and root else None
        safe = _contained_file(Path(raw), root_text)
        if safe is None:
            continue
        try:
            os.utime(safe, ns=(safe.stat().st_atime_ns, mtime_ns))
        except OSError:
            pass
    return {"preview": False, "written": True, "undone": snapshot_id}


def action(payload: Mapping[str, object]) -> dict[str, object]:
    """Run one ``POST /api/flac-seek`` request.

    Args:
        payload: ``action`` ``preview``, ``apply``, or ``undo``. Apply
            without ``confirm`` true does not write.

    Returns:
        The preview, the apply result, or the undo result.

    Raises:
        library.LibraryError: The body is not valid, confirm is missing,
            or the write was refused.
        library.SeratoOpen: Serato still has the library open.
    """
    kind = payload.get("action")
    if kind == "undo":
        snapshot_id = payload.get("snapshot_id")
        if payload.get("confirm") is not True:
            return {"preview": True, "action": "undo", "snapshot_id": snapshot_id}
        if not isinstance(snapshot_id, str) or not snapshot_id:
            raise library.LibraryError("The pre-write snapshot is missing.", 409)
        return undo(snapshot_id)
    space = _space(payload.get("space"))
    crate_id = _crate(payload.get("crate"))
    drive = _drive(payload.get("drive"))
    database = Path(library.MASTER)
    if kind == "preview" or payload.get("confirm") is not True:
        if kind == "apply" and payload.get("confirm") is not True:
            raise library.LibraryError(NEEDS_CONFIRM, 400)
        return preview(database, space, crate_id, drive)
    if kind == "apply":
        return apply(database, space, crate_id, drive, payload.get("files"))
    raise library.LibraryError("That request is not valid.", 400)


def missing_count(database: Path, space: str, crate_id: int | None) -> int:
    """Return how many FLAC files in this scope have no seek table.

    Args:
        database: ``master.sqlite``.
        space: Space name.
        crate_id: Crate id, or None for the whole space.

    Returns:
        The count. A read error returns 0 so the gig check still finishes.
    """
    try:
        report = scan(database, space, crate_id)
    except (library.LibraryError, OSError):
        return 0
    missing = report.get("missing")
    return int(missing) if isinstance(missing, int) else 0


def main(argv: Sequence[str] | None = None) -> int:
    """Print the report as JSON. This command does not write.

    Args:
        argv: Arguments, or None for ``sys.argv``.

    Returns:
        0 when the report was printed, 1 when the library could not be read.
    """
    parser = argparse.ArgumentParser(
        description="Flag FLAC files with no seek table. Read-only."
    )
    parser.add_argument("--database", type=Path, default=Path(library.MASTER))
    parser.add_argument("--space", default=library.LIBRARY_SPACE)
    parser.add_argument("--crate", type=int, default=None)
    parser.add_argument("--drive", default=None)
    args = parser.parse_args(argv)
    try:
        result = scan(args.database, args.space, args.crate, args.drive)
    except library.LibraryError as exc:
        print(exc.message, file=sys.stderr)
        return 1
    json.dump(result, sys.stdout, indent=2, ensure_ascii=False)
    sys.stdout.write("\n")
    return 0


def _unread(reason: str) -> dict[str, object]:
    """Return an inspect result for a file that was not opened."""
    return {
        "has_seektable": False,
        "padding": 0,
        "can_fix": False,
        "reason": reason,
        "audio_offset": 0,
        "size": 0,
        "mtime_ns": 0,
        "opened": False,
    }


def _read_metadata(
    path: Path, size: int, root: str | None = None
) -> tuple[list[tuple[bool, int, bytes]], int, dict[str, int] | None] | None:
    """Walk FLAC metadata blocks up to ``tags.FLAC_BLOCK_LIMIT``.

    Args:
        path: FLAC file.
        size: File size in bytes.

    Returns:
        Blocks, audio offset, and STREAMINFO fields, or None when the
        file is not FLAC or the walk cannot finish.
    """
    if size < 8:
        return None
    safe = _contained_file(path, root)
    if safe is None:
        return None
    path = safe
    blocks: list[tuple[bool, int, bytes]] = []
    stream: dict[str, int] | None = None
    with path.open("rb") as handle:
        if handle.read(4) != b"fLaC":
            return None
        walked = 0
        while True:
            if walked >= tags.FLAC_BLOCK_LIMIT:
                return None
            walked += 1
            header = handle.read(4)
            if len(header) < 4:
                return None
            last = bool(header[0] & 0x80)
            block_type = header[0] & 0x7F
            length = int.from_bytes(header[1:4], "big")
            if block_type == 127 or length > size - handle.tell():
                return None
            data = handle.read(length)
            if len(data) != length:
                return None
            if block_type == STREAMINFO:
                stream = _streaminfo(data)
            blocks.append((last, block_type, data))
            if last:
                return blocks, handle.tell(), stream
    return None


def _streaminfo(data: bytes) -> dict[str, int] | None:
    """Read sample rate and total samples from a STREAMINFO body.

    Args:
        data: 34-byte STREAMINFO block.

    Returns:
        ``rate``, ``channels``, ``bits``, ``total``, and ``block``, or
        None when the block is short or the rate is zero.
    """
    if len(data) < 18:
        return None
    packed = int.from_bytes(data[10:18], "big")
    rate = (packed >> 44) & ((1 << 20) - 1)
    channels = ((packed >> 41) & 7) + 1
    bits = ((packed >> 36) & 31) + 1
    total = packed & ((1 << 36) - 1)
    block = int.from_bytes(data[2:4], "big")
    if rate <= 0:
        return None
    return {
        "rate": rate,
        "channels": channels,
        "bits": bits,
        "total": total,
        "block": block,
    }


def _padding_bytes(blocks: Sequence[tuple[bool, int, bytes]]) -> int:
    """Return the largest padding body, or 0 when there is none."""
    sizes = [len(data) for _last, block_type, data in blocks if block_type == PADDING]
    return max(sizes) if sizes else 0


def _seek_table_bytes(
    path: Path, audio_offset: int, stream: Mapping[str, int], root: str | None = None
) -> bytes | None:
    """Build a 10-second SEEKTABLE body from the audio frames.

    Args:
        path: FLAC file.
        audio_offset: Byte offset of the first audio frame.
        stream: STREAMINFO fields.

    Returns:
        Seek-table bytes, or None when the frames cannot be walked.
    """
    frames = _walk_frames(path, audio_offset, root)
    if not frames:
        return None
    rate = int(stream["rate"])
    total = int(stream["total"])
    if total <= 0:
        last = frames[-1]
        total = int(last["sample"]) + int(last["block"])
    step = rate * INTERVAL_SECONDS
    if step <= 0:
        return None
    points: list[bytes] = []
    target = 0
    index = 0
    while target < total:
        while index + 1 < len(frames) and int(frames[index + 1]["sample"]) <= target:
            index += 1
        frame = frames[index]
        sample = int(frame["sample"])
        if sample > target and index > 0:
            frame = frames[index - 1]
            sample = int(frame["sample"])
        points.append(
            sample.to_bytes(8, "big")
            + int(frame["offset"]).to_bytes(8, "big")
            + int(frame["block"]).to_bytes(2, "big")
        )
        target += step
    if not points:
        return None
    return b"".join(points)


def _walk_frames(
    path: Path, audio_offset: int, root: str | None = None
) -> list[dict[str, int]]:
    """Return each audio frame's first sample, offset, and block size.

    Args:
        path: FLAC file.
        audio_offset: Byte offset of the first audio frame.

    Returns:
        Frame rows. An empty list means the frames could not be walked.
    """
    safe = _contained_file(path, root)
    if safe is None:
        return []
    try:
        data = safe.read_bytes()
    except OSError:
        return []
    frames: list[dict[str, int]] = []
    pos = audio_offset
    sample = 0
    while pos < len(data) - 2:
        parsed = _parse_frame(data, pos)
        if parsed is None:
            return []
        end = _frame_end(data, pos, parsed["header_end"])
        if end is None:
            return []
        frames.append({
            "sample": sample if parsed["fixed"] else parsed["number"],
            "offset": pos - audio_offset,
            "block": parsed["block"],
        })
        sample += parsed["block"]
        pos = end
    return frames


def _parse_frame(data: bytes, pos: int) -> dict[str, int] | None:
    """Parse one FLAC frame header.

    Args:
        data: Whole file bytes.
        pos: Offset of the frame sync.

    Returns:
        Header fields, or None when this offset is not a frame.
    """
    start = pos
    if pos + 6 > len(data) or data[pos] != 0xFF or (data[pos + 1] & 0xFE) != 0xF8:
        return None
    fixed = (data[pos + 1] & 1) == 0
    block_code = data[pos + 2] >> 4
    rate_code = data[pos + 2] & 0x0F
    pos += 4
    number, pos = _utf8_number(data, pos)
    if number is None:
        return None
    if block_code == 0:
        return None
    if block_code == 0b0110:
        if pos >= len(data):
            return None
        block = data[pos] + 1
        pos += 1
    elif block_code == 0b0111:
        if pos + 2 > len(data):
            return None
        block = int.from_bytes(data[pos:pos + 2], "big") + 1
        pos += 2
    elif block_code in _BLOCK_SIZES:
        block = _BLOCK_SIZES[block_code]
    else:
        return None
    if rate_code == 0b1100:
        pos += 1
    elif rate_code in (0b1101, 0b1110):
        pos += 2
    elif rate_code == 0b1111:
        return None
    if pos >= len(data) or _crc8(data[start:pos]) != data[pos]:
        return None
    return {
        "header_end": pos + 1,
        "number": number,
        "block": block,
        "fixed": 1 if fixed else 0,
    }


def _frame_end(data: bytes, start: int, header_end: int) -> int | None:
    """Return the offset after one frame, including its CRC-16.

    Args:
        data: Whole file bytes.
        start: Frame start.
        header_end: First byte after the header CRC-8.

    Returns:
        Offset of the next frame, or the file end, or None.
    """
    pos = header_end
    while pos < len(data) - 1:
        if data[pos] == 0xFF and (data[pos + 1] & 0xFE) == 0xF8:
            nxt = _parse_frame(data, pos)
            if (
                nxt is not None
                and pos >= start + 2
                and _crc16(data[start:pos - 2]) == int.from_bytes(data[pos - 2:pos], "big")
            ):
                return pos
        pos += 1
    if len(data) >= start + 2 and _crc16(data[start:-2]) == int.from_bytes(data[-2:], "big"):
        return len(data)
    return None


def _utf8_number(data: bytes, pos: int) -> tuple[int | None, int]:
    """Read a FLAC UTF-8 coded number."""
    if pos >= len(data):
        return None, pos
    first = data[pos]
    if first < 0x80:
        return first, pos + 1
    if first & 0xE0 == 0xC0 and pos + 1 < len(data):
        return ((first & 0x1F) << 6) | (data[pos + 1] & 0x3F), pos + 2
    if first & 0xF0 == 0xE0 and pos + 2 < len(data):
        value = ((first & 0x0F) << 12) | ((data[pos + 1] & 0x3F) << 6) | (data[pos + 2] & 0x3F)
        return value, pos + 3
    if first & 0xF8 == 0xF0 and pos + 3 < len(data):
        value = (
            ((first & 0x07) << 18)
            | ((data[pos + 1] & 0x3F) << 12)
            | ((data[pos + 2] & 0x3F) << 6)
            | (data[pos + 3] & 0x3F)
        )
        return value, pos + 4
    return None, pos


def _crc8(data: bytes) -> int:
    """FLAC CRC-8 with polynomial 0x07."""
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = ((crc << 1) ^ 0x07) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
    return crc


def _crc16(data: bytes) -> int:
    """FLAC CRC-16 with polynomial 0x8005."""
    crc = 0
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x8005) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


def _library_rows(
    database: Path, space: str, crate_id: int | None
) -> list[dict[str, object]]:
    """Return FLAC library rows in the space or crate."""
    import bitrate_check
    import gig_check

    if space not in library.ALLOWED_SPACES:
        raise library.LibraryError("That space is not available here.")
    conn = gig_check.open_read_only(database)
    try:
        rows = conn.execute(
            """
            SELECT a.id, a.name, a.artist, a.file_name, a.portable_id
            FROM asset a
            JOIN space_asset sa ON sa.asset_id = a.id
            JOIN space s ON s.id = sa.space_id
            WHERE s.name = ?
            ORDER BY a.name COLLATE NOCASE, a.id
            """,
            (space,),
        ).fetchall()
        if crate_id is not None:
            library.container_in_space(conn, crate_id, space)
            members = bitrate_check._crate_assets(conn, library.descendant_ids(conn, crate_id))
            rows = [row for row in rows if int(row["id"]) in members]
    finally:
        conn.close()
    found: list[dict[str, object]] = []
    mounts = volumes.Mounts()
    for row in rows:
        stored = row["portable_id"] if isinstance(row["portable_id"], str) else ""
        label = _file_label(row["file_name"], stored)
        if Path(label).suffix.lower() != ".flac":
            continue
        if skip_stick_name(Path(label).name):
            continue
        if stored and volumes.absent_volume(stored, mounts=mounts) is not None:
            continue
        resolved = library.resolved_path(stored) if stored else None
        path = Path(resolved) if resolved else None
        root = _library_root(path) if path is not None else None
        found.append({
            "id": int(row["id"]),
            "name": str(row["name"] or ""),
            "artist": str(row["artist"] or ""),
            "path": path,
            "root": root,
        })
    return found


def _stick_rows(drive: str) -> list[dict[str, object]]:
    """Walk a stick and return FLAC files, skipping names that start with ``.``."""
    root = stick_health.accepted_drive(drive)
    if root is None:
        raise library.LibraryError(NEEDS_DRIVE, 400)
    base = _anchored(os.fspath(root))
    if base is None or not base.startswith(_filesystem_prefix(base)):
        raise library.LibraryError(NEEDS_DRIVE, 400)
    found: list[dict[str, object]] = []
    for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
        kept: list[str] = []
        for dirname in dirnames:
            if skip_stick_name(dirname):
                continue
            child = _under(base, os.path.join(dirpath, dirname))
            if child is None or not child.startswith(base + os.sep) or os.path.islink(child):
                continue
            kept.append(dirname)
        dirnames[:] = kept
        for name in filenames:
            if skip_stick_name(name):
                continue
            if Path(name).suffix.lower() != ".flac":
                continue
            file = _under(base, os.path.join(dirpath, name))
            if file is None or not file.startswith(base + os.sep) or os.path.islink(file):
                continue
            found.append({
                "id": None,
                "name": name,
                "artist": "",
                "path": Path(file),
                "root": base,
            })
    return found


def _file_label(file_name: object, stored: str) -> str:
    """Return the file name from the library row."""
    if isinstance(file_name, str) and file_name.strip():
        return Path(file_name).name
    if stored:
        return Path(stored.replace("\\", "/")).name
    return ""


def _paths_for_apply(
    database: Path,
    space: str,
    crate_id: int | None,
    drive: str | None,
) -> list[tuple[Path, str | None]]:
    """Resolve the files that can take a seek table."""
    rows = _stick_rows(drive) if drive else _library_rows(database, space, crate_id)
    paths: list[tuple[Path, str | None]] = []
    for row in rows:
        path = row.get("path")
        root = row.get("root")
        root_text = root if isinstance(root, str) else None
        if isinstance(path, Path):
            info = inspect_flac(path, root_text)
            if info.get("can_fix") is True:
                paths.append((path, root_text))
    if not paths:
        raise library.LibraryError(NOTHING_TO_WRITE, 400)
    return paths


def _write_one(path: Path, root: str | None = None) -> None:
    """Insert a seek table into padding, keeping size, mtime, and audio.

    Args:
        path: FLAC file to rewrite.
        root: Stick or library folder the file must stay inside.

    Raises:
        library.LibraryError: The file cannot take a table, or the
            read-back failed and the original bytes were put back.
    """
    safe = _contained_file(path, root)
    if safe is None:
        raise library.LibraryError(UNREADABLE, 400)
    path = safe
    before = path.read_bytes()
    stat = path.stat()
    parsed = _read_metadata(path, stat.st_size, root)
    if parsed is None:
        raise library.LibraryError(UNREADABLE, 400)
    blocks, audio_offset, stream = parsed
    if any(block_type == SEEKTABLE for _last, block_type, _data in blocks):
        raise library.LibraryError(ALREADY_HAS_TABLE, 400)
    if stream is None:
        raise library.LibraryError(UNREADABLE, 400)
    table = _seek_table_bytes(path, audio_offset, stream, root)
    if table is None:
        raise library.LibraryError(UNREADABLE, 400)
    rewritten = _insert_table(blocks, table)
    if rewritten is None:
        raise library.LibraryError(TOO_LITTLE_PADDING, 400)
    audio = before[audio_offset:]
    payload = b"fLaC" + rewritten + audio
    if len(payload) != len(before):
        raise library.LibraryError(TOO_LITTLE_PADDING, 400)
    fd, tmp_name = tempfile.mkstemp(prefix=".flac-seek-", suffix=".tmp", dir=str(path.parent))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        _put_back(path, before, stat.st_atime_ns, stat.st_mtime_ns)
        raise
    after = path.read_bytes()
    after_stat = path.stat()
    parsed_after = _read_metadata(path, after_stat.st_size, root)
    audio_ok = after[audio_offset:] == audio
    table_ok = (
        parsed_after is not None
        and any(block_type == SEEKTABLE for _last, block_type, _data in parsed_after[0])
    )
    size_ok = after_stat.st_size == stat.st_size
    mtime_ok = after_stat.st_mtime_ns == stat.st_mtime_ns
    if not mtime_ok:
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        after_stat = path.stat()
        mtime_ok = abs(after_stat.st_mtime - stat.st_mtime) < 2.0
    offset_ok = parsed_after is not None and parsed_after[1] == audio_offset
    if not (audio_ok and table_ok and size_ok and mtime_ok and offset_ok):
        _put_back(path, before, stat.st_atime_ns, stat.st_mtime_ns)
        if not audio_ok:
            raise library.LibraryError(AUDIO_CHANGED, 409)
        raise library.LibraryError(DID_NOT_STICK, 409)


def _insert_table(
    blocks: Sequence[tuple[bool, int, bytes]], table: bytes
) -> bytes | None:
    """Return rewritten metadata with a SEEKTABLE taken from padding.

    Args:
        blocks: Current metadata blocks.
        table: SEEKTABLE body.

    Returns:
        Encoded metadata bytes, or None when padding is too small.
    """
    need = 4 + len(table)
    chosen = None
    for index, (_last, block_type, data) in enumerate(blocks):
        if block_type == PADDING and len(data) >= need:
            if chosen is None or len(data) > len(blocks[chosen][2]):
                chosen = index
    if chosen is None:
        return None
    new_blocks: list[tuple[int, bytes]] = []
    inserted = False
    for index, (_last, block_type, data) in enumerate(blocks):
        if index == chosen:
            new_blocks.append((SEEKTABLE, table))
            remain = len(data) - need
            new_blocks.append((PADDING, bytes(remain)))
            inserted = True
            continue
        new_blocks.append((block_type, data))
    if not inserted:
        return None
    encoded = bytearray()
    last_index = len(new_blocks) - 1
    for index, (block_type, data) in enumerate(new_blocks):
        header = (0x80 if index == last_index else 0) | block_type
        encoded.append(header)
        encoded.extend(len(data).to_bytes(3, "big"))
        encoded.extend(data)
    return bytes(encoded)


def _put_back(path: Path, before: bytes, atime_ns: int, mtime_ns: int) -> None:
    """Put the previous FLAC bytes back through a temp file.

    Args:
        path: File to restore.
        before: Bytes saved before the write.
        atime_ns: Access time to restore.
        mtime_ns: Modified time to restore.
    """
    fd, tmp_name = tempfile.mkstemp(prefix=".flac-seek-", suffix=".tmp", dir=str(path.parent))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(before)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
        os.utime(path, ns=(atime_ns, mtime_ns))
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _refuse_archive(drive: str) -> None:
    """Refuse a write onto an archive-role drive."""
    _refuse_archive_file(Path(drive))


def _refuse_archive_file(path: Path) -> None:
    """Refuse a write when this file sits on an archive-role drive.

    Args:
        path: File or drive the write would touch.

    Raises:
        library.LibraryError: The volume role is archive.
    """
    try:
        key = drive_roles.volume_key(os.fspath(path))
    except library.LibraryError:
        return
    if drive_roles.get_role(key) == "archive":
        raise library.LibraryError(ARCHIVE_MESSAGE, 400)


def _refuse_apps_open() -> None:
    """Refuse a stick write while Serato is open."""
    import snapshots

    if snapshots.serato_dj_running():
        raise library.LibraryError(drive_roles.SERATO_MESSAGE, 409)


def _space(value: object) -> str:
    """Return a space name from a JSON body."""
    if value is None or value == "":
        return library.LIBRARY_SPACE
    if not isinstance(value, str) or value not in library.ALLOWED_SPACES:
        raise library.LibraryError("That space is not available here.")
    return value


def _crate(value: object) -> int | None:
    """Return a crate id from a JSON body."""
    if value is None or value == "" or value == "all":
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise library.LibraryError("That request is not valid.", 400)
    return value


def _drive(value: object) -> str | None:
    """Return a stick path from a JSON body."""
    if value is None or value == "":
        return None
    if not isinstance(value, str) or "\x00" in value:
        raise library.LibraryError(NEEDS_DRIVE, 400)
    return value


def _filesystem_prefix(path: str) -> str:
    """Return the filesystem root a normalized path must stay under.

    Args:
        path: A normalized absolute path.

    Returns:
        ``/`` on Unix, or the drive prefix on Windows.
    """
    if os.name == "nt":
        return os.path.splitdrive(path)[0] + "\\"
    return os.path.abspath(os.sep)


def _anchored(path: str) -> str | None:
    """Normalize one path and keep it only under a filesystem root.

    Args:
        path: Caller path. A null byte is refused.

    Returns:
        The normalized path, or None when it cannot be used. ``realpath``
        collapses ``..`` before the prefix check.
    """
    if "\x00" in path or not path.strip():
        return None
    try:
        normalized = os.path.normpath(os.path.realpath(path))
    except (OSError, ValueError):
        return None
    prefix = _filesystem_prefix(normalized)
    # CodeQL accepts this check only as its own true branch, after normpath.
    if not prefix or not normalized.startswith(prefix):
        return None
    return normalized


def _library_root(path: Path) -> str | None:
    """Return the folder a library FLAC must stay inside.

    Args:
        path: Resolved library path.

    Returns:
        The real parent folder, or None when the path cannot be used.
    """
    anchored = _anchored(os.fspath(path))
    if anchored is None:
        return None
    parent = os.path.dirname(anchored)
    return _anchored(parent)


def _contained_file(path: Path, root: str | None) -> Path | None:
    """Return a real file path that stays inside ``root``.

    Args:
        path: File to open.
        root: Stick or library folder. When omitted, the file's own
            folder after ``realpath`` is the root.

    Returns:
        The resolved path, or None when it leaves the root.
    """
    text = os.fspath(path)
    if root is None:
        root = _library_root(path)
    else:
        root = _anchored(root)
    if root is None:
        return None
    full = _under(root, text)
    if full is None or full == root:
        return None
    prefix = root if root.endswith(os.sep) else root + os.sep
    # CodeQL accepts this check only as its own true branch, after realpath.
    if not full.startswith(prefix):
        return None
    return Path(full)


def _relative_name(path: Path, root: str | None) -> str:
    """Return a stick-relative name, or the file name for a library row."""
    if not root:
        return path.name
    contained = _under(root, os.fspath(path))
    if contained is None:
        return path.name
    try:
        return Path(contained).relative_to(root).as_posix()
    except ValueError:
        return path.name


def _file_hash(path: Path, root: str | None) -> str | None:
    """Return the SHA-256 of a contained FLAC, or None when it cannot be read."""
    safe = _contained_file(path, root)
    if safe is None:
        return None
    digest = hashlib.sha256()
    try:
        with safe.open("rb") as handle:
            while True:
                chunk = handle.read(1024 * 1024)
                if not chunk:
                    break
                digest.update(chunk)
    except OSError:
        return None
    return digest.hexdigest()


def _expected_files(expected: object) -> list[dict[str, object]]:
    """Return the previewed writable files the DJ confirmed.

    Args:
        expected: ``files`` from the apply body.

    Returns:
        Rows with ``id``, ``file``, ``rel``, and ``fingerprint``.

    Raises:
        library.LibraryError: The preview list is missing or not valid.
    """
    if not isinstance(expected, list) or not expected:
        raise library.LibraryError(NEEDS_PREVIEW, 400)
    rows: list[dict[str, object]] = []
    for item in expected:
        if not isinstance(item, dict):
            raise library.LibraryError(NEEDS_PREVIEW, 400)
        fingerprint = item.get("fingerprint")
        name = item.get("rel") if isinstance(item.get("rel"), str) else item.get("file")
        if not isinstance(fingerprint, str) or not fingerprint or not isinstance(name, str) or not name:
            raise library.LibraryError(NEEDS_PREVIEW, 400)
        rows.append({
            "id": item.get("id"),
            "file": item.get("file") if isinstance(item.get("file"), str) else name,
            "rel": name,
            "fingerprint": fingerprint,
        })
    return rows


def _paths_for_expected(
    database: Path,
    space: str,
    crate_id: int | None,
    drive: str | None,
    expected: Sequence[Mapping[str, object]],
) -> list[tuple[Path, str | None]]:
    """Resolve only the previewed files, and only when each hash still matches."""
    plan = preview(database, space, crate_id, drive)
    writable = plan.get("writable")
    if not isinstance(writable, list):
        raise library.LibraryError(PREVIEW_STALE, 409)
    current: dict[tuple[object, str], dict[str, object]] = {}
    for row in writable:
        if not isinstance(row, dict):
            continue
        rel = row.get("rel") if isinstance(row.get("rel"), str) else row.get("file")
        if not isinstance(rel, str):
            continue
        current[(row.get("id"), rel)] = row
    try:
        live = _paths_for_apply(database, space, crate_id, drive)
    except library.LibraryError as exc:
        raise library.LibraryError(PREVIEW_STALE, 409) from exc
    by_key: dict[tuple[object, str], tuple[Path, str | None]] = {}
    rows = _stick_rows(drive) if drive else _library_rows(database, space, crate_id)
    live_paths = {os.fspath(path): (path, root) for path, root in live}
    for row in rows:
        path = row.get("path")
        root = row.get("root")
        root_text = root if isinstance(root, str) else None
        if not isinstance(path, Path):
            continue
        key_path = live_paths.get(os.fspath(path))
        if key_path is None:
            contained = _contained_file(path, root_text)
            if contained is None:
                continue
            key_path = live_paths.get(os.fspath(contained))
        if key_path is None:
            continue
        rel = _relative_name(path, root_text)
        by_key[(row.get("id"), rel)] = key_path
    chosen: list[tuple[Path, str | None]] = []
    for item in expected:
        rel = item.get("rel")
        key = (item.get("id"), rel if isinstance(rel, str) else "")
        now = current.get(key)
        target = by_key.get(key)
        if now is None or target is None:
            raise library.LibraryError(PREVIEW_STALE, 409)
        if now.get("fingerprint") != item.get("fingerprint"):
            raise library.LibraryError(PREVIEW_STALE, 409)
        path, root = target
        if _file_hash(path, root) != item.get("fingerprint"):
            raise library.LibraryError(PREVIEW_STALE, 409)
        chosen.append(target)
    if not chosen:
        raise library.LibraryError(NOTHING_TO_WRITE, 400)
    return chosen


def _undo_path() -> Path:
    """Return the sidecar that remembers post-write FLAC hashes."""
    return Path(app_config.config_dir()) / UNDO_STORE


def _remember_undo(snapshot_id: str, files: Sequence[Mapping[str, object]]) -> None:
    """Store the hashes undo must still see before it puts bytes back."""
    path = _undo_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload: dict[str, object] = {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            payload = raw
    except (OSError, json.JSONDecodeError):
        payload = {}
    payload[snapshot_id] = {"files": list(files)}
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _undo_record(snapshot_id: str) -> dict[str, object]:
    """Return the saved post-write hashes for one snapshot."""
    path = _undo_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise library.LibraryError(UNDO_STALE, 409) from exc
    if not isinstance(raw, dict):
        raise library.LibraryError(UNDO_STALE, 409)
    record = raw.get(snapshot_id)
    if not isinstance(record, dict):
        raise library.LibraryError(UNDO_STALE, 409)
    return record


def _under(root: str, candidate: str) -> str | None:
    """Return ``candidate`` when it stays inside ``root``.

    Args:
        root: Normalized stick directory.
        candidate: A path found under that directory.

    Returns:
        The normalized candidate, or None when it leaves the stick.
        ``normpath`` collapses ``..`` before the prefix check. The
        separator stops a sibling whose name only starts with the root.
    """
    try:
        full = os.path.normpath(os.path.realpath(candidate))
    except (OSError, ValueError):
        return None
    # CodeQL accepts this check only as its own true branch, after realpath.
    if full == root or full.startswith(root + os.sep):
        return full
    return None


if __name__ == "__main__":
    raise SystemExit(main())
