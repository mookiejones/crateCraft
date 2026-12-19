#!/usr/bin/env python3
"""Compare Serato crates with the legacy files Engine DJ reads (#551).

Engine DJ's Serato import reads ``_Serato_/Subcrates`` ``.crate`` files and
``database V2``. This module lists crates in ``master.sqlite`` that are
missing or stale in those files. A confirmed repair rebuilds only those
files. ``master.sqlite`` is the source of truth and is not written.

Whether Serato 4 or 5 still writes those legacy files for a new crate is
unverified. This check does not launch Serato and does not claim a cause.
Only a crate that already exists in ``master.sqlite`` is written, so a
later Serato launch should not delete the file as unknown (#82).
"""

from __future__ import annotations

import hashlib
import sqlite3
from collections.abc import Mapping, Sequence
from pathlib import Path

import drive_crates
import gig_check
import legacy_library
import library
import snapshots
import volumes
import xattr_publish
from library import LibraryError

UNVERIFIED = (
    "Whether Serato 4 or 5 still writes these legacy files for a new crate "
    "is unverified. This check compares the files Engine DJ's Serato import "
    "reads. It does not launch Serato."
)
READBACK = "The rebuilt legacy files did not match the library, so they were put back."
MASTER_CHANGED = "The library database changed during the repair, so the files were put back."
_ACTIONS = frozenset({"preview", "apply", "undo"})
_PREIMAGE_MISSING = "The pre-write snapshot is missing."


def _norm(path: str) -> str:
    """Return a crate path with forward slashes and no leading slash.

    Args:
        path: Stored portable id or a path read from a crate file.

    Returns:
        The comparable path. An empty input stays empty.
    """
    text = path.replace("\\", "/").strip()
    while text.startswith("/"):
        text = text[1:]
    return text


def _home_path(portable: str) -> str:
    """Return the path a home ``.crate`` file stores for one track.

    Args:
        portable: ``asset.portable_id``.

    Returns:
        A forward-slash path. A Windows drive letter is dropped.
    """
    text = portable.replace("\\", "/")
    if len(text) >= 2 and text[1] == ":":
        text = text[2:]
    return _norm(text)


def _drive_path(portable: str, root: Path) -> str:
    """Return the path a drive crate stores, or empty when the track is elsewhere.

    Args:
        portable: Stored track path.
        root: The drive's ``_Serato_`` folder. The drive root is its parent.

    Returns:
        Path relative to the drive, or ``""``.
    """
    volume = volumes.external_volume(portable)
    if volume is None:
        return ""
    drive = root.parent
    try:
        if Path(volume.root).resolve() != drive.resolve():
            return ""
    except OSError:
        return ""
    return _norm(drive_crates._relative(portable, volume))  # pyright: ignore[reportPrivateUsage]


def _roots() -> list[dict[str, object]]:
    """Return the ``_Serato_`` folders this compare reads.

    The home folder is always included, even when it is missing, so a
    crate with no legacy file is listed. Mounted drives that already have
    a ``_Serato_`` folder are included. An unplugged drive is left out
    and is not treated as a missing crate file. A shortcut is not followed.

    Returns:
        Dicts with ``label``, ``path``, and ``role``.
    """
    found: list[dict[str, object]] = []
    home = legacy_library.home_serato_folder()
    found.append({"label": "Music", "path": home, "role": "internal"})
    seen = {str(home)}
    try:
        home_resolved = str(home.resolve()) if home.exists() else str(home)
    except OSError:
        home_resolved = str(home)
    seen.add(home_resolved)
    for spec in snapshots.discover_drives():
        root = spec.serato_root
        if root is None or spec.role != "external" or not spec.present:
            continue
        if root.is_symlink() or not root.is_dir():
            continue
        key = str(root)
        try:
            key = str(root.resolve())
        except OSError:
            pass
        if key in seen or str(root) in seen:
            continue
        seen.add(key)
        found.append({"label": spec.label, "path": root, "role": "external"})
    return found


def _members(conn: sqlite3.Connection, crate_id: int) -> list[str]:
    """Return portable ids in crate order.

    Args:
        conn: Open read-only connection.
        crate_id: Container id.

    Returns:
        Paths in list order. A blank portable id is left out.
    """
    tables = library._tables(conn)  # pyright: ignore[reportPrivateUsage]
    if "container_asset" not in tables or "asset" not in tables:
        return []
    columns = library._columns(conn, "container_asset")  # pyright: ignore[reportPrivateUsage]
    rows: list[sqlite3.Row] = []
    if "location_container_id" in columns and "location_container" in tables:
        rows = conn.execute(
            """
            SELECT asset.portable_id AS portable_id
            FROM container_asset ca
            JOIN location_container lc ON lc.id = ca.location_container_id
            JOIN asset ON asset.id = ca.asset_id
            WHERE lc.container_id = ?
            ORDER BY ca.list_order, ca.id
            """,
            (crate_id,),
        ).fetchall()
    if not rows and "container_id" in columns:
        rows = conn.execute(
            """
            SELECT asset.portable_id AS portable_id
            FROM container_asset ca
            JOIN asset ON asset.id = ca.asset_id
            WHERE ca.container_id = ?
            ORDER BY ca.list_order, ca.id
            """,
            (crate_id,),
        ).fetchall()
    paths: list[str] = []
    for row in rows:
        raw = row["portable_id"]
        if isinstance(raw, str) and raw.strip():
            paths.append(raw)
    return paths


def _crates(conn: sqlite3.Connection, space: str) -> list[dict[str, object]]:
    """List type-1 crates in one space.

    Args:
        conn: Open connection.
        space: Space name.

    Returns:
        One dict per normal crate. Smart crates are left out: Engine DJ's
        legacy import reads ``.crate`` files, not smart-crate rules.
    """
    tables = library._tables(conn)  # pyright: ignore[reportPrivateUsage]
    if "container" not in tables or "space" not in tables:
        return []
    rows = conn.execute(
        """
        SELECT c.id, c.name, c.type
        FROM container c
        JOIN space s ON s.id = c.space_id
        WHERE s.name = ? AND c.type = 1
        ORDER BY c.list_order, c.id
        """,
        (space,),
    ).fetchall()
    found: list[dict[str, object]] = []
    for row in rows:
        crate_id = int(row["id"])
        try:
            names = library._ancestry(conn, crate_id)  # pyright: ignore[reportPrivateUsage]
        except (LibraryError, sqlite3.Error, TypeError, ValueError):
            names = []
        if not names:
            stored = row["name"]
            names = [library.display_name(stored if isinstance(stored, str) else "")]
        filename = library._filename(conn, crate_id, 1)  # pyright: ignore[reportPrivateUsage]
        found.append(
            {
                "id": crate_id,
                "name": names[-1],
                "path": " / ".join(names),
                "filename": filename,
                "members": _members(conn, crate_id),
            }
        )
    return found


def _read_crate(path: Path) -> tuple[str, list[str]]:
    """Read one crate file.

    Args:
        path: ``Subcrates`` file.

    Returns:
        ``missing``, ``unreadable``, or ``ok``, and the track paths.
        A shortcut is unreadable and is not followed.
    """
    if path.is_symlink():
        return "unreadable", []
    if not path.is_file():
        return "missing", []
    try:
        data = path.read_bytes()
    except OSError:
        return "unreadable", []
    _chunks, error = snapshots.parse_chunks(data)
    if error is not None:
        return "unreadable", []
    return "ok", [_norm(item) for item in snapshots.parse_serato_bytes(data)]


def _read_database(path: Path) -> tuple[str, set[str]]:
    """Read ``database V2`` paths.

    Args:
        path: The ``database V2`` file.

    Returns:
        Status and the set of stored paths.
    """
    if path.is_symlink():
        return "unreadable", set()
    if not path.is_file():
        return "missing", set()
    try:
        data = path.read_bytes()
    except OSError:
        return "unreadable", set()
    _chunks, error = snapshots.parse_chunks(data)
    if error is not None:
        return "unreadable", set()
    paths = {_norm(str(row.get("path") or "")) for row in snapshots.parse_database_v2(data)}
    paths.discard("")
    return "ok", paths


def _expected(members: Sequence[str], root: Mapping[str, object]) -> list[str]:
    """Return the track paths one crate file should hold on one folder.

    Args:
        members: Portable ids in crate order.
        root: One row from :func:`_roots`.

    Returns:
        Paths in crate order. A drive crate keeps only tracks on that drive.
    """
    role = root["role"]
    folder = root["path"]
    if not isinstance(folder, Path):
        return []
    paths: list[str] = []
    for member in members:
        if role == "external":
            relative = _drive_path(member, folder)
            if relative:
                paths.append(relative)
        else:
            paths.append(_home_path(member))
    return paths


def _status(expected: Sequence[str], found: Sequence[str], file_status: str) -> str:
    """Classify one crate file against the library.

    Args:
        expected: Paths from ``master.sqlite``.
        found: Paths from the crate file.
        file_status: ``missing``, ``unreadable``, or ``ok``.

    Returns:
        ``missing``, ``stale``, ``unreadable``, or ``in_sync``.
    """
    if file_status == "missing":
        return "missing"
    if file_status == "unreadable":
        return "unreadable"
    if list(found) != list(expected):
        return "stale"
    return "in_sync"


def _scan_conn(conn: sqlite3.Connection, space: str) -> dict[str, object]:
    """Compare crates on an open connection.

    Args:
        conn: Read-only connection.
        space: Space name.

    Returns:
        The report. ``crates`` lists missing, stale, and unreadable rows.
        ``in_sync`` counts crates whose legacy files already match.
    """
    crates = _crates(conn, space)
    roots = _roots()
    problems: list[dict[str, object]] = []
    in_sync = 0
    databases: list[dict[str, object]] = []
    needed_by_root: dict[str, list[str]] = {}
    for root in roots:
        folder = root["path"]
        label = str(root["label"])
        if not isinstance(folder, Path):
            continue
        db_status, db_paths = _read_database(folder / "database V2")
        needed: list[str] = []
        seen: set[str] = set()
        root_problems = 0
        for crate in crates:
            expected = _expected(crate["members"] if isinstance(crate["members"], list) else [], root)
            if root["role"] == "external" and not expected:
                continue
            filename = str(crate["filename"])
            crate_file = folder / "Subcrates" / filename
            file_status, found = _read_crate(crate_file)
            status = _status(expected, found, file_status)
            for path in expected:
                if path not in seen:
                    seen.add(path)
                    needed.append(path)
            if status == "in_sync":
                in_sync += 1
                continue
            root_problems += 1
            problems.append(
                {
                    "id": crate["id"],
                    "name": crate["name"],
                    "path": crate["path"],
                    "filename": filename,
                    "folder": label,
                    "status": status,
                    "tracks": len(expected),
                }
            )
        missing_tracks = [path for path in needed if path not in db_paths]
        db_row_status = db_status
        if db_status == "ok" and missing_tracks:
            db_row_status = "stale"
        elif db_status == "ok":
            db_row_status = "in_sync"
        databases.append(
            {
                "folder": label,
                "status": db_row_status,
                "missing_tracks": len(missing_tracks),
            }
        )
        needed_by_root[label] = needed
        del root_problems
    stale_db = any(row["status"] != "in_sync" for row in databases)
    return {
        "checked": len(crates),
        "in_sync": in_sync,
        "missing": sum(1 for row in problems if row["status"] == "missing"),
        "stale": sum(1 for row in problems if row["status"] == "stale"),
        "unreadable": sum(1 for row in problems if row["status"] == "unreadable"),
        "crates": problems,
        "databases": databases,
        "database_stale": stale_db,
        "unverified": UNVERIFIED,
        "preview": False,
        "written": False,
        "changed": 0,
        "snapshot_id": None,
        "_roots": roots,
        "_library": crates,
        "_needed": needed_by_root,
    }


def _public(report: Mapping[str, object]) -> dict[str, object]:
    """Drop private scan fields before the page sees the report.

    Args:
        report: A scan result.

    Returns:
        The JSON object. Paths of ``_Serato_`` folders are not included.
    """
    return {key: value for key, value in report.items() if not str(key).startswith("_")}


def scan(database: Path, space: str) -> dict[str, object]:
    """List crates whose legacy files are missing or stale.

    Args:
        database: ``master.sqlite``.
        space: Space name.

    Returns:
        The public report. Nothing is written.

    Raises:
        LibraryError: The space is unknown, or the database cannot be read.
    """
    if space not in library.ALLOWED_SPACES:
        raise LibraryError("That space is not available here.")
    conn = gig_check.open_read_only(database)
    try:
        return _public(_scan_conn(conn, space))
    finally:
        conn.close()


def _fingerprint(path: Path) -> str:
    """Return a hash of the library file bytes.

    Args:
        path: ``master.sqlite``.

    Returns:
        Hex digest. A missing file hashes as empty.
    """
    if not path.is_file():
        return ""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _parent_names(filename: str) -> list[str]:
    """Return parent crate filenames for a nested ``%%`` name.

    Args:
        filename: ``House%%Peak.crate``.

    Returns:
        ``House.crate`` when the child is nested. Empty when there is no parent.
    """
    if not filename.endswith(".crate") or filename.endswith(".scrate"):
        return []
    stem = filename[: -len(".crate")]
    parts = stem.split("%%")
    names: list[str] = []
    for index in range(1, len(parts)):
        names.append("%%".join(parts[:index]) + ".crate")
    return names


def _safe_crate_name(filename: str) -> str:
    """Refuse a crate filename that would leave ``Subcrates``.

    Args:
        filename: Basename from the library.

    Returns:
        The same name.

    Raises:
        LibraryError: The name is not a single ``.crate`` file.
    """
    if (
        not filename
        or filename != Path(filename).name
        or "/" in filename
        or "\\" in filename
        or "\x00" in filename
        or not filename.endswith(".crate")
        or filename.endswith(".scrate")
        or filename in {".crate", "..crate"}
    ):
        raise LibraryError("That request is not valid.", 400)
    return filename


def _planned_files(report: Mapping[str, object]) -> list[Path]:
    """Return every legacy file a repair may create or replace.

    Args:
        report: A private scan.

    Returns:
        Crate files, missing parent crate files, and ``database V2`` files.
    """
    roots = report.get("_roots")
    library_crates = report.get("_library")
    problems = report.get("crates")
    databases = report.get("databases")
    if not isinstance(roots, list) or not isinstance(library_crates, list):
        return []
    by_label = {
        str(root["label"]): root["path"]
        for root in roots
        if isinstance(root, dict) and isinstance(root.get("path"), Path)
    }
    known = {
        str(crate["filename"])
        for crate in library_crates
        if isinstance(crate, dict)
    }
    planned: list[Path] = []
    seen: set[Path] = set()

    def add(path: Path) -> None:
        if path not in seen:
            seen.add(path)
            planned.append(path)

    if isinstance(problems, list):
        for row in problems:
            if not isinstance(row, dict):
                continue
            folder = by_label.get(str(row.get("folder") or ""))
            filename = str(row.get("filename") or "")
            if not isinstance(folder, Path) or not filename:
                continue
            add(folder / "Subcrates" / _safe_crate_name(filename))
            for parent in _parent_names(filename):
                if parent in known:
                    parent_path = folder / "Subcrates" / parent
                    if not parent_path.is_file():
                        add(parent_path)
    if isinstance(databases, list):
        for row in databases:
            if not isinstance(row, dict) or row.get("status") == "in_sync":
                continue
            folder = by_label.get(str(row.get("folder") or ""))
            if isinstance(folder, Path):
                add(folder / "database V2")
    return planned


def _write_bytes(path: Path, data: bytes) -> None:
    """Replace one file without leaving a partial crate beside it.

    Args:
        path: Destination.
        data: Full file bytes.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".cratecraft-tmp")
    temporary.write_bytes(data)
    xattr_publish.replace_keeping_xattrs(temporary, path)


def _database_bytes(existing: bytes | None, needed: Sequence[str]) -> bytes:
    """Return ``database V2`` bytes that include every needed track.

    Existing rows stay. A missing file is created with the needed tracks.

    Args:
        existing: Current file bytes, or None when the file is missing.
        needed: Paths that must be present.

    Returns:
        The file bytes.
    """
    if existing is None:
        parts = [drive_crates._text("vrsn", drive_crates.DATABASE_VERSION)]  # pyright: ignore[reportPrivateUsage]
        for path in needed:
            parts.append(drive_crates._database_track(path))  # pyright: ignore[reportPrivateUsage]
        return b"".join(parts)
    present = {
        _norm(str(row.get("path") or ""))
        for row in snapshots.parse_database_v2(existing)
    }
    extra = b"".join(
        drive_crates._database_track(path)  # pyright: ignore[reportPrivateUsage]
        for path in needed
        if path and path not in present
    )
    return existing + extra


def _take_snapshot(database: Path) -> str:
    """Save Subcrates, database V2, and the library before a repair.

    Args:
        database: ``master.sqlite``.

    Returns:
        The snapshot id.

    Raises:
        LibraryError: The snapshot could not be saved.
    """
    try:
        store = snapshots.SnapshotStore(database, recover=False)
        info = store.take("before-write", "before Engine DJ crate repair")
    except snapshots.SnapshotError as exc:
        raise LibraryError(exc.message, getattr(exc, "status", 409)) from exc
    snapshot_id = info.get("id") if isinstance(info, dict) else None
    if not isinstance(snapshot_id, str) or not snapshot_id:
        raise LibraryError("The snapshot could not be saved.", 409)
    return snapshot_id


def _readback(report: Mapping[str, object]) -> None:
    """Confirm rebuilt files match the library for the crates that were listed.

    Args:
        report: The private scan taken before the write.

    Raises:
        safe_write.VerifyMismatch: A rebuilt file does not match.
    """
    import safe_write

    roots = report.get("_roots")
    library_crates = report.get("_library")
    problems = report.get("crates")
    needed = report.get("_needed")
    if not isinstance(roots, list) or not isinstance(library_crates, list) or not isinstance(problems, list):
        raise safe_write.VerifyMismatch(READBACK)
    by_id = {
        int(crate["id"]): crate
        for crate in library_crates
        if isinstance(crate, dict)
    }
    by_label = {
        str(root["label"]): root
        for root in roots
        if isinstance(root, dict)
    }
    for row in problems:
        if not isinstance(row, dict):
            continue
        crate = by_id.get(int(row["id"]))
        root = by_label.get(str(row.get("folder") or ""))
        if crate is None or root is None:
            raise safe_write.VerifyMismatch(READBACK)
        folder = root.get("path")
        if not isinstance(folder, Path):
            raise safe_write.VerifyMismatch(READBACK)
        expected = _expected(crate["members"] if isinstance(crate["members"], list) else [], root)
        status, found = _read_crate(folder / "Subcrates" / str(crate["filename"]))
        if status != "ok" or found != expected:
            raise safe_write.VerifyMismatch(READBACK)
    databases = report.get("databases")
    if isinstance(databases, list) and isinstance(needed, dict):
        for row in databases:
            if not isinstance(row, dict) or row.get("status") == "in_sync":
                continue
            root = by_label.get(str(row.get("folder") or ""))
            if root is None or not isinstance(root.get("path"), Path):
                raise safe_write.VerifyMismatch(READBACK)
            status, paths = _read_database(root["path"] / "database V2")
            want = needed.get(str(row.get("folder") or ""), [])
            if status != "ok" or any(path not in paths for path in want):
                raise safe_write.VerifyMismatch(READBACK)


def apply(space: str) -> dict[str, object]:
    """Rebuild missing or stale legacy files through ``safe_write``.

    Args:
        space: Space name.

    Returns:
        The report after the write. ``written`` is true only when a file
        was rebuilt. ``master.sqlite`` is not modified.

    Raises:
        LibraryError: The space is unknown, the read-back failed, or the
            library database changed.
        SeratoOpen: If Serato still has the library open.
    """
    import safe_write

    database = Path(library.MASTER)
    if space not in library.ALLOWED_SPACES:
        raise LibraryError("That space is not available here.")
    conn = gig_check.open_read_only(database)
    try:
        report = _scan_conn(conn, space)
    finally:
        conn.close()
    planned = _planned_files(report)
    if not planned:
        public = _public(report)
        public["preview"] = False
        public["written"] = False
        return public

    before = _fingerprint(database)
    library_snapshot = _take_snapshot(database)
    roots = report["_roots"]
    library_crates = report["_library"]
    problems = report["crates"]
    needed = report["_needed"]
    by_id = {int(crate["id"]): crate for crate in library_crates}  # type: ignore[index]
    by_label = {str(root["label"]): root for root in roots}  # type: ignore[union-attr]
    known = {str(crate["filename"]) for crate in library_crates}  # type: ignore[union-attr]

    def run(_conn: sqlite3.Connection, write: safe_write.Session) -> dict[str, object]:
        """Write only the missing or stale legacy files.

        Args:
            _conn: Write connection. This repair does not use it.
            write: Session that records the read-back.

        Returns:
            The public report.
        """
        written = 0
        for row in problems:  # type: ignore[union-attr]
            crate = by_id[int(row["id"])]
            root = by_label[str(row["folder"])]
            folder = root["path"]
            filename = _safe_crate_name(str(crate["filename"]))
            if filename not in known:
                continue
            expected = _expected(crate["members"], root)
            for parent in _parent_names(filename):
                if parent not in known:
                    continue
                parent_path = folder / "Subcrates" / parent
                if not parent_path.exists():
                    _write_bytes(parent_path, drive_crates._crate_bytes([]))  # pyright: ignore[reportPrivateUsage]
                    written += 1
            _write_bytes(
                folder / "Subcrates" / filename,
                drive_crates._crate_bytes(expected),  # pyright: ignore[reportPrivateUsage]
            )
            written += 1
        databases = report["databases"]
        for row in databases:  # type: ignore[union-attr]
            if row["status"] == "in_sync":
                continue
            root = by_label[str(row["folder"])]
            folder = root["path"]
            target = folder / "database V2"
            existing = target.read_bytes() if target.is_file() and not target.is_symlink() else None
            want = needed.get(str(row["folder"]), [])  # type: ignore[union-attr]
            _write_bytes(target, _database_bytes(existing, want))
            written += 1

        def check(_copied: sqlite3.Connection) -> None:
            """Fail when the files or the library database do not match.

            Args:
                _copied: Temporary database copy. Unused: this repair does
                    not change rows.
            """
            del _copied
            if _fingerprint(database) != before:
                raise safe_write.VerifyMismatch(MASTER_CHANGED)
            _readback(report)

        write.check(check)
        after = scan(database, space)
        after["preview"] = False
        after["written"] = True
        after["changed"] = written
        after["snapshot_id"] = write.snapshot_id
        after["library_snapshot"] = library_snapshot
        return after

    result = safe_write.run("engine_crates", "Engine crates", run, planned)
    if _fingerprint(database) != before:
        raise LibraryError(MASTER_CHANGED, 409)
    return result


def undo(snapshot_id: object) -> dict[str, object]:
    """Put one Engine-crate preimage back.

    Args:
        snapshot_id: Id returned by a repair that wrote.

    Returns:
        The undo result.

    Raises:
        LibraryError: The id is missing or the preimage cannot be restored.
        SeratoOpen: If Serato DJ is open.
    """
    import safe_write

    if not isinstance(snapshot_id, str) or not snapshot_id.strip():
        raise LibraryError(_PREIMAGE_MISSING, 409)
    record = safe_write.undo_preimage(
        snapshot_id,
        operation="engine_crates_undo",
        target="Engine crates",
    )
    return {
        "ok": True,
        "action": "undo",
        "preview": False,
        "written": True,
        "changed": 0,
        "snapshot_id": snapshot_id,
        "operation": record,
        "crates": [],
        "databases": [],
        "checked": 0,
        "in_sync": 0,
        "missing": 0,
        "stale": 0,
        "unreadable": 0,
        "database_stale": False,
        "unverified": UNVERIFIED,
    }


def action(payload: Mapping[str, object]) -> dict[str, object]:
    """Run one ``POST /api/engine-crates`` request.

    Args:
        payload: ``action`` is ``preview``, ``apply``, or ``undo``.
            ``preview`` and ``apply`` take ``space``. ``apply`` writes only
            when ``confirm`` is true. ``undo`` takes ``snapshot_id`` and
            ``confirm`` true.

    Returns:
        That action's result.

    Raises:
        LibraryError: The action or a field is not valid.
        SeratoOpen: If a write runs while Serato DJ is open.
    """
    kind = payload.get("action")
    if kind == "undo":
        if payload.get("confirm") is not True:
            raise LibraryError("That request is not valid.", 400)
        return undo(payload.get("snapshot_id"))
    space = payload.get("space") or library.LIBRARY_SPACE
    if not isinstance(space, str):
        raise LibraryError("That space is not available here.")
    if kind not in _ACTIONS or not isinstance(kind, str):
        raise LibraryError("That action is not available.")
    if kind == "preview" or payload.get("confirm") is not True:
        report = scan(Path(library.MASTER), space)
        report["preview"] = True
        report["written"] = False
        return report
    return apply(space)
