#!/usr/bin/env python3
"""Import a Serato or rekordbox USB stick into the library (#534).

Listing, preview, and the dedupe report are read-only. Apply copies only
new files into the chosen folder, recreates crates under
``_crateCraft generated`` / ``From stick``, and carries cues and grids
with the copied bytes. A matched library file is never overwritten.
Cues on a matched track stay unless ``import_cues`` is true, and even
then only empty pads are filled. The stick is never written or formatted.

``python3 stick_import.py DRIVE`` prints the crate list. Preview is the
default POST. Apply needs ``confirm`` true, a snapshot, and Serato quit.
A rekordbox stick also needs rekordbox quit. Undo puts that snapshot back
and removes copies this write created when they still match.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import time
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from contextlib import closing
from pathlib import Path

import app_config
import drive_check
import library
import music_roots
import other_dj
import snapshots
import stick_health
import tags
import usb_playlist_drift
from library import LibraryError

GENERATED_FOLDER = "_crateCraft generated"
IMPORT_FOLDER = "From stick"
STORE_NAME = "stick-import-undo.json"
AUDIO_SUFFIXES = frozenset(
    {".mp3", ".wav", ".aiff", ".aif", ".flac", ".m4a", ".mp4", ".ogg", ".aac"}
)
LENGTH_SLACK_MS = 4000
TRACK_CAP = 5000
HASH_CHUNK = 1024 * 1024

NEEDS_DRIVE = "Choose a stick to import."
NEEDS_CONFIRM = "Confirm before the stick is imported into the library."
NEEDS_DEST = "Choose a folder for the copied tracks."
DEST_STICK = "The copy folder cannot be on the stick. Nothing was written."
DEST_LIBRARY = "The copy folder cannot be inside the Serato library. Nothing was written."
DEST_SERATO = "The copy folder cannot be a _Serato_ folder. Nothing was written."
DEST_LINK = "That copy folder is a shortcut. Nothing was written."
STICK_LINK = "That stick path is a shortcut. Nothing was written."
NOT_STICK = "That folder is not a Serato or rekordbox stick."
OVERWRITE = "An existing library file would be overwritten. Nothing was written."
EMPTY_PLAN = "Nothing new to import from this stick."
UNDO_MISSING = "That stick import cannot be undone."
UNDO_CHANGED = "The library changed after the stick import. Nothing was written."
REKORDBOX = "Quit rekordbox before importing this stick. Nothing was changed."
VERIFY = "The stick import did not match. The library was put back."
FINGERPRINT = "The stick import plan changed. Review it again. Nothing was written."

RunningFn = Callable[[], bool]


def listing(drive: str = "") -> dict[str, object]:
    """List connected sticks, or the crates on one stick. Read-only.

    Args:
        drive: Stick root. Blank lists candidate drives and does not
            open the library.

    Returns:
        ``writes`` false. With no drive, ``drives``. With a drive,
        ``kind``, ``crates``, and ``status``. An unmounted drive is
        ``not_connected``.
    """
    text = drive.strip() if isinstance(drive, str) else ""
    if not text:
        return {
            "writes": False,
            "preview": True,
            "drives": stick_health.list_drives(),
            "dest_default": _default_dest_text(),
        }
    root = _optional_root(text)
    if root is None:
        return {
            "writes": False,
            "preview": True,
            "status": "not_connected",
            "drive": text,
            "kind": None,
            "crates": [],
            "dest_default": _default_dest_text(),
        }
    scanned = scan_stick(root)
    scanned["writes"] = False
    scanned["preview"] = True
    scanned["dest_default"] = _default_dest_text()
    return scanned


def scan_stick(root: Path) -> dict[str, object]:
    """Read crates and playlists on one connected stick. Does not write.

    Args:
        root: Resolved stick directory.

    Returns:
        ``kind`` ``serato``, ``rekordbox``, or ``both``, plus crate rows
        with track paths relative to the stick when they resolve.
    """
    serato = _serato_dir(root)
    pdb = _find_named(root, ("PIONEER", "rekordbox", "export.pdb"))
    onelib = _find_named(root, ("PIONEER", "rekordbox", "exportLibrary.db"))
    crates: list[dict[str, object]] = []
    kind = None
    if serato is not None:
        kind = "serato"
        crates.extend(_serato_crates(root, serato))
    if pdb is not None or onelib is not None:
        kind = "both" if kind == "serato" else "rekordbox"
        crates.extend(_rekordbox_crates(root, pdb, onelib))
    if kind is None:
        raise LibraryError(NOT_STICK, 400)
    return {
        "status": "ready",
        "drive": str(root),
        "kind": kind,
        "crates": crates,
        "crate_count": len(crates),
        "track_count": sum(len(item.get("tracks") or []) for item in crates),
    }


def preview(
    drive: str,
    dest: str,
    space: str,
    *,
    import_cues: bool = False,
) -> dict[str, object]:
    """Build the import plan. Nothing is written.

    Args:
        drive: Stick root.
        dest: Folder that will receive new files.
        space: Library space.
        import_cues: When true, empty pads on a matched track may be filled.

    Returns:
        The plan with ``preview`` true and ``written`` false.
    """
    plan = _plan(drive, dest, space, import_cues=import_cues)
    return _public(plan, preview=True, written=False)


def apply(
    drive: str,
    dest: str,
    space: str,
    *,
    import_cues: bool = False,
    fingerprint: str | None = None,
    serato_running: RunningFn | None = None,
    rekordbox_open: RunningFn | None = None,
) -> dict[str, object]:
    """Copy new files, recreate crates, and carry cues through ``safe_write``.

    Args:
        drive: Stick root.
        dest: Copy folder.
        space: Library space.
        import_cues: Fill empty pads on matched tracks when true.
        fingerprint: Plan fingerprint from preview. A mismatch refuses.
        serato_running: Test stand-in. None asks the process list.
        rekordbox_open: Test stand-in. None asks the process list.

    Returns:
        ``written`` true when files or crates changed, plus ``snapshot_id``.
    """
    import safe_write

    plan = _plan(drive, dest, space, import_cues=import_cues)
    if plan["status"] != "ready":
        return _public(plan, preview=False, written=False)
    if fingerprint and fingerprint != plan["fingerprint"]:
        raise LibraryError(FINGERPRINT, 409)
    refused = [
        item
        for item in plan["skipped"]
        if isinstance(item, dict) and item.get("reason") == "overwrite"
    ]
    if refused:
        raise LibraryError(OVERWRITE, 409)
    if not plan["copy"] and not any(
        isinstance(crate, dict) and crate.get("tracks") for crate in plan["crates"]
    ):
        return _public(plan, preview=False, written=False)
    _require_apps(plan["kind"], serato_running, rekordbox_open)
    copied: list[tuple[Path, str]] = []
    dest_root = Path(str(plan["dest"]))
    extra = _extra_files(plan)

    def body(conn: sqlite3.Connection, write: object) -> dict[str, object]:
        session = write
        session.set_target(IMPORT_FOLDER)  # type: ignore[attr-defined]
        id_for: dict[str, int] = {}
        for item in plan["matched"]:
            asset_id = item.get("asset_id")
            stick_path = item.get("stick_path")
            if isinstance(asset_id, int) and isinstance(stick_path, str):
                id_for[stick_path] = asset_id
        stick_root = Path(str(plan["drive"]))
        inserted: list[tuple[int, str, str]] = []
        for item in plan["copy"]:
            stick_path = str(item.get("stick_path") or "")
            source = _safe_file(stick_root, Path(stick_path))
            target = _safe_under(dest_root, Path(str(item["dest_path"])))
            if source is None or target is None:
                raise LibraryError(VERIFY, 500)
            if item.get("present") is True:
                if not target.is_file() or _sha256(target) != str(item.get("sha256") or ""):
                    raise LibraryError(VERIFY, 500)
            else:
                digest = _copy_new(source, target, dest_root)
                copied.append((target, digest))
            asset_id = _insert_asset(conn, space, target, item)
            id_for[stick_path] = asset_id
            id_for[str(source)] = asset_id
            inserted.append(
                (
                    asset_id,
                    str(item.get("title") or target.stem),
                    str(item.get("artist") or ""),
                )
            )
        created = _recreate_crates(conn, space, plan["crates"], id_for)
        filled = 0
        if import_cues:
            filled = _carry_missing_cues(plan["cue_fills"])
        _verify(conn, space, created, copied, inserted)

        def check(verify: sqlite3.Connection) -> None:
            try:
                _verify(verify, space, created, copied, inserted)
            except LibraryError as exc:
                raise safe_write.VerifyMismatch(VERIFY) from exc

        session.check(check)  # type: ignore[attr-defined]
        public = _public(plan, preview=False, written=True)
        public.update(
            {
                "copied": len(copied),
                "matched": len(plan["matched"]),
                "crates": created,
                "cues_filled": filled,
                "snapshot_id": getattr(session, "snapshot_id", None),
            }
        )
        return public

    try:
        result = safe_write.run("stick_import", IMPORT_FOLDER, body, extra_files=extra)
    except Exception:
        _remove_copies(copied)
        raise
    snapshot_id = result.get("snapshot_id")
    if result.get("written") and isinstance(snapshot_id, str) and snapshot_id:
        _remember(snapshot_id, copied, str(plan["drive"]), _library_mark())
    return result


def undo(
    snapshot_id: str,
    *,
    serato_running: RunningFn | None = None,
) -> dict[str, object]:
    """Put the pre-import snapshot back and remove unchanged copies.

    Args:
        snapshot_id: Id returned by apply.
        serato_running: Test stand-in.

    Returns:
        ``undone`` true.
    """
    import safe_write

    running = snapshots.serato_dj_running if serato_running is None else serato_running
    if running():
        raise library.SeratoOpen(library.serato_status())
    record = _record()
    if record is None or record.get("snapshot_id") != snapshot_id:
        raise LibraryError(UNDO_MISSING, 409)
    copies = record.get("copies")
    if not isinstance(copies, list):
        raise LibraryError(UNDO_MISSING, 409)
    stored = record.get("library")
    if not isinstance(stored, str) or stored != _library_mark():
        raise LibraryError(UNDO_CHANGED, 409)
    safe_write.undo_preimage(snapshot_id, operation="stick_import_undo", target=IMPORT_FOLDER)
    removed = 0
    for row in copies:
        if not isinstance(row, dict):
            continue
        path = Path(str(row.get("path") or ""))
        digest = str(row.get("sha256") or "")
        if path.is_file() and digest and _sha256(path) == digest:
            path.unlink()
            removed += 1
    _forget()
    return {
        "ok": True,
        "preview": False,
        "written": True,
        "undone": True,
        "removed": removed,
        "snapshot_id": snapshot_id,
    }


def action(payload: Mapping[str, object]) -> dict[str, object]:
    """Run one ``POST /api/stick-import`` request.

    Args:
        payload: ``action`` is ``preview``, ``apply``, or ``undo``.
            ``apply`` writes only when ``confirm`` is true.

    Returns:
        That action's result.
    """
    kind = payload.get("action")
    if kind not in {"preview", "apply", "undo"}:
        raise LibraryError("That action is not available.", 400)
    if kind == "undo":
        if payload.get("confirm") is not True:
            record = _record()
            return {
                "preview": True,
                "written": False,
                "undone": False,
                "snapshot_id": None if record is None else record.get("snapshot_id"),
            }
        snapshot_id = payload.get("snapshot_id")
        if not isinstance(snapshot_id, str) or not snapshot_id:
            raise LibraryError(UNDO_MISSING, 409)
        return undo(snapshot_id)
    drive = payload.get("drive")
    dest = payload.get("dest")
    space = payload.get("space") or library.LIBRARY_SPACE
    if not isinstance(drive, str):
        raise LibraryError(NEEDS_DRIVE, 400)
    if not isinstance(space, str):
        raise LibraryError("That space is not available here.")
    dest_text = dest if isinstance(dest, str) else ""
    import_cues = payload.get("import_cues") is True
    if kind == "preview" or payload.get("confirm") is not True:
        if kind == "apply" and payload.get("confirm") is not True:
            plan = preview(drive, dest_text, space, import_cues=import_cues)
            plan["needs_confirm"] = True
            return plan
        return preview(drive, dest_text, space, import_cues=import_cues)
    fingerprint = payload.get("fingerprint")
    if not isinstance(fingerprint, str) or not fingerprint:
        raise LibraryError(FINGERPRINT, 409)
    return apply(
        drive,
        dest_text,
        space,
        import_cues=import_cues,
        fingerprint=fingerprint,
    )


def _plan(
    drive: str,
    dest: str,
    space: str,
    *,
    import_cues: bool,
) -> dict[str, object]:
    """Return the internal plan, including Path objects as strings."""
    if space not in library.ALLOWED_SPACES:
        raise LibraryError("That space is not available here.")
    root = _require_root(drive)
    scanned = scan_stick(root)
    dest_root = _require_dest(dest, root)
    library_index = _library_index(space)
    matched: list[dict[str, object]] = []
    copies: list[dict[str, object]] = []
    skipped: list[dict[str, object]] = []
    cue_fills: list[dict[str, object]] = []
    seen_stick: set[str] = set()
    crate_plans: list[dict[str, object]] = []
    for crate in scanned["crates"]:
        members: list[str] = []
        tracks = crate.get("tracks") if isinstance(crate, dict) else None
        if not isinstance(tracks, list):
            continue
        for track in tracks:
            if not isinstance(track, dict):
                continue
            stick_path = track.get("path")
            if not isinstance(stick_path, str) or not stick_path:
                skipped.append({"file": track.get("file"), "reason": "missing"})
                continue
            members.append(stick_path)
            if stick_path in seen_stick:
                continue
            seen_stick.add(stick_path)
            decision = _classify(Path(stick_path), dest_root, library_index, root)
            decision["stick_path"] = stick_path
            decision["file"] = Path(stick_path).name
            if decision["action"] == "match":
                matched.append(decision)
                library_path = decision.get("library_path")
                if (
                    import_cues
                    and isinstance(library_path, str)
                    and _needs_cue_fill(stick_path, library_path)
                ):
                    cue_fills.append(
                        {
                            "stick_path": stick_path,
                            "library_path": library_path,
                        }
                    )
            elif decision["action"] == "copy":
                copies.append(decision)
            else:
                skipped.append(decision)
        crate_plans.append(
            {
                "name": crate.get("name"),
                "kind": crate.get("kind"),
                "tracks": members,
            }
        )
    copies, skipped = _refuse_dest_collisions(copies, skipped)
    fingerprint = _fingerprint(
        root, dest_root, copies, matched, crate_plans, import_cues, cue_fills
    )
    return {
        "status": scanned["status"],
        "drive": str(root),
        "kind": scanned["kind"],
        "dest": str(dest_root),
        "space": space,
        "crates": crate_plans,
        "copy": copies,
        "matched": matched,
        "skipped": skipped,
        "cue_fills": cue_fills,
        "import_cues": import_cues,
        "fingerprint": fingerprint,
        "overwrite": False,
        "stick_writes": False,
    }


def _classify(
    stick_file: Path,
    dest_root: Path,
    index: dict[str, object],
    stick_root: Path,
) -> dict[str, object]:
    """Decide match, copy, or skip for one stick file."""
    if stick_file.is_symlink() or not stick_file.is_file():
        return {"action": "skip", "reason": "missing"}
    digest = _sha256(stick_file)
    by_hash = index["by_hash"]
    assert isinstance(by_hash, dict)
    hashed = by_hash.get(digest)
    hit = None if hashed is None else {**hashed, "match": "fingerprint"}
    tags_found = tags.read_text_tags(stick_file)
    title = tags_found.get("title") or stick_file.stem
    artist = tags_found.get("artist") or ""
    if hit is None:
        hit = _tag_hit(index, title, artist, None)
    dest_path = _dest_for(stick_file, stick_root, dest_root)
    if dest_path is None:
        return {"action": "refuse", "reason": "overwrite", "sha256": digest}
    present = False
    if dest_path.exists():
        if dest_path.is_file() and _sha256(dest_path) == digest:
            if hit is None:
                present = True
            # Same bytes already in the copy folder and already in the library:
            # keep the library match below.
        else:
            return {
                "action": "refuse",
                "reason": "overwrite",
                "dest_path": str(dest_path),
                "sha256": digest,
            }
    if isinstance(hit, dict):
        return {
            "action": "match",
            "reason": hit.get("match"),
            "asset_id": hit.get("id"),
            "library_path": hit.get("path"),
            "dest_path": str(dest_path),
            "sha256": digest,
            "match": hit.get("match"),
            "title": title,
            "artist": artist,
        }
    return {
        "action": "copy",
        "reason": "already_copied" if present else None,
        "dest_path": str(dest_path),
        "sha256": digest,
        "title": title,
        "artist": artist,
        "size": stick_file.stat().st_size,
        "present": present,
    }


def _tag_hit(
    index: dict[str, object],
    title: str,
    artist: str,
    length_ms: int | None,
) -> dict[str, object] | None:
    """Return a library row with the same title and artist, or None."""
    if not title.strip() or not artist.strip():
        return None
    by_tags = index["by_tags"]
    assert isinstance(by_tags, dict)
    key = (_fold(title), _fold(artist))
    rows = by_tags.get(key)
    if not isinstance(rows, list) or not rows:
        return None
    if length_ms is None:
        chosen = rows[0]
        return {
            "id": chosen["id"],
            "path": chosen["path"],
            "match": "tags",
        }
    for row in rows:
        stored = row.get("length_ms")
        if isinstance(stored, int) and abs(stored - length_ms) <= LENGTH_SLACK_MS:
            return {"id": row["id"], "path": row["path"], "match": "tags"}
    return None


def _library_index(space: str) -> dict[str, object]:
    """Hash and tag index of tracks already in the library."""
    by_hash: dict[str, dict[str, object]] = {}
    by_tags: dict[tuple[str, str], list[dict[str, object]]] = {}
    if not Path(library.MASTER).is_file():
        return {"by_hash": by_hash, "by_tags": by_tags}
    with closing(library.read_conn()) as conn:
        rows = conn.execute(
            """
            SELECT a.id, a.name, a.artist, a.length_ms, a.portable_id, a.file_name
            FROM asset a
            JOIN space_asset sa ON sa.asset_id = a.id
            JOIN space s ON s.id = sa.space_id
            WHERE s.name = ?
            """,
            (space,),
        ).fetchall()
    for row in rows:
        path = library._resolved(row["portable_id"] if isinstance(row["portable_id"], str) else None)
        record = {
            "id": int(row["id"]),
            "path": path,
            "length_ms": int(row["length_ms"]) if isinstance(row["length_ms"], int) else None,
        }
        title = str(row["name"] or "")
        artist = str(row["artist"] or "")
        if title.strip() and artist.strip():
            by_tags.setdefault((_fold(title), _fold(artist)), []).append(record)
        if path and Path(path).is_file() and not Path(path).is_symlink():
            try:
                by_hash[_sha256(Path(path))] = record
            except OSError:
                continue
    return {"by_hash": by_hash, "by_tags": by_tags}


def _serato_crates(root: Path, serato: Path) -> list[dict[str, object]]:
    """Read ``.crate`` files. Smart crates are listed with no tracks."""
    files, _errors = drive_check._crate_files(serato)
    parsed = drive_check._parse_crates(serato, files, [])
    crates: list[dict[str, object]] = []
    for item in parsed:
        tracks: list[dict[str, object]] = []
        if not item.smart:
            for stored in item.paths:
                found = _resolve_on_stick(root, stored)
                tracks.append(
                    {
                        "stored": stored,
                        "path": None if found is None else str(found),
                        "file": Path(stored.replace("\\", "/")).name,
                    }
                )
        crates.append(
            {
                "name": item.label,
                "kind": "smart" if item.smart else "serato",
                "tracks": tracks,
            }
        )
    return crates


def _rekordbox_crates(
    root: Path,
    pdb: Path | None,
    onelib: Path | None,
) -> list[dict[str, object]]:
    """Read Device Library playlists, then OneLibrary when pdb is absent."""
    playlists: list[dict[str, object]] = []
    source = "rekordbox"
    if pdb is not None:
        try:
            safe_pdb = _safe_file(root, pdb)
            if safe_pdb is None:
                playlists = []
            else:
                playlists = usb_playlist_drift.read_playlists_pdb(safe_pdb.read_bytes())
        except (OSError, ValueError):
            playlists = []
    elif onelib is not None:
        source = "onelibrary"
        try:
            safe_lib = _safe_file(root, onelib)
            if safe_lib is None:
                playlists = []
            else:
                wal_path = Path(str(safe_lib) + "-wal")
                safe_wal = _safe_file(root, wal_path)
                wal = safe_wal.read_bytes() if safe_wal is not None else None
                playlists = usb_playlist_drift.read_playlists_onelibrary(safe_lib.read_bytes(), wal)
        except (OSError, ValueError):
            playlists = []
    crates: list[dict[str, object]] = []
    for row in playlists:
        tracks: list[dict[str, object]] = []
        raw_tracks = row.get("tracks")
        if isinstance(raw_tracks, list):
            for stored in raw_tracks:
                if not isinstance(stored, str):
                    continue
                found = _resolve_on_stick(root, stored)
                tracks.append(
                    {
                        "stored": stored,
                        "path": None if found is None else str(found),
                        "file": Path(stored.replace("\\", "/")).name,
                    }
                )
        crates.append(
            {
                "name": row.get("name") or row.get("path"),
                "kind": source,
                "tracks": tracks,
            }
        )
    return crates


def _extra_files(plan: Mapping[str, object]) -> list[Path]:
    """Library files this write will rewrite. New copies stay out of the snapshot."""
    extra: list[Path] = []
    seen: set[str] = set()
    if plan.get("import_cues") is True:
        fills = plan.get("cue_fills")
        if isinstance(fills, list):
            for item in fills:
                if not isinstance(item, dict):
                    continue
                library_path = item.get("library_path")
                if isinstance(library_path, str) and library_path and library_path not in seen:
                    seen.add(library_path)
                    extra.append(Path(library_path))
    return extra


def _copy_new(source: Path, target: Path, dest_root: Path) -> str:
    """Copy one new file. An existing destination is refused."""
    safe_target = _safe_under(dest_root, target)
    if safe_target is None:
        raise LibraryError(DEST_LINK, 400)
    if safe_target.exists() or os.path.islink(os.fspath(safe_target)):
        raise LibraryError(OVERWRITE, 409)
    target = safe_target
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target, follow_symlinks=False)
    digest = _sha256(target)
    if digest != _sha256(source):
        target.unlink(missing_ok=True)
        raise LibraryError(VERIFY, 500)
    return digest


def _insert_asset(
    conn: sqlite3.Connection,
    space: str,
    path: Path,
    item: Mapping[str, object],
) -> int:
    """Insert one library row for a copied file."""
    portable = library._portable_for_existing_file(str(path))
    title = str(item.get("title") or path.stem)
    artist = str(item.get("artist") or "")
    size = path.stat().st_size
    now = int(time.time())
    location_id = _location_id(conn)
    columns = library._columns(conn, "asset")
    fields: dict[str, object] = {
        "name": title,
        "artist": artist,
        "portable_id": portable,
        "file_name": path.name,
        "file_size": size,
        "is_missing": 0,
        "location_id": location_id,
        "time_added": now,
        "time_modified": now,
    }
    present = {key: value for key, value in fields.items() if key in columns}
    names = ", ".join(present)
    slots = ", ".join("?" for _ in present)
    conn.execute(
        f"INSERT INTO asset ({names}) VALUES ({slots})",
        tuple(present.values()),
    )
    asset_id = int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])
    library._space_asset(conn, asset_id, space, create=True)
    return asset_id


def _recreate_crates(
    conn: sqlite3.Connection,
    space: str,
    crates: Sequence[Mapping[str, object]],
    id_for: Mapping[str, int],
) -> list[dict[str, object]]:
    """Create ``From stick`` and one child crate per stick crate."""
    root_id = library._space_root(conn, space)
    generated_id = library._find_child(conn, root_id, GENERATED_FOLDER, 1)
    if generated_id is None:
        made = library._create_crate(conn, space, root_id, GENERATED_FOLDER, False, None)
        generated_id = made["id"]
    if not isinstance(generated_id, int):
        raise LibraryError("The crate could not be created.")
    folder_id = library._find_child(conn, generated_id, IMPORT_FOLDER, 1)
    if folder_id is None:
        made = library._create_crate(conn, space, generated_id, IMPORT_FOLDER, False, None)
        folder_id = made["id"]
    if not isinstance(folder_id, int):
        raise LibraryError("The crate could not be created.")
    created: list[dict[str, object]] = []
    for crate in crates:
        name = str(crate.get("name") or "Imported")
        child_id = library._find_child(conn, folder_id, name, 1)
        if child_id is None:
            made = library._create_crate(conn, space, folder_id, name, False, None)
            child_id = made["id"]
        if not isinstance(child_id, int):
            raise LibraryError("The crate could not be created.")
        added = 0
        members_added: list[int] = []
        tracks = crate.get("tracks")
        if isinstance(tracks, list):
            for stick_path in tracks:
                asset_id = id_for.get(str(stick_path))
                if asset_id is None:
                    continue
                library._membership(conn, child_id, asset_id, space, True)
                added += 1
                members_added.append(asset_id)
        created.append(
            {"id": child_id, "name": name, "added": added, "members": members_added}
        )
    return created


def _needs_cue_fill(stick_path: str, library_path: str) -> bool:
    """True when the library file has no cues and the stick file does."""
    library_file = Path(library_path)
    if not library_file.is_file() or library_file.is_symlink():
        return False
    if tags.read_serato_tags(str(library_file))["cues"]:
        return False
    return bool(tags.read_serato_tags(stick_path)["cues"])


def _carry_missing_cues(fills: Sequence[Mapping[str, object]]) -> int:
    """Copy stick cues onto a matched file that has none. Existing cues stay."""
    filled = 0
    for item in fills:
        stick_path = item.get("stick_path")
        library_path = item.get("library_path")
        if not isinstance(stick_path, str) or not isinstance(library_path, str):
            continue
        library_file = Path(library_path)
        if not library_file.is_file() or library_file.is_symlink():
            continue
        if tags.read_serato_tags(str(library_file))["cues"]:
            continue
        if not tags.read_serato_tags(stick_path)["cues"]:
            continue
        result = tags.copy_serato_geob(stick_path, library_file)
        if result.get("status") == "copied":
            filled += 1
    return filled


def _verify(
    conn: sqlite3.Connection,
    space: str,
    created: Sequence[Mapping[str, object]],
    copied: Sequence[tuple[Path, str]],
    inserted: Sequence[tuple[int, str, str]],
) -> None:
    """Fail when a copy, inserted track, or crate membership does not match."""
    del space
    for path, digest in copied:
        if not path.is_file() or _sha256(path) != digest:
            raise LibraryError(VERIFY, 500)
    for asset_id, name, artist in inserted:
        row = conn.execute(
            "SELECT name, artist FROM asset WHERE id = ?",
            (asset_id,),
        ).fetchone()
        if row is None or str(row[0] or "") != name or str(row[1] or "") != artist:
            raise LibraryError(VERIFY, 500)
    for crate in created:
        crate_id = crate.get("id")
        if not isinstance(crate_id, int):
            raise LibraryError(VERIFY, 500)
        named = conn.execute(
            "SELECT name FROM container WHERE id = ?",
            (crate_id,),
        ).fetchone()
        if named is None:
            raise LibraryError(VERIFY, 500)
        members = crate.get("members")
        if not isinstance(members, list):
            raise LibraryError(VERIFY, 500)
        stored = {
            int(row[0])
            for row in conn.execute(
                """
                SELECT ca.asset_id FROM container_asset ca
                JOIN location_container lc ON lc.id = ca.location_container_id
                WHERE lc.container_id = ?
                """,
                (crate_id,),
            )
            if row[0] is not None
        }
        for asset_id in members:
            if not isinstance(asset_id, int) or asset_id not in stored:
                raise LibraryError(VERIFY, 500)


def _public(plan: Mapping[str, object], *, preview: bool, written: bool) -> dict[str, object]:
    """JSON-safe plan for the page."""
    refuse = [
        item
        for item in (plan.get("skipped") or [])
        if isinstance(item, dict) and item.get("reason") == "overwrite"
    ]
    return {
        "ok": True,
        "preview": preview,
        "written": written,
        "status": plan.get("status"),
        "drive": plan.get("drive"),
        "kind": plan.get("kind"),
        "dest": plan.get("dest"),
        "space": plan.get("space"),
        "crates": plan.get("crates"),
        "copy": plan.get("copy"),
        "matched": plan.get("matched"),
        "skipped": plan.get("skipped"),
        "copy_count": len(plan.get("copy") or []),
        "matched_count": len(plan.get("matched") or []),
        "skipped_count": len(plan.get("skipped") or []),
        "overwrite_refused": len(refuse),
        "import_cues": plan.get("import_cues"),
        "cue_fills": plan.get("cue_fills"),
        "fingerprint": plan.get("fingerprint"),
        "overwrite": False,
        "stick_writes": False,
        "folder": GENERATED_FOLDER,
        "import_folder": IMPORT_FOLDER,
    }


def _require_root(drive: str) -> Path:
    """Return a connected stick directory, or raise."""
    root = _optional_root(drive)
    if root is None:
        if not isinstance(drive, str) or not drive.strip():
            raise LibraryError(NEEDS_DRIVE, 400)
        raise LibraryError("That drive is not connected.", 400)
    return root


def _optional_root(drive: str) -> Path | None:
    """Return the stick path when it is a real directory."""
    if not isinstance(drive, str) or not drive.strip() or "\x00" in drive:
        return None
    raw = drive.strip()
    if not os.path.isabs(raw):
        raise LibraryError(NEEDS_DRIVE, 400)
    lexical = _checked_absolute(raw)
    if lexical is None:
        return None
    try:
        if os.path.islink(lexical):
            raise LibraryError(STICK_LINK, 400)
    except OSError:
        return None
    normalized = _normalized(lexical)
    if normalized is None:
        return None
    try:
        if not os.path.isdir(normalized):
            return None
    except OSError:
        return None
    return Path(normalized)


def _require_dest(dest: str, stick: Path) -> Path:
    """Return a copy folder that is not the stick or the library."""
    text = dest.strip() if isinstance(dest, str) else ""
    if not text:
        text = _default_dest_text()
    if not text or "\x00" in text:
        raise LibraryError(NEEDS_DEST, 400)
    if not os.path.isabs(text):
        raise LibraryError(NEEDS_DEST, 400)
    lexical = _checked_absolute(text)
    if lexical is None:
        raise LibraryError(NEEDS_DEST, 400)
    try:
        if os.path.islink(lexical):
            raise LibraryError(DEST_LINK, 400)
    except OSError as exc:
        raise LibraryError(NEEDS_DEST, 400) from exc
    normalized = _normalized(lexical)
    if normalized is None:
        raise LibraryError(NEEDS_DEST, 400)
    resolved = Path(normalized)
    if _contained(stick, resolved) or resolved == stick:
        raise LibraryError(DEST_STICK, 400)
    master_text = os.path.realpath(library.MASTER) if os.path.exists(library.MASTER) else library.MASTER
    library_dir = Path(os.path.dirname(master_text))
    if _contained(library_dir, resolved) or resolved == library_dir:
        raise LibraryError(DEST_LIBRARY, 400)
    if resolved.name == "_Serato_" or "_Serato_" in resolved.parts:
        raise LibraryError(DEST_SERATO, 400)
    return resolved


def _default_dest_text() -> str:
    """Prefer the first music root, then a From stick folder under it."""
    try:
        roots = music_roots.music_roots()
    except (OSError, LibraryError, sqlite3.Error):
        roots = []
    for row in roots:
        path = row.get("path") if isinstance(row, dict) else None
        if isinstance(path, str) and path and Path(path).is_dir():
            return str(Path(path) / IMPORT_FOLDER)
    home_music = Path.home() / "Music" / IMPORT_FOLDER
    return str(home_music)


def _serato_dir(root: Path) -> Path | None:
    """Return ``_Serato_`` on this stick, or None."""
    candidate = _safe_dir(root, root / "_Serato_")
    return candidate


def _find_named(root: Path, parts: tuple[str, ...]) -> Path | None:
    """Find a relative path, ignoring ASCII case."""
    base = _normalized(root)
    if base is None:
        return None
    current = base
    for part in parts:
        if part in {"", ".", ".."} or os.sep in part or (os.altsep and os.altsep in part):
            return None
        try:
            names = os.listdir(current)
        except OSError:
            return None
        match = next((name for name in names if name.casefold() == part.casefold()), None)
        if match is None:
            return None
        joined = os.path.normpath(os.path.join(current, match))
        if joined != base and not joined.startswith(base + os.sep):
            return None
        try:
            if os.path.islink(joined):
                return None
        except OSError:
            return None
        safe = _safe_under(Path(base), Path(joined))
        if safe is None:
            return None
        current = os.fspath(safe)
    return Path(current) if os.path.isfile(current) else None


def _resolve_on_stick(root: Path, stored: str) -> Path | None:
    """Resolve a crate or playlist path onto this stick."""
    text = unicodedata.normalize("NFC", stored.replace("\\", "/")).strip()
    if not text or "\x00" in text:
        return None
    if len(text) >= 2 and text[0].isalpha() and text[1] == ":":
        text = text[2:]
    relative = text.lstrip("/")
    if ".." in Path(relative).parts:
        return None
    direct = root / relative
    found = _case_walk(root, relative)
    candidate = found if found is not None else direct
    resolved = _safe_file(root, candidate)
    if resolved is None:
        return None
    if resolved.suffix.casefold() not in AUDIO_SUFFIXES:
        return None
    return resolved


def _case_walk(root: Path, relative: str) -> Path | None:
    """Walk ``relative`` under ``root``, ignoring ASCII case."""
    base = _normalized(root)
    if base is None:
        return None
    current = base
    for part in Path(relative).parts:
        if part in {"", ".", ".."} or os.sep in part or (os.altsep and os.altsep in part):
            return None
        try:
            names = os.listdir(current)
        except OSError:
            return None
        match = next((name for name in names if name.casefold() == part.casefold()), None)
        if match is None:
            return None
        joined = os.path.normpath(os.path.join(current, match))
        if joined != base and not joined.startswith(base + os.sep):
            return None
        try:
            if os.path.islink(joined):
                return None
        except OSError:
            return None
        safe = _safe_under(Path(base), Path(joined))
        if safe is None:
            return None
        current = os.fspath(safe)
    return Path(current)


def _checked_absolute(text: str) -> str | None:
    """Return a normalized absolute path that stays under the filesystem root.

    ``os.path.normpath`` plus a prefix check is a sanitizer CodeQL
    recognizes. The result does not follow shortcuts, so a later
    ``os.path.islink`` still sees a symlink the user named.
    """
    if "\x00" in text or not os.path.isabs(text):
        return None
    try:
        lexical = os.path.normpath(text)
    except (OSError, ValueError):
        return None
    if os.name == "nt":
        prefix = os.path.splitdrive(lexical)[0] + "\\"
    else:
        prefix = os.path.abspath(os.sep)
    if not prefix or not lexical.startswith(prefix):
        return None
    return lexical


def _normalized(path: Path | str) -> str | None:
    """Return a real path that stays under the filesystem root.

    ``os.path.realpath`` plus a prefix check is the sanitizer CodeQL
    recognizes for ``py/path-injection``. ``Path.resolve`` is not.
    """
    return stick_health.normalized_drive(path)


def _dest_for(stick_file: Path, stick_root: Path, dest_root: Path) -> Path | None:
    """Keep the stick folder layout under the copy folder."""
    safe = _safe_file(stick_root, stick_file)
    if safe is None:
        return None
    base = _normalized(stick_root)
    if base is None:
        return None
    full = os.fspath(safe)
    if full != base and not full.startswith(base + os.sep):
        return None
    if not full.startswith(base + os.sep):
        return None
    relative = full[len(base) + 1 :]
    if not relative or ".." in Path(relative).parts:
        return None
    joined = os.path.normpath(os.path.join(os.fspath(dest_root), relative))
    return _safe_under(dest_root, Path(joined))


def _refuse_dest_collisions(
    copies: list[dict[str, object]],
    skipped: list[dict[str, object]],
) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    """Refuse two planned copies that would land on the same destination."""
    seen: set[str] = set()
    kept: list[dict[str, object]] = []
    for item in copies:
        dest_path = item.get("dest_path")
        if not isinstance(dest_path, str) or not dest_path or dest_path in seen:
            skipped.append({**item, "action": "refuse", "reason": "overwrite"})
            continue
        seen.add(dest_path)
        kept.append(item)
    return kept, skipped


def _library_mark() -> str:
    """Hash library rows so undo can refuse a later edit."""
    conn = library.read_conn()
    try:
        digest = hashlib.sha256()
        for table in ("asset", "container", "container_asset"):
            digest.update(table.encode("utf-8"))
            rows = conn.execute(f"SELECT * FROM {table} ORDER BY id").fetchall()
            for row in rows:
                digest.update(repr(tuple(row)).encode("utf-8"))
        return digest.hexdigest()
    finally:
        conn.close()


def _safe_under(root: Path, candidate: Path) -> Path | None:
    """Return ``candidate`` only when its real path stays inside ``root``."""
    base = _normalized(root)
    if base is None:
        return None
    try:
        full = os.path.normpath(os.path.realpath(os.fspath(candidate)))
    except (OSError, ValueError):
        return None
    if full != base and not full.startswith(base + os.sep):
        return None
    return Path(full)


def _safe_file(root: Path, candidate: Path) -> Path | None:
    """Return a real file inside ``root``, or None."""
    safe = _safe_under(root, candidate)
    if safe is None:
        return None
    try:
        if os.path.islink(os.fspath(safe)) or not os.path.isfile(os.fspath(safe)):
            return None
    except OSError:
        return None
    return safe


def _safe_dir(root: Path, candidate: Path) -> Path | None:
    """Return a real directory inside ``root``, or None."""
    safe = _safe_under(root, candidate)
    if safe is None:
        return None
    try:
        if os.path.islink(os.fspath(safe)) or not os.path.isdir(os.fspath(safe)):
            return None
    except OSError:
        return None
    return safe


def _contained(root: Path, candidate: Path) -> bool:
    """True when ``candidate`` is ``root`` or a path inside it."""
    return _safe_under(root, candidate) is not None


def _sha256(path: Path) -> str:
    """Return the SHA-256 of one file."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(HASH_CHUNK)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _fold(value: str) -> str:
    """Casefold a tag for matching."""
    return unicodedata.normalize("NFC", value).strip().casefold()


def _fingerprint(
    root: Path,
    dest: Path,
    copies: Sequence[Mapping[str, object]],
    matched: Sequence[Mapping[str, object]],
    crates: Sequence[Mapping[str, object]],
    import_cues: bool,
    cue_fills: Sequence[Mapping[str, object]],
) -> str:
    """Hash the plan so apply can refuse a stale preview."""
    payload = {
        "drive": str(root),
        "dest": str(dest),
        "copy": [
            {"sha256": item.get("sha256"), "dest_path": item.get("dest_path")}
            for item in copies
        ],
        "matched": [item.get("asset_id") for item in matched],
        "crates": [item.get("name") for item in crates],
        "import_cues": import_cues,
        "cue_fills": [
            {
                "stick_path": item.get("stick_path"),
                "library_path": item.get("library_path"),
            }
            for item in cue_fills
        ],
    }
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def _location_id(conn: sqlite3.Connection) -> int:
    """Return a location id already used by this library, else 1."""
    row = conn.execute(
        "SELECT location_id FROM asset WHERE location_id IS NOT NULL LIMIT 1"
    ).fetchone()
    if row is not None and row[0] is not None:
        return int(row[0])
    return 1


def _require_apps(
    kind: object,
    serato_running: RunningFn | None,
    rekordbox_open: RunningFn | None,
) -> None:
    """Refuse a write while Serato, or rekordbox for a rekordbox stick, is open."""
    running = snapshots.serato_dj_running if serato_running is None else serato_running
    if running():
        raise library.SeratoOpen(library.serato_status())
    if kind in {"rekordbox", "both"}:
        opened = (
            bool(other_dj.apps_open(["rekordbox"]))
            if rekordbox_open is None
            else rekordbox_open()
        )
        if opened:
            raise LibraryError(REKORDBOX, 409)


def _store_path() -> Path:
    """Undo record beside settings."""
    return Path(app_config.config_dir()) / STORE_NAME


def _remember(
    snapshot_id: str,
    copies: Sequence[tuple[Path, str]],
    drive: str,
    library_mark: str,
) -> None:
    """Save the undo record. Does not write the stick."""
    payload = {
        "snapshot_id": snapshot_id,
        "drive": drive,
        "library": library_mark,
        "copies": [{"path": str(path), "sha256": digest} for path, digest in copies],
    }
    path = _store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def _record() -> dict[str, object] | None:
    """Return the saved undo record, or None."""
    path = _store_path()
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def _forget() -> None:
    """Remove the undo record."""
    try:
        _store_path().unlink()
    except OSError:
        return


def _remove_copies(copied: Sequence[tuple[Path, str]]) -> None:
    """Delete copies this failed write created."""
    for path, digest in copied:
        try:
            if path.is_file() and _sha256(path) == digest:
                path.unlink()
        except OSError:
            continue


def main(argv: Sequence[str] | None = None) -> int:
    """Print the crate list for one stick. Writes nothing."""
    parser = argparse.ArgumentParser(description="List crates on a Serato or rekordbox stick.")
    parser.add_argument("drive")
    args = parser.parse_args(argv)
    try:
        report = listing(args.drive)
    except LibraryError as exc:
        print(exc.message, file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
