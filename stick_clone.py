#!/usr/bin/env python3
"""Clone a gig USB onto a second USB, or copy selected crates stick to stick (#644).

The source stick is only read. The laptop Serato library is not opened
for writing and is not changed. Preview lists playlists, track count,
size, and free space on the target. Apply copies through a partial file,
hash-checks every copied file, snapshots the target first, and puts the
previous target bytes back when verify fails. Undo restores that
snapshot when the target still matches the write.

A full clone copies music, ``_Serato_``, and ``PIONEER``. A selective
copy takes named Serato crates or rekordbox playlists, copies those
tracks (cues, grids, and artwork stay in the audio bytes), copies
analysis files, and rewrites path prefixes in the target stick's
plaintext databases. Encrypted OneLibrary files are copied as bytes
and are not rewritten.

``python3 stick_clone.py SOURCE DEST`` prints the preview as JSON.
``--clone`` or ``--copy`` writes after confirm.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import unicodedata
import uuid
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

import app_config
import drive_roles
import folder_sync
import library
import other_dj
import path_forms
import snapshots
import stick_backup
import volumes
from library import LibraryError

ACTIONS = frozenset({"preview", "clone", "copy", "undo"})
MODES = frozenset({"clone", "copy"})
ROW_CAP = 200
CHUNK = 1024 * 1024
SNAPSHOT_DIR = "stick-clone-snapshots"
JOURNAL_NAME = "journal.json"
SERATO_DIR = "_Serato_"
PIONEER_DIR = "PIONEER"
SKIP_DIR_NAMES = frozenset(
    {
        "system volume information",
        "$recycle.bin",
        ".trashes",
        ".spotlight-v100",
        ".fseventsd",
        ".temporaryitems",
        ".documentrevisions-v100",
    }
)
REWRITE_SUFFIXES = frozenset({".crate", ".scrate"})
REWRITE_NAMES = frozenset(
    {"database v2", "export.pdb", "exportext.pdb"}
)
NO_REWRITE_NAMES = frozenset(
    {
        "exportlibrary.db",
        "exportlibrary.db-wal",
        "exportlibrary.db-shm",
        "exportsynccore.db",
        "exportsynccore.db-wal",
        "exportsynccore.db-shm",
    }
)

SOURCE_MISSING = "Choose a gig stick to copy from."
SOURCE_EMPTY = "That stick has no Serato or rekordbox library."
DEST_MISSING = "Choose a second USB stick."
DEST_SOURCE = "The target stick cannot be the source stick."
DEST_SAME_DISK = "The target cannot be the same disk as the source stick."
DEST_ARCHIVE = "An archive drive is never written. Nothing was changed."
DEST_SPACE = "The target stick does not have enough free space. Nothing was written."
DEST_LIBRARY = "A different library is already on the target. Confirm to snapshot it, then write."
NEEDS_CONFIRM = "Confirm before the target stick is written."
NEEDS_SELECTION = "Choose at least one crate or playlist to copy."
SERATO_RUNNING = "Quit Serato DJ Pro first. Nothing was changed."
REKORDBOX_RUNNING = "Quit rekordbox first. Nothing was changed."
SNAPSHOT_FAILED = "The target stick snapshot could not be saved. Nothing was written."
VERIFY_FAILED = "The copy did not match. The previous target stick was put back."
UNDO_MISSING = "That stick clone cannot be undone."
UNDO_CHANGED = "The target stick changed after the clone. Nothing was written."
SHORTCUT = "That stick path is a shortcut. Nothing was written."
TARGET_SHORTCUT = "A folder or file on the target is a shortcut. Nothing was written."
FINGERPRINT = "The clone plan changed. Review it again. Nothing was written."
UNDO_EXTRA = "The target has files added after the clone. Confirm to keep them, then undo."
RESTORE_LEFT = "The previous target stick could not be put back completely."

RunningFn = Callable[[], bool]


def snapshot_root() -> Path:
    """Return ``stick-clone-snapshots`` beside settings. The folder is not created."""
    return app_config.config_dir() / SNAPSHOT_DIR


def _normalized(path: Path) -> Path:
    """Resolve so ``/var`` and ``/private/var`` compare as one folder."""
    try:
        return path.resolve(strict=False)
    except OSError:
        return path


def _hash_file(path: Path) -> str | None:
    """SHA-256 of a file, or None when it cannot be read."""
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


def _hash_bytes(data: bytes) -> str:
    """SHA-256 of bytes already in memory."""
    return hashlib.sha256(data).hexdigest()


def _device_id(path: Path) -> int | None:
    """``st_dev`` for a path, or None when stat fails."""
    try:
        probe = path if path.exists() else path.parent
        return probe.stat().st_dev
    except OSError:
        return None


def _is_file(path: Path) -> bool:
    """True when path is a regular file and not a shortcut."""
    try:
        return path.is_file() and not path.is_symlink()
    except OSError:
        return False


def _is_link(path: Path) -> bool:
    """True when ``path`` itself is a symlink, including a broken one."""
    try:
        return path.is_symlink()
    except OSError:
        return False


def _refuse_link_chain(root: Path, path: Path) -> None:
    """Refuse when ``root`` or any component down to ``path`` is a symlink."""
    if _is_link(root):
        raise LibraryError(TARGET_SHORTCUT, 409)
    try:
        rel = path.relative_to(root)
    except ValueError as exc:
        raise LibraryError(TARGET_SHORTCUT, 409) from exc
    current = root
    for part in rel.parts:
        current = current / part
        if _is_link(current):
            raise LibraryError(TARGET_SHORTCUT, 409)


def _ensure_dir(root: Path, folder: Path) -> None:
    """Create folders under ``root`` without following a symlink."""
    _refuse_link_chain(root, folder)
    try:
        rel = folder.relative_to(root)
    except ValueError as exc:
        raise LibraryError(TARGET_SHORTCUT, 409) from exc
    current = root
    for part in rel.parts:
        current = current / part
        if _is_link(current):
            raise LibraryError(TARGET_SHORTCUT, 409)
        if current.exists():
            if not current.is_dir() or current.is_symlink():
                raise LibraryError(TARGET_SHORTCUT, 409)
            continue
        current.mkdir()


def _open_partial(partial: Path) -> int:
    """Create the temp file exclusively. A symlink or leftover link is refused."""
    if os.path.lexists(partial):
        if _is_link(partial) or not partial.is_file():
            raise LibraryError(TARGET_SHORTCUT, 409)
        partial.unlink()
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    if nofollow:
        flags |= nofollow
    try:
        return os.open(partial, flags, 0o644)
    except OSError as exc:
        raise LibraryError(TARGET_SHORTCUT, 409) from exc


def _copy_nofollow(source_file: Path, dest_file: Path, dest_root: Path) -> None:
    """Copy bytes onto ``dest_file`` without following a target symlink."""
    _refuse_link_chain(dest_root, dest_file)
    if os.path.lexists(dest_file) and (_is_link(dest_file) or not dest_file.is_file()):
        raise LibraryError(TARGET_SHORTCUT, 409)
    _ensure_dir(dest_root, dest_file.parent)
    partial = dest_file.with_name(dest_file.name + ".cratecraft-partial")
    _refuse_link_chain(dest_root, partial)
    fd = _open_partial(partial)
    try:
        with os.fdopen(fd, "wb") as out, source_file.open("rb") as inp:
            shutil.copyfileobj(inp, out)
        shutil.copystat(source_file, partial, follow_symlinks=False)
        os.replace(partial, dest_file)
    except Exception:
        try:
            if os.path.lexists(partial) and not _is_link(partial):
                partial.unlink()
        except OSError:
            pass
        raise


def _absolute_under_drive(value: str) -> str:
    """Normalize a caller path and require it stay on its drive root."""
    expanded = os.path.expanduser(value)
    normalized = os.path.normpath(os.path.abspath(expanded))
    root = os.path.abspath(os.path.splitdrive(normalized)[0] + os.sep)
    if not normalized.startswith(root):
        raise LibraryError(folder_sync.FOLDER_UNREADABLE)
    return normalized


def _open_stick(value: object, *, missing: str) -> Path:
    """Resolve a stick root. Does not write.

    Args:
        value: Caller path.
        missing: Sentence when the path is blank or not a folder.

    Returns:
        Resolved stick root.

    Raises:
        LibraryError: Missing path, shortcut, or unreadable folder.
    """
    if not isinstance(value, str) or not value.strip():
        raise LibraryError(missing)
    if "\x00" in value or len(value.strip()) > 4096:
        raise LibraryError(folder_sync.FOLDER_UNREADABLE)
    path = Path(_absolute_under_drive(value.strip()))
    try:
        if path.is_symlink():
            raise LibraryError(SHORTCUT)
        if not path.is_dir():
            raise LibraryError(missing)
    except LibraryError:
        raise
    except OSError as exc:
        raise LibraryError(folder_sync.FOLDER_UNREADABLE) from exc
    return _normalized(path)


def _has_serato(root: Path) -> bool:
    """True when ``_Serato_`` is a real directory."""
    folder = root / SERATO_DIR
    try:
        return folder.is_dir() and not folder.is_symlink()
    except OSError:
        return False


def _has_pioneer(root: Path) -> bool:
    """True when ``PIONEER`` is a real directory."""
    folder = root / PIONEER_DIR
    try:
        return folder.is_dir() and not folder.is_symlink()
    except OSError:
        return False


def _open_source(value: object) -> Path:
    """Resolve the source stick. Needs ``_Serato_`` or ``PIONEER``."""
    root = _open_stick(value, missing=SOURCE_MISSING)
    if not _has_serato(root) and not _has_pioneer(root):
        raise LibraryError(SOURCE_EMPTY)
    return root


def _role_for(root: Path) -> str:
    """Saved drive role, or ``unset``."""
    volume = volumes.volume_of(str(root))
    key = volume.root if volume is not None else str(root)
    return drive_roles.get_role(key)


def _open_dest(value: object, source: Path) -> Path:
    """Resolve the target stick and refuse source, same disk, and archive."""
    dest = _open_stick(value, missing=DEST_MISSING)
    if dest == source:
        raise LibraryError(DEST_SOURCE)
    if folder_sync.rel_parts(source.parts, dest.parts) is not None:
        raise LibraryError(DEST_SOURCE)
    if folder_sync.rel_parts(dest.parts, source.parts) is not None:
        raise LibraryError(DEST_SOURCE)
    source_dev = _device_id(source)
    dest_dev = _device_id(dest)
    if source_dev is not None and dest_dev is not None and source_dev == dest_dev:
        raise LibraryError(DEST_SAME_DISK)
    if _role_for(dest) == "archive":
        raise LibraryError(DEST_ARCHIVE)
    library_file = Path(library.MASTER).expanduser()
    try:
        library_dir = library_file.resolve(strict=False).parent
    except OSError:
        library_dir = library_file.parent
    if folder_sync.rel_parts(library_dir.parts, dest.parts) is not None:
        raise LibraryError(stick_backup.DEST_LIBRARY)
    return dest


def _refuse_unsafe_dest(dest: Path) -> None:
    """Refuse an archive drive or the laptop library folder."""
    if _role_for(dest) == "archive":
        raise LibraryError(DEST_ARCHIVE)
    library_file = Path(library.MASTER).expanduser()
    try:
        library_dir = library_file.resolve(strict=False).parent
    except OSError:
        library_dir = library_file.parent
    if folder_sync.rel_parts(library_dir.parts, dest.parts) is not None:
        raise LibraryError(stick_backup.DEST_LIBRARY)


def _guard_plan_targets(dest: Path, plan: Mapping[str, object]) -> None:
    """Refuse a write whose target path crosses a symlink."""
    rows = plan.get("copy")
    if not isinstance(rows, list):
        return
    for item in rows:
        if not isinstance(item, dict):
            continue
        dest_path = Path(str(item.get("dest") or ""))
        _refuse_link_chain(dest, dest_path)
        partial = dest_path.with_name(dest_path.name + ".cratecraft-partial")
        if os.path.lexists(partial) and (_is_link(partial) or not partial.is_file()):
            raise LibraryError(TARGET_SHORTCUT, 409)
        if os.path.lexists(dest_path) and _is_link(dest_path):
            raise LibraryError(TARGET_SHORTCUT, 409)


def _walk_files(root: Path) -> tuple[list[tuple[str, Path]], bool]:
    """List regular files under ``root`` without following links."""
    found: list[tuple[str, Path]] = []
    unreadable = False
    root_text = str(root)
    try:
        if root.is_symlink() or not root.is_dir():
            return found, False
    except OSError:
        return found, True

    def onerror(_error: OSError) -> None:
        nonlocal unreadable
        unreadable = True

    try:
        for dirpath, dirnames, filenames in os.walk(
            root_text, followlinks=False, onerror=onerror
        ):
            if not (dirpath == root_text or dirpath.startswith(root_text + os.sep)):
                dirnames[:] = []
                continue
            kept: list[str] = []
            for name in dirnames:
                if name in (".", "..") or name.casefold() in SKIP_DIR_NAMES:
                    continue
                child = os.path.join(dirpath, name)
                if not child.startswith(root_text + os.sep):
                    continue
                if os.path.islink(child):
                    continue
                kept.append(name)
            dirnames[:] = kept
            for name in filenames:
                if name in (".", "..") or "\x00" in name:
                    continue
                joined = os.path.join(dirpath, name)
                if not joined.startswith(root_text + os.sep):
                    continue
                path = Path(joined)
                if path.is_symlink() or not path.is_file():
                    continue
                try:
                    rel = path.relative_to(root).as_posix()
                except ValueError:
                    continue
                found.append((rel, path))
    except OSError:
        unreadable = True
    return found, unreadable


def _crate_label(path: Path) -> str:
    """Display name of a crate file."""
    return path.stem


def list_crates(source: Path) -> list[dict[str, object]]:
    """Serato crates on the source stick. Smart crates list no tracks."""
    serato = source / SERATO_DIR
    found: list[dict[str, object]] = []
    if not _has_serato(source):
        return found
    for folder_name in ("Subcrates", "SmartCrates"):
        folder = serato / folder_name
        try:
            if not folder.is_dir() or folder.is_symlink():
                continue
            children = sorted(folder.iterdir(), key=lambda item: item.name.casefold())
        except OSError:
            continue
        for child in children:
            if child.is_symlink() or not child.is_file():
                continue
            suffix = child.suffix.casefold()
            if suffix not in {".crate", ".scrate"}:
                continue
            tracks: list[str] = []
            if suffix == ".crate":
                try:
                    tracks = snapshots.parse_serato_bytes(child.read_bytes())
                except OSError:
                    tracks = []
            found.append(
                {
                    "name": _crate_label(child),
                    "rel": child.relative_to(source).as_posix(),
                    "kind": "serato",
                    "smart": suffix == ".scrate",
                    "tracks": tracks,
                    "track_count": len(tracks),
                }
            )
    return found


def _rekordbox_dir(root: Path) -> Path | None:
    """``PIONEER/rekordbox`` when it is a real directory."""
    pioneer = root / PIONEER_DIR
    folder = pioneer / "rekordbox"
    try:
        if pioneer.is_symlink() or folder.is_symlink():
            return None
        if folder.is_dir():
            return folder
    except OSError:
        return None
    return None


def list_playlists(source: Path) -> list[dict[str, object]]:
    """Rekordbox playlists from Device Library and OneLibrary, read-only."""
    import usb_playlist_drift

    found: list[dict[str, object]] = []
    seen: set[str] = set()
    rekordbox = _rekordbox_dir(source)
    if rekordbox is None:
        return found
    pdb = rekordbox / "export.pdb"
    if _is_file(pdb):
        try:
            rows = usb_playlist_drift.read_playlists_pdb(pdb.read_bytes())
        except (OSError, ValueError):
            rows = []
        for row in rows:
            name = str(row.get("name") or "")
            key = path_forms.form_key(name)
            if not name or key in seen:
                continue
            seen.add(key)
            tracks = [str(item) for item in row.get("tracks") or [] if item]
            found.append(
                {
                    "name": name,
                    "rel": "PIONEER/rekordbox/export.pdb",
                    "kind": "rekordbox",
                    "tracks": tracks,
                    "track_count": len(tracks),
                }
            )
    library_db = rekordbox / "exportLibrary.db"
    if _is_file(library_db):
        wal_path = rekordbox / "exportLibrary.db-wal"
        wal = wal_path.read_bytes() if _is_file(wal_path) else None
        try:
            rows = usb_playlist_drift.read_playlists_onelibrary(
                library_db.read_bytes(), wal
            )
        except (OSError, ValueError):
            rows = []
        for row in rows:
            name = str(row.get("name") or "")
            key = path_forms.form_key(name)
            if not name or key in seen:
                continue
            seen.add(key)
            tracks = [str(item) for item in row.get("tracks") or [] if item]
            found.append(
                {
                    "name": name,
                    "rel": "PIONEER/rekordbox/exportLibrary.db",
                    "kind": "onelibrary",
                    "tracks": tracks,
                    "track_count": len(tracks),
                }
            )
    return found


def listing(source: object) -> dict[str, object]:
    """Crates, playlists, and connected drives for one source stick.

    Does not write. Does not open the laptop library.
    """
    stick = _open_source(source)
    crates = list_crates(stick)
    playlists = list_playlists(stick)
    files, unreadable = _walk_files(stick)
    size = 0
    for _rel, path in files:
        try:
            size += path.stat().st_size
        except OSError:
            unreadable = True
    return {
        "source": str(stick),
        "crates": [
            {key: row[key] for key in ("name", "rel", "kind", "smart", "track_count")}
            for row in crates
        ],
        "playlists": [
            {key: row[key] for key in ("name", "rel", "kind", "track_count")}
            for row in playlists
        ],
        "connected": drive_roles.connected_drives(),
        "track_files": len(files),
        "bytes": size,
        "unreadable": unreadable,
        "preview": True,
        "written": False,
    }


def _rel_on_stick(source: Path, stored: str) -> str | None:
    """Map a stored crate or playlist path onto a stick-relative path."""
    text = stored.replace("\\", "/").strip()
    if not text or "\x00" in text:
        return None
    source_text = str(source).replace("\\", "/")
    if text.startswith(source_text + "/"):
        text = text[len(source_text) + 1 :]
    elif text.casefold().startswith(source_text.casefold() + "/"):
        text = text[len(source_text) + 1 :]
    if text.startswith("/"):
        text = text.lstrip("/")
    parts = Path(text).parts
    if not parts or stick_backup._unsafe_rel_parts(parts):
        return None
    candidate = source.joinpath(*parts)
    if not stick_backup._under_base(source, candidate):
        return None
    found = _find_casefold(source, Path(*parts).as_posix())
    if found is not None:
        return found
    if _is_file(candidate):
        return candidate.relative_to(source).as_posix()
    # Rekordbox often stores /Contents/... while the file sits at Contents/...
    return Path(*parts).as_posix()


def _wanted_rel(rel: str, wanted: set[str]) -> bool:
    """True when ``rel`` is one of the planned stick paths, ignoring case."""
    if rel in wanted:
        return True
    key = rel.replace("\\", "/").casefold()
    return any(item.replace("\\", "/").casefold() == key for item in wanted)


def _existing_spelling(root: Path, rel: str) -> str | None:
    """Keep the on-disk spelling of each component that already exists."""
    current = root
    walked: list[str] = []
    parts = Path(rel).parts
    for index, part in enumerate(parts):
        try:
            names = os.listdir(current)
        except OSError:
            walked.extend(parts[index:])
            break
        match = next((name for name in names if name.casefold() == part.casefold()), None)
        if match is None:
            walked.extend(parts[index:])
            break
        walked.append(match)
        current = current / match
        if _is_link(current):
            return None
    if not walked:
        return None
    return Path(*walked).as_posix()


def _dest_path(dest: Path, rel: str) -> Path | None:
    """Map a stick-relative path onto dest, keeping an existing spelling."""
    candidate = stick_backup._dest_for(dest, rel)
    if candidate is None:
        return None
    found = _existing_spelling(dest, rel)
    if found is not None:
        return stick_backup._dest_for(dest, found)
    return candidate


def _find_casefold(root: Path, rel: str) -> str | None:
    """Return the stored relative path when only the letter case differs."""
    current = root
    walked: list[str] = []
    for part in Path(rel).parts:
        try:
            names = os.listdir(current)
        except OSError:
            return None
        match = next((name for name in names if name.casefold() == part.casefold()), None)
        if match is None:
            return None
        walked.append(match)
        current = current / match
    if not _is_file(current):
        return None
    return Path(*walked).as_posix()


def _selected_names(value: object) -> list[str]:
    """Normalize a list of crate or playlist names."""
    if value is None:
        return []
    if not isinstance(value, list):
        raise LibraryError("That request is not valid.", 400)
    names: list[str] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, str):
            raise LibraryError("That request is not valid.", 400)
        name = item.strip()
        if not name or "\x00" in name or len(name) > 200:
            raise LibraryError("That request is not valid.", 400)
        key = path_forms.form_key(name)
        if key in seen:
            continue
        seen.add(key)
        names.append(name)
    return names


def _match_named(
    rows: Sequence[Mapping[str, object]], names: Sequence[str]
) -> list[Mapping[str, object]]:
    """Return rows whose name matches one of ``names``."""
    wanted = {path_forms.form_key(name) for name in names}
    found: list[Mapping[str, object]] = []
    for row in rows:
        key = path_forms.form_key(str(row.get("name") or ""))
        if key in wanted:
            found.append(row)
    return found


def _needs_rewrite(rel: str) -> bool:
    """True when this copied file may hold a stick path prefix."""
    name = Path(rel).name.casefold()
    if name in NO_REWRITE_NAMES:
        return False
    if name in REWRITE_NAMES:
        return True
    return Path(rel).suffix.casefold() in REWRITE_SUFFIXES


def rewrite_paths(data: bytes, source: Path, dest: Path) -> bytes:
    """Replace source stick path prefixes with the target stick.

    Encrypted OneLibrary bytes are not passed here. UTF-8, UTF-16-BE, and
    UTF-16-LE prefixes are rewritten, with both slash styles.

    Args:
        data: File bytes from the source stick.
        source: Source stick root.
        dest: Target stick root.

    Returns:
        Bytes with path prefixes rewritten. Unchanged when no prefix matched.
    """
    dest_posix = str(dest).replace("\\", "/")
    dest_windows = str(dest).replace("/", "\\")
    out = data
    for src_text in _path_forms(source):
        dest_text = dest_windows if "\\" in src_text and "/" not in src_text else dest_posix
        if src_text == dest_text:
            continue
        out = out.replace(src_text.encode("utf-8"), dest_text.encode("utf-8"))
        out = out.replace(src_text.encode("utf-16-be"), dest_text.encode("utf-16-be"))
        out = out.replace(src_text.encode("utf-16-le"), dest_text.encode("utf-16-le"))
    return out


def _path_forms(root: Path) -> tuple[str, ...]:
    """Slash variants of a stick root used in stored paths."""
    text = str(root)
    posix = text.replace("\\", "/")
    windows = text.replace("/", "\\")
    forms = [text, posix, windows]
    if posix.endswith("/"):
        forms.append(posix.rstrip("/"))
    unique: list[str] = []
    for item in forms:
        if item and item not in unique:
            unique.append(item)
    return tuple(unique)


def _library_mark(root: Path) -> str:
    """Stable mark of the library files on a stick. Empty when none."""
    parts: list[str] = []
    database = root / SERATO_DIR / "database V2"
    if _is_file(database):
        digest = _hash_file(database)
        if digest:
            parts.append("v2:" + digest)
    rekordbox = _rekordbox_dir(root)
    if rekordbox is not None:
        pdb = rekordbox / "export.pdb"
        if _is_file(pdb):
            digest = _hash_file(pdb)
            if digest:
                parts.append("pdb:" + digest)
        library_db = rekordbox / "exportLibrary.db"
        if _is_file(library_db):
            digest = _hash_file(library_db)
            if digest:
                parts.append("ol:" + digest)
    crates = list_crates(root)
    if crates:
        names = ",".join(sorted(str(row["name"]) for row in crates))
        parts.append("crates:" + names)
    return "|".join(parts)


def _target_occupied(dest: Path) -> bool:
    """True when the target already holds a library or music files."""
    if _has_serato(dest) or _has_pioneer(dest):
        return True
    files, _bad = _walk_files(dest)
    return bool(files)


def _different_library(source: Path, dest: Path) -> bool:
    """True when the target holds a library that is not this source."""
    if not _target_occupied(dest):
        return False
    source_mark = _library_mark(source)
    dest_mark = _library_mark(dest)
    if not dest_mark:
        return True
    return dest_mark != source_mark


def _free_bytes(dest: Path) -> int | None:
    """Free space on the target, or None when it cannot be read."""
    try:
        return int(shutil.disk_usage(dest).free)
    except OSError:
        return None


def _plan_files(
    source: Path,
    dest: Path,
    *,
    mode: str,
    crates: Sequence[str],
    playlists: Sequence[str],
) -> dict[str, object]:
    """Build the copy list. Nothing is written."""
    files, unreadable = _walk_files(source)
    crate_rows = list_crates(source)
    playlist_rows = list_playlists(source)
    wanted_rels: set[str] | None = None
    selected_crates: list[str] = []
    selected_playlists: list[str] = []
    track_paths: list[str] = []
    if mode == "copy":
        if not crates and not playlists:
            raise LibraryError(NEEDS_SELECTION)
        chosen_crates = _match_named(crate_rows, crates)
        chosen_playlists = _match_named(playlist_rows, playlists)
        if crates and len(chosen_crates) != len(crates):
            raise LibraryError(NEEDS_SELECTION)
        if playlists and len(chosen_playlists) != len(playlists):
            raise LibraryError(NEEDS_SELECTION)
        wanted_rels = set()
        for row in chosen_crates:
            selected_crates.append(str(row["name"]))
            wanted_rels.add(str(row["rel"]))
            for stored in row.get("tracks") or []:
                rel = _rel_on_stick(source, str(stored))
                if rel:
                    wanted_rels.add(rel)
                    track_paths.append(rel)
        for row in chosen_playlists:
            selected_playlists.append(str(row["name"]))
            for stored in row.get("tracks") or []:
                rel = _rel_on_stick(source, str(stored))
                if rel:
                    wanted_rels.add(rel)
                    track_paths.append(rel)
        # Databases, analysis, and remaining _Serato_ files keep ratings,
        # comments, cues, and grids playable on the target.
        for rel, _path in files:
            folded = rel.replace("\\", "/")
            top = folded.split("/", 1)[0]
            if top in {SERATO_DIR, PIONEER_DIR}:
                if top == SERATO_DIR and folded.casefold().endswith((".crate", ".scrate")):
                    if rel not in wanted_rels and not any(
                        path_forms.form_key(rel) == path_forms.form_key(str(item["rel"]))
                        for item in chosen_crates
                    ):
                        continue
                name = Path(folded).name.casefold()
                if (
                    selected_playlists
                    and len(selected_playlists) != len(playlist_rows)
                    and name in {
                        "export.pdb",
                        "exportext.pdb",
                        "exportlibrary.db",
                        "exportlibrary.db-wal",
                        "exportlibrary.db-shm",
                    }
                ):
                    continue
                wanted_rels.add(rel)
    copy: list[dict[str, object]] = []
    skipped: list[dict[str, object]] = []
    missing: list[dict[str, object]] = []
    bytes_needed = 0
    fat = stick_backup.fat_family(_filesystem(source))
    for rel, path in files:
        if wanted_rels is not None and not _wanted_rel(rel, wanted_rels):
            continue
        dest_path = _dest_path(dest, rel)
        if dest_path is None:
            missing.append({"rel": rel, "reason": "unsafe"})
            continue
        if not _is_file(path):
            missing.append({"rel": rel, "reason": "missing"})
            continue
        item = {
            "rel": rel,
            "file": Path(rel).name,
            "source": str(path),
            "dest": str(dest_path),
            "rewrite": _needs_rewrite(rel),
        }
        if _is_file(dest_path) and not item["rewrite"] and stick_backup.files_match(
            path, dest_path, fat=fat
        ):
            skipped.append(item)
            continue
        try:
            bytes_needed += path.stat().st_size
        except OSError:
            missing.append({"rel": rel, "reason": "unreadable"})
            continue
        copy.append(item)
    for rel in track_paths:
        candidate = source / rel
        if not _is_file(candidate):
            missing.append({"rel": rel, "reason": "missing"})
    free = _free_bytes(dest)
    occupied = _target_occupied(dest)
    different = _different_library(source, dest)
    fingerprint = _fingerprint(source, dest, mode, selected_crates, selected_playlists, copy)
    return {
        "copy": copy,
        "skipped": skipped,
        "missing": missing,
        "copy_count": len(copy),
        "skip_count": len(skipped),
        "missing_count": len(missing),
        "bytes": bytes_needed,
        "free_bytes": free,
        "occupied": occupied,
        "different_library": different,
        "needs_confirm": occupied,
        "selected_crates": selected_crates,
        "selected_playlists": selected_playlists,
        "crates": [
            {key: row[key] for key in ("name", "rel", "kind", "smart", "track_count")}
            for row in crate_rows
        ],
        "playlists": [
            {key: row[key] for key in ("name", "rel", "kind", "track_count")}
            for row in playlist_rows
        ],
        "track_count": len({path_forms.form_key(item) for item in track_paths})
        if mode == "copy"
        else len(files),
        "unreadable": unreadable,
        "fingerprint": fingerprint,
        "fat_tolerance": fat,
    }


def _filesystem(root: Path) -> str | None:
    """Filesystem name for FAT mtime compare."""
    import drive_check

    try:
        return drive_check.detect_filesystem(root)
    except OSError:
        return None


def _fingerprint(
    source: Path,
    dest: Path,
    mode: str,
    crates: Sequence[str],
    playlists: Sequence[str],
    copy: Sequence[Mapping[str, object]],
) -> str:
    """Hash of the plan the DJ previewed."""
    payload = {
        "source": str(source),
        "dest": str(dest),
        "mode": mode,
        "crates": list(crates),
        "playlists": list(playlists),
        "rels": [str(row.get("rel") or "") for row in copy],
    }
    text = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _public_plan(
    source: Path,
    dest: Path,
    mode: str,
    plan: Mapping[str, object],
    *,
    preview: bool,
    written: bool,
    copied: int = 0,
    verified: bool = False,
    snapshot_id: str = "",
    failed: Sequence[Mapping[str, object]] | None = None,
) -> dict[str, object]:
    """JSON the page reads."""
    copy = plan.get("copy") if isinstance(plan.get("copy"), list) else []
    skipped = plan.get("skipped") if isinstance(plan.get("skipped"), list) else []
    missing = plan.get("missing") if isinstance(plan.get("missing"), list) else []
    failed_rows = list(failed or [])
    return {
        "source": str(source),
        "dest": str(dest),
        "mode": mode,
        "preview": preview,
        "written": written,
        "copied": copied,
        "verified": verified,
        "snapshot_id": snapshot_id,
        "copy": copy[:ROW_CAP],
        "copy_count": plan.get("copy_count", len(copy)),
        "skipped": skipped[:ROW_CAP],
        "skip_count": plan.get("skip_count", len(skipped)),
        "missing": missing[:ROW_CAP],
        "missing_count": plan.get("missing_count", len(missing)),
        "failed": failed_rows[:ROW_CAP],
        "failed_count": len(failed_rows),
        "bytes": plan.get("bytes", 0),
        "free_bytes": plan.get("free_bytes"),
        "occupied": plan.get("occupied") is True,
        "different_library": plan.get("different_library") is True,
        "needs_confirm": plan.get("needs_confirm") is True,
        "selected_crates": plan.get("selected_crates") or [],
        "selected_playlists": plan.get("selected_playlists") or [],
        "crates": plan.get("crates") or [],
        "playlists": plan.get("playlists") or [],
        "track_count": plan.get("track_count", 0),
        "fingerprint": plan.get("fingerprint", ""),
        "unreadable": plan.get("unreadable") is True,
        "no_space": plan.get("no_space") is True,
    }


def preview(
    source: object,
    dest: object,
    *,
    mode: str = "clone",
    crates: object = None,
    playlists: object = None,
) -> dict[str, object]:
    """Read-only clone or copy plan.

    Args:
        source: Source stick root.
        dest: Target stick root.
        mode: ``clone`` or ``copy``.
        crates: Selected Serato crate names for ``copy``.
        playlists: Selected rekordbox playlist names for ``copy``.

    Returns:
        Plan with ``preview`` true. Nothing is written.
    """
    if mode not in MODES:
        raise LibraryError("That request is not valid.", 400)
    stick = _open_source(source)
    target = _open_dest(dest, stick)
    plan = _plan_files(
        stick,
        target,
        mode=mode,
        crates=_selected_names(crates),
        playlists=_selected_names(playlists),
    )
    free = plan.get("free_bytes")
    needed = int(plan.get("bytes") or 0)
    if isinstance(free, int) and needed > free:
        plan = dict(plan)
        plan["no_space"] = True
    return _public_plan(stick, target, mode, plan, preview=True, written=False)


def _require_apps(
    *,
    serato_running: RunningFn | None,
    rekordbox_running: RunningFn | None,
) -> None:
    """Refuse a write while Serato or rekordbox is open."""
    serato = snapshots.serato_dj_running if serato_running is None else serato_running
    rekordbox = other_dj.rekordbox_running if rekordbox_running is None else rekordbox_running
    if serato():
        raise LibraryError(SERATO_RUNNING, 409)
    if rekordbox():
        raise LibraryError(REKORDBOX_RUNNING, 409)


def _snapshot_target(dest: Path) -> str:
    """Copy the current target stick beside settings. Dest is not written.

    Returns:
        Snapshot id.

    Raises:
        LibraryError: When the copy cannot be saved.
    """
    snap_id = uuid.uuid4().hex
    folder = snapshot_root() / snap_id
    try:
        folder.mkdir(parents=True, exist_ok=False)
        files, unreadable = _walk_files(dest)
        if unreadable:
            raise OSError("unreadable")
        manifest: list[dict[str, str]] = []
        for rel, path in files:
            target = folder / "files" / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
            digest = _hash_file(target)
            source_digest = _hash_file(path)
            if digest is None or digest != source_digest:
                raise OSError("snapshot hash")
            manifest.append({"rel": rel, "sha256": digest})
        payload = {
            "id": snap_id,
            "dest": str(dest),
            "files": manifest,
            "dirs": _list_dirs(dest),
        }
        (folder / JOURNAL_NAME).write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
    except OSError as exc:
        shutil.rmtree(folder, ignore_errors=True)
        raise LibraryError(SNAPSHOT_FAILED, 409) from exc
    try:
        import stick_rekordbox

        stick_rekordbox.snapshot_before_write(str(dest))
    except LibraryError:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    except OSError as exc:
        shutil.rmtree(folder, ignore_errors=True)
        raise LibraryError(SNAPSHOT_FAILED, 409) from exc
    return snap_id


def _load_journal(snapshot_id: str) -> dict[str, object] | None:
    """Read one clone journal, or None when it is missing."""
    if not snapshot_id or "/" in snapshot_id or "\\" in snapshot_id or ".." in snapshot_id:
        return None
    path = snapshot_root() / snapshot_id / JOURNAL_NAME
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    return payload


def _list_dirs(root: Path) -> list[str]:
    """Relative directories under ``root``, without following links."""
    found: list[str] = []
    root_text = str(root)
    for dirpath, dirnames, _filenames in os.walk(root_text, followlinks=False):
        kept: list[str] = []
        for name in dirnames:
            child = os.path.join(dirpath, name)
            if os.path.islink(child):
                continue
            kept.append(name)
            try:
                found.append(Path(child).relative_to(root).as_posix())
            except ValueError:
                continue
        dirnames[:] = kept
    return found


def _case_swap(rel: str) -> str:
    """Swap ASCII case in one relative path."""
    chars: list[str] = []
    for char in rel:
        if "a" <= char <= "z":
            chars.append(char.upper())
        elif "A" <= char <= "Z":
            chars.append(char.lower())
        else:
            chars.append(char)
    return "".join(chars)


def _volume_traits(root: Path) -> tuple[bool, bool]:
    """Whether this folder treats case or Unicode form as the same file."""
    fold_case = False
    fold_norm = False
    files, _bad = _walk_files(root)
    saw_case = False
    saw_norm = False
    for rel, path in files:
        if not saw_case:
            swapped = _case_swap(rel)
            if swapped != rel:
                saw_case = True
                other = root.joinpath(*Path(swapped).parts)
                try:
                    fold_case = other.exists() and path.samefile(other)
                except OSError:
                    fold_case = False
        if not saw_norm:
            nfc = unicodedata.normalize("NFC", rel)
            nfd = unicodedata.normalize("NFD", rel)
            if nfc != nfd:
                saw_norm = True
                other_rel = nfd if rel != nfd else nfc
                other = root.joinpath(*Path(other_rel).parts)
                try:
                    fold_norm = other.exists() and path.samefile(other)
                except OSError:
                    fold_norm = False
        if saw_case and saw_norm:
            break
    return fold_case, fold_norm


def _path_key(rel: str, traits: tuple[bool, bool]) -> str:
    """Identity of one path on this target disk."""
    fold_case, fold_norm = traits
    text = rel.replace("\\", "/")
    if fold_norm:
        text = unicodedata.normalize("NFC", text)
    if fold_case:
        text = text.casefold()
    return text


def _drop_empty_dirs(
    dest: Path,
    journal: Mapping[str, object],
    traits: tuple[bool, bool],
    *,
    created: Sequence[str] | None,
) -> None:
    """Remove empty folders this write created. Leave later empty folders."""
    snapshot_dirs = journal.get("dirs")
    if not isinstance(snapshot_dirs, list) or created is None:
        return
    kept = {_path_key(str(item), traits) for item in snapshot_dirs if isinstance(item, str)}
    allowed = {_path_key(item, traits) for item in created}
    current = _list_dirs(dest)
    for rel in sorted(current, key=lambda item: item.count("/"), reverse=True):
        key = _path_key(rel, traits)
        if key in kept or key not in allowed:
            continue
        folder = dest / rel
        try:
            if folder.is_dir() and not folder.is_symlink() and not any(folder.iterdir()):
                folder.rmdir()
        except OSError:
            pass


def _published_rels(dest: Path, journal: Mapping[str, object]) -> set[str]:
    """Relative paths this clone wrote, from the journal."""
    found: set[str] = set()
    rows = journal.get("published")
    if not isinstance(rows, list):
        return found
    for row in rows:
        if not isinstance(row, dict):
            continue
        rel = str(row.get("rel") or "")
        if rel:
            found.add(_path_key(rel, _volume_traits(dest)))
            continue
        path = Path(str(row.get("path") or ""))
        try:
            found.add(_path_key(path.relative_to(dest).as_posix(), _volume_traits(dest)))
        except ValueError:
            continue
    return found


def _extra_files(dest: Path, journal: Mapping[str, object]) -> list[str]:
    """Target files that are neither in the snapshot nor written by the clone."""
    traits = _volume_traits(dest)
    kept = {
        _path_key(str(row.get("rel") or ""), traits)
        for row in journal.get("files") or []
        if isinstance(row, dict)
    }
    written = _published_rels(dest, journal)
    extras: list[str] = []
    current, _bad = _walk_files(dest)
    for rel, _path in current:
        key = _path_key(rel, traits)
        if key in kept or key in written:
            continue
        extras.append(rel)
    return extras


def _restore_complete(
    dest: Path,
    journal: Mapping[str, object],
    written: set[str],
    traits: tuple[bool, bool],
) -> bool:
    """True when snapshot files are back and clone-only files are gone."""
    kept = {
        _path_key(str(row.get("rel") or ""), traits): str(row.get("sha256") or "")
        for row in journal.get("files") or []
        if isinstance(row, dict)
    }
    current, _bad = _walk_files(dest)
    seen: set[str] = set()
    for rel, path in current:
        key = _path_key(rel, traits)
        seen.add(key)
        if key in kept:
            if kept[key] and _hash_file(path) != kept[key]:
                return False
            continue
        if key in written:
            return False
    return all(key in seen for key in kept)


def _restore_snapshot(
    dest: Path,
    snapshot_id: str,
    written_rels: Sequence[str] | None = None,
    *,
    undo: bool = False,
) -> None:
    """Put the snapshotted target bytes back and remove files the write added."""
    journal = _load_journal(snapshot_id)
    if journal is None:
        raise LibraryError(UNDO_MISSING, 409)
    folder = snapshot_root() / snapshot_id / "files"
    traits = _volume_traits(dest)
    kept = {
        _path_key(str(row.get("rel") or ""), traits)
        for row in journal.get("files") or []
        if isinstance(row, dict)
    }
    written = (
        {_path_key(rel, traits) for rel in written_rels}
        if written_rels is not None
        else _published_rels(dest, journal)
    )
    current, _bad = _walk_files(dest)
    for rel, path in current:
        key = _path_key(rel, traits)
        if key in kept or key not in written:
            continue
        _refuse_link_chain(dest, path)
        try:
            path.unlink()
        except OSError as exc:
            raise LibraryError(RESTORE_LEFT, 409) from exc
    for row in journal.get("files") or []:
        if not isinstance(row, dict):
            continue
        rel = str(row.get("rel") or "")
        saved = folder / rel
        target = _dest_path(dest, rel)
        if target is None or not _is_file(saved):
            continue
        _copy_nofollow(saved, target, dest)
    created: list[str] | None
    if undo:
        raw = journal.get("after_dirs")
        created = [str(item) for item in raw] if isinstance(raw, list) else None
    else:
        created = _list_dirs(dest)
    _drop_empty_dirs(dest, journal, traits, created=created)
    if not _restore_complete(dest, journal, written, traits):
        raise LibraryError(RESTORE_LEFT, 409)


def _publish_one(
    source_file: Path,
    dest_file: Path,
    *,
    source_root: Path,
    dest_root: Path,
    rewrite: bool,
) -> str:
    """Copy one file through a partial, rewrite paths when asked, and hash-check.

    Returns:
        ``copied`` or ``failed``.
    """
    before = _hash_file(source_file)
    if before is None:
        return "failed"
    partial = dest_file.with_name(dest_file.name + ".cratecraft-partial")
    try:
        _copy_nofollow(source_file, partial, dest_root)
        after_source = _hash_file(source_file)
        copied_hash = _hash_file(partial)
        if after_source != before or copied_hash != before:
            if os.path.lexists(partial) and not _is_link(partial):
                partial.unlink()
            return "failed"
        if rewrite:
            data = partial.read_bytes()
            rewritten = rewrite_paths(data, source_root, dest_root)
            if rewritten != data:
                _refuse_link_chain(dest_root, partial)
                flags = os.O_WRONLY | os.O_TRUNC
                nofollow = getattr(os, "O_NOFOLLOW", 0)
                if nofollow:
                    flags |= nofollow
                fd = os.open(partial, flags)
                with os.fdopen(fd, "wb") as handle:
                    handle.write(rewritten)
        _refuse_link_chain(dest_root, dest_file)
        if os.path.lexists(dest_file) and _is_link(dest_file):
            raise LibraryError(TARGET_SHORTCUT, 409)
        os.replace(partial, dest_file)
    except LibraryError:
        raise
    except OSError:
        try:
            if os.path.lexists(partial) and not _is_link(partial):
                partial.unlink()
        except OSError:
            pass
        return "failed"
    if rewrite:
        expected = rewrite_paths(source_file.read_bytes(), source_root, dest_root)
        if _hash_file(dest_file) != _hash_bytes(expected):
            return "failed"
        if dest_file.suffix.casefold() in REWRITE_SUFFIXES or dest_file.name.casefold() == "database v2":
            snapshots.parse_serato_bytes(dest_file.read_bytes())
    else:
        if _hash_file(dest_file) != before:
            return "failed"
        if _hash_file(source_file) != before:
            return "failed"
    return "copied"


def apply(
    source: object,
    dest: object,
    *,
    mode: str = "clone",
    crates: object = None,
    playlists: object = None,
    confirm: bool = False,
    fingerprint: object = None,
    confirm_different: bool = False,
    serato_running: RunningFn | None = None,
    rekordbox_running: RunningFn | None = None,
) -> dict[str, object]:
    """Write the clone or selective copy onto the target stick.

    Preview when ``confirm`` is not true. The source stick is never written.
    """
    plan_report = preview(
        source, dest, mode=mode, crates=crates, playlists=playlists
    )
    if not confirm:
        return plan_report
    stick = _open_source(source)
    target = _open_dest(dest, stick)
    _require_apps(serato_running=serato_running, rekordbox_running=rekordbox_running)
    plan = _plan_files(
        stick,
        target,
        mode=mode,
        crates=_selected_names(crates),
        playlists=_selected_names(playlists),
    )
    if not isinstance(fingerprint, str) or not fingerprint:
        raise LibraryError(NEEDS_CONFIRM, 409)
    if fingerprint != plan.get("fingerprint"):
        raise LibraryError(FINGERPRINT, 409)
    free = plan.get("free_bytes")
    needed = int(plan.get("bytes") or 0)
    if isinstance(free, int) and needed > free:
        raise LibraryError(DEST_SPACE)
    if plan.get("different_library") is True and confirm_different is not True:
        raise LibraryError(DEST_LIBRARY, 409)
    _guard_plan_targets(target, plan)
    source_stamp = _tree_stamp(stick)
    library_stamp = _library_stamp()
    snapshot_id = _snapshot_target(target)
    copied = 0
    failed: list[dict[str, object]] = []
    published: list[tuple[Path, str, str]] = []
    written_rels: list[str] = []
    try:
        for item in plan["copy"] if isinstance(plan["copy"], list) else []:
            if not isinstance(item, dict):
                continue
            src = Path(str(item.get("source") or ""))
            dest_path = Path(str(item.get("dest") or ""))
            rel = str(item.get("rel") or "")
            if not stick_backup._under_base(stick, src):
                failed.append({"rel": item.get("rel"), "reason": "outside"})
                continue
            if not stick_backup._under_base(target, dest_path):
                failed.append({"rel": item.get("rel"), "reason": "outside"})
                continue
            result = _publish_one(
                src,
                dest_path,
                source_root=stick,
                dest_root=target,
                rewrite=item.get("rewrite") is True,
            )
            actual = _existing_spelling(target, rel) or rel
            if os.path.lexists(dest_path) and not _is_link(dest_path):
                written_rels.append(actual)
            if result != "copied":
                failed.append({"rel": item.get("rel"), "reason": "verify"})
                break
            digest = _hash_file(dest_path) or ""
            published.append((dest_path, digest, actual))
            copied += 1
        if failed or _tree_stamp(stick) != source_stamp or _library_stamp() != library_stamp:
            _restore_snapshot(target, snapshot_id, written_rels)
            raise LibraryError(VERIFY_FAILED, 409)
    except LibraryError:
        if snapshot_id:
            _restore_snapshot(target, snapshot_id, written_rels)
        raise
    except OSError as exc:
        _restore_snapshot(target, snapshot_id, written_rels)
        raise LibraryError(VERIFY_FAILED, 409) from exc
    _remember_published(snapshot_id, published, target)
    return _public_plan(
        stick,
        target,
        mode,
        plan,
        preview=False,
        written=True,
        copied=copied,
        verified=True,
        snapshot_id=snapshot_id,
        failed=failed,
    )


def _remember_published(
    snapshot_id: str,
    published: Sequence[tuple[Path, str, str]],
    dest: Path,
) -> None:
    """Record hashes of files this write published, for undo."""
    journal = _load_journal(snapshot_id)
    if journal is None:
        return
    journal["published"] = [
        {"path": str(path), "sha256": digest, "rel": rel}
        for path, digest, rel in published
    ]
    journal["after_dirs"] = _list_dirs(dest)
    path = snapshot_root() / snapshot_id / JOURNAL_NAME
    path.write_text(json.dumps(journal, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _tree_stamp(root: Path) -> list[tuple[str, int, str]]:
    """Relative path, size, and hash for every regular file under ``root``."""
    rows: list[tuple[str, int, str]] = []
    files, _bad = _walk_files(root)
    for rel, path in files:
        try:
            size = path.stat().st_size
        except OSError:
            size = -1
        rows.append((rel, size, _hash_file(path) or ""))
    return sorted(rows)


def _library_stamp() -> tuple[int, int] | None:
    """Size and mtime of the laptop library file, or None when it is absent."""
    master = Path(library.MASTER)
    try:
        if not master.is_file():
            return None
        stat = master.stat()
        return (stat.st_size, stat.st_mtime_ns)
    except OSError:
        return None


def undo(
    dest: object,
    snapshot_id: object,
    *,
    confirm: bool = False,
    confirm_extra: bool = False,
    serato_running: RunningFn | None = None,
    rekordbox_running: RunningFn | None = None,
) -> dict[str, object]:
    """Put the target stick back to the snapshot taken before the write."""
    target = _open_stick(dest, missing=DEST_MISSING)
    _refuse_unsafe_dest(target)
    if not isinstance(snapshot_id, str) or not snapshot_id:
        raise LibraryError(UNDO_MISSING, 409)
    journal = _load_journal(snapshot_id)
    if journal is None or str(journal.get("dest") or "") != str(target):
        raise LibraryError(UNDO_MISSING, 409)
    extras = _extra_files(target, journal)
    report = {
        "dest": str(target),
        "snapshot_id": snapshot_id,
        "preview": not confirm,
        "written": False,
        "verified": False,
        "extra_files": extras[:ROW_CAP],
        "extra_count": len(extras),
        "needs_confirm": bool(extras),
    }
    if not confirm:
        return report
    if extras and confirm_extra is not True:
        raise LibraryError(UNDO_EXTRA, 409)
    _require_apps(serato_running=serato_running, rekordbox_running=rekordbox_running)
    published = journal.get("published")
    if isinstance(published, list):
        for row in published:
            if not isinstance(row, dict):
                continue
            path = Path(str(row.get("path") or ""))
            digest = str(row.get("sha256") or "")
            if digest and _hash_file(path) != digest:
                raise LibraryError(UNDO_CHANGED, 409)
    _restore_snapshot(target, snapshot_id, undo=True)
    report["preview"] = False
    report["written"] = True
    report["verified"] = True
    return report


def action(
    payload: Mapping[str, object],
    *,
    serato_running: RunningFn | None = None,
    rekordbox_running: RunningFn | None = None,
) -> dict[str, object]:
    """Run one ``POST /api/stick-clone`` request."""
    kind = payload.get("action")
    if kind == "undo":
        return undo(
            payload.get("dest"),
            payload.get("snapshot_id"),
            confirm=payload.get("confirm") is True,
            confirm_extra=payload.get("confirm_extra") is True,
            serato_running=serato_running,
            rekordbox_running=rekordbox_running,
        )
    mode = "clone" if kind in (None, "preview", "clone") else "copy" if kind == "copy" else ""
    if kind == "preview":
        raw_mode = payload.get("mode")
        mode = str(raw_mode) if raw_mode in MODES else "clone"
        return preview(
            payload.get("source"),
            payload.get("dest"),
            mode=mode,
            crates=payload.get("crates"),
            playlists=payload.get("playlists"),
        )
    if kind in ("clone", "copy"):
        return apply(
            payload.get("source"),
            payload.get("dest"),
            mode=kind,
            crates=payload.get("crates"),
            playlists=payload.get("playlists"),
            confirm=payload.get("confirm") is True,
            fingerprint=payload.get("fingerprint"),
            confirm_different=payload.get("confirm_different") is True,
            serato_running=serato_running,
            rekordbox_running=rekordbox_running,
        )
    raise LibraryError("That action is not available.")


def main(argv: Sequence[str] | None = None) -> int:
    """Print a clone preview, or write with ``--clone`` / ``--copy``."""
    parser = argparse.ArgumentParser(
        description="Clone a gig USB to a second USB without writing the source."
    )
    parser.add_argument("source")
    parser.add_argument("dest")
    parser.add_argument("--clone", action="store_true")
    parser.add_argument("--copy", action="store_true")
    parser.add_argument("--crate", action="append", default=[])
    parser.add_argument("--playlist", action="append", default=[])
    parser.add_argument("--confirm", action="store_true")
    parser.add_argument("--fingerprint", default="")
    parser.add_argument("--confirm-different", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.clone or args.copy:
            result = apply(
                args.source,
                args.dest,
                mode="copy" if args.copy else "clone",
                crates=args.crate,
                playlists=args.playlist,
                confirm=args.confirm,
                fingerprint=args.fingerprint,
                confirm_different=args.confirm_different,
            )
        else:
            result = preview(args.source, args.dest, mode="clone")
    except LibraryError as exc:
        print(exc.message, file=sys.stderr)
        return 1
    json.dump(result, sys.stdout, indent=2, ensure_ascii=False)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
