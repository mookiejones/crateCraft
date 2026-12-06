#!/usr/bin/env python3
"""Review crates for uncrated tracks and never-imported audio (#560).

``scan`` lists library tracks that sit in no crate, and audio files under
the collapsed music folders that were never imported. It reuses
``library_health._unused_files`` and writes nothing. Apply builds two
children under ``_crateCraft generated``: ``Not in a crate`` and
``Not in the library``. The orphan crate is a name only. Audio is not
imported, moved, or deleted. A path reveal is limited to a file the scan
returned, under a collapsed music root, with no symlink escape.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath

import file_scan
import gig_check
import library
import library_health
import music_roots
import path_forms
import tonight_crates
from library import LibraryError

GENERATED_FOLDER = tonight_crates.GENERATED_FOLDER
UNCRATED_NAME = "Not in a crate"
ORPHAN_NAME = "Not in the library"
STORE_NAME = "review-undo.json"
INVALID = "That request is not valid."
UNDO_MISSING = "There is no review-crates snapshot to undo."
UNDO_STALE = "The library changed since review crates were built."
_MISSING_SNAPSHOT = "The pre-write snapshot is missing."


def _windows_path(path: PurePath) -> bool:
    """Return True for a Windows path, including on macOS or Linux.

    Args:
        path: A pure or concrete path.

    Returns:
        True when ``path`` uses Windows drive rules.
    """
    return isinstance(path, PureWindowsPath) and not isinstance(path, PurePosixPath)


def under_root(path: PurePath, root: PurePath) -> bool:
    """Return True when ``path`` is a file strictly inside ``root``.

    POSIX paths keep case. Windows paths compare casefolded parts, so
    ``D:\\Music`` and ``d:\\music`` match. A sibling such as ``MusicOther``
    does not match ``Music``. A different drive does not match. A POSIX
    path is not inside a Windows root.

    Args:
        path: File path to test.
        root: Collapsed music folder.

    Returns:
        True when every root part matches and the file has a part beyond it.
    """
    if _windows_path(path) != _windows_path(root):
        return False
    if _windows_path(path):
        path_parts = tuple(part.casefold() for part in path.parts)
        root_parts = tuple(part.casefold() for part in root.parts)
    else:
        path_parts = path.parts
        root_parts = root.parts
    if len(path_parts) <= len(root_parts):
        return False
    return path_parts[: len(root_parts)] == root_parts


def escapes_root(path: Path, roots: Sequence[PurePath]) -> bool:
    """Return True when resolving ``path`` leaves every music root.

    A symlink whose target sits outside the collapsed folders escapes.
    A path that cannot be resolved escapes.

    Args:
        path: File path from the walk or from a reveal request.
        roots: Collapsed music folders for the present library files.

    Returns:
        True when the resolved file is not strictly inside one root.
    """
    try:
        resolved = path.resolve()
    except OSError:
        return True
    return not any(under_root(resolved, Path(str(root))) for root in roots)


def _require_space(space: str) -> None:
    """Refuse a space this library does not serve.

    Args:
        space: Space name from the query or the body.

    Raises:
        LibraryError: The space is not one of the four library spaces.
    """
    if space not in library.ALLOWED_SPACES:
        raise LibraryError("That space is not available here.")


def _collapsed_roots(present: Sequence[str]) -> list[Path]:
    """Collapse parents of library files that exist on disk.

    Args:
        present: Absolute paths of library audio that opens.

    Returns:
        One folder per shared music root. Does not widen to home.
    """
    parents: list[Path] = []
    for raw in present:
        try:
            parents.append(Path(raw).resolve().parent)
        except OSError:
            continue
    return [Path(str(item)) for item in music_roots.collapse_track_folders(parents)]


def _own_review_ids(conn: sqlite3.Connection, space: str) -> set[int]:
    """Ids of the two review children under ``_crateCraft generated``.

    A crate of the same name whose parent is the space root still counts
    as a real crate. Missing children contribute nothing.

    Args:
        conn: Open read connection.
        space: Space name.

    Returns:
        Container ids to leave out of the "already in a crate" set.
    """
    try:
        root_id = library._space_root(conn, space)
    except LibraryError:
        return set()
    folder_id = library._find_child(conn, root_id, GENERATED_FOLDER, 1)
    if folder_id is None:
        return set()
    found: set[int] = set()
    for name in (UNCRATED_NAME, ORPHAN_NAME):
        child = library._find_child(conn, int(folder_id), name, 1)
        if child is not None:
            found.add(int(child))
    return found


def _from_conn(
    conn: sqlite3.Connection, space: str
) -> tuple[list[dict[str, object]], list[dict[str, object]], list[Path]]:
    """Read uncrated tracks, kept orphans, and the music roots.

    Args:
        conn: Open read connection. Not written.
        space: Space name.

    Returns:
        Track dicts, orphan ``{file, path}`` rows, and collapsed roots.

    Raises:
        LibraryError: The space is missing from this database.
    """
    space_row = conn.execute("SELECT id FROM space WHERE name = ?", (space,)).fetchone()
    if space_row is None:
        raise LibraryError("That space is not available here.")
    space_id = int(space_row[0])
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
    own = _own_review_ids(conn, space)
    crate_ids = [
        item
        for item in library_health._crate_ids_in_space(conn, space_id)
        if item not in own
    ]
    in_crate = file_scan._crate_assets(conn, crate_ids) if crate_ids else set()
    _collapsed, groups = path_forms.collapse_rows(rows)
    covered = path_forms.covered_from(rows, groups, in_crate)
    kept_rows, _forms = path_forms.collapse_rows(rows)
    tracks: list[dict[str, object]] = []
    present: list[str] = []
    for row in kept_rows:
        path = library_health._present_path(row["portable_id"])
        if path is not None:
            present.append(path)
        if int(row["id"]) not in covered:
            tracks.append(library_health._track(row))
    roots = _collapsed_roots(present)
    orphans: list[dict[str, object]] = []
    for row in library_health._unused_files(present, None):
        raw = Path(str(row["path"]))
        if escapes_root(raw, roots):
            continue
        if not any(under_root(raw, root) for root in roots):
            continue
        orphans.append({"file": str(row["file"]), "path": str(raw)})
    return tracks, orphans, roots


def _payload(
    space: str,
    tracks: Sequence[Mapping[str, object]],
    orphans: Sequence[Mapping[str, object]],
    *,
    preview: bool,
    written: bool,
) -> dict[str, object]:
    """Shape one scan or write result.

    Args:
        space: Space name.
        tracks: Uncrated library rows.
        orphans: Never-imported audio rows.
        preview: True when nothing was written.
        written: True when a crate write or undo finished.

    Returns:
        The JSON object ``GET`` and ``POST`` share.
    """
    cap = library_health.ROW_CAP
    return {
        "preview": preview,
        "written": written,
        "space": space,
        "folder": GENERATED_FOLDER,
        "uncrated_name": UNCRATED_NAME,
        "orphan_name": ORPHAN_NAME,
        "uncrated": {"count": len(tracks), "tracks": list(tracks)[:cap]},
        "orphans": {"count": len(orphans), "files": list(orphans)[:cap]},
        "snapshot_id": None,
    }


def scan(database: Path, space: str) -> dict[str, object]:
    """List uncrated tracks and never-imported audio. Writes nothing.

    A missing database returns an empty scan. This does not create
    ``master.sqlite`` or its parent folder.

    Args:
        database: ``master.sqlite``.
        space: Space name.

    Returns:
        ``preview`` true, ``written`` false, and the two lists.

    Raises:
        LibraryError: The space name is not served here.
    """
    _require_space(space)
    path = Path(database)
    if path.is_symlink() or not path.is_file():
        return _payload(space, [], [], preview=True, written=False)
    conn = gig_check.open_read_only(path)
    try:
        tracks, orphans, _roots = _from_conn(conn, space)
    finally:
        conn.close()
    return _payload(space, tracks, orphans, preview=True, written=False)


def preview(database: Path, space: str) -> dict[str, object]:
    """Return the scan. Does not write.

    Args:
        database: ``master.sqlite``.
        space: Space name.

    Returns:
        The same object as ``scan``.
    """
    return scan(database, space)


def _expect_gone(write: object, crate_id: int) -> None:
    """Register a check that a deleted crate id is absent after commit."""
    import safe_write

    def check(copied: sqlite3.Connection, crate_id: int = crate_id) -> None:
        row = copied.execute("SELECT COUNT(*) FROM container WHERE id = ?", (crate_id,)).fetchone()
        if row is None or int(row[0]) != 0:
            raise safe_write.VerifyMismatch("The crate is still in the library.")

    write.check(check)  # type: ignore[attr-defined]


def _expect_named(write: object, crate_id: int, wanted: str) -> None:
    """Register a check that a crate displays as ``wanted``."""
    import safe_write

    def check(copied: sqlite3.Connection, crate_id: int = crate_id, wanted: str = wanted) -> None:
        row = copied.execute("SELECT name FROM container WHERE id = ?", (crate_id,)).fetchone()
        if row is None or library.display_name(str(row[0])) != wanted:
            raise safe_write.VerifyMismatch("The crate name does not match.")

    write.check(check)  # type: ignore[attr-defined]


def _store_path() -> Path:
    """Return ``review-undo.json`` beside ``settings.json``.

    Returns:
        The path. The file may not exist yet. It is not inside the Serato folder.
    """
    import app_config

    return app_config.config_dir() / STORE_NAME


def _library_key() -> str:
    """Key the undo record by the library file it belongs to."""
    return str(Path(library.MASTER).resolve())


def _read_store() -> dict[str, dict[str, object]]:
    """Read every remembered review-crate undo.

    Returns:
        ``{library path: record}``. A missing or damaged file reads as empty.
    """
    try:
        data = json.loads(_store_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(key): value for key, value in data.items() if isinstance(value, dict)}


def _write_store(data: Mapping[str, Mapping[str, object]]) -> None:
    """Replace the undo file. It stays beside settings, not in the library."""
    path = _store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _quote_ident(name: str) -> str:
    """Quote one SQLite identifier."""
    return '"' + name.replace('"', '""') + '"'


def _fingerprint_conn(conn: sqlite3.Connection) -> str:
    """Hash every user table so a later edit is visible."""
    digest = hashlib.sha256()
    tables = conn.execute(
        """
        SELECT name FROM sqlite_master
        WHERE type = 'table' AND name NOT LIKE 'sqlite_%'
        ORDER BY name
        """
    ).fetchall()
    for (name,) in tables:
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            continue
        quoted = _quote_ident(name)
        digest.update(name.encode())
        columns = conn.execute(f"PRAGMA table_info({quoted})").fetchall()
        for column in columns:
            digest.update(b"\0")
            digest.update(str(column[1]).encode())
        rows = conn.execute(f"SELECT * FROM {quoted} ORDER BY rowid").fetchall()
        for row in rows:
            for cell in row:
                digest.update(b"\x1f")
                if cell is None:
                    digest.update(b"\x00")
                elif isinstance(cell, bytes):
                    digest.update(cell)
                else:
                    digest.update(str(cell).encode())
            digest.update(b"\x1e")
    return digest.hexdigest()


def _fingerprint_file(path: Path) -> str | None:
    """Hash one database file without opening the live file for write."""
    if path.is_symlink() or not path.is_file():
        return None
    conn = library.read_conn(path)
    try:
        return _fingerprint_conn(conn)
    finally:
        conn.close()


def _fingerprint() -> dict[str, str | None]:
    """Hash the master database and ``root.sqlite`` when it is present."""
    master = Path(library.MASTER).resolve()
    return {
        "master": _fingerprint_file(master),
        "root": _fingerprint_file(master.parent / "root.sqlite"),
    }


def _remember(snapshot_id: str) -> None:
    """Store the preimage id and the library fingerprint for this file."""
    data = _read_store()
    data[_library_key()] = {"snapshot_id": snapshot_id, "fingerprint": _fingerprint()}
    _write_store(data)


def _forget() -> None:
    """Drop the undo record for the open library."""
    data = _read_store()
    data.pop(_library_key(), None)
    _write_store(data)


def _record() -> dict[str, object] | None:
    """Return the undo record for the open library, if one was stored."""
    found = _read_store().get(_library_key())
    if not isinstance(found, dict):
        return None
    snapshot_id = found.get("snapshot_id")
    fingerprint = found.get("fingerprint")
    if not isinstance(snapshot_id, str) or not snapshot_id:
        return None
    if not isinstance(fingerprint, dict):
        return None
    return {"snapshot_id": snapshot_id, "fingerprint": fingerprint}


def _preimage_ready(snapshot_id: str) -> bool:
    """Return whether that preimage directory is still a real folder."""
    import safe_write

    directory = safe_write._image_dir(snapshot_id)
    return directory is not None and not directory.is_symlink() and directory.is_dir()


def _undo_snapshot() -> str | None:
    """Return the snapshot id undo can still apply, or None."""
    record = _record()
    if record is None:
        return None
    snapshot_id = str(record["snapshot_id"])
    if not _preimage_ready(snapshot_id):
        _forget()
        return None
    if _fingerprint() != record["fingerprint"]:
        return None
    return snapshot_id


def _flags(payload: Mapping[str, object]) -> tuple[bool, bool]:
    """Read which lists apply should fill.

    Booleans ``uncrated`` and ``orphans`` select a list. ``lists`` may
    also name ``uncrated`` or ``orphans``.

    Args:
        payload: POST body.

    Returns:
        ``(uncrated, orphans)``.
    """
    uncrated = payload.get("uncrated") is True
    orphans = payload.get("orphans") is True
    lists = payload.get("lists")
    if isinstance(lists, list):
        names = {item for item in lists if isinstance(item, str)}
        uncrated = uncrated or "uncrated" in names
        orphans = orphans or "orphans" in names
    return uncrated, orphans


def _replace_child(
    conn: sqlite3.Connection,
    write: object,
    space: str,
    parent_id: int,
    name: str,
    asset_ids: Sequence[int],
) -> int:
    """Delete one named child under the generated folder and create it again.

    Args:
        conn: Write connection inside ``safe_write``.
        write: The session, used for read-back checks.
        space: Space name.
        parent_id: ``_crateCraft generated`` id.
        name: Child crate name.
        asset_ids: Members. Empty for the orphan crate.

    Returns:
        The new crate id.

    Raises:
        LibraryError: The crate could not be created.
    """
    import smart_presets

    old = library._find_child(conn, parent_id, name, 1)
    if old is not None:
        library._delete_crate(conn, space, int(old))
        _expect_gone(write, int(old))
    created = library._create_crate(conn, space, parent_id, name, False, None)
    child_id = created["id"]
    if not isinstance(child_id, int):
        raise LibraryError("The crate could not be created.")
    _expect_named(write, child_id, name)
    for asset_id in asset_ids:
        library._membership(conn, child_id, asset_id, space, True)
    smart_presets._expect_members(write, child_id, tuple(asset_ids))
    return child_id


def apply(
    database: Path,
    space: str,
    *,
    uncrated: bool,
    orphans: bool,
) -> dict[str, object]:
    """Write the selected review crates through ``safe_write``.

    An empty plan does not write. Serato must be quit. The new crate is
    read back. Audio files stay where they are.

    Args:
        database: ``master.sqlite``. A missing file does not write.
        space: Space name.
        uncrated: Fill ``Not in a crate`` when that list is not empty.
        orphans: Fill ``Not in the library`` when that list is not empty.

    Returns:
        ``written`` true with ``snapshot_id`` when a crate was created.
        ``written`` false when every selected list is empty.

    Raises:
        LibraryError: Neither list was selected, or the write was refused.
        library.SeratoOpen: Serato still holds the library.
    """
    import safe_write

    _require_space(space)
    if not uncrated and not orphans:
        raise LibraryError(INVALID, 400)
    path = Path(database)
    if path.is_symlink() or not path.is_file():
        return _payload(space, [], [], preview=False, written=False)
    draft = scan(path, space)
    draft_tracks = draft["uncrated"]["tracks"] if isinstance(draft["uncrated"], dict) else []
    draft_files = draft["orphans"]["files"] if isinstance(draft["orphans"], dict) else []
    want_tracks = uncrated and isinstance(draft_tracks, list) and bool(draft["uncrated"]["count"])  # type: ignore[index]
    want_files = orphans and isinstance(draft_files, list) and bool(draft["orphans"]["count"])  # type: ignore[index]
    if not want_tracks and not want_files:
        result = _payload(
            space,
            draft_tracks if isinstance(draft_tracks, list) else [],
            draft_files if isinstance(draft_files, list) else [],
            preview=False,
            written=False,
        )
        return result

    def write_children(conn: sqlite3.Connection, write: safe_write.Session) -> dict[str, object]:
        """Create the generated folder and the selected children."""
        tracks, files, _roots = _from_conn(conn, space)
        fill_tracks = uncrated and bool(tracks)
        fill_files = orphans and bool(files)
        if not fill_tracks and not fill_files:
            raise LibraryError(INVALID, 400)
        root_id = library._space_root(conn, space)
        generated_id = library._find_child(conn, root_id, GENERATED_FOLDER, 1)
        if generated_id is None:
            made = library._create_crate(conn, space, root_id, GENERATED_FOLDER, False, None)
            generated_id = made["id"]
            if not isinstance(generated_id, int):
                raise LibraryError("The crate could not be created.")
            _expect_named(write, generated_id, GENERATED_FOLDER)
        else:
            generated_id = int(generated_id)
        made_ids: dict[str, int] = {}
        if fill_tracks:
            ids = [int(str(row["id"])) for row in tracks]
            made_ids["uncrated"] = _replace_child(
                conn, write, space, generated_id, UNCRATED_NAME, ids
            )
        if fill_files:
            made_ids["orphans"] = _replace_child(
                conn, write, space, generated_id, ORPHAN_NAME, []
            )
        write.set_target(GENERATED_FOLDER)
        body = _payload(space, tracks, files, preview=False, written=True)
        body["id"] = generated_id
        body["crates"] = made_ids
        body["snapshot_id"] = write.snapshot_id
        return body

    result = safe_write.run("review_crates", GENERATED_FOLDER, write_children)
    snapshot_id = result.get("snapshot_id")
    if result.get("written") and isinstance(snapshot_id, str) and snapshot_id:
        try:
            _remember(snapshot_id)
        except (OSError, sqlite3.Error, LibraryError):
            result["snapshot_id"] = None
    else:
        result["snapshot_id"] = None
    return result


def undo(snapshot_id: str) -> dict[str, object]:
    """Put the review-crate preimage back when the library still matches.

    Args:
        snapshot_id: Id returned by apply.

    Returns:
        ``undone`` true. The undo record is removed.

    Raises:
        LibraryError: The id does not match, the library changed, or the
            preimage is missing.
        library.SeratoOpen: Serato still holds the library.
    """
    import safe_write

    if not isinstance(snapshot_id, str) or not snapshot_id:
        raise LibraryError(UNDO_MISSING, 409)
    record = _record()
    if record is None or record.get("snapshot_id") != snapshot_id:
        raise LibraryError(UNDO_MISSING, 409)
    if not _preimage_ready(snapshot_id):
        _forget()
        raise LibraryError(UNDO_MISSING, 409)
    if _fingerprint() != record["fingerprint"]:
        raise LibraryError(UNDO_STALE, 409)
    try:
        safe_write.undo_preimage(snapshot_id, operation="review_undo", target=GENERATED_FOLDER)
    except LibraryError as exc:
        if exc.message == _MISSING_SNAPSHOT:
            _forget()
        raise
    _forget()
    return {
        "ok": True,
        "preview": False,
        "written": True,
        "undone": True,
        "snapshot_id": snapshot_id,
        "folder": GENERATED_FOLDER,
        "uncrated_name": UNCRATED_NAME,
        "orphan_name": ORPHAN_NAME,
    }


def reveal_path(database: Path, space: str, raw_path: str) -> dict[str, object]:
    """Show one never-imported file in the system file manager.

    The path must be a file this scan returned. A symlink that resolves
    outside a collapsed music root is refused, and the file manager is
    not started. Library rows use ``library.reveal`` instead.

    Args:
        database: ``master.sqlite``.
        space: Space name.
        raw_path: Absolute path from the scan.

    Returns:
        ``ok`` true, ``written`` false, and the path.

    Raises:
        LibraryError: The path is not on this scan (404) or is not a string (400).
    """
    if not isinstance(raw_path, str) or not raw_path or "\x00" in raw_path:
        raise LibraryError(INVALID, 400)
    _require_space(space)
    path = Path(database)
    if path.is_symlink() or not path.is_file():
        raise LibraryError("That file is not on disk.", 404)
    conn = gig_check.open_read_only(path)
    try:
        _tracks, orphans, roots = _from_conn(conn, space)
    finally:
        conn.close()
    wanted = os.path.normcase(os.path.normpath(raw_path))
    match: Path | None = None
    for row in orphans:
        candidate = Path(str(row["path"]))
        if os.path.normcase(os.path.normpath(str(candidate))) == wanted:
            match = candidate
            break
    if match is None or escapes_root(match, roots) or not match.is_file():
        raise LibraryError("That file is not on disk.", 404)
    subprocess.run(library.reveal_command(str(match)), check=False)
    return {"ok": True, "preview": True, "written": False, "path": str(match)}


def action(payload: Mapping[str, object]) -> dict[str, object]:
    """Run one ``POST /api/review-crates`` request.

    Args:
        payload: ``action`` is ``preview``, ``apply``, ``undo``, or ``reveal``.
            ``apply`` writes only when ``confirm`` is true and at least one
            of ``uncrated`` or ``orphans`` is selected. ``undo`` without
            ``confirm`` reports ``snapshot_id`` and does not write.

    Returns:
        That action's result.

    Raises:
        LibraryError: The action or its fields are invalid.
        library.SeratoOpen: ``apply`` or ``undo`` runs while Serato holds the library.
    """
    kind = payload.get("action")
    space = payload.get("space") or library.LIBRARY_SPACE
    if not isinstance(space, str):
        raise LibraryError("That space is not available here.")
    database = Path(library.MASTER)
    confirm = payload.get("confirm") is True
    if kind == "preview" or (kind == "apply" and not confirm):
        return preview(database, space)
    if kind == "apply":
        uncrated, orphans = _flags(payload)
        return apply(database, space, uncrated=uncrated, orphans=orphans)
    if kind == "undo":
        if not confirm:
            return {
                "preview": True,
                "written": False,
                "undone": False,
                "snapshot_id": _undo_snapshot(),
                "folder": GENERATED_FOLDER,
                "uncrated_name": UNCRATED_NAME,
                "orphan_name": ORPHAN_NAME,
            }
        raw_id = payload.get("snapshot_id")
        if not isinstance(raw_id, str):
            raise LibraryError(UNDO_MISSING, 409)
        return undo(raw_id)
    if kind == "reveal":
        raw_path = payload.get("path")
        if not isinstance(raw_path, str):
            raise LibraryError(INVALID, 400)
        return reveal_path(database, space, raw_path)
    raise LibraryError("That action is not available.")
