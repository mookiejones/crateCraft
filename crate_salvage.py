"""Rebuild a partly readable database V2 or crate, then swap it (#546).

Analyze and preview do not write. Rebuild writes a temp file outside
``_Serato_``. Only the swap writer replaces the live file, and only after
the rebuild reparses. The idea is borrowed from sammdu/rekordbox-repair-tools
(MIT). This module does not copy that code.

A gap is filled only from the newest snapshot whose track list starts with
the tracks that still read. A deleted track in a complete file is not put back.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import stat
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import library
import snapshots
import xattr_publish

OUTSIDE = "That file is not inside a _Serato_ folder."
BAD_NAME = "Choose a database V2 file or a .crate file."
MISSING = "That file is not on disk."
SYMLINK = "That shortcut points outside the _Serato_ folder."
NEEDS_CONFIRM = "Confirm before the salvaged file replaces the damaged one."
NEEDS_UNDO = "Confirm before the salvaged file is put back."
MISSING_UNDO = "The salvage snapshot is missing."
NOTHING = "Nothing readable was found, and no backup has those tracks."
VERIFY = "The rebuilt file did not match, so the original was left unchanged."
_UNKNOWN = "That action is not available."
_PREIMAGE_MISSING = "The pre-write snapshot is missing."

_DRIVE = __import__("re").compile(r"^[A-Za-z]:$")
_DB_FIELDS = (
    ("tsng", "title"),
    ("tart", "artist"),
    ("talb", "album"),
    ("tbpm", "bpm"),
    ("ttyp", "type"),
)


@dataclass(frozen=True)
class BackupCopy:
    """One snapshot copy of a crate or ``database V2``, newest first when injected.

    Args:
        snapshot_id: Snapshot id used as the source label.
        data: File bytes from that snapshot. Not a guess.
    """

    snapshot_id: str
    data: bytes


def guard_path(raw: object) -> Path:
    """Refuse a path that is not a crate or ``database V2`` inside ``_Serato_``.

    The name and the ``_Serato_`` check run on the string before ``Path``
    is constructed and before any file is read.

    Args:
        raw: Caller-supplied path.

    Returns:
        The file to read. A shortcut that stays inside ``_Serato_`` is the
        regular file it points at.

    Raises:
        LibraryError: The name is wrong, the path leaves ``_Serato_``, the
            file is missing, or a shortcut resolves outside that folder.
    """
    if not isinstance(raw, str) or raw == "" or "\x00" in raw:
        raise library.LibraryError(BAD_NAME, 400)
    parts = _logical_parts(raw)
    name = parts[-1] if parts else ""
    if not _name_ok(name):
        raise library.LibraryError(BAD_NAME, 400)
    if "_Serato_" not in parts[:-1]:
        raise library.LibraryError(OUTSIDE, 400)
    normalized = os.path.normpath(raw.replace("\\", "/"))
    prefix = _serato_prefix(normalized)
    if prefix is None:
        raise library.LibraryError(OUTSIDE, 400)
    # CodeQL accepts this check only as its own true branch, after normpath.
    if not normalized.startswith(prefix):
        raise library.LibraryError(OUTSIDE, 400)
    path = Path(normalized)
    try:
        info = path.lstat()
    except OSError as exc:
        raise library.LibraryError(MISSING, 404) from exc
    anchor = _anchor_real(path)
    if anchor is None:
        raise library.LibraryError(OUTSIDE, 400)
    try:
        real = path.resolve(strict=True)
    except OSError as exc:
        raise library.LibraryError(MISSING, 404) from exc
    if not _is_inside(real, anchor):
        raise library.LibraryError(SYMLINK, 400)
    if real.is_symlink() or not real.is_file():
        raise library.LibraryError(MISSING, 404)
    if stat.S_ISLNK(info.st_mode):
        return real
    if not stat.S_ISREG(info.st_mode):
        raise library.LibraryError(MISSING, 404)
    return path


def analyze_path(
    raw: object,
    backups: Sequence[BackupCopy] | None = None,
) -> dict[str, object]:
    """List readable records and gaps. Does not write.

    Args:
        raw: Path of a ``database V2`` or ``.crate`` file.
        backups: Newest-first copies. ``None`` reads the existing snapshot
            store and does not create it. An empty list means there is no backup.

    Returns:
        The salvage report. ``written`` and ``preview`` are false.

    Raises:
        LibraryError: The path is refused or the file cannot be read.
    """
    path = guard_path(raw)
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise library.LibraryError(MISSING, 404) from exc
    return _analyze_bytes(path, data, backups)


def action(
    payload: object,
    backups: Sequence[BackupCopy] | None = None,
) -> dict[str, object]:
    """Preview, replace, or undo one salvage.

    Args:
        payload: ``action`` of ``preview``, ``apply``, or ``undo``.
        backups: Same as :func:`analyze_path`. Undo does not use it.

    Returns:
        The report. Apply adds ``snapshot_id`` when it writes.

    Raises:
        LibraryError: The action, confirm, path, or rebuild check failed.
    """
    if not isinstance(payload, Mapping):
        raise library.LibraryError(_UNKNOWN, 404)
    act = payload.get("action")
    if act == "undo":
        return _undo(payload)
    if act not in ("preview", "apply"):
        raise library.LibraryError(_UNKNOWN, 404)
    path = guard_path(payload.get("path"))
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise library.LibraryError(MISSING, 404) from exc
    report = _analyze_bytes(path, data, backups)
    if act == "preview":
        report["preview"] = True
        return report
    if payload.get("confirm") is not True:
        raise library.LibraryError(NEEDS_CONFIRM, 400)
    readable = report["readable"]
    filled = report["filled"]
    if not readable and not filled:
        report["message"] = NOTHING
        report["code"] = "crate_salvage_empty"
        return report
    kind = str(report["kind"])
    body = _assemble(data, filled if isinstance(filled, Sequence) else [], kind)
    temp = _write_temp(body)
    try:
        written = temp.read_bytes()
        if written != body:
            raise library.LibraryError(VERIFY, 409)
        _verify(written, readable, filled, kind)
        report["written"] = True
        report["snapshot_id"] = _swap(path, temp, written)
        return report
    finally:
        if temp.exists():
            temp.unlink()


def _logical_parts(text: str) -> list[str]:
    """Collapse ``.`` and ``..`` on both slash styles.

    Args:
        text: Raw path text.

    Returns:
        Logical parts. A drive letter and a POSIX root stay put.
    """
    slash = text.replace("\\", "/")
    drive = ""
    rest = slash
    if len(slash) >= 2 and slash[0].isalpha() and slash[1] == ":":
        drive = slash[:2]
        rest = slash[2:]
    absolute = rest.startswith("/")
    stack: list[str] = []
    if drive:
        stack.append(drive)
    elif absolute:
        stack.append("")
    for part in rest.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if stack and stack[-1] != "" and not _DRIVE.fullmatch(stack[-1]):
                stack.pop()
            continue
        stack.append(part)
    return stack


def _serato_prefix(normalized: str) -> str | None:
    """Return ``<folder>/_Serato_/`` from a path ``os.path.normpath`` already cleaned.

    The slash after ``_Serato_`` keeps a sibling such as ``_Serato_extra`` out.
    This check is string-only. It does not touch the file.

    Args:
        normalized: Output of ``os.path.normpath``.

    Returns:
        The prefix, or None when ``_Serato_`` is missing or is the file name.
    """
    parts = normalized.split(os.sep)
    try:
        index = parts.index("_Serato_")
    except ValueError:
        return None
    if index >= len(parts) - 1:
        return None
    anchor = os.sep.join(parts[: index + 1])
    if anchor == "":
        return None
    return anchor + os.sep


def _name_ok(name: str) -> bool:
    """Return whether the file name is a crate or ``database V2``.

    Args:
        name: Final path part.

    Returns:
        True for ``database V2`` or a name that ends in ``.crate``.
    """
    return name == "database V2" or name.endswith(".crate")


def _anchor_real(path: Path) -> Path | None:
    """Return the ``_Serato_`` folder without following links inside it.

    Args:
        path: Path that already passed the string check.

    Returns:
        The anchor, or None when the parent above ``_Serato_`` is missing.
    """
    anchor = next((parent for parent in path.parents if parent.name == "_Serato_"), None)
    if anchor is None:
        return None
    try:
        above = anchor.parent.resolve(strict=True)
    except OSError:
        return None
    return above / "_Serato_"


def _is_inside(real: Path, anchor: Path) -> bool:
    """Return whether ``real`` stays under ``anchor``.

    Args:
        real: Resolved file.
        anchor: ``_Serato_`` folder whose own parents are resolved.

    Returns:
        True when the file is inside that folder.
    """
    try:
        real.relative_to(anchor)
    except ValueError:
        return False
    return True


def _analyze_bytes(
    path: Path,
    data: bytes,
    backups: Sequence[BackupCopy] | None,
) -> dict[str, object]:
    """Build the report from bytes that were already read.

    Args:
        path: Guarded file.
        data: Live bytes.
        backups: Newest-first copies, or None to read the store.

    Returns:
        The report. Nothing is written.
    """
    kind = "database" if path.name == "database V2" else "crate"
    readable = _live_records(data, kind)
    unreadable = _gaps(data)
    filled: list[dict[str, object]] = []
    if unreadable:
        copies = list(backups) if backups is not None else _read_store(path)
        filled = _fill(kind, [str(row["path"]) for row in readable], copies)
    return {
        "path": str(path),
        "kind": kind,
        "readable": readable,
        "unreadable": unreadable,
        "filled": filled,
        "sha256": hashlib.sha256(data).hexdigest(),
        "preview": False,
        "written": False,
    }


def _live_records(data: bytes, kind: str) -> list[dict[str, object]]:
    """Return records the live file still parses.

    Args:
        data: Live bytes.
        kind: ``crate`` or ``database``.

    Returns:
        Rows labelled ``live``. No track is invented.
    """
    if kind == "database":
        return [_labelled(row, "live") for row in snapshots.parse_database_v2(data)]
    return [{"path": track, "source": "live"} for track in snapshots.parse_serato_bytes(data)]


def _gaps(data: bytes) -> list[dict[str, str]]:
    """Name a cut-off record or unread tail.

    Args:
        data: Live bytes.

    Returns:
        One named gap, or an empty list when every byte was a complete record.
    """
    chunks, error = snapshots.parse_chunks(data)
    if error:
        return [{"name": error}]
    consumed = sum(8 + len(payload) for _tag, payload in chunks)
    if consumed < len(data):
        return [{"name": "unreadable"}]
    return []


def _fill(
    kind: str,
    live_paths: Sequence[str],
    backups: Sequence[BackupCopy],
) -> list[dict[str, object]]:
    """Take the suffix from the newest backup that starts with the live tracks.

    Args:
        kind: ``crate`` or ``database``.
        live_paths: Readable paths in file order.
        backups: Newest first. Injected order is kept.

    Returns:
        Suffix rows. Each source is the newest snapshot that has that path.
        An empty suffix does not fall through to an older copy.
    """
    prefix = list(live_paths)
    for backup in backups:
        rows = _track_rows(backup.data, kind)
        paths = [str(row["path"]) for row in rows]
        if paths[: len(prefix)] != prefix:
            continue
        filled: list[dict[str, object]] = []
        for track in paths[len(prefix) :]:
            source, row = _newest_row(track, kind, backups)
            if row is None:
                continue
            filled.append(_labelled(row, source))
        return filled
    return []


def _track_rows(data: bytes, kind: str) -> list[dict[str, object]]:
    """Return parsed tracks from one backup.

    Args:
        data: Backup bytes.
        kind: ``crate`` or ``database``.

    Returns:
        Path rows. A database row keeps the fields that file stored.
    """
    if kind == "database":
        return [dict(row) for row in snapshots.parse_database_v2(data)]
    return [{"path": track} for track in snapshots.parse_serato_bytes(data)]


def _newest_row(
    track: str,
    kind: str,
    backups: Sequence[BackupCopy],
) -> tuple[str, Mapping[str, object] | None]:
    """Find the newest backup row for one path.

    Args:
        track: Stored path.
        kind: ``crate`` or ``database``.
        backups: Newest first.

    Returns:
        Snapshot id and row. The row is None when no backup has the path.
    """
    for backup in backups:
        for row in _track_rows(backup.data, kind):
            if str(row.get("path") or "") == track:
                return backup.snapshot_id, row
    return "", None


def _labelled(row: Mapping[str, object], source: str) -> dict[str, object]:
    """Copy a parsed row and set its source label.

    Args:
        row: Parsed fields. ``source`` is not a file field.
        source: ``live`` or a snapshot id.

    Returns:
        A new row.
    """
    labelled = {key: value for key, value in row.items() if key != "source"}
    labelled["source"] = source
    return labelled


def _assemble(data: bytes, filled: Sequence[Mapping[str, object]], kind: str) -> bytes:
    """Keep complete live chunks and append filled tracks.

    Args:
        data: Live bytes.
        filled: Rows to append. Their ``source`` label is not written.
        kind: ``crate`` or ``database``.

    Returns:
        Rebuilt bytes. The cut-off tail is dropped.
    """
    chunks, _error = snapshots.parse_chunks(data)
    body = b"".join(
        tag.encode("ascii") + len(payload).to_bytes(4, "big") + payload
        for tag, payload in chunks
    )
    extra = b"".join(_encode_track(kind, row) for row in filled)
    return body + extra


def _encode_track(kind: str, row: Mapping[str, object]) -> bytes:
    """Encode one filled track.

    Args:
        kind: ``crate`` or ``database``.
        row: Fields to write. Missing keys stay missing.

    Returns:
        One ``otrk`` chunk.
    """
    if kind != "database":
        return _chunk("otrk", _text_chunk("ptrk", str(row.get("path") or "")))
    bits: list[bytes] = []
    for tag, key in _DB_FIELDS:
        if key in row:
            bits.append(_text_chunk(tag, str(row[key])))
    if "serato_missing" in row:
        flag = b"\x01" if row["serato_missing"] else b"\x00"
        bits.append(_chunk("bmis", flag))
    bits.append(_text_chunk("pfil", str(row.get("path") or "")))
    return _chunk("otrk", b"".join(bits))


def _chunk(tag: str, body: bytes) -> bytes:
    """Encode one Serato chunk.

    Args:
        tag: Four-byte ASCII tag.
        body: Payload.

    Returns:
        Tag, big-endian length, and payload.
    """
    return tag.encode("ascii") + len(body).to_bytes(4, "big") + body


def _text_chunk(tag: str, text: str) -> bytes:
    """Encode one UTF-16-BE text chunk.

    Args:
        tag: Four-byte ASCII tag.
        text: Stored text.

    Returns:
        One chunk, without a byte-order mark.
    """
    return _chunk(tag, text.encode("utf-16-be"))


def _verify(
    rebuilt: bytes,
    readable: object,
    filled: object,
    kind: str,
) -> None:
    """Require the rebuild to reparse as the readable rows plus the fill.

    Args:
        rebuilt: Temp bytes.
        readable: Live rows from the report.
        filled: Filled rows from the report.
        kind: ``crate`` or ``database``.

    Raises:
        LibraryError: A record is missing, extra, or different from the backup.
    """
    chunks, error = snapshots.parse_chunks(rebuilt)
    consumed = sum(8 + len(payload) for _tag, payload in chunks)
    if error is not None or consumed != len(rebuilt):
        raise library.LibraryError(VERIFY, 409)
    live_rows = _mapping_list(readable)
    fill_rows = _mapping_list(filled)
    if kind == "database":
        expect = [_plain(row) for row in live_rows] + [_plain(row) for row in fill_rows]
        if snapshots.parse_database_v2(rebuilt) != expect:
            raise library.LibraryError(VERIFY, 409)
        return
    expect_paths = [str(row.get("path") or "") for row in live_rows + fill_rows]
    if snapshots.parse_serato_bytes(rebuilt) != expect_paths:
        raise library.LibraryError(VERIFY, 409)


def _mapping_list(value: object) -> list[Mapping[str, object]]:
    """Return mapping rows from a report list.

    Args:
        value: Report field.

    Returns:
        Mapping rows. Anything else is dropped.
    """
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        return []
    return [row for row in value if isinstance(row, Mapping)]


def _plain(row: Mapping[str, object]) -> dict[str, object]:
    """Drop the source label so a reparse can match.

    Args:
        row: Report row.

    Returns:
        File fields only.
    """
    return {key: value for key, value in row.items() if key != "source"}


def _write_temp(body: bytes) -> Path:
    """Write the rebuild outside ``_Serato_``.

    Args:
        body: Rebuilt bytes.

    Returns:
        The temp file.

    Raises:
        LibraryError: The temp path landed inside ``_Serato_``.
    """
    fd, name = tempfile.mkstemp(prefix="crate-salvage-", suffix=".part")
    os.close(fd)
    path = Path(name)
    if "_Serato_" in path.parts:
        path.unlink()
        raise library.LibraryError(OUTSIDE, 400)
    path.write_text(body.decode("latin-1"), encoding="latin-1", newline="")
    return path


def _swap(live: Path, temp: Path, expected: bytes) -> str:
    """Replace the live file through ``safe_write`` after a snapshot.

    Args:
        live: File to replace.
        temp: Checked rebuild. The replace moves it and keeps extended attributes.
        expected: Bytes the live file must match after the replace.

    Returns:
        The preimage id.

    Raises:
        LibraryError: The read-back did not match, or the snapshot id is empty.
    """
    import safe_write

    def apply(_conn: object, session: safe_write.Session) -> str:
        try:
            xattr_publish.replace_keeping_xattrs(temp, live)
        except xattr_publish.XattrCopyError as exc:
            temp.unlink(missing_ok=True)
            raise library.LibraryError(xattr_publish.failure_sentence(exc)) from exc
        if live.read_bytes() != expected:
            raise safe_write.VerifyMismatch(VERIFY)
        snapshot_id = session.snapshot_id
        if not isinstance(snapshot_id, str) or snapshot_id == "":
            raise safe_write.VerifyMismatch(VERIFY)
        return snapshot_id

    try:
        return safe_write.run(
            "crate_salvage",
            "crate salvage",
            apply,
            extra_files=[live],
        )
    except safe_write.VerifyMismatch as exc:
        raise library.LibraryError(VERIFY, 409) from exc


def _undo(payload: Mapping[str, object]) -> dict[str, object]:
    """Put the preimage back.

    Args:
        payload: Must include ``confirm`` true and ``snapshot_id``.

    Returns:
        A short report. The live file is the preimage again.

    Raises:
        LibraryError: Confirm is missing, the id is missing, or restore failed.
    """
    if payload.get("confirm") is not True:
        raise library.LibraryError(NEEDS_UNDO, 400)
    snapshot_id = payload.get("snapshot_id")
    if not isinstance(snapshot_id, str) or snapshot_id == "":
        raise library.LibraryError(MISSING_UNDO, 409)
    import safe_write

    try:
        safe_write.undo_preimage(
            snapshot_id,
            operation="crate_salvage",
            target="crate salvage",
        )
    except library.LibraryError as exc:
        if exc.message == _PREIMAGE_MISSING:
            raise library.LibraryError(MISSING_UNDO, 409) from exc
        raise
    return {
        "written": False,
        "preview": False,
        "snapshot_id": snapshot_id,
        "restored": True,
    }


def _read_store(live: Path) -> list[BackupCopy]:
    """Read backup bytes for this file without creating the snapshot store.

    Args:
        live: Guarded file.

    Returns:
        Newest-first copies that contain this relative path. Errors are empty.
    """
    try:
        return _load_store(live)
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError, TypeError):
        return []


def _load_store(live: Path) -> list[BackupCopy]:
    """Load complete snapshot blobs for one ``_Serato_`` file.

    Args:
        live: Guarded file.

    Returns:
        Copies whose manifest HMAC already checks out. No key is created.
    """
    rel = _serato_rel(live)
    anchor = _anchor_real(live)
    if rel is None or anchor is None:
        return []
    root = Path(library.MASTER).resolve().parent / "Backups" / "snapshots"
    manifests = root / "manifests"
    key_path = root / snapshots._KEY_NAME
    if not manifests.is_dir() or key_path.is_symlink() or not key_path.is_file():
        return []
    key = key_path.read_bytes()
    if len(key) != 32:
        return []
    found: list[tuple[str, BackupCopy]] = []
    for directory in manifests.iterdir():
        if directory.is_symlink() or not directory.is_dir():
            continue
        if not _complete(directory):
            continue
        manifest_path = directory / "manifest.json"
        if manifest_path.is_symlink() or not manifest_path.is_file():
            continue
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not isinstance(manifest, dict):
            continue
        snapshot_id = manifest.get("id")
        if not isinstance(snapshot_id, str) or snapshot_id == "":
            continue
        if not snapshots._body_digest_matches(manifest, key):
            continue
        blob = _blob_for(root / "objects", manifest, rel, anchor)
        if blob is None:
            continue
        created = manifest.get("created")
        found.append((created if isinstance(created, str) else "", BackupCopy(snapshot_id, blob)))
    found.sort(key=lambda item: item[0], reverse=True)
    return [copy for _created, copy in found]


def _complete(directory: Path) -> bool:
    """Return whether a snapshot directory is finished.

    Args:
        directory: One manifest directory.

    Returns:
        True when the shared completeness check passes.
    """
    from serato_web.completeness import is_complete

    return is_complete(directory)


def _serato_rel(path: Path) -> str | None:
    """Return the path relative to its ``_Serato_`` folder.

    Args:
        path: Guarded file.

    Returns:
        A POSIX relative path, or None.
    """
    anchor = next((parent for parent in path.parents if parent.name == "_Serato_"), None)
    if anchor is None:
        return None
    try:
        return path.relative_to(anchor).as_posix()
    except ValueError:
        return None


def _blob_for(
    objects: Path,
    manifest: Mapping[str, object],
    rel: str,
    anchor: Path,
) -> bytes | None:
    """Read one drive file's blob when it belongs to this ``_Serato_`` folder.

    Args:
        objects: Snapshot object directory. It is not created.
        manifest: Checked manifest.
        rel: Relative POSIX path under ``_Serato_``.
        anchor: Live ``_Serato_`` folder.

    Returns:
        Blob bytes, or None when the file is not in a single matching drive.
    """
    drives = manifest.get("drives")
    if not isinstance(drives, list):
        return None
    root_hit: Mapping[str, object] | None = None
    path_hits: list[Mapping[str, object]] = []
    for drive in drives:
        if not isinstance(drive, Mapping):
            continue
        hit = _file_record(drive.get("files"), rel)
        if hit is None:
            continue
        root = drive.get("root")
        if isinstance(root, str) and _same_root(root, anchor):
            root_hit = hit
            break
        path_hits.append(hit)
    chosen = root_hit if root_hit is not None else (path_hits[0] if len(path_hits) == 1 else None)
    if chosen is None:
        return None
    digest = chosen.get("sha256")
    if not isinstance(digest, str):
        return None
    return _read_blob(objects, digest)


def _file_record(files: object, rel: str) -> Mapping[str, object] | None:
    """Find the file record for one relative path.

    Args:
        files: Drive file list.
        rel: Relative POSIX path.

    Returns:
        The record, or None.
    """
    if not isinstance(files, list):
        return None
    for item in files:
        if isinstance(item, Mapping) and item.get("path") == rel:
            return item
    return None


def _same_root(recorded: str, anchor: Path) -> bool:
    """Return whether a stored drive root is this ``_Serato_`` folder.

    Args:
        recorded: Root stored on the manifest.
        anchor: Live folder.

    Returns:
        True when both paths resolve to the same folder.
    """
    try:
        return Path(recorded).resolve() == anchor.resolve()
    except OSError:
        return False


def _read_blob(objects: Path, digest: str) -> bytes | None:
    """Read one blob that stays inside the object store.

    Args:
        objects: Object directory.
        digest: SHA-256 hex digest.

    Returns:
        The bytes, or None when the hash, the link, or the path is refused.
    """
    if not snapshots._HEX_RE.fullmatch(digest):
        return None
    parent = objects / digest[:2]
    candidate = parent / digest
    if parent.is_symlink() or candidate.is_symlink():
        return None
    base = os.path.realpath(objects)
    resolved = os.path.realpath(candidate)
    prefix = base + os.sep
    if not resolved.startswith(prefix) or Path(base) not in Path(resolved).parents:
        return None
    if os.path.islink(resolved) or not os.path.isfile(resolved):
        return None
    data = Path(resolved).read_bytes()
    if not hmac.compare_digest(hashlib.sha256(data).hexdigest(), digest):
        return None
    return data
