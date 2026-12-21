#!/usr/bin/env python3
"""WAV or AIFF copies of lossless masters, written only on the stick (#521).

Masters stay where they are. A gig or backup stick receives 16-bit PCM
copies, with Serato cues, the beatgrid, and the track colour carried onto
the copy, plus one crate that lists those copies. An AIFF copy of a WAV
master also gets the library key as TKEY, because rekordbox reads that
tag from AIFF. The WAV master is not rewritten. A transcode cache sits
beside settings. Deleting it does not touch a master or the live library.
A shifted beatgrid, a cue list that does not match, or a read-back that
does not match puts the stick files back. Serato DJ and rekordbox must be
quit before a write. An archive drive is never a destination.

``python3 stick_masters.py STICK`` prints the preview. ``--apply`` writes
after the same checks. This module does not write ``master.sqlite``.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import shutil
import struct
import sys
import uuid
import wave
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import app_config
import drive_roles
import gig_check
import library
import miniaudio
import other_dj
import snapshot_frames
import snapshots
import tags
import volumes
from library import LibraryError

ACTIONS = frozenset({"preview", "apply", "undo", "clear-cache"})
DRIFT_SECONDS = 0.001
ROW_CAP = 200
CHUNK = 1024 * 1024
CACHE_NAME = "transcode-cache"
JOURNAL_NAME = "stick-masters"
MUSIC_DIR = "Music/lossless"
CRATE_FALLBACK = "Lossless masters"
CRATE_VERSION = "1.0/Serato ScratchLive Crate"
SNAPSHOT_REASON = "Before lossless copies on the stick."
_LOSSLESS_SUFFIX = frozenset({".flac", ".fla", ".wav", ".aiff", ".aif", ".alac"})
_M4A_SUFFIX = frozenset({".m4a", ".mp4"})
_FRAME_NAME = {
    "Markers2": "Serato Markers2",
    "BeatGrid": "Serato BeatGrid",
    "Autotags": "Serato Autotags",
}
_UNWRAP_NAMES = frozenset(_FRAME_NAME.values())

CHOOSE_STICK = "Choose a gig or backup stick."
BAD_FORMAT = "Choose WAV or AIFF for the stick copies."
REKORDBOX = "Quit rekordbox first. Nothing was changed."
DRIFT = "The beatgrid on the copy shifted. The stick was put back."
CUES = "The cue points on the copy do not match. The stick was put back."
COLOUR = "The colour on the copy does not match. The stick was put back."
KEY = "The key on the copy does not match. The stick was put back."
FINGERPRINT = "The stick plan changed. Review it again. Nothing was written."
SERATO_LINK = "That _Serato_ folder is a shortcut. Nothing was written."
STICK_SHORTCUT = "That stick path is a shortcut. Nothing was written."
UNDO_MISSING = "That stick copy cannot be undone."
UNDO_CHANGED = "The stick changed after the copy. Nothing was written."
VERIFY = "The copy did not match. The stick was put back."
SNAPSHOT_FAILED = "The safety snapshot could not be saved. Nothing was written."

RunningFn = Callable[[], bool]
TakeFn = Callable[[], str]


@dataclass(frozen=True, slots=True)
class Master:
    """One lossless file the stick copy is built from.

    Attributes:
        source: Master file. It is only read.
        name: Track title for the report.
        artist: Track artist for the report.
        color: Library colour as a 24-bit integer, or None.
        crate: Crate name to write on the stick.
        asset_id: Library row id, or None for a direct file.
        key: Library key text. Written onto an AIFF copy of a WAV master.
    """

    source: Path
    name: str
    artist: str
    color: int | None
    crate: str
    asset_id: int | None = None
    key: str = ""


@dataclass(frozen=True, slots=True)
class TagFacts:
    """Cues, beatgrid positions, and track colour read from one file."""

    cues: tuple[tuple[int, int], ...]
    positions: tuple[float, ...]
    color: str | None
    frames: int


def grids_drift(source: Sequence[float], dest: Sequence[float]) -> bool:
    """Return whether a stored beatgrid moved on the copy.

    An empty source grid has nothing to shift. A missing or shorter copy
    grid is drift. Positions within :data:`DRIFT_SECONDS` match.

    Args:
        source: Marker times in seconds from the master.
        dest: Marker times in seconds from the copy.

    Returns:
        True when the copy must not be published.
    """
    if not source:
        return False
    if len(source) != len(dest):
        return True
    return any(abs(left - right) > DRIFT_SECONDS for left, right in zip(source, dest))


def frames_drift(source_frames: int, dest_frames: int) -> bool:
    """Return whether the copy's PCM length left the master's timeline.

    Args:
        source_frames: Sample frames reported for the master.
        dest_frames: Sample frames written on the copy.

    Returns:
        True when the lengths differ by more than one frame. A master
        whose length is unknown (0) is not a drift.
    """
    if source_frames <= 0:
        return False
    return abs(source_frames - dest_frames) > 1


def is_lossless(path: Path) -> bool:
    """Return whether this file is a lossless master.

    FLAC, WAV, AIFF, and ALAC count. An ``.m4a`` counts only when its
    sample description is ``alac``. MP3 and AAC do not.

    Args:
        path: Audio file. A missing file is not lossless.

    Returns:
        True when a stick copy may be made from this file.
    """
    suffix = path.suffix.lower()
    if suffix in _LOSSLESS_SUFFIX:
        return True
    if suffix in _M4A_SUFFIX:
        return _alac_file(path)
    return False


def cache_dir() -> Path:
    """Return the transcode cache beside settings, not in the library."""
    return app_config.config_dir() / CACHE_NAME


def clear_cache() -> dict[str, object]:
    """Delete cached transcodes. Masters and the library are not opened.

    Returns:
        ``cleared`` true and ``written`` false. The cache directory is
        removed when it exists.
    """
    folder = cache_dir()
    if folder.is_dir() and not folder.is_symlink():
        shutil.rmtree(folder)
    return {"cleared": True, "written": False, "preview": False, "masters_unchanged": True}


def preview(
    stick: Path,
    masters: Sequence[Master],
    fmt: str,
) -> dict[str, object]:
    """Describe stick copies without creating a file.

    Args:
        stick: Stick root. The role is checked. Nothing is created.
        masters: Lossless files to consider. Lossy files are skipped.
        fmt: ``wav`` or ``aiff``.

    Returns:
        The plan, including ``fingerprint`` and ``preview`` true.

    Raises:
        LibraryError: When the stick or the format is refused. No file
            is created.
    """
    root = _require_stick(stick)
    chosen = _require_format(fmt)
    rows, skipped = _classify(root, masters, chosen)
    return _report(
        root,
        chosen,
        rows,
        skipped,
        preview=True,
        written=False,
        snapshot_id="",
        library_snapshot_id="",
    )


def apply_copies(
    stick: Path,
    masters: Sequence[Master],
    fmt: str,
    *,
    confirm: bool,
    fingerprint: str,
    serato_running: RunningFn | None = None,
    rekordbox_open: RunningFn | None = None,
    take: TakeFn | None = None,
) -> dict[str, object]:
    """Write stick copies, or describe them when confirm is not true.

    The master files are hashed before and after. A mismatch rolls the
    stick back and raises. Confirm false returns the preview and does
    not create a file.

    Args:
        stick: Stick root.
        masters: Lossless files. Other files are listed and skipped.
        fmt: ``wav`` or ``aiff``.
        confirm: True publishes after the checks.
        fingerprint: Value from the preview. A different plan is refused
            before any stick byte is written.
        serato_running: None asks the operating system.
        rekordbox_open: None asks the operating system.
        take: None takes a library snapshot when ``master.sqlite`` exists.

    Returns:
        The report. ``written`` is true only when every published file
        verified. ``snapshot_id`` undoes that stick write.

    Raises:
        LibraryError: When the stick, the apps, the plan, or the verify
            step refuses the write. A failed verify leaves the previous
            stick bytes.
    """
    root = _require_stick(stick)
    chosen = _require_format(fmt)
    before = _master_hashes(masters)
    rows, skipped = _classify(root, masters, chosen)
    plan_id = _fingerprint(root, chosen, rows)
    if not confirm:
        report = _report(root, chosen, rows, skipped, preview=True, written=False, snapshot_id="", library_snapshot_id="")
        _assert_masters(masters, before)
        return report
    if fingerprint != plan_id:
        _assert_masters(masters, before)
        raise LibraryError(FINGERPRINT, 409)
    _require_apps(serato_running, rekordbox_open)
    if not rows:
        report = _report(root, chosen, rows, skipped, preview=False, written=False, snapshot_id="", library_snapshot_id="")
        _assert_masters(masters, before)
        return report
    import stick_rekordbox

    stick_rekordbox.snapshot_before_write(root)
    library_snapshot = _take(take)
    journal = _Journal(root)
    try:
        _stage_and_publish(journal, root, rows, chosen)
    except LibraryError:
        journal.rollback()
        _assert_masters(masters, before)
        raise
    except Exception as exc:
        journal.rollback()
        _assert_masters(masters, before)
        raise LibraryError(VERIFY, 409) from exc
    _assert_masters(masters, before)
    journal.save()
    return _report(
        root,
        chosen,
        rows,
        skipped,
        preview=False,
        written=True,
        snapshot_id=journal.snapshot_id,
        library_snapshot_id=library_snapshot,
    )


def undo(
    stick: Path,
    snapshot_id: str,
    *,
    confirm: bool,
    serato_running: RunningFn | None = None,
    rekordbox_open: RunningFn | None = None,
) -> dict[str, object]:
    """Put one stick write back.

    Args:
        stick: Stick root. The role is checked again.
        snapshot_id: Id returned by :func:`apply_copies`.
        confirm: True restores. False describes the journal.
        serato_running: None asks the operating system.
        rekordbox_open: None asks the operating system.

    Returns:
        ``written`` true when the previous stick bytes are back.

    Raises:
        LibraryError: When the journal is missing, the stick changed, or
            an app is open. Confirm false does not write.
    """
    root = _require_stick(stick)
    journal = _Journal.load(snapshot_id)
    if journal is None or journal.root != root.resolve():
        raise LibraryError(UNDO_MISSING, 404)
    if not confirm:
        return {
            "preview": True,
            "written": False,
            "snapshot_id": snapshot_id,
            "stick": str(root),
            "masters_unchanged": True,
        }
    _require_apps(serato_running, rekordbox_open)
    if not journal.matches_published():
        raise LibraryError(UNDO_CHANGED, 409)
    journal.rollback()
    journal.mark_undone()
    return {
        "preview": False,
        "written": True,
        "snapshot_id": snapshot_id,
        "stick": str(root),
        "masters_unchanged": True,
    }


def library_masters(space: str, crate_id: int | None) -> list[Master]:
    """Read lossless rows from the library. The database is not written.

    Args:
        space: Space name.
        crate_id: Crate id, or None for the whole space.

    Returns:
        Masters that are lossless files on a connected drive. Lossy,
        missing, and offline rows are not included.

    Raises:
        LibraryError: When the library or the crate cannot be read.
    """
    if space not in library.ALLOWED_SPACES:
        raise LibraryError("That space is not available here.")
    database = Path(library.MASTER)
    if not database.is_file():
        raise LibraryError("No Serato library was found on this computer.", 404)
    conn = gig_check.open_read_only(database)
    try:
        crate_name = CRATE_FALLBACK
        members: set[int] | None = None
        if crate_id is not None:
            library.container_in_space(conn, crate_id, space)
            named = conn.execute("SELECT name FROM container WHERE id = ?", (crate_id,)).fetchone()
            if named is not None and isinstance(named["name"], str) and named["name"].strip():
                crate_name = named["name"].strip()
            import bitrate_check

            members = bitrate_check._crate_assets(conn, library.descendant_ids(conn, crate_id))
        rows = conn.execute(
            """
            SELECT a.id, a.name, a.artist, a.color, a.key, a.portable_id, a.file_name
            FROM asset a
            JOIN space_asset sa ON sa.asset_id = a.id
            JOIN space s ON s.id = sa.space_id
            WHERE s.name = ?
            ORDER BY a.name COLLATE NOCASE, a.id
            """,
            (space,),
        ).fetchall()
    finally:
        conn.close()
    found: list[Master] = []
    for row in rows:
        asset_id = int(row["id"])
        if members is not None and asset_id not in members:
            continue
        stored = row["portable_id"] if isinstance(row["portable_id"], str) else ""
        if not stored or volumes.absent_volume(stored) is not None:
            continue
        resolved = library.resolved_path(stored) or stored
        path = Path(resolved)
        try:
            if not path.is_file() or path.is_symlink():
                continue
        except OSError:
            continue
        if not is_lossless(path):
            continue
        color = row["color"] if isinstance(row["color"], int) and row["color"] not in (0, 0xFFFFFF) else None
        name = row["name"] if isinstance(row["name"], str) and row["name"] else path.stem
        artist = row["artist"] if isinstance(row["artist"], str) else ""
        key = row["key"].strip() if isinstance(row["key"], str) else ""
        found.append(Master(path, name, artist, color, crate_name, asset_id, key))
    return found


def action(payload: Mapping[str, object]) -> dict[str, object]:
    """Run preview, apply, undo, or clear-cache from a POST body.

    Args:
        payload: ``action``, ``stick``, ``format``, ``confirm``,
            ``fingerprint``, ``snapshot_id``, ``space``, and ``crate``.

    Returns:
        The report for that action.

    Raises:
        LibraryError: When the action or the stick is refused.
    """
    name = str(payload.get("action") or "")
    if name not in ACTIONS:
        raise LibraryError("That action is not available.", 400)
    if name == "clear-cache":
        if payload.get("confirm") is not True:
            return {"preview": True, "written": False, "cleared": False, "masters_unchanged": True}
        return clear_cache()
    stick = Path(str(payload.get("stick") or ""))
    if name == "undo":
        return undo(
            stick,
            str(payload.get("snapshot_id") or ""),
            confirm=payload.get("confirm") is True,
        )
    fmt = str(payload.get("format") or "wav")
    space = str(payload.get("space") or library.LIBRARY_SPACE)
    raw_crate = payload.get("crate")
    crate_id: int | None
    if raw_crate is None or raw_crate == "" or raw_crate == "all":
        crate_id = None
    elif isinstance(raw_crate, int) and not isinstance(raw_crate, bool):
        crate_id = raw_crate
    elif isinstance(raw_crate, str) and raw_crate.isdigit():
        crate_id = int(raw_crate)
    else:
        raise LibraryError("That request is not valid.", 400)
    masters = library_masters(space, crate_id)
    if name == "preview" or payload.get("confirm") is not True:
        return preview(stick, masters, fmt)
    return apply_copies(
        stick,
        masters,
        fmt,
        confirm=True,
        fingerprint=str(payload.get("fingerprint") or ""),
    )


def _require_stick(stick: Path) -> Path:
    """Return the stick root after the role and shortcut checks.

    Args:
        stick: Path the caller named.

    Returns:
        The resolved directory.

    Raises:
        LibraryError: When the path is empty, not a drive, not connected,
            a shortcut, an archive, or not a gig or backup. Nothing is
            created.
    """
    text = str(stick).strip()
    if not text or text == "." or "\x00" in text:
        raise LibraryError(CHOOSE_STICK, 400)
    # abspath first, then a prefix check, before any directory read.
    # CodeQL only treats the path as safe in that order.
    absolute = os.path.abspath(text)
    key = drive_roles.volume_key(absolute)
    root = os.path.abspath(key)
    if not absolute.startswith(root):
        raise LibraryError(drive_roles.NOT_A_DRIVE, 400)
    if absolute != root and not absolute.startswith(root + os.sep):
        raise LibraryError(drive_roles.NOT_A_DRIVE, 400)
    candidate = Path(absolute)
    try:
        if candidate.is_symlink():
            raise LibraryError(STICK_SHORTCUT, 400)
        if not candidate.is_dir():
            raise LibraryError(drive_roles.NOT_CONNECTED, 400)
    except OSError as exc:
        raise LibraryError(drive_roles.NOT_CONNECTED, 400) from exc
    drive_roles.assert_writable(drive_roles.get_role(key))
    serato = candidate / "_Serato_"
    try:
        if serato.is_symlink():
            raise LibraryError(SERATO_LINK, 400)
    except OSError as exc:
        raise LibraryError(SERATO_LINK, 400) from exc
    return candidate


def _require_format(fmt: str) -> str:
    """Return ``wav`` or ``aiff``.

    Args:
        fmt: Caller spelling.

    Returns:
        The literal ``wav`` or ``aiff``. The caller's string is not used
        as a path suffix.

    Raises:
        LibraryError: When the format is something else.
    """
    chosen = fmt.strip().lower()
    if chosen == "wav":
        return "wav"
    if chosen == "aiff":
        return "aiff"
    raise LibraryError(BAD_FORMAT, 400)


def _require_apps(serato_running: RunningFn | None, rekordbox_open: RunningFn | None) -> None:
    """Refuse a write while Serato DJ or rekordbox is open.

    Args:
        serato_running: None uses :func:`snapshots.serato_dj_running`.
        rekordbox_open: None uses :func:`other_dj.apps_open`.

    Raises:
        LibraryError: Status 409. Nothing has been written yet.
    """
    running = snapshots.serato_dj_running if serato_running is None else serato_running
    if running():
        raise LibraryError(drive_roles.SERATO_MESSAGE, 409)
    if rekordbox_open is None:
        open_apps = other_dj.apps_open(["rekordbox"])
        rekordbox = bool(open_apps)
    else:
        rekordbox = rekordbox_open()
    if rekordbox:
        raise LibraryError(REKORDBOX, 409)


def _take(take: TakeFn | None) -> str:
    """Take the library snapshot, or call the injected function.

    Args:
        take: None uses :func:`_default_take`.

    Returns:
        The snapshot id, or an empty string when there is no library file.

    Raises:
        LibraryError: When the snapshot cannot be saved. The stick is
            still unchanged.
    """
    try:
        return _default_take() if take is None else take()
    except (snapshots.SnapshotError, LibraryError, OSError) as exc:
        message = exc.message if isinstance(exc, LibraryError) else SNAPSHOT_FAILED
        status = exc.status if isinstance(exc, LibraryError) else 409
        raise LibraryError(message, status) from exc


def _default_take() -> str:
    """Snapshot the open library when the database file exists.

    Returns:
        The snapshot id, or ``""`` when ``master.sqlite`` is missing.
        The live database is not opened for writing.
    """
    master = Path(library.MASTER)
    if not master.is_file():
        return ""
    info = snapshots.current_store().take("before-write", SNAPSHOT_REASON)
    return str(info["id"])


def _classify(
    root: Path,
    masters: Sequence[Master],
    fmt: str,
) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    """Split masters into copies and skips. Does not create files."""
    rows: list[dict[str, object]] = []
    skipped: list[dict[str, object]] = []
    used: set[str] = set()
    for master in masters:
        source = master.source
        reason = _skip_reason(source)
        if reason is None and not _same_container(source, fmt):
            reason = _transcode_reason(source)
        if reason is not None:
            skipped.append(_skip_row(master, reason))
            continue
        rel = _rel_for(master, fmt, used)
        dest = _contained(root, rel)
        try:
            if dest.resolve() == source.resolve():
                skipped.append(_skip_row(master, "same_file"))
                continue
        except OSError:
            skipped.append(_skip_row(master, "missing"))
            continue
        facts = _read_facts(source)
        rows.append({
            "id": master.asset_id,
            "name": master.name,
            "artist": master.artist,
            "file": source.name,
            "rel": rel.as_posix(),
            "_source": source,
            "color": master.color,
            "key": master.key,
            "cues": len(facts.cues),
            "grid": len(facts.positions),
            "cached": _cache_hit(source, fmt) is not None,
            "crate": _crate_filename(master.crate),
            "source_hash": _hash_file(source),
        })
    return rows, skipped


def _transcode_reason(source: Path) -> str | None:
    """Return ``unsupported`` when this file cannot become a 16-bit copy.

    WAV at 16 or 24 bits and AIFF at 16 bits are read from their sample
    chunks. Anything else has to open in miniaudio. A same-container copy
    does not call this: those bytes are copied as they are.

    Args:
        source: A lossless file that is not a shortcut.

    Returns:
        ``unsupported``, or None when a transcode can be written.
    """
    try:
        magic, offset = _container_magic(source)
        if magic.startswith(b"RIFF"):
            return None if _wav_bits(source, offset) in {16, 24} else "unsupported"
        if magic.startswith(b"FORM"):
            return None if _aiff_bits(source) == 16 else "unsupported"
        miniaudio.get_file_info(str(source))
    except (OSError, ValueError, miniaudio.DecodeError):
        return "unsupported"
    return None


def _container_magic(source: Path) -> tuple[bytes, int]:
    """Return the audio magic and the byte offset after a leading ID3 tag."""
    with source.open("rb") as handle:
        magic = handle.read(12)
    if not magic.startswith(b"ID3"):
        return magic, 0
    with source.open("rb") as handle:
        header = handle.read(10)
        offset = 10 + (tags._synchsafe(header[6:10]) if len(header) == 10 else 0)
        handle.seek(offset)
        return handle.read(12), offset


def _wav_bits(path: Path, offset: int) -> int:
    """Return the WAV sample width, or 0 when the fmt chunk is missing."""
    with path.open("rb") as handle:
        handle.seek(offset)
        if handle.read(4) != b"RIFF":
            return 0
        handle.read(4)
        if handle.read(4) != b"WAVE":
            return 0
        while True:
            header = handle.read(8)
            if len(header) < 8:
                return 0
            kind = header[:4]
            size = int.from_bytes(header[4:8], "little")
            if kind == b"fmt " and size >= 16:
                body = handle.read(16)
                return int.from_bytes(body[14:16], "little")
            handle.seek(size + (size % 2), os.SEEK_CUR)


def _aiff_bits(path: Path) -> int:
    """Return the AIFF sample width, or 0 when COMM is missing."""
    data = path.read_bytes()
    if not data.startswith(b"FORM"):
        return 0
    pos = 12
    while pos + 8 <= len(data):
        kind = data[pos:pos + 4]
        size = int.from_bytes(data[pos + 4:pos + 8], "big")
        if kind == b"COMM" and size >= 8 and pos + 16 <= len(data):
            return int.from_bytes(data[pos + 14:pos + 16], "big")
        pos += 8 + size + (size % 2)
    return 0


def _skip_reason(source: Path) -> str | None:
    """Return a skip code, or None when the file can be copied."""
    try:
        if source.is_symlink():
            return "shortcut"
        if not source.is_file():
            return "missing"
    except OSError:
        return "missing"
    import cloud_files

    if cloud_files.is_placeholder(source):
        return "cloud"
    if not is_lossless(source):
        return "not_lossless"
    return None


def _skip_row(master: Master, reason: str) -> dict[str, object]:
    return {
        "id": master.asset_id,
        "name": master.name,
        "file": master.source.name,
        "reason": reason,
    }


def _rel_for(master: Master, fmt: str, used: set[str]) -> Path:
    """Return a relative path under ``Music/lossless`` that stays on the stick."""
    stem = _safe_stem(master.source.stem)
    if master.asset_id is not None:
        base = f"{stem}-{master.asset_id}"
    else:
        base = stem
    name = f"{base}.{fmt}"
    rel = Path(MUSIC_DIR) / name
    key = rel.as_posix().casefold()
    if key in used:
        rel = Path(MUSIC_DIR) / f"{base}-{len(used)}.{fmt}"
    used.add(rel.as_posix().casefold())
    return rel


def _safe_stem(stem: str) -> str:
    cleaned = "".join(ch if ch not in '\\/:*?"<>|' and ord(ch) >= 32 else "_" for ch in stem)
    cleaned = cleaned.strip().rstrip(".")
    return cleaned or "track"


def _crate_filename(name: str) -> str:
    cleaned = "".join(ch if ch not in '\\/:*?"<>|' and ord(ch) >= 32 else "_" for ch in name)
    cleaned = cleaned.strip().rstrip(".")
    if not cleaned:
        cleaned = CRATE_FALLBACK
    return f"{cleaned}.crate"


def _contained(root: Path, rel: Path) -> Path:
    """Join a relative path that stays on the stick after normalization.

    Args:
        root: Stick root already checked by :func:`_require_stick`.
        rel: Parts under that root. ``..`` is refused.

    Returns:
        The absolute file path.

    Raises:
        LibraryError: When the joined path would leave the stick.
    """
    if rel.is_absolute() or any(part in {"", ".", ".."} for part in rel.parts):
        raise LibraryError(VERIFY, 400)
    base = os.path.abspath(str(root))
    joined = os.path.abspath(os.path.join(base, *rel.parts))
    if not joined.startswith(base):
        raise LibraryError(VERIFY, 400)
    if not joined.startswith(base + os.sep):
        raise LibraryError(VERIFY, 400)
    return Path(joined)


def _fingerprint(root: Path, fmt: str, rows: Sequence[Mapping[str, object]]) -> str:
    lines = [f"{root}|{fmt}"]
    for row in rows:
        lines.append(f"{row.get('source_hash')}|{row.get('rel')}|{row.get('crate')}")
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def _report(
    root: Path,
    fmt: str,
    rows: Sequence[Mapping[str, object]],
    skipped: Sequence[Mapping[str, object]],
    *,
    preview: bool,
    written: bool,
    snapshot_id: str,
    library_snapshot_id: str,
) -> dict[str, object]:
    visible = [dict(row) for row in rows[:ROW_CAP]]
    for row in visible:
        row.pop("source_hash", None)
        row.pop("_source", None)
    return {
        "stick": str(root),
        "format": fmt,
        "preview": preview,
        "written": written,
        "masters_unchanged": True,
        "fingerprint": _fingerprint(root, fmt, rows),
        "count": len(rows),
        "tracks": visible,
        "skipped": [dict(row) for row in skipped[:ROW_CAP]],
        "skip_count": len(skipped),
        "snapshot_id": snapshot_id,
        "library_snapshot_id": library_snapshot_id,
        "crate": rows[0]["crate"] if rows else "",
    }


def _master_hashes(masters: Sequence[Master]) -> dict[str, tuple[int, int, str]]:
    found: dict[str, tuple[int, int, str]] = {}
    for master in masters:
        path = master.source
        try:
            if not path.is_file() or path.is_symlink():
                continue
            stat = path.stat()
            digest = _hash_file(path)
        except OSError:
            continue
        if digest is None:
            continue
        found[str(path)] = (stat.st_size, stat.st_mtime_ns, digest)
    return found


def _assert_masters(masters: Sequence[Master], before: Mapping[str, tuple[int, int, str]]) -> None:
    """Raise when a master file changed size, time, or hash."""
    after = _master_hashes(masters)
    if after != before:
        raise LibraryError(VERIFY, 409)


def _stage_and_publish(journal: _Journal, root: Path, rows: Sequence[Mapping[str, object]], fmt: str) -> None:
    """Stage every copy, check it, then publish. A failure rolls back."""
    staged: list[tuple[dict[str, object], Path, str]] = []
    crate_name = str(rows[0]["crate"])
    crate_rel = Path("_Serato_") / "Subcrates" / crate_name
    paths = [str(row["rel"]) for row in rows]
    for row in rows:
        rel = Path(str(row["rel"]))
        dest = _contained(root, rel)
        source_hash = str(row["source_hash"])
        source = _source_for_hash(source_hash, row)
        partial = dest.with_name(dest.name + ".partial")
        journal.remember(dest)
        journal.note_dirs(partial.parent, root)
        color = row.get("color") if isinstance(row.get("color"), int) else None
        key = row.get("key") if isinstance(row.get("key"), str) else ""
        _write_partial(source, partial, fmt, color, key)
        problem = _verify_partial(source, partial, fmt, color, key)
        if problem is not None:
            partial.unlink(missing_ok=True)
            raise LibraryError(problem, 409)
        digest = _hash_file(partial)
        if digest is None:
            partial.unlink(missing_ok=True)
            raise LibraryError(VERIFY, 409)
        staged.append((dict(row), partial, digest))
    crate_dest = _contained(root, crate_rel)
    journal.remember(crate_dest)
    crate_partial = crate_dest.with_name(crate_dest.name + ".partial")
    journal.note_dirs(crate_partial.parent, root)
    crate_partial.parent.mkdir(parents=True, exist_ok=True)
    crate_partial.write_bytes(_crate_bytes(paths))
    try:
        for row, partial, digest in staged:
            dest = _contained(root, Path(str(row["rel"])))
            os.replace(partial, dest)
            _fsync(dest)
            # Record the file before the read-back. rollback only restores
            # paths in published, so a mismatch after replace still puts
            # the previous stick bytes back.
            journal.published.append({"rel": str(row["rel"]), "hash": digest})
            if _hash_file(dest) != digest:
                raise LibraryError(VERIFY, 409)
            _remember_cache(_source_for_hash(str(row["source_hash"]), row), fmt, dest)
        crate_digest = _hash_file(crate_partial)
        if crate_digest is None:
            raise LibraryError(VERIFY, 409)
        os.replace(crate_partial, crate_dest)
        _fsync(crate_dest)
        journal.published.append({"rel": crate_rel.as_posix(), "hash": crate_digest})
        if _hash_file(crate_dest) != crate_digest:
            raise LibraryError(VERIFY, 409)
    finally:
        crate_partial.unlink(missing_ok=True)


def _source_for_hash(source_hash: str, row: Mapping[str, object]) -> Path:
    """The writer stores the source path on the row during classify.

    ``source_hash`` selects the cache. The path is attached as ``_source``
    by :func:`_stage_and_publish` via the row's private key set in
    :func:`_classify` — the public row does not include a path, so the
    path is recovered from the hash map filled just before publish.
    """
    del source_hash
    path = row.get("_source")
    if isinstance(path, Path):
        return path
    raise LibraryError(VERIFY, 409)


def _write_partial(
    source: Path,
    partial: Path,
    fmt: str,
    color: int | None,
    key: str = "",
) -> None:
    """Write one copy beside its final name. The master is only read."""
    partial.parent.mkdir(parents=True, exist_ok=True)
    same = _same_container(source, fmt)
    cached = _cache_hit(source, fmt)
    if cached is not None and _cache_color_ok(cached, color):
        shutil.copyfile(cached, partial)
        _write_wav_aiff_key(source, partial, fmt, key)
        return
    if same and _color_already(source, color):
        shutil.copyfile(source, partial)
        _write_wav_aiff_key(source, partial, fmt, key)
        return
    if not same:
        _write_pcm(source, partial, fmt)
    else:
        shutil.copyfile(source, partial)
    payloads = _logical_payloads(source)
    markers = payloads.get("Markers2", b"")
    payloads["Markers2"] = _with_color(markers, color)
    wanted = {kind: _geob(_FRAME_NAME[kind], blob) for kind, blob in payloads.items() if blob and kind in _FRAME_NAME}
    if wanted:
        snapshot_frames.restore_stored_frames(partial, wanted)
    _write_wav_aiff_key(source, partial, fmt, key)


def _wav_master(path: Path) -> bool:
    """Return whether this master is a WAV file. The file is not opened."""
    return path.suffix.lower() in {".wav", ".wave"}


def _aiff_key(path: Path) -> str:
    """Return the TKEY text on an AIFF copy, or empty when it has none."""
    try:
        from mutagen.aiff import AIFF

        audio = AIFF(str(path))
    except Exception:
        return ""
    if audio.tags is None:
        return ""
    frame = audio.tags.get("TKEY")
    if frame is None:
        return ""
    text = getattr(frame, "text", None)
    if isinstance(text, list) and text:
        return str(text[0]).strip()
    return str(frame).strip()


def _write_wav_aiff_key(source: Path, dest: Path, fmt: str, key: str) -> None:
    """Write the library key onto an AIFF copy of a WAV master.

    The WAV master is only read. A blank key writes nothing. Other
    formats are left as they are.
    """
    wanted = key.strip()
    if fmt != "aiff" or not wanted or not _wav_master(source):
        return
    from mutagen.aiff import AIFF
    from mutagen.id3 import TKEY, Encoding

    audio = AIFF(str(dest))
    if audio.tags is None:
        audio.add_tags()
    audio.tags.delall("TKEY")
    audio.tags.add(TKEY(encoding=Encoding.UTF16, text=wanted))
    audio.save()


def _verify_partial(
    source: Path,
    partial: Path,
    fmt: str,
    color: int | None,
    key: str = "",
) -> str | None:
    """Return an error sentence when the partial must not be published."""
    source_facts = _read_facts(source)
    dest_facts = _read_facts(partial)
    if grids_drift(source_facts.positions, dest_facts.positions):
        return DRIFT
    if not _same_container(source, fmt) and frames_drift(source_facts.frames, dest_facts.frames):
        return DRIFT
    if source_facts.cues != dest_facts.cues:
        return CUES
    expected = source_facts.color or _hex_color(color)
    if expected is not None and dest_facts.color != expected:
        return COLOUR
    wanted = key.strip()
    if fmt == "aiff" and wanted and _wav_master(source) and _aiff_key(partial) != wanted:
        return KEY
    read_back = _hash_file(partial)
    if read_back is None:
        return VERIFY
    return None


def _same_container(source: Path, fmt: str) -> bool:
    suffix = source.suffix.lower()
    if fmt == "wav":
        return suffix == ".wav"
    return suffix in {".aiff", ".aif"}


def _color_already(source: Path, color: int | None) -> bool:
    if color is None:
        return True
    return _read_facts(source).color == _hex_color(color)


def _cache_color_ok(cached: Path, color: int | None) -> bool:
    if color is None:
        return True
    return _read_facts(cached).color == _hex_color(color)


def _write_pcm(source: Path, dest: Path, fmt: str) -> None:
    """Decode the master and write 16-bit PCM at the master's rate."""
    try:
        channels, rate, pcm = _decode_pcm(source)
    except (OSError, ValueError, miniaudio.DecodeError) as exc:
        raise LibraryError(VERIFY, 409) from exc
    if channels <= 0 or rate <= 0 or not pcm:
        raise LibraryError(VERIFY, 409)
    if fmt == "wav":
        with wave.open(str(dest), "wb") as handle:
            handle.setnchannels(channels)
            handle.setsampwidth(2)
            handle.setframerate(rate)
            handle.writeframes(pcm)
        return
    dest.write_bytes(_aiff_bytes(channels, rate, pcm))


def _decode_pcm(source: Path) -> tuple[int, int, bytes]:
    """Return channels, sample rate, and little-endian 16-bit PCM.

    WAV and AIFF are read from their sample chunks so a leading Serato
    tag does not hide the audio. FLAC goes through miniaudio at the
    file's own rate and channel count, without a resample.
    """
    magic, offset = _container_magic(source)
    if magic.startswith(b"RIFF"):
        return _wav_pcm(source, offset)
    if magic.startswith(b"FORM"):
        return _aiff_pcm(source)
    info = miniaudio.get_file_info(str(source))
    channels = int(info.nchannels)
    rate = int(info.sample_rate)
    decoded = miniaudio.decode_file(
        str(source),
        output_format=miniaudio.SampleFormat.SIGNED16,
        nchannels=channels,
        sample_rate=rate,
    )
    return channels, rate, decoded.samples.tobytes()


def _wav_pcm(path: Path, offset: int) -> tuple[int, int, bytes]:
    """Read 16-bit PCM from a WAV file. 24-bit samples keep the top 16 bits."""
    with path.open("rb") as handle:
        handle.seek(offset)
        if handle.read(4) != b"RIFF":
            raise ValueError("not wav")
        handle.read(4)
        if handle.read(4) != b"WAVE":
            raise ValueError("not wav")
        channels = 0
        rate = 0
        bits = 0
        data = b""
        while True:
            header = handle.read(8)
            if len(header) < 8:
                break
            kind = header[:4]
            size = int.from_bytes(header[4:8], "little")
            body = handle.read(size)
            if size % 2:
                handle.read(1)
            if kind == b"fmt " and len(body) >= 16:
                channels = int.from_bytes(body[2:4], "little")
                rate = int.from_bytes(body[4:8], "little")
                bits = int.from_bytes(body[14:16], "little")
            elif kind == b"data":
                data = body
                break
    if channels <= 0 or rate <= 0 or not data:
        raise ValueError("wav has no pcm")
    if bits == 16:
        return channels, rate, data
    if bits == 24:
        samples = bytearray()
        for index in range(0, len(data) - 2, 3):
            samples.extend(data[index + 1:index + 3])
        return channels, rate, bytes(samples)
    raise ValueError("wav bit depth")


def _aiff_pcm(path: Path) -> tuple[int, int, bytes]:
    """Read AIFF COMM and SSND into little-endian 16-bit PCM."""
    data = path.read_bytes()
    if not data.startswith(b"FORM"):
        raise ValueError("not aiff")
    channels = 0
    frames = 0
    bits = 0
    rate = 0
    pcm = b""
    pos = 12
    while pos + 8 <= len(data):
        kind = data[pos:pos + 4]
        size = int.from_bytes(data[pos + 4:pos + 8], "big")
        body = data[pos + 8:pos + 8 + size]
        pos += 8 + size + (size % 2)
        if kind == b"COMM" and len(body) >= 18:
            channels = int.from_bytes(body[0:2], "big")
            frames = int.from_bytes(body[2:6], "big")
            bits = int.from_bytes(body[6:8], "big")
            rate = _ieee80_int(body[8:18])
        elif kind == b"SSND" and len(body) >= 8:
            pcm = body[8:]
    if channels <= 0 or rate <= 0 or not pcm:
        raise ValueError("aiff has no pcm")
    count = frames * channels
    if bits == 16:
        samples = struct.unpack(">" + "h" * min(count, len(pcm) // 2), pcm[: count * 2])
        return channels, rate, struct.pack("<" + "h" * len(samples), *samples)
    raise ValueError("aiff bit depth")


def _ieee80_int(raw: bytes) -> int:
    """Read a positive integer sample rate from an 80-bit IEEE float."""
    if len(raw) < 10:
        return 0
    exponent = int.from_bytes(raw[:2], "big") - 16383
    mantissa = int.from_bytes(raw[2:10], "big")
    if exponent < 0 or mantissa <= 0:
        return 0
    shift = exponent - 63
    if shift >= 0:
        return mantissa << shift
    return mantissa >> -shift


def _aiff_bytes(channels: int, rate: int, pcm_le: bytes) -> bytes:
    """Build a PCM AIFF file. Samples are converted to big-endian."""
    count = len(pcm_le) // 2
    if count * 2 != len(pcm_le):
        pcm_le = pcm_le[: count * 2]
    samples = struct.unpack("<" + "h" * count, pcm_le) if count else ()
    be = struct.pack(">" + "h" * count, *samples) if count else b""
    frames = count // channels if channels else 0
    comm = struct.pack(">hIh", channels, frames, 16) + _ieee80(rate)
    ssnd = struct.pack(">II", 0, 0) + be
    payload = b"AIFF" + _aiff_chunk(b"COMM", comm) + _aiff_chunk(b"SSND", ssnd)
    return b"FORM" + len(payload).to_bytes(4, "big") + payload


def _aiff_chunk(kind: bytes, data: bytes) -> bytes:
    body = data + (b"\x00" if len(data) % 2 else b"")
    return kind + len(data).to_bytes(4, "big") + body


def _ieee80(rate: int) -> bytes:
    """Encode an integer sample rate as an 80-bit IEEE extended float."""
    if rate <= 0:
        return b"\x00" * 10
    exponent = rate.bit_length() - 1
    shift = exponent - 63
    mantissa = rate >> shift if shift >= 0 else rate << -shift
    return struct.pack(">H", exponent + 16383) + struct.pack(">Q", mantissa)


def _logical_payloads(path: Path) -> dict[str, bytes]:
    """Return Markers2, BeatGrid, and Autotags payloads from any container."""
    stored = snapshot_frames.read_stored_frames(path)
    found: dict[str, bytes] = {}
    for kind, raw in stored.items():
        payload = _logical(raw)
        if payload:
            found[kind] = payload
    return found


def _logical(raw: bytes) -> bytes:
    if raw.startswith(b"GEOB") and len(raw) > 10:
        _name, payload = tags._geob_body(raw[10:])
        return payload
    unwrapped = tags._unwrap_serato_envelope(raw, _UNWRAP_NAMES)
    if unwrapped is not None:
        return unwrapped[1]
    if len(raw) >= 8 and raw[:8] == b"\x00" * 8:
        unwrapped = tags._unwrap_serato_envelope(raw[8:], _UNWRAP_NAMES)
        if unwrapped is not None:
            return unwrapped[1]
    return b""


def _with_color(payload: bytes, color: int | None) -> bytes:
    """Return a Markers2 payload that includes the library colour.

    A colour already stored in the payload is left as it is. Cues already
    in the payload stay at the same times.
    """
    if color is None:
        return payload
    facts_color = _color_in_markers(payload)
    if facts_color is not None:
        return payload
    rgb = bytes([(color >> 16) & 0xFF, (color >> 8) & 0xFF, color & 0xFF])
    entry = b"COLOR\x00" + (4).to_bytes(4, "big") + bytes([0]) + rgb
    decoded = b""
    if payload.startswith(b"\x01\x01"):
        decoded = tags._decode_serato_base64(payload[2:]) or b""
        if decoded.startswith(b"\x01\x01"):
            decoded = decoded[2:]
    body = b"\x01\x01" + entry + decoded
    if not body.endswith(b"\x00"):
        body += b"\x00"
    text = base64.b64encode(body).decode("ascii").rstrip("=")
    lined = "\n".join(text[index:index + 72] for index in range(0, len(text), 72)).encode("ascii")
    out = b"\x01\x01" + lined
    if len(out) < 470:
        out += b"\x00" * (470 - len(out))
    return out


def _color_in_markers(payload: bytes) -> str | None:
    return _walk_markers(payload)[1]


def _read_facts(path: Path) -> TagFacts:
    payloads = _logical_payloads(path)
    cues, color = _walk_markers(payloads.get("Markers2", b""))
    positions = tuple(
        float(marker["position"])
        for marker in snapshot_frames.parse_beatgrid_payload(payloads.get("BeatGrid", b""))
        if "position" in marker
    )
    frames = _frame_count(path)
    return TagFacts(cues, positions, color, frames)


def _walk_markers(payload: bytes) -> tuple[tuple[tuple[int, int], ...], str | None]:
    if len(payload) < 2 or payload[:2] != b"\x01\x01":
        return (), None
    decoded = tags._decode_serato_base64(payload[2:])
    if not decoded:
        return (), None
    if decoded.startswith(b"\x01\x01"):
        decoded = decoded[2:]
    cues: list[tuple[int, int]] = []
    color: str | None = None
    pos = 0
    while pos < len(decoded):
        if decoded[pos] == 0:
            break
        end = decoded.find(b"\x00", pos)
        if end < 0 or end + 5 > len(decoded):
            break
        kind = decoded[pos:end].decode("ascii", "replace")
        length = int.from_bytes(decoded[end + 1:end + 5], "big")
        start = end + 5
        blob = decoded[start:start + length]
        if len(blob) < length:
            break
        pos = start + length
        if kind == "CUE" and len(blob) >= 6:
            cues.append((blob[1], int.from_bytes(blob[2:6], "big")))
        elif kind == "COLOR" and len(blob) >= 4 and color is None:
            color = f"#{blob[1]:02X}{blob[2]:02X}{blob[3]:02X}"
    return tuple(cues), color


def _frame_count(path: Path) -> int:
    """Return PCM frames, including a WAV whose ID3 tag sits in front."""
    try:
        with path.open("rb") as handle:
            magic = handle.read(12)
        if magic.startswith(b"FORM"):
            return _aiff_frames(path)
        if magic.startswith(b"RIFF"):
            return _wav_frames(path, 0)
        if magic.startswith(b"ID3"):
            with path.open("rb") as handle:
                header = handle.read(10)
                size = tags._synchsafe(header[6:10]) if len(header) == 10 else 0
                return _wav_frames(path, 10 + size)
        info = miniaudio.get_file_info(str(path))
        return int(info.num_frames)
    except (OSError, ValueError, EOFError, miniaudio.DecodeError):
        return 0


def _wav_frames(path: Path, offset: int) -> int:
    """Read the WAV data-chunk size and return the frame count."""
    with path.open("rb") as handle:
        handle.seek(offset)
        if handle.read(4) != b"RIFF":
            return 0
        handle.read(4)
        if handle.read(4) != b"WAVE":
            return 0
        block_align = 1
        while True:
            header = handle.read(8)
            if len(header) < 8:
                return 0
            kind = header[:4]
            size = int.from_bytes(header[4:8], "little")
            if kind == b"fmt " and size >= 16:
                body = handle.read(16)
                block_align = int.from_bytes(body[12:14], "little") or 1
                handle.seek(size - 16, os.SEEK_CUR)
            elif kind == b"data":
                return size // block_align
            else:
                handle.seek(size + (size % 2), os.SEEK_CUR)
    return 0


def _aiff_frames(path: Path) -> int:
    data = path.read_bytes()
    if len(data) < 12 or data[:4] != b"FORM":
        return 0
    pos = 12
    while pos + 8 <= len(data):
        kind = data[pos:pos + 4]
        size = int.from_bytes(data[pos + 4:pos + 8], "big")
        if kind == b"COMM" and size >= 6 and pos + 16 <= len(data):
            return int.from_bytes(data[pos + 10:pos + 14], "big")
        pos += 8 + size + (size % 2)
    return 0


def _hex_color(color: int | None) -> str | None:
    if color is None:
        return None
    return f"#{(color >> 16) & 0xFF:02X}{(color >> 8) & 0xFF:02X}{color & 0xFF:02X}"


def _geob(description: str, payload: bytes) -> bytes:
    body = bytes([0]) + b"application/octet-stream\x00\x00" + description.encode("latin-1") + b"\x00" + payload
    return b"GEOB" + len(body).to_bytes(4, "big") + b"\x00\x00" + body


def _crate_bytes(paths: Sequence[str]) -> bytes:
    parts = [_text_chunk("vrsn", CRATE_VERSION)]
    for path in paths:
        parts.append(_chunk("otrk", _text_chunk("ptrk", path)))
    return b"".join(parts)


def _chunk(tag: str, data: bytes) -> bytes:
    return tag.encode("ascii") + struct.pack(">I", len(data)) + data


def _text_chunk(tag: str, value: str) -> bytes:
    return _chunk(tag, value.encode("utf-16-be"))


def _alac_file(path: Path) -> bool:
    try:
        size = path.stat().st_size
        with path.open("rb") as handle:
            head = handle.read(min(size, 65536))
            tail = b""
            if size > 65536:
                handle.seek(max(0, size - 2_000_000))
                tail = handle.read(2_000_000)
    except OSError:
        return False
    blob = head + tail
    index = blob.find(b"stsd")
    if index < 0:
        return False
    return b"alac" in blob[index:index + 512]


def _hash_file(path: Path) -> str | None:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            while True:
                chunk = handle.read(CHUNK)
                if not chunk:
                    break
                digest.update(chunk)
    except OSError:
        return None
    return digest.hexdigest()


def _cache_key(source: Path, fmt: str) -> str:
    digest = _hash_file(source) or ""
    return hashlib.sha256(f"{digest}|{fmt}|v1".encode("utf-8")).hexdigest()


def _cache_path(source: Path, fmt: str) -> Path | None:
    """Return a cache file that stays inside the cache directory.

    Args:
        source: Master file. Only its hash is used in the name.
        fmt: ``wav`` or ``aiff``.

    Returns:
        The cache path, or None when the name would leave the cache.
    """
    key = _cache_key(source, fmt)
    if fmt not in {"wav", "aiff"} or not key.isalnum():
        return None
    folder = os.path.abspath(str(cache_dir()))
    joined = os.path.abspath(os.path.join(folder, f"{key}.{fmt}"))
    if not joined.startswith(folder):
        return None
    if not joined.startswith(folder + os.sep):
        return None
    return Path(joined)


def _cache_hit(source: Path, fmt: str) -> Path | None:
    path = _cache_path(source, fmt)
    if path is None:
        return None
    try:
        if path.is_file() and not path.is_symlink():
            return path
    except OSError:
        return None
    return None


def _remember_cache(source: Path, fmt: str, published: Path) -> None:
    """Copy a verified stick file into the cache. Failures are ignored."""
    try:
        folder = cache_dir()
        folder.mkdir(parents=True, exist_ok=True)
        dest = _cache_path(source, fmt)
        if dest is None:
            return
        if os.path.abspath(dest) == os.path.abspath(source):
            return
        if os.path.abspath(dest) == os.path.abspath(published):
            return
        partial = dest.with_name(dest.name + ".partial")
        shutil.copyfile(published, partial)
        os.replace(partial, dest)
    except OSError:
        return


def _fsync(path: Path) -> None:
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


class _Journal:
    """Preimages for one stick write, stored beside settings."""

    def __init__(self, root: Path):
        self.root = root.resolve()
        self.snapshot_id = uuid.uuid4().hex
        self.folder = app_config.config_dir() / JOURNAL_NAME / self.snapshot_id
        self.preimages: list[dict[str, object]] = []
        self.published: list[dict[str, str]] = []
        self.created_dirs: list[str] = []

    def remember(self, dest: Path) -> None:
        """Copy an existing stick file into the journal before it is replaced."""
        rel = dest.resolve().relative_to(self.root).as_posix()
        record: dict[str, object] = {"rel": rel, "existed": False}
        try:
            if dest.is_symlink():
                raise LibraryError(STICK_SHORTCUT, 400)
            if dest.is_file():
                self.folder.mkdir(parents=True, exist_ok=True)
                stored = self.folder / "preimage" / rel
                stored.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(dest, stored)
                record["existed"] = True
        except OSError as exc:
            raise LibraryError(VERIFY, 409) from exc
        self.preimages.append(record)

    def note_dirs(self, directory: Path, root: Path) -> None:
        current = directory.resolve()
        root_resolved = root.resolve()
        while current != root_resolved and root_resolved in current.parents:
            rel = current.relative_to(root_resolved).as_posix()
            if rel not in self.created_dirs and not current.exists():
                self.created_dirs.append(rel)
            current = current.parent

    def save(self) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        body = {
            "stick": str(self.root),
            "preimages": self.preimages,
            "published": self.published,
            "created_dirs": self.created_dirs,
            "undone": False,
        }
        target = self.folder / "manifest.json"
        target.write_text(json.dumps(body), encoding="utf-8")

    def matches_published(self) -> bool:
        for item in self.published:
            path = self.root / str(item["rel"])
            digest = _hash_file(path) if path.is_file() else None
            if digest != item.get("hash"):
                return False
        return True

    def rollback(self) -> None:
        """Restore preimages and delete files this write created."""
        for item in self.published:
            rel = str(item["rel"])
            dest = self.root / rel
            pre = next((row for row in self.preimages if row.get("rel") == rel), None)
            if pre is not None and pre.get("existed") is True:
                stored = self.folder / "preimage" / rel
                if stored.is_file():
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(stored, dest)
                continue
            if dest.is_file() and not dest.is_symlink():
                dest.unlink()
        # Partials first. An empty folder check that runs while a .partial
        # is still inside leaves Music/lossless behind.
        for item in self.preimages:
            rel = str(item["rel"])
            partial = self.root / (rel + ".partial")
            partial.unlink(missing_ok=True)
        for rel in sorted(self.created_dirs, key=lambda value: value.count("/"), reverse=True):
            folder = self.root / rel
            try:
                if folder.is_dir() and not any(folder.iterdir()):
                    folder.rmdir()
            except OSError:
                continue

    def mark_undone(self) -> None:
        self.published = []
        path = self.folder / "manifest.json"
        if path.is_file():
            body = json.loads(path.read_text(encoding="utf-8"))
            body["undone"] = True
            body["published"] = []
            path.write_text(json.dumps(body), encoding="utf-8")

    @classmethod
    def load(cls, snapshot_id: str) -> _Journal | None:
        if not snapshot_id or "/" in snapshot_id or "\\" in snapshot_id or snapshot_id.startswith("."):
            return None
        folder = app_config.config_dir() / JOURNAL_NAME / snapshot_id
        path = folder / "manifest.json"
        try:
            if not path.is_file() or path.is_symlink():
                return None
            body = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        if not isinstance(body, dict) or body.get("undone") is True:
            return None
        stick = body.get("stick")
        if not isinstance(stick, str):
            return None
        journal = cls(Path(stick))
        journal.snapshot_id = snapshot_id
        journal.folder = folder
        preimages = body.get("preimages")
        published = body.get("published")
        created = body.get("created_dirs")
        journal.preimages = [row for row in preimages if isinstance(row, dict)] if isinstance(preimages, list) else []
        journal.published = [row for row in published if isinstance(row, dict)] if isinstance(published, list) else []
        journal.created_dirs = [row for row in created if isinstance(row, str)] if isinstance(created, list) else []
        return journal


def main(argv: Sequence[str] | None = None) -> int:
    """Print a preview, or write when ``--apply`` is set.

    Args:
        argv: Arguments without the program name. None reads the system.

    Returns:
        0 when the report is printed. 1 when the request is refused.
    """
    parser = argparse.ArgumentParser(description="Write WAV or AIFF copies of lossless masters onto a stick.")
    parser.add_argument("stick", nargs="?", default="")
    parser.add_argument("--format", choices=("wav", "aiff"), default="wav")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--undo", default="")
    parser.add_argument("--space", default="Serato Library")
    parser.add_argument("--crate", default="all")
    args = parser.parse_args(list(argv) if argv is not None else None)
    payload: dict[str, object] = {
        "stick": args.stick,
        "format": args.format,
        "space": args.space,
        "crate": args.crate,
    }
    if args.undo:
        payload["action"] = "undo"
        payload["snapshot_id"] = args.undo
        payload["confirm"] = True
    elif args.apply:
        payload["action"] = "preview"
        try:
            plan = action(payload)
        except LibraryError as exc:
            print(exc.message, file=sys.stderr)
            return 1
        payload["action"] = "apply"
        payload["confirm"] = True
        payload["fingerprint"] = plan.get("fingerprint")
    else:
        payload["action"] = "preview"
    try:
        report = action(payload)
    except LibraryError as exc:
        print(exc.message, file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2))
    return 0 if report.get("written") is True or report.get("preview") is True else 1


if __name__ == "__main__":
    sys.exit(main())
