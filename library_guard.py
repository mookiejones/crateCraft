"""Warn when the Serato library looks empty or moved.

The check reads a 16-byte header and the newest snapshot manifest. It does
not open the database. Restore and choosing a folder go through the
existing snapshot restore and the remembered library path, and only after
confirm.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path

MIN_CRATES = 4
MIN_DB = 8 * 1024
SEARCH_CAP = 20
SEARCH_DEPTH = 3
SQLITE_MAGIC = b"SQLite format 3\x00"

EMPTY = "Your library looks empty or moved."
UNREADABLE = "Couldn't read your library. Retry."
NO_SNAPSHOT = "There is no snapshot to compare."
NEEDS_CONFIRM = "Nothing is written until you confirm."
NO_DATABASE = "That folder has no library file to use."
DIFFERENT = "That folder looks like a different library, so it was not selected."
NOT_LATEST = "That snapshot is not the last good copy."
UNAVAILABLE = "That action is not available."

_EXCLUDED = frozenset({"export backups", "lexicon"})


def looks_different(live_size: int | None, snapshot_size: int) -> bool:
    """Return whether a folder's library file is a different library.

    Args:
        live_size: Size of that folder's ``master.sqlite``. None when the
            file is missing or a shortcut.
        snapshot_size: Size recorded for the open library's newest snapshot.
            Zero or less means there is nothing to compare.

    Returns:
        True when one file is more than twice the other. An exact double
        is the same library. A missing file is not a different library.
    """
    if live_size is None or snapshot_size <= 0:
        return False
    return live_size > 2 * snapshot_size or snapshot_size > 2 * live_size


def listed_crate_count(drives: object) -> int:
    """Count crate files recorded on internal drives in a snapshot.

    Args:
        drives: Drive records from a snapshot manifest. Records that are
            not objects are ignored.

    Returns:
        Unique crate names. When any record has role ``internal``, only
        those records count, including a record with no files. Otherwise
        every record counts. ``database V2`` is not a crate. Names that
        differ only by case count once.
    """
    if not isinstance(drives, list):
        return 0
    records = [item for item in drives if isinstance(item, dict)]
    internal = [item for item in records if item.get("role") == "internal"]
    chosen = internal if internal else records
    names: set[str] = set()
    for record in chosen:
        files = record.get("files")
        if not isinstance(files, list):
            continue
        for item in files:
            if not isinstance(item, dict):
                continue
            raw = item.get("path")
            if not isinstance(raw, str):
                continue
            base = _basename(raw)
            if _is_crate_filename(base):
                names.add(base.casefold())
    return len(names)


def report(
    master: Path | None = None,
    *,
    home: Path | None = None,
    volumes: Sequence[Path] | None = None,
) -> dict[str, object]:
    """Compare the open library with the newest snapshot.

    Args:
        master: ``master.sqlite`` to read. Defaults to the open library.
        home: Folder to search for another ``_Serato_`` directory. Defaults
            to the home directory. This is not the live crate folder.
        volumes: Extra folders to search. None scans attached volumes. An
            empty list scans only ``home``.

    Returns:
        Status ``offline``, ``unreadable``, ``no_snapshot``, ``empty``, or
        ``ok``, plus the snapshot, the live sizes, and any folders found.
        ``written`` is false. A folder search runs only for ``empty``.
    """
    master_path = _master_path(master)
    offline = _offline_volume(master_path)
    if offline is not None:
        return _attach(
            _body(
                "offline",
                f"The drive {offline.name} is not connected.",
                None,
                0,
                0,
                None,
                offline.name,
                [],
            ),
            None,
        )
    kind, size = _read_header(master_path)
    facts = _snapshot_facts(master_path)
    folder = _live_folder()
    mtime, mtime_ns = _folder_times(folder)
    crates = _count_live_crates(folder)
    if kind == "unreadable":
        status, message = "unreadable", UNREADABLE
    elif facts is None:
        status, message = "no_snapshot", NO_SNAPSHOT
    elif kind == "missing":
        status, message = "empty", EMPTY
    elif _sharp_drop(facts, size, crates, mtime_ns):
        status, message = "empty", EMPTY
    else:
        status, message = "ok", ""
    hits: list[dict[str, object]] = []
    if status == "empty":
        snap_size = 0 if facts is None else int(facts["database_size"])
        hits = _search(home, volumes, snap_size)
    return _attach(
        _body(
            status,
            message,
            _snapshot_json(facts),
            0 if kind == "missing" else size,
            crates,
            mtime,
            None,
            hits,
        ),
        folder,
    )


def action(
    payload: object,
    master: Path | None = None,
    *,
    home: Path | None = None,
    volumes: Sequence[Path] | None = None,
    serato: Path | None = None,
    store: object | None = None,
) -> dict[str, object]:
    """Restore the newest snapshot, remember a folder, or recreate parents.

    Args:
        payload: ``action`` is ``restore``, ``use-folder``, or
            ``recreate-parents``. ``confirm`` must be true before a change.
            ``snapshot_id`` selects the snapshot. ``path`` is the
            ``_Serato_`` folder to remember.
        master: Open library file. Defaults to the process library.
        home: Search root passed through to :func:`report`.
        volumes: Volume roots passed through to :func:`report`.
        serato: ``_Serato_`` folder to scan and repair. None uses the folder
            that holds ``master`` when that folder is a Serato library.
        store: Snapshot store to use. None opens one drive for ``serato``.
            Tests pass a store whose process check is quiet.

    Returns:
        The report with ``written`` false until confirm. After confirm, a
        restore result with ``written`` true, the remembered path, or the
        parent-crate result.

    Raises:
        LibraryError: The action is unknown, the folder shape is wrong,
            confirm would restore over a library that is not empty, the
            snapshot is not the newest, the folder is not this library,
            Serato is open, or a parent file already exists.
    """
    if not isinstance(payload, dict):
        _fail(UNAVAILABLE)
    kind = payload.get("action")
    if kind == "use-folder":
        folder = _folder_shape(payload.get("path"))
        if payload.get("confirm") is not True:
            return _needs_confirm(master, home=home, volumes=volumes)
        return _use_folder(folder, _master_path(master))
    if kind == "restore":
        if payload.get("confirm") is not True:
            return _needs_confirm(master, home=home, volumes=volumes)
        return _restore(payload.get("snapshot_id"), master, home=home, volumes=volumes)
    if kind == "recreate-parents":
        if payload.get("confirm") is not True:
            body = report(master, home=home, volumes=volumes)
            if serato is not None:
                body["orphans"] = _scan_folder(serato)
            body["written"] = False
            return body
        return _recreate_parents(
            master,
            home=home,
            volumes=volumes,
            serato=serato,
            store=store,
        )
    _fail(UNAVAILABLE)
    raise AssertionError("unreachable")


def _needs_confirm(
    master: Path | None,
    *,
    home: Path | None,
    volumes: Sequence[Path] | None,
) -> dict[str, object]:
    """Return the live report and say that confirm is still required.

    Args:
        master: Open library file.
        home: Search root.
        volumes: Volume roots.

    Returns:
        The report with ``written`` false and the confirm sentence.
    """
    body = report(master, home=home, volumes=volumes)
    body["written"] = False
    body["message"] = NEEDS_CONFIRM
    return body


def _restore(
    snapshot_id: object,
    master: Path | None,
    *,
    home: Path | None,
    volumes: Sequence[Path] | None,
) -> dict[str, object]:
    """Put the newest snapshot back when the library looks empty.

    Args:
        snapshot_id: Id the page asked to restore.
        master: Open library file.
        home: Search root.
        volumes: Volume roots.

    Returns:
        The restore result with ``written`` true.

    Raises:
        LibraryError: The drive is offline, the id is not the newest
            snapshot, or the library does not look empty.
    """
    import snapshots

    body = report(master, home=home, volumes=volumes)
    if body["status"] == "offline":
        _fail(UNAVAILABLE)
    master_path = _master_path(master)
    try:
        store = snapshots.SnapshotStore(master_path, recover=False)
        latest = _latest_id(store)
    except (OSError, snapshots.SnapshotError):
        _fail(NOT_LATEST)
    if latest is None or snapshot_id != latest:
        _fail(NOT_LATEST)
    if body["status"] != "empty":
        _fail(UNAVAILABLE)
    try:
        result = store.restore(snapshot_id)
    except snapshots.SnapshotError as exc:
        _fail(exc.message, exc.status)
    if not isinstance(result, dict):
        result = {"ok": True}
    else:
        result = dict(result)
    result["written"] = True
    return result


def _use_folder(folder: Path, master: Path) -> dict[str, object]:
    """Remember ``master.sqlite`` inside ``folder`` as the library.

    Args:
        folder: Directory named ``_Serato_``.
        master: Open library file, used only to read its snapshot size.

    Returns:
        ``written`` true, the absolute library path, and status ``ok``.

    Raises:
        LibraryError: The folder has no library file, or that file looks
            like a different library.
    """
    import app_config

    library_file = folder / "master.sqlite"
    try:
        if library_file.is_symlink() or not library_file.is_file():
            _fail(NO_DATABASE)
        live_size = library_file.stat().st_size
    except OSError:
        _fail(NO_DATABASE)
    facts = _snapshot_facts(master)
    snap_size = 0 if facts is None else int(facts["database_size"])
    if looks_different(live_size, snap_size):
        _fail(DIFFERENT)
    try:
        app_config.remember_library(library_file)
    except ValueError:
        _fail(NO_DATABASE)
    return {"written": True, "path": str(library_file.resolve()), "status": "ok"}


def _folder_shape(value: object) -> Path:
    """Return an absolute ``_Serato_`` directory.

    Args:
        value: Path string from the page.

    Returns:
        The folder.

    Raises:
        LibraryError: The path is empty, relative, a shortcut, the wrong
            name, or not a directory.
    """
    if not isinstance(value, str) or not value or "\x00" in value:
        _fail(UNAVAILABLE)
    folder = Path(value)
    if not folder.is_absolute():
        _fail(UNAVAILABLE)
    try:
        if folder.is_symlink() or not folder.is_dir():
            _fail(UNAVAILABLE)
    except OSError:
        _fail(UNAVAILABLE)
    if folder.name.casefold() != "_serato_":
        _fail(UNAVAILABLE)
    return folder


def _sharp_drop(
    facts: dict[str, object],
    live_size: int,
    live_crates: int,
    mtime_ns: int | None,
) -> bool:
    """Return whether the live library fell off the newest snapshot.

    Args:
        facts: Snapshot id, sizes, and crate count.
        live_size: Size of the live database file.
        live_crates: Crate files in the live ``_Serato_`` folder.
        mtime_ns: Nanosecond mtime of that folder, or None when it is missing.

    Returns:
        True when the crate count or the database is under half a snapshot
        that was large enough, or the folder's nanosecond mtime is strictly
        newer than the snapshot and fewer than two crates remain. Float
        seconds are not compared, because they round an equal timestamp
        into the future.
    """
    snap_crates = int(facts["crate_count"])
    snap_size = int(facts["database_size"])
    if snap_crates >= MIN_CRATES and live_crates < snap_crates / 2:
        return True
    if snap_size >= MIN_DB and live_size < snap_size / 2:
        return True
    created_ns = _created_ns(facts.get("created"))
    if (
        created_ns is not None
        and mtime_ns is not None
        and mtime_ns > created_ns
        and live_crates < 2
    ):
        return True
    return False


def _snapshot_facts(master: Path) -> dict[str, object] | None:
    """Read the newest snapshot manifest without rolling anything back.

    Args:
        master: Library file the snapshot sits beside.

    Returns:
        Id, created time, label, database size, and crate count. None when
        there is no snapshot or the store cannot be read.
    """
    import snapshots

    try:
        store = snapshots.SnapshotStore(master, recover=False)
        manifest = store._latest_manifest()
    except (OSError, snapshots.SnapshotError):
        return None
    if not isinstance(manifest, dict):
        return None
    snap_id = manifest.get("id")
    if not isinstance(snap_id, str) or not snap_id:
        try:
            rows = store.list_snapshots()
        except (OSError, snapshots.SnapshotError):
            return None
        if not rows:
            return None
        snap_id = rows[0].get("id")
        if not isinstance(snap_id, str) or not snap_id:
            return None
    label = manifest.get("label")
    if not isinstance(label, str) or not label.strip():
        reason = manifest.get("reason")
        label = reason if isinstance(reason, str) else ""
    created = manifest.get("created")
    database = manifest.get("database")
    master_info = database.get("master") if isinstance(database, dict) else None
    size = _size_of(master_info.get("size")) if isinstance(master_info, dict) else 0
    return {
        "id": snap_id,
        "created": created if isinstance(created, str) else "",
        "label": label,
        "database_size": size,
        "crate_count": listed_crate_count(manifest.get("drives")),
    }


def _latest_id(store: object) -> str | None:
    """Return the newest snapshot id on ``store``.

    Args:
        store: An open snapshot store.

    Returns:
        The id, or None when the store is empty.
    """
    manifest = store._latest_manifest()  # type: ignore[attr-defined]
    if isinstance(manifest, dict):
        snap_id = manifest.get("id")
        if isinstance(snap_id, str) and snap_id:
            return snap_id
    rows = store.list_snapshots()  # type: ignore[attr-defined]
    if not rows:
        return None
    snap_id = rows[0].get("id")
    if isinstance(snap_id, str) and snap_id:
        return snap_id
    return None


def _snapshot_json(facts: dict[str, object] | None) -> dict[str, object] | None:
    """Return the snapshot object the page reads.

    Args:
        facts: Values from the manifest, or None.

    Returns:
        The snapshot object, or None when there is no snapshot.
    """
    if facts is None:
        return None
    return {
        "id": facts["id"],
        "created": facts["created"],
        "label": facts["label"],
        "database_size": facts["database_size"],
        "crate_count": facts["crate_count"],
    }


def _body(
    status: str,
    message: str,
    snapshot: dict[str, object] | None,
    database_size: int,
    crate_count: int,
    serato_mtime: float | None,
    offline_drive: str | None,
    hits: list[dict[str, object]],
) -> dict[str, object]:
    """Assemble one guard report.

    Args:
        status: ``offline``, ``unreadable``, ``no_snapshot``, ``empty``, or ``ok``.
        message: Sentence for the page. Empty when the library looks fine.
        snapshot: Newest snapshot, or None.
        database_size: Live database size in bytes.
        crate_count: Live crate files.
        serato_mtime: Mtime of the live ``_Serato_`` folder, or None.
        offline_drive: Volume name when the library drive is unplugged.
        hits: Other ``_Serato_`` folders. Empty unless the status is ``empty``.

    Returns:
        The report. ``written`` is false.
    """
    return {
        "status": status,
        "message": message,
        "snapshot": snapshot,
        "live": {
            "database_size": database_size,
            "crate_count": crate_count,
            "serato_mtime": serato_mtime,
            "offline_drive": offline_drive,
        },
        "hits": hits,
        "written": False,
    }


def _read_header(path: Path) -> tuple[str, int]:
    """Classify the library file from its header.

    Args:
        path: ``master.sqlite`` path. It may be missing.

    Returns:
        ``missing``, ``unreadable``, or ``ok``, and the file size. A missing
        file is size 0. A shortcut is unreadable before the target is opened.
    """
    try:
        if path.is_symlink():
            return "unreadable", 0
        if not path.exists():
            return "missing", 0
        if not path.is_file():
            return "unreadable", 0
        size = path.stat().st_size
    except OSError:
        return "unreadable", 0
    try:
        with path.open("rb") as handle:
            header = handle.read(16)
    except OSError:
        return "unreadable", size
    if size == 0 or header != SQLITE_MAGIC:
        return "unreadable", size
    return "ok", size


def _count_live_crates(folder: Path) -> int:
    """Count crate files under the live ``_Serato_`` folder.

    Args:
        folder: The live crate folder.

    Returns:
        ``.crate`` and ``.scrate`` files. Shortcut files and shortcut
        directories are skipped. ``Export Backups`` and ``Lexicon`` are
        skipped. ``database V2`` is not a crate.
    """
    try:
        if folder.is_symlink() or not folder.is_dir():
            return 0
    except OSError:
        return 0
    count = 0
    for dirpath, dirnames, filenames in os.walk(folder, followlinks=False):
        kept: list[str] = []
        for name in dirnames:
            child = Path(dirpath) / name
            try:
                if child.is_symlink() or name.casefold() in _EXCLUDED:
                    continue
            except OSError:
                continue
            kept.append(name)
        dirnames[:] = kept
        for name in filenames:
            path = Path(dirpath) / name
            try:
                if path.is_symlink():
                    continue
            except OSError:
                continue
            if _is_crate_filename(name):
                count += 1
    return count


def _search(
    home: Path | None,
    volumes: Sequence[Path] | None,
    snapshot_size: int,
) -> list[dict[str, object]]:
    """Find nearby ``_Serato_`` folders.

    Args:
        home: Search root. None uses the home directory.
        volumes: Extra roots. None uses attached volumes.
        snapshot_size: Newest snapshot database size, for the different-library flag.

    Returns:
        Up to 20 folders. Each hit has the folder path, the library file
        size, the crate count, and whether it looks like a different library.
    """
    root = Path.home() if home is None else home
    roots = [root, root / "Documents", root / "Music", root / "Desktop"]
    if volumes is None:
        roots.extend(_volume_tops())
    else:
        roots.extend(volumes)
    skip = _live_skip()
    hits: list[dict[str, object]] = []
    seen: set[str] = set()

    def add(folder: Path) -> bool:
        try:
            if folder.is_symlink():
                return False
            key = str(folder.resolve())
        except OSError:
            return False
        if key == skip or key in seen:
            return False
        seen.add(key)
        library_file = folder / "master.sqlite"
        listed, compared = _hit_size(library_file)
        hits.append({
            "path": key,
            "size": listed,
            "crate_count": _count_live_crates(folder),
            "different_library": looks_different(compared, snapshot_size),
        })
        return len(hits) >= SEARCH_CAP

    def walk(directory: Path, depth: int) -> None:
        if len(hits) >= SEARCH_CAP:
            return
        try:
            if directory.is_symlink() or not directory.is_dir():
                return
        except OSError:
            return
        if directory.name.casefold() == "_serato_":
            if depth <= SEARCH_DEPTH:
                add(directory)
            return
        if depth >= SEARCH_DEPTH:
            return
        try:
            children = list(directory.iterdir())
        except OSError:
            return
        for child in children:
            if len(hits) >= SEARCH_CAP:
                return
            try:
                if child.is_symlink() or not child.is_dir():
                    continue
            except OSError:
                continue
            if child.name.casefold() == "_serato_":
                if depth + 1 <= SEARCH_DEPTH and add(child):
                    return
                continue
            walk(child, depth + 1)

    for start in roots:
        if len(hits) >= SEARCH_CAP:
            break
        walk(start, 0)
    return hits


def _hit_size(path: Path) -> tuple[int, int | None]:
    """Return the listed size and the size used for the different-library check.

    Args:
        path: ``master.sqlite`` inside a found folder.

    Returns:
        A listed size of 0 and a compare size of None when the file is
        missing or a shortcut. Otherwise the same byte size for both.
    """
    try:
        if path.is_symlink():
            return 0, None
        if not path.is_file():
            return 0, None
        size = path.stat().st_size
    except OSError:
        return 0, None
    return size, size


def _volume_tops() -> list[Path]:
    """Return attached volume roots for this operating system.

    Returns:
        Volume directories. Shortcut volumes are skipped.
    """
    if sys.platform == "darwin":
        return _child_dirs(Path("/Volumes"))
    if sys.platform == "win32":
        try:
            letters = os.listdrives()
        except AttributeError:
            return []
        return [Path(letter) for letter in letters]
    tops = _child_dirs(Path("/media")) + _child_dirs(Path("/mnt"))
    for user in _child_dirs(Path("/run/media")):
        tops.extend(_child_dirs(user))
    return tops


def _child_dirs(root: Path) -> list[Path]:
    """Return child directories of ``root``, skipping shortcuts.

    Args:
        root: Directory to list.

    Returns:
        Child directories. An unreadable root contributes nothing.
    """
    try:
        children = list(root.iterdir())
    except OSError:
        return []
    found: list[Path] = []
    for child in children:
        try:
            if child.is_symlink() or not child.is_dir():
                continue
        except OSError:
            continue
        found.append(child)
    return found


def _offline_volume(master: Path):
    """Return the unplugged volume that holds ``master``, if any.

    Args:
        master: Library path.

    Returns:
        The volume, or None when the path is on a connected drive.
    """
    import volumes

    return volumes.absent_volume(str(master))


def _live_folder() -> Path:
    """Return the live ``_Serato_`` folder.

    Returns:
        The folder named by the home-serato setting, or the usual Music folder.
    """
    import legacy_library

    return legacy_library.home_serato_folder()


def _live_skip() -> str:
    """Return the resolved live ``_Serato_`` path so search can skip it.

    Returns:
        The resolved path, or the path text when resolve fails.
    """
    folder = _live_folder()
    try:
        return str(folder.resolve())
    except OSError:
        return str(folder)


def _folder_times(folder: Path) -> tuple[float | None, int | None]:
    """Return the folder mtime in seconds and in nanoseconds.

    Args:
        folder: Live ``_Serato_`` folder.

    Returns:
        ``st_mtime`` and ``st_mtime_ns``, or ``(None, None)`` for a missing
        folder or a shortcut.
    """
    try:
        if folder.is_symlink() or not folder.exists():
            return None, None
        info = folder.stat()
        return info.st_mtime, info.st_mtime_ns
    except OSError:
        return None, None


def _master_path(master: Path | None) -> Path:
    """Return the library file to read.

    Args:
        master: Explicit path, or None for the process library.

    Returns:
        The path. The file may be missing.
    """
    if master is not None:
        return Path(master)
    import library

    return Path(library.MASTER)


def _created_epoch(value: object) -> float | None:
    """Parse a snapshot ``created`` timestamp.

    Args:
        value: Manifest timestamp.

    Returns:
        Seconds since the epoch, or None when the text is not that shape.
    """
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%S.%fZ")
    except ValueError:
        return None
    return parsed.replace(tzinfo=timezone.utc).timestamp()


def _created_ns(value: object) -> int | None:
    """Return a snapshot ``created`` time as integer nanoseconds.

    Args:
        value: Manifest timestamp.

    Returns:
        Nanoseconds since the epoch, or None when the text is not that shape.
        The same rounding as a folder ``utime`` so an equal stamp compares equal.
    """
    epoch = _created_epoch(value)
    if epoch is None:
        return None
    return int(round(epoch * 1_000_000_000))


def _size_of(value: object) -> int:
    """Return a byte size, or 0 when the value is not a positive integer.

    Args:
        value: Manifest size field.

    Returns:
        The size. Booleans and negative numbers are 0.
    """
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return 0
    return value


def _basename(path: str) -> str:
    """Return the file name from a snapshot path.

    Args:
        path: Relative path using either slash.

    Returns:
        The last path segment.
    """
    return path.replace("\\", "/").rsplit("/", 1)[-1]


def _is_crate_filename(name: str) -> bool:
    """Return whether ``name`` is a crate or a smart crate.

    Args:
        name: File name, not a directory.

    Returns:
        True for ``.crate`` and ``.scrate``.
    """
    folded = name.casefold()
    return folded.endswith(".scrate") or folded.endswith(".crate")


def _attach(body: dict[str, object], folder: Path | None) -> dict[str, object]:
    """Add the orphan scan to a report.

    Args:
        body: Guard report. ``written`` is left as it is.
        folder: Live ``_Serato_`` folder. None, a shortcut, or a missing
            folder records an empty scan.

    Returns:
        The same report with ``orphans``.
    """
    body["orphans"] = _scan_folder(folder)
    return body


def _scan_folder(folder: Path | None) -> dict[str, object]:
    """Scan one folder for hidden subcrates.

    Args:
        folder: ``_Serato_`` folder, or None.

    Returns:
        The scan. A folder that cannot be read is an empty scan.
    """
    import orphan_parents

    if folder is None:
        return orphan_parents.empty()
    try:
        if folder.is_symlink() or not folder.is_dir():
            return orphan_parents.empty()
    except OSError:
        return orphan_parents.empty()
    return orphan_parents.scan(folder)


def _write_root(master: Path, serato: Path | None) -> Path:
    """Return the ``_Serato_`` folder a parent repair may write.

    Args:
        master: Library file.
        serato: Explicit folder. None derives it from ``master``.

    Returns:
        The folder. A test library that is not inside ``_Serato_`` and does
        not pass ``serato`` is refused, so the home library is not written.

    Raises:
        LibraryError: The folder cannot be chosen.
    """
    if serato is not None:
        return Path(serato)
    parent = master.parent
    try:
        if parent.name.casefold() == "_serato_" or (parent / "Subcrates").is_dir():
            return parent
    except OSError:
        pass
    import library

    try:
        if master.resolve() == Path(library.MASTER).resolve():
            return _live_folder()
    except OSError:
        pass
    _fail("That folder has no Subcrates directory to repair.")
    raise AssertionError("unreachable")


def _orphan_store(master: Path, folder: Path) -> object:
    """Open a snapshot store for the one folder being repaired.

    Args:
        master: Library file. The snapshot directory is beside this file,
            not inside ``folder`` unless ``master`` already lives there.
        folder: ``_Serato_`` folder whose crate files the snapshot must include.

    Returns:
        A store that recovers nothing on open.
    """
    import snapshots

    spec = snapshots.DriveSpec(
        drive_id="orphan-parents",
        label="Library",
        serato_root=folder,
        music_root=folder.parent,
        role="internal",
        present=True,
    )
    return snapshots.SnapshotStore(master, [spec], recover=False)


def _undo_exact(store: object, snapshot_id: str) -> None:
    """Put the pre-fix snapshot back, including removal of new files.

    Args:
        store: Store that saved ``snapshot_id``.
        snapshot_id: Snapshot taken before the parent files were written.

    Raises:
        LibraryError: The exact restore failed.
    """
    import snapshots

    try:
        store.restore(snapshot_id, exact=True, exact_confirm=True)  # type: ignore[attr-defined]
    except snapshots.SnapshotError as exc:
        raise library_error(exc.message, exc.status) from exc


def library_error(message: str, status: int = 400) -> BaseException:
    """Build a library error without importing ``library`` at module load.

    Args:
        message: Sentence the page shows.
        status: HTTP status.

    Returns:
        The error. Callers raise it.
    """
    import library

    return library.LibraryError(message, status)


def _recreate_parents(
    master: Path | None,
    *,
    home: Path | None,
    volumes: Sequence[Path] | None,
    serato: Path | None,
    store: object | None,
) -> dict[str, object]:
    """Write missing empty parent crates after a snapshot.

    A parent that already exists, including a shortcut, is refused before
    the snapshot. Serato must be quit. The child file is not changed. A
    read-back that does not match undoes the write with an exact restore,
    because a keep-later restore would leave the new file.

    Args:
        master: Open library file.
        home: Search root for the report.
        volumes: Volume roots for the report.
        serato: Folder to repair. None derives it from ``master``.
        store: Snapshot store. None opens one for this folder.

    Returns:
        The report. ``written`` is true only after the new files read back.
        ``snapshot_id`` is the snapshot taken before the write.

    Raises:
        LibraryError: Serato is open, a parent already exists, or the
            read-back failed. A failed read-back is raised after the undo.
    """
    import drive_crates
    import library
    import orphan_parents
    import snapshots

    master_path = _master_path(master)
    folder = _write_root(master_path, serato)
    found = orphan_parents.scan(folder)
    stubs = found["stubs"]
    if not isinstance(stubs, list) or not stubs:
        body = report(master, home=home, volumes=volumes)
        body["orphans"] = found
        body["written"] = False
        return body
    for rel in stubs:
        if not isinstance(rel, str):
            _fail(orphan_parents.PARENT_EXISTS)
        target = folder / rel
        try:
            if target.exists() or target.is_symlink():
                _fail(orphan_parents.PARENT_EXISTS)
        except OSError as exc:
            raise library_error(orphan_parents.PARENT_EXISTS) from exc
    children: dict[str, bytes] = {}
    rows = found["orphans"]
    if isinstance(rows, list):
        for row in rows:
            if not isinstance(row, dict):
                continue
            rel = row.get("path")
            if not isinstance(rel, str):
                continue
            path = folder / rel
            try:
                if path.is_symlink() or not path.is_file():
                    continue
                children[rel] = path.read_bytes()
            except OSError as exc:
                raise library_error("That crate file could not be read, so nothing was written.") from exc
    owned = store if store is not None else _orphan_store(master_path, folder)
    try:
        running = bool(owned.serato_running())  # type: ignore[attr-defined]
    except Exception as exc:
        raise library_error("Could not tell whether Serato is open, so nothing was written.") from exc
    if running:
        _fail(snapshots.SERATO_RUNNING_MESSAGE)
    try:
        info = owned.take("manual", "Checkpoint before recreating parent crates.")  # type: ignore[attr-defined]
    except snapshots.SnapshotError as exc:
        raise library_error(exc.message, exc.status) from exc
    pre_id = str(info["id"])
    try:
        drive_crates.write_empty_stubs(folder, [rel for rel in stubs if isinstance(rel, str)])
        expected = drive_crates._crate_bytes([])
        for rel in stubs:
            if not isinstance(rel, str) or (folder / rel).read_bytes() != expected:
                raise library_error(orphan_parents.READBACK)
        for rel, before in children.items():
            if (folder / rel).read_bytes() != before:
                raise library_error(orphan_parents.READBACK)
    except library.LibraryError:
        _undo_exact(owned, pre_id)
        raise
    except (OSError, drive_crates.CratePlaceError) as exc:
        _undo_exact(owned, pre_id)
        message = exc.message if isinstance(exc, drive_crates.CratePlaceError) else orphan_parents.READBACK
        raise library_error(message) from exc
    body = report(master, home=home, volumes=volumes)
    body["orphans"] = orphan_parents.scan(folder)
    body["written"] = True
    body["snapshot_id"] = pre_id
    return body


def _fail(message: str, status: int = 400) -> None:
    """Raise a library error for ``message``.

    Args:
        message: Sentence the page shows.
        status: HTTP status. Defaults to 400.

    Raises:
        LibraryError: Always.
    """
    import library

    raise library.LibraryError(message, status)
