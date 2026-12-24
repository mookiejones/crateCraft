"""Compare an already-exported stick with the current Serato crates.

Read-only. The stick is not written or formatted, and the Serato
library is not written. The dated report is ``stick-checks.json`` beside
settings. ``gig_checklist`` must not import this module. It reads that
file on its own.
"""

from __future__ import annotations

import json
import os
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

import app_config
import drive_check
import library
import loss_codes
import stick_health
import volumes


REPORT_NAME = "stick-checks.json"
REPORT_CAP = 40
_CHECKED = "checked"
_NOT_CHECKED = "not_checked"
_TARGETS = {
    "export_pdb": "export.pdb",
    "onelibrary": "OneLibrary",
    "serato": "_Serato_",
}
_UNIX_SECONDS = 1_000_000_000
_UNIX_MILLIS = 10_000_000_000


def check(drive: str, space: str, *, filesystem: str | None = None) -> dict[str, object]:
    """Compare one stick with the crates in one space.

    Args:
        drive: Stick directory. A missing or relative path is refused.
        space: Library space name. Must be one of ``library.ALLOWED_SPACES``.
        filesystem: Filesystem name for the 4 GB FAT check. None detects it.
            Detection is read-only.

    Returns:
        The live report. ``coverage`` is ``checked`` or ``not_checked``.
        ``passed`` is false whenever coverage is ``not_checked``. ``crates``
        lists tracks that are not on the stick. The saved file keeps only
        the dated-report contract.

    Raises:
        library.LibraryError: The stick is missing, the space is unknown,
            the stick cannot be listed, or the library file is missing.
    """
    root = _drive_root(drive)
    if space not in library.ALLOWED_SPACES:
        raise library.LibraryError("That space is not available here.")
    names = _stick_names(root)
    export_mtime = _export_mtime(root)
    fs = filesystem if filesystem is not None else drive_check.detect_filesystem(Path(root))
    crates = _crates(space, names, export_mtime, fs)
    coverage, passed = _coverage(root)
    missing_count = sum(len(crate["missing"]) for crate in crates)
    target = ""
    for item_id in stick_health.COVERAGE_IDS:
        if coverage[item_id] == _CHECKED:
            target = _TARGETS[item_id]
            break
    row = {
        "id": uuid.uuid4().hex,
        "checked_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "stick": drive.strip(),
        "target": target,
        "missing_count": missing_count,
        "coverage": coverage,
    }
    _save(row)
    return {
        **row,
        "passed": passed,
        "crates": crates,
    }


def _drive_root(drive: str) -> str:
    """Return the stick directory, or refuse a path that is not a drive.

    Args:
        drive: Caller-supplied path.

    Returns:
        The normalized directory. ``..`` is collapsed before the prefix
        check, and the result must stay on one filesystem root.

    Raises:
        library.LibraryError: The path is blank, relative, or not a directory.
    """
    text = drive.strip()
    if not text:
        raise library.LibraryError("Choose a stick to compare.")
    if "\x00" in text or not os.path.isabs(text):
        raise library.LibraryError("That drive is not connected.")
    normalized = _anchored(text)
    if normalized is None:
        raise library.LibraryError("That drive is not connected.")
    # realpath collapses ".." before the prefix check.
    if not normalized.startswith(_filesystem_prefix(normalized)):
        raise library.LibraryError("That drive is not connected.")
    try:
        present = os.path.isdir(normalized)
    except OSError as exc:
        raise library.LibraryError("That drive is not connected.") from exc
    if not present:
        raise library.LibraryError("That drive is not connected.")
    return normalized


def _anchored(path: str) -> str | None:
    """Normalize one path and keep it only under a filesystem root.

    Args:
        path: Absolute path. A null byte is already refused.

    Returns:
        The normalized path, or None when it cannot be used. ``realpath``
        collapses ``..`` before the prefix check.
    """
    try:
        normalized = os.path.normpath(os.path.realpath(path))
    except (OSError, ValueError):
        return None
    prefix = _filesystem_prefix(normalized)
    if not prefix or not normalized.startswith(prefix):
        return None
    return normalized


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
        full = os.path.normpath(candidate)
    except (OSError, ValueError):
        return None
    if full == root or full.startswith(root + os.sep):
        return full
    return None


def _stick_names(root: str) -> set[str]:
    """Return the case-folded file names on the stick.

    Args:
        root: Normalized stick directory.

    Returns:
        File names only. Directory names are not tracks. Symlinks are not
        followed. A directory that cannot be listed is skipped.

    Raises:
        library.LibraryError: The stick root itself cannot be listed.
    """
    base = _anchored(root)
    if base is None or not base.startswith(_filesystem_prefix(base)):
        raise library.LibraryError("That stick could not be read.")
    try:
        os.listdir(base)
    except OSError as exc:
        raise library.LibraryError("That stick could not be read.") from exc
    found: set[str] = set()
    for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
        kept: list[str] = []
        for dirname in dirnames:
            child = _under(base, os.path.join(dirpath, dirname))
            if child is None or not child.startswith(base + os.sep) or os.path.islink(child):
                continue
            kept.append(dirname)
        dirnames[:] = kept
        for filename in filenames:
            if filename.startswith("."):
                continue
            file = _under(base, os.path.join(dirpath, filename))
            if file is None or not file.startswith(base + os.sep) or os.path.islink(file):
                continue
            found.add(filename.casefold())
    return found


def _crates(
    space: str,
    names: set[str],
    export_mtime: float | None,
    filesystem: str | None,
) -> list[dict[str, object]]:
    """Read user crates and classify tracks that are not on the stick.

    Args:
        space: Allowed space name.
        names: Case-folded file names present on the stick.
        export_mtime: Newest export artifact mtime, or None.
        filesystem: Filesystem name for the FAT size check.

    Returns:
        One object per user crate. The space root is not a crate.

    Raises:
        library.LibraryError: The library file does not exist.
    """
    with closing(library.read_conn()) as conn:
        space_id = conn.execute("SELECT id FROM space WHERE name = ?", (space,)).fetchone()
        if space_id is None:
            return []
        sid = int(space_id["id"])
        membership = _membership(conn)
        assets = _assets(conn, sid)
        crates: list[dict[str, object]] = []
        for crate in _crate_rows(conn, sid):
            missing: list[dict[str, str]] = []
            for asset_id in membership.get(int(crate["id"]), []):
                asset = assets.get(asset_id)
                if asset is None:
                    continue
                label = _file_label(asset)
                if label and label.casefold() in names:
                    continue
                missing.append(
                    {
                        "track": _track_label(asset, label),
                        "path": asset["path"],
                        "code": _reason(asset, export_mtime, filesystem),
                    }
                )
            crates.append({"name": str(crate["name"] or "Crate"), "missing": missing})
        return crates


def _crate_rows(conn: sqlite3.Connection, space_id: int) -> list[sqlite3.Row]:
    """Return user crates in one space.

    Args:
        conn: Open read-only connection.
        space_id: Space primary key.

    Returns:
        Crates whose type is not the space root. Ordered by list order
        when that column exists.
    """
    columns = _columns(conn, "container")
    if "name" not in columns or "type" not in columns:
        return []
    order = "list_order, id" if "list_order" in columns else "id"
    return list(
        conn.execute(
            f"SELECT id, name FROM container WHERE space_id = ? AND type != 0 ORDER BY {order}",
            (space_id,),
        )
    )


def _assets(conn: sqlite3.Connection, space_id: int) -> dict[int, dict[str, object]]:
    """Return assets that belong to one space.

    Args:
        conn: Open read-only connection.
        space_id: Space primary key.

    Returns:
        Asset id to the fields the check classifies. A database without
        ``space_asset`` yields nothing.
    """
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if "asset" not in tables or "space_asset" not in tables:
        return {}
    columns = _columns(conn, "asset")
    wanted = ("file_name", "portable_id", "file_size", "time_added", "name")
    selected = ["id"] + [name for name in wanted if name in columns]
    rows = conn.execute(
        f"""
        SELECT {", ".join(f"a.{name}" for name in selected)}
        FROM asset a
        JOIN space_asset sa ON sa.asset_id = a.id
        WHERE sa.space_id = ?
        """,
        (space_id,),
    )
    found: dict[int, dict[str, object]] = {}
    for row in rows:
        asset_id = _optional_int(row["id"])
        if asset_id is None:
            continue
        path = str(row["portable_id"] or "") if "portable_id" in selected else ""
        file_name = str(row["file_name"] or "") if "file_name" in selected else ""
        found[asset_id] = {
            "path": path,
            "file_name": file_name,
            "title": str(row["name"] or "") if "name" in selected else "",
            "size": _optional_int(row["file_size"]) if "file_size" in selected else None,
            "time_added": row["time_added"] if "time_added" in selected else None,
        }
    return found


def _membership(conn: sqlite3.Connection) -> dict[int, list[int]]:
    """Read crate membership from whichever columns this database has.

    Args:
        conn: Open read-only connection.

    Returns:
        Crate id to asset ids. A live Serato library links
        ``container_asset`` through ``location_container``. The test schema
        also stores ``container_id`` on the membership row. Both are read.
    """
    found: dict[int, list[int]] = {}

    def add(crate_id: object, asset_id: object) -> None:
        crate = _optional_int(crate_id)
        asset = _optional_int(asset_id)
        if crate is None or asset is None:
            return
        bucket = found.setdefault(crate, [])
        if asset not in bucket:
            bucket.append(asset)

    columns = _columns(conn, "container_asset")
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if "location_container_id" in columns and "location_container" in tables:
        for row in conn.execute(
            """
            SELECT lc.container_id AS crate_id, ca.asset_id
            FROM container_asset ca
            JOIN location_container lc ON lc.id = ca.location_container_id
            """
        ):
            add(row["crate_id"], row["asset_id"])
    if "container_id" in columns:
        for row in conn.execute("SELECT container_id, asset_id FROM container_asset"):
            add(row["container_id"], row["asset_id"])
    return found


def _reason(
    asset: dict[str, object],
    export_mtime: float | None,
    filesystem: str | None,
) -> str:
    """Classify one track that is not on the stick.

    Args:
        asset: Path, size, and time added.
        export_mtime: Newest export artifact mtime, or None.
        filesystem: Filesystem name for the FAT size check.

    Returns:
        One code from ``loss_codes.CODES``. An unsafe name is decided
        before an offline drive or a missing file.
    """
    path = str(asset["path"])
    size = asset["size"] if isinstance(asset["size"], int) else None
    if loss_codes.name_unsupported(path) or loss_codes.size_unsupported(size, filesystem):
        return loss_codes.FORMAT_UNSUPPORTED
    if volumes.absent_volume(path) is not None:
        return loss_codes.SOURCE_OFFLINE
    on_disk, mtime = _on_disk(path)
    if not on_disk:
        return loss_codes.FILE_MISSING
    added = _epoch(asset["time_added"])
    if export_mtime is not None and (
        (mtime is not None and mtime > export_mtime)
        or (added is not None and added > export_mtime)
    ):
        return loss_codes.ADDED_AFTER_EXPORT
    return loss_codes.NOT_ON_STICK


def _on_disk(path: str) -> tuple[bool, float | None]:
    """Return whether an absolute stored path is a file, and its mtime.

    Args:
        path: Stored path.

    Returns:
        False and None for a relative path, a missing file, or a path
        that cannot be stated. The mtime is seconds.
    """
    if not path or not Path(path).is_absolute():
        return False, None
    file = Path(path)
    try:
        if not file.is_file():
            return False, None
        return True, file.stat().st_mtime
    except OSError:
        return False, None


def _epoch(value: object) -> float | None:
    """Return a Unix timestamp, or None when the value is not one.

    Args:
        value: ``time_added`` from the library. Milliseconds are scaled.

    Returns:
        Seconds, or None for a missing or pre-2001 value. The fixture
        seeds small integers that are not export times.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if number > _UNIX_MILLIS:
        number /= 1000
    if number < _UNIX_SECONDS:
        return None
    return number


def _file_label(asset: dict[str, object]) -> str:
    """Return the file name used to match the stick.

    Args:
        asset: Asset fields.

    Returns:
        ``file_name`` when it is set, otherwise the last path component.
    """
    file_name = str(asset["file_name"] or "")
    if file_name:
        return file_name
    path = str(asset["path"] or "").replace("\\", "/")
    return path.rsplit("/", 1)[-1]


def _track_label(asset: dict[str, object], file_name: str) -> str:
    """Return the name shown for one missing track.

    Args:
        asset: Asset fields.
        file_name: File name already chosen for the stick match.

    Returns:
        The title when the library has one, otherwise the file name.
    """
    title = str(asset["title"] or "").strip()
    return title or file_name


def _coverage(root: str) -> tuple[dict[str, str], dict[str, bool]]:
    """Look for export.pdb, OneLibrary, and ``_Serato_``.

    Args:
        root: Normalized stick directory.

    Returns:
        Coverage words and a passed map. Absent is ``not_checked`` and
        not passed. Unreadable is ``checked`` and not passed. A readable
        artifact is ``checked`` and passed. Passed is never true for
        ``not_checked``.
    """
    export = _file_item(root, ("PIONEER", "rekordbox", "export.pdb"))
    library_item = _file_item(root, ("PIONEER", "rekordbox", "exportLibrary.db"))
    if library_item[0] == _NOT_CHECKED:
        folder = _child(root, ("OneLibrary",))
        if folder is not None and _under(root, folder) is not None:
            library_item = _dir_item(root, folder)
    serato = _dir_item(root, _child(root, ("_Serato_",)))
    items = {
        "export_pdb": export,
        "onelibrary": library_item,
        "serato": serato,
    }
    coverage = {item_id: items[item_id][0] for item_id in stick_health.COVERAGE_IDS}
    passed = {
        item_id: items[item_id][1] if coverage[item_id] == _CHECKED else False
        for item_id in stick_health.COVERAGE_IDS
    }
    return coverage, passed


def _file_item(root: str, parts: tuple[str, ...]) -> tuple[str, bool]:
    """Classify one file artifact.

    Args:
        root: Normalized stick directory.
        parts: Case-insensitive path under the stick.

    Returns:
        ``not_checked`` when the file is absent or a symlink.
        ``checked`` and not passed when it cannot be read.
        ``checked`` and passed when a byte can be read.
    """
    found = _kept(root, _child(root, parts))
    if found is None or os.path.islink(found) or not os.path.isfile(found):
        return _NOT_CHECKED, False
    try:
        with open(found, "rb") as handle:
            handle.read(1)
    except OSError:
        return _CHECKED, False
    return _CHECKED, True


def _dir_item(root: str, found: str | None) -> tuple[str, bool]:
    """Classify one directory artifact.

    Args:
        root: Normalized stick directory.
        found: Directory, or None when the lookup missed.

    Returns:
        ``not_checked`` when it is absent or not a directory.
        ``checked`` and not passed when it cannot be listed.
        ``checked`` and passed when it can be listed.
    """
    found = _kept(root, found)
    if found is None or os.path.islink(found) or not os.path.isdir(found):
        return _NOT_CHECKED, False
    try:
        os.listdir(found)
    except OSError:
        return _CHECKED, False
    return _CHECKED, True


def _kept(root: str, found: str | None) -> str | None:
    """Return ``found`` when it is still inside the stick.

    Args:
        root: Normalized stick directory.
        found: A path from a child lookup.

    Returns:
        The path, or None when it is missing or leaves the stick.
        ``normpath`` collapses ``..`` before the prefix check.
    """
    if found is None:
        return None
    full = _under(root, found)
    if full is None or not (full == root or full.startswith(root + os.sep)):
        return None
    return full


def _child(root: str, parts: tuple[str, ...]) -> str | None:
    """Find a case-insensitive path under the stick.

    Args:
        root: Normalized stick directory.
        parts: Path components. Each part is one name, not a user path.

    Returns:
        The match, or None when a component is missing or cannot be listed.
    """
    current = _anchored(root)
    if current is None or not current.startswith(_filesystem_prefix(current)):
        return None
    for part in parts:
        if not part or part in {".", ".."} or "/" in part or "\\" in part or "\x00" in part:
            return None
        try:
            names = os.listdir(current)
        except OSError:
            return None
        match = next((name for name in names if name.casefold() == part.casefold()), None)
        if match is None:
            return None
        found = os.path.normpath(os.path.join(current, match))
        # normpath collapses ".." before the prefix check.
        if not found.startswith(current + os.sep) or os.path.islink(found):
            return None
        current = found
    return current


def _export_mtime(root: str) -> float | None:
    """Return the newest mtime among the export artifacts.

    Args:
        root: Normalized stick directory.

    Returns:
        Seconds, or None when none of the artifacts exist. Candidates are
        ``export.pdb``, ``exportLibrary.db``, the ``_Serato_`` directory,
        and ``database V2`` inside it.
    """
    times: list[float] = []
    for parts in (
        ("PIONEER", "rekordbox", "export.pdb"),
        ("PIONEER", "rekordbox", "exportLibrary.db"),
        ("_Serato_",),
        ("_Serato_", "database V2"),
    ):
        found = _kept(root, _child(root, parts))
        if found is None or os.path.islink(found):
            continue
        try:
            times.append(os.stat(found).st_mtime)
        except OSError:
            continue
    if not times:
        return None
    return max(times)


def _save(row: dict[str, object]) -> None:
    """Prepend one dated report beside settings.

    Args:
        row: Contract fields only. Crates and passed are not stored.

    The file holds at most ``REPORT_CAP`` reports, newest first.
    A corrupt file is replaced by this report.
    """
    directory = app_config.config_dir()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / REPORT_NAME
    reports = [row, *_load(path)][:REPORT_CAP]
    payload = json.dumps({"reports": reports}, indent=2) + "\n"
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(payload, encoding="utf-8")
    os.replace(temporary, path)


def _load(path: Path) -> list[dict[str, object]]:
    """Read saved reports.

    Args:
        path: ``stick-checks.json``.

    Returns:
        Report objects. Empty when the file is missing or not that contract.
    """
    if not path.is_file():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeError):
        return []
    if not isinstance(payload, dict):
        return []
    reports = payload.get("reports")
    if not isinstance(reports, list):
        return []
    return [item for item in reports if isinstance(item, dict)]


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    """Return column names for one table.

    Args:
        conn: Open connection.
        table: Table name. Not caller input.

    Returns:
        Column names. Empty when the table is missing.
    """
    try:
        rows = conn.execute(f"PRAGMA table_info({table})")
    except sqlite3.Error:
        return set()
    return {str(row[1]) for row in rows}


def _optional_int(value: object) -> int | None:
    """Return an int, or None when the value is empty.

    Args:
        value: SQLite value.

    Returns:
        The integer, or None.
    """
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value)
    return None
