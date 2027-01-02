#!/usr/bin/env python3
"""Named USB stick presets for Gig readiness (#549).

A preset is a saved pack of crates, a stick layout, and player settings.
It lives in ``usb-presets.json`` beside settings, never on the stick and
never inside the Serato folder. Preview is read-only. Apply writes only
while Serato DJ and rekordbox are quit, after a library snapshot when
``master.sqlite`` exists, and only inside the DJ app folders
(``_Serato_``, ``PIONEER``) and the music folder the preset named.

Clearing playlists already on the stick is off until the caller sends
``clear_playlists`` true and ``confirm_clear`` true. A declined clear
leaves playlists this preset is not writing. A playlist whose name and
folder path already match is updated in place. The write never creates a
``Playlist (1)`` copy. A track the DJ removed from that playlist since
the last write stays out (#529). A Never export track is removed from a
same-named playlist even when there is no last-written record, and even
when the DJ added that track on the stick. An archive-role drive is
refused before any stick file is created. The stick is never formatted.
A failed write puts the previous stick bytes back. Undo restores that
journal when the stick still matches. APFS, NTFS, and read-only sticks
are refused. exFAT, and FAT32 on a GUID map, are warnings. A track
already on the stick is kept only when its content hash matches. Each
new file is read back from a side file before it replaces the previous
bytes. A write that was cut off stays in the journal until Finish or
Undo. Preview names kept and skipped tracks.

A rekordbox-layout apply that finds a rekordbox export database
snapshots those stick databases, then removes leftover
``exportSyncCore.db`` and its sidecars. The three export databases stay.
Whether a leftover sync file resurrects, deletes, or renames playlists
is unverified.

``python3 usb_presets.py`` prints the saved presets. Ideas only from
Stickmate (GPL-3.0); that source is not copied.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import struct
import uuid
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

import app_config
import drive_check
import drive_crates
import drive_roles
import folder_sync
import gig_check
import last_written
import library
import other_dj
import snapshots
import stick_health
from library import LibraryError

STORE_NAME = "usb-presets.json"
JOURNAL_NAME = "usb-preset-undo"
NAME_MAX = 80
TEMPO_MAX = 16
ACTIONS = frozenset({"save", "delete", "preview", "apply", "undo", "resume"})
CRATE_VERSION = "1.0/Serato ScratchLive Crate"
SNAPSHOT_REASON = "Before USB stick preset."
SERATO_DIR = "_Serato_"
PIONEER_DIR = "PIONEER"
DEFAULT_MUSIC = "Music"
PLAYLIST_SUFFIX = frozenset({".crate", ".scrate"})
REKORDBOX_PLAYLIST_SUFFIX = frozenset({".m3u", ".m3u8", ".xml"})

INVALID = "That request is not valid."
NAME_BAD = "Give this USB preset a name. Nothing was saved."
NAME_TAKEN = "A USB preset with that name is already saved. Nothing was saved."
PRESET_MISSING = "That USB preset is not saved."
CHOOSE_STICK = "Choose a gig or backup stick."
CHOOSE_CRATES = "Choose at least one crate for this USB preset."
MUSIC_BAD = "That music folder is not allowed on the stick. Nothing was written."
MUSIC_LINK = "That music folder is a shortcut. Nothing was written."
OUTSIDE = "That write would leave the DJ folders and the chosen music folder. Nothing was written."
UNREADABLE = "A playlist already on the stick could not be read. Nothing was written."
FINGERPRINT = "The stick plan changed. Review it again. Nothing was written."
SERATO_LINK = "That _Serato_ folder is a shortcut. Nothing was written."
PIONEER_LINK = "That PIONEER folder is a shortcut. Nothing was written."
STICK_SHORTCUT = "That stick path is a shortcut. Nothing was written."
UNDO_MISSING = "That USB preset write cannot be undone."
UNDO_CHANGED = "The stick changed after the preset write. Nothing was written."
VERIFY = "The stick write did not match. The stick was put back."
SNAPSHOT_FAILED = "The safety snapshot could not be saved. Nothing was written."
REKORDBOX = "Quit rekordbox first. Nothing was changed."
LIBRARY_TARGET = "That stick path is the Serato library folder. Nothing was written."
NOTE_SETTINGS = "settings_kept"
NOTE_PDB = "pdb_kept"
NOTE_SYNC_REMOVED = "sync_removed"
NOTE_SYNC_UNVERIFIED = "sync_unverified"
NOTE_SYNC_PLUG = "sync_plug"
NOTE_EXFAT = "format_exfat"
NOTE_FAT32_GUID = "format_fat32_guid"
NOTE_HFS = "format_hfs"
NOTE_FORMAT_UNKNOWN = "format_unknown"
NOTE_PARTITION_UNKNOWN = "partition_unknown"
FS_BLOCKED = "This stick is APFS or NTFS. Use FAT32 or exFAT. Nothing was written."
STICK_READONLY = "This stick is read-only. Nothing was written."
UNFINISHED = "Finish or undo the last USB preset write first. Nothing was written."
RESUME_MISSING = "There is no unfinished USB preset write to finish."
BLOCKED_FS = frozenset({"apfs", "ntfs", "ntfs3"})
EXFAT_FS = frozenset({"exfat", "exfatfs", "texfat"})

RunningFn = Callable[[], bool]
TakeFn = Callable[[], str]
_NAME_OK = re.compile(r"^[^\x00-\x1f]+$")
_FOLDER_OK = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._ -]{0,63}$")


def store_path() -> Path:
    """Return ``usb-presets.json`` beside settings."""
    return app_config.config_dir() / STORE_NAME


def listing(space: str = "") -> dict[str, object]:
    """Return saved presets, crates, and connected drives. Nothing is written.

    Args:
        space: Space whose crates the page can pack. Blank skips the library.

    Returns:
        ``presets``, ``crates``, and ``connected``. A missing library
        leaves ``crates`` empty.
    """
    crates: list[dict[str, object]] = []
    if space:
        try:
            crates = library_crates(space)
        except LibraryError:
            crates = []
    return {
        "presets": _public_presets(),
        "crates": crates,
        "connected": drive_roles.connected_drives(),
        "unfinished": unfinished_writes(),
        "preview": True,
        "written": False,
    }


def library_crates(space: str) -> list[dict[str, object]]:
    """List crates in one space. The database is not written.

    Args:
        space: Space name.

    Returns:
        ``id``, ``name``, and ``tracks`` for each crate that is not the
        space root.

    Raises:
        LibraryError: When the library cannot be read.
    """
    if space not in library.ALLOWED_SPACES:
        raise LibraryError("That space is not available here.")
    database = Path(library.MASTER)
    if not database.is_file():
        raise LibraryError("No Serato library was found on this computer.", 404)
    conn = gig_check.open_read_only(database)
    try:
        space_id = _space_id(conn, space)
        rows = conn.execute(
            "SELECT id, name, parent_id FROM container WHERE space_id = ? ORDER BY list_order, id",
            (space_id,),
        ).fetchall()
        found: list[dict[str, object]] = []
        for row in rows:
            crate_id = int(row[0])
            parent = row[2]
            if parent is None:
                continue
            members = _members(conn, [crate_id])
            found.append({
                "id": crate_id,
                "name": library.display_name(str(row[1] or "")),
                "tracks": len(members),
            })
        return found
    finally:
        conn.close()


def save_preset(payload: Mapping[str, object]) -> dict[str, object]:
    """Save or replace one named preset beside settings.

    The stick is not opened. Serato may stay open.

    Args:
        payload: ``name``, ``crates``, ``layout``, ``player_settings``,
            optional ``id`` to replace, and ``space``.

    Returns:
        The saved preset and ``written`` true for the sidecar only.

    Raises:
        LibraryError: When the name, crates, or layout is refused.
    """
    preset = _normalize_preset(payload, existing_id=_optional_id(payload.get("id")))
    stored = _load()
    for row in stored:
        if row["id"] != preset["id"] and str(row["name"]).casefold() == str(preset["name"]).casefold():
            raise LibraryError(NAME_TAKEN, 400)
    kept = [row for row in stored if row["id"] != preset["id"]]
    kept.append(preset)
    _save(kept)
    return {"preset": _public(preset), "presets": [_public(row) for row in kept], "written": True, "preview": False}


def delete_preset(preset_id: str) -> dict[str, object]:
    """Forget one preset. The stick is not opened.

    Args:
        preset_id: Saved id.

    Returns:
        Remaining presets.

    Raises:
        LibraryError: When the id is missing.
    """
    stored = _load()
    kept = [row for row in stored if row["id"] != preset_id]
    if len(kept) == len(stored):
        raise LibraryError(PRESET_MISSING, 404)
    _save(kept)
    return {"presets": [_public(row) for row in kept], "written": True, "preview": False}


def preview(
    stick: Path,
    preset_id: str,
    *,
    clear_playlists: bool = False,
    never_export: bool = True,
) -> dict[str, object]:
    """Describe one apply without creating a file.

    Args:
        stick: Stick root. The role is checked. Nothing is created.
        preset_id: Saved preset.
        clear_playlists: True plans to remove playlists already on the
            stick. The default leaves them.
        never_export: True leaves Never export tracks off the stick.
            False includes them for this one write.

    Returns:
        The plan, including ``fingerprint`` and ``preview`` true.

    Raises:
        LibraryError: When the stick, the preset, or a path is refused.
    """
    root = _require_stick(stick)
    _refuse_unfinished(root)
    preset = _require_preset(preset_id)
    return preview_row(
        root, preset, clear_playlists=clear_playlists, never_export=never_export
    )


def preview_row(
    root: Path,
    preset: Mapping[str, object],
    *,
    clear_playlists: bool = False,
    never_export: bool = True,
) -> dict[str, object]:
    """Describe one apply of a preset snapshot without creating a file.

    Args:
        root: Stick root already checked by :func:`_require_stick`.
        preset: Saved preset or a last-good layout snapshot of one.
        clear_playlists: True plans to remove playlists already on the
            stick. The default leaves them.
        never_export: True leaves Never export tracks off the stick.

    Returns:
        The plan, including ``fingerprint``, ``missing``, and ``preview`` true.

    Raises:
        LibraryError: When a path is refused.
    """
    _refuse_unfinished(root)
    plan = _plan(root, preset, clear_playlists=clear_playlists, never_export=never_export)
    return _report(root, preset, plan, preview=True, written=False, snapshot_id="")


def apply_preset(
    stick: Path,
    preset_id: str,
    *,
    confirm: bool,
    fingerprint: str,
    clear_playlists: bool = False,
    confirm_clear: bool = False,
    serato_running: RunningFn | None = None,
    rekordbox_open: RunningFn | None = None,
    take: TakeFn | None = None,
    never_export: bool = True,
) -> dict[str, object]:
    """Write one preset onto a gig or backup stick, or describe it.

    Confirm false returns the preview and does not create a file.
    Clearing playlists stays off unless both ``clear_playlists`` and
    ``confirm_clear`` are true.

    Args:
        stick: Stick root.
        preset_id: Saved preset.
        confirm: True publishes after the checks.
        fingerprint: Value from the preview.
        clear_playlists: True asks to clear playlists already on the stick.
        confirm_clear: True is the explicit clear confirmation.
        serato_running: None asks the operating system.
        rekordbox_open: None asks the operating system.
        take: None takes a library snapshot when ``master.sqlite`` exists.
        never_export: True leaves Never export tracks off the stick.

    Returns:
        The report. ``written`` is true only when the stick matches.

    Raises:
        LibraryError: When the stick, the apps, the plan, or verify
            refuses the write. A failed verify leaves the previous bytes.
    """
    clearing = clear_playlists is True and confirm_clear is True
    if clear_playlists is True and confirm_clear is not True:
        clearing = False
    root = _require_stick(stick)
    _refuse_unfinished(root)
    preset = _require_preset(preset_id)
    return apply_row(
        root,
        preset,
        confirm=confirm,
        fingerprint=fingerprint,
        clear_playlists=clear_playlists,
        confirm_clear=confirm_clear,
        serato_running=serato_running,
        rekordbox_open=rekordbox_open,
        take=take,
        never_export=never_export,
    )


def apply_row(
    root: Path,
    preset: Mapping[str, object],
    *,
    confirm: bool,
    fingerprint: str,
    clear_playlists: bool = False,
    confirm_clear: bool = False,
    serato_running: RunningFn | None = None,
    rekordbox_open: RunningFn | None = None,
    take: TakeFn | None = None,
    never_export: bool = True,
    remember_layout: bool = True,
) -> dict[str, object]:
    """Write one preset snapshot onto a gig or backup stick, or describe it.

    Confirm false returns the preview and does not create a file.
    Clearing playlists stays off unless both ``clear_playlists`` and
    ``confirm_clear`` are true. A successful write records the last good
    layout beside settings unless ``remember_layout`` is false.

    Args:
        root: Stick root already checked by :func:`_require_stick`.
        preset: Saved preset or a last-good layout snapshot of one.
        confirm: True publishes after the checks.
        fingerprint: Value from the preview.
        clear_playlists: True asks to clear playlists already on the stick.
        confirm_clear: True is the explicit clear confirmation.
        serato_running: None asks the operating system.
        rekordbox_open: None asks the operating system.
        take: None takes a library snapshot when ``master.sqlite`` exists.
        never_export: True leaves Never export tracks off the stick.
        remember_layout: True records the last good layout after a
            successful write. Rebuild passes false so a restore does not
            replace the saved layout.

    Returns:
        The report. ``written`` is true only when the stick matches.

    Raises:
        LibraryError: When the apps, the plan, or verify refuses the
            write. A failed verify leaves the previous bytes.
    """
    clearing = clear_playlists is True and confirm_clear is True
    if clear_playlists is True and confirm_clear is not True:
        clearing = False
    _refuse_unfinished(root)
    plan = _plan(root, preset, clear_playlists=clearing, never_export=never_export)
    plan_id = str(plan["fingerprint"])
    if not confirm:
        return _report(root, preset, plan, preview=True, written=False, snapshot_id="")
    if fingerprint != plan_id:
        raise LibraryError(FINGERPRINT, 409)
    _require_apps(serato_running, rekordbox_open)
    writes = plan["writes"]
    deletes = plan["deletes"]
    if not isinstance(writes, list) or not isinstance(deletes, list):
        raise LibraryError(INVALID, 400)
    kept_tracks = plan.get("kept_tracks")
    if not writes and not deletes and not kept_tracks:
        return _report(root, preset, plan, preview=False, written=False, snapshot_id="")
    library_snapshot = _take(take)
    drop_sync = plan.get("drop_sync") is True
    export_hashes = _export_hashes(root) if drop_sync else {}
    if drop_sync:
        import stick_rekordbox

        try:
            stick_rekordbox.snapshot_before_write(str(root))
        except (OSError, LibraryError) as exc:
            message = exc.message if isinstance(exc, LibraryError) else SNAPSHOT_FAILED
            status = exc.status if isinstance(exc, LibraryError) else 409
            raise LibraryError(message, status) from exc
    journal = _Journal(root)
    journal.usb_before = last_written.usb_stick_records(str(root))
    journal.plan = dict(plan)
    journal.preset_id = str(preset.get("id") or "")
    journal.export_hashes = dict(export_hashes)
    journal.complete = False
    journal.save()
    try:
        _publish(journal, root, preset, plan)
        if drop_sync:
            _drop_leftover_sync(journal, root)
        _verify(root, plan)
        if drop_sync:
            _verify_exports_kept(root, export_hashes)
            _verify_sync_gone(root)
    except LibraryError:
        journal.rollback()
        journal.mark_undone()
        raise
    except Exception as exc:
        journal.rollback()
        journal.mark_undone()
        raise LibraryError(VERIFY, 409) from exc
    journal.complete = True
    journal.save()
    last_written.remember_usb(str(root), _written_members(root, plan))
    report = _report(
        root,
        preset,
        plan,
        preview=False,
        written=True,
        snapshot_id=journal.snapshot_id,
    )
    report["library_snapshot_id"] = library_snapshot
    if remember_layout:
        import stick_layout

        stick_layout.remember(root, preset, plan)
    return report


def undo(
    stick: Path,
    snapshot_id: str,
    *,
    confirm: bool,
    serato_running: RunningFn | None = None,
    rekordbox_open: RunningFn | None = None,
) -> dict[str, object]:
    """Put one preset write back.

    Args:
        stick: Stick root. The role is checked again.
        snapshot_id: Id returned by :func:`apply_preset`.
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
        }
    _require_apps(serato_running, rekordbox_open)
    if not journal.matches_published():
        raise LibraryError(UNDO_CHANGED, 409)
    journal.rollback()
    last_written.restore_usb(str(root), journal.usb_before)
    journal.mark_undone()
    return {
        "preview": False,
        "written": True,
        "snapshot_id": snapshot_id,
        "stick": str(root),
    }


def action(payload: Mapping[str, object]) -> dict[str, object]:
    """Run save, delete, preview, apply, or undo from a POST body.

    Args:
        payload: ``action`` plus the fields that action needs.

    Returns:
        The report for that action.

    Raises:
        LibraryError: When the action or the stick is refused.
    """
    name = str(payload.get("action") or "")
    if name not in ACTIONS:
        raise LibraryError("That action is not available.", 400)
    if name == "save":
        return save_preset(payload)
    if name == "delete":
        return delete_preset(str(payload.get("id") or ""))
    stick = Path(str(payload.get("stick") or ""))
    if name == "undo":
        return undo(
            stick,
            str(payload.get("snapshot_id") or ""),
            confirm=payload.get("confirm") is True,
        )
    if name == "resume":
        return resume_preset(
            stick,
            str(payload.get("snapshot_id") or ""),
            confirm=payload.get("confirm") is True,
        )
    preset_id = str(payload.get("id") or payload.get("preset") or "")
    clear_playlists = payload.get("clear_playlists") is True
    confirm_clear = payload.get("confirm_clear") is True
    import never_export as never_export_list

    apply_list = never_export_list.enabled_from(payload.get("never_export"), default=True)
    if name == "preview" or payload.get("confirm") is not True:
        return preview(
            stick,
            preset_id,
            clear_playlists=clear_playlists and confirm_clear,
            never_export=apply_list,
        )
    return apply_preset(
        stick,
        preset_id,
        confirm=True,
        fingerprint=str(payload.get("fingerprint") or ""),
        clear_playlists=clear_playlists,
        confirm_clear=confirm_clear,
        never_export=apply_list,
    )


def allowed_write(stick: Path, dest: Path, music_folder: str) -> bool:
    """Return whether ``dest`` sits in a folder this write may touch.

    A sibling whose name only starts with ``_Serato_`` is outside. A
    shortcut on the path, including the chosen music folder, is outside.

    Args:
        stick: Stick root.
        dest: Path the write would create or replace.
        music_folder: Chosen music folder name on the stick.

    Returns:
        True when the resolved destination is inside ``_Serato_``,
        ``PIONEER``, or the chosen music folder.
    """
    try:
        root = stick.resolve()
        if _symlink_on_path(stick, dest):
            return False
        target = dest.resolve()
    except OSError:
        return False
    if target != root and root not in target.parents:
        return False
    allowed = (root / SERATO_DIR, root / PIONEER_DIR, root / music_folder)
    for folder in allowed:
        try:
            if folder.is_symlink():
                continue
            resolved = folder.resolve()
        except OSError:
            continue
        if target == resolved or resolved in target.parents:
            return True
    return False


def _plan(
    root: Path,
    preset: Mapping[str, object],
    *,
    clear_playlists: bool,
    never_export: bool = True,
) -> dict[str, object]:
    """Build the write plan. Nothing on the stick is created."""
    layout = preset["layout"]
    if not isinstance(layout, dict):
        raise LibraryError(INVALID, 400)
    music = str(layout.get("music_folder") or DEFAULT_MUSIC)
    _require_music_folder(music)
    _require_plain_folder(root, music)
    existing = _existing_playlists(root)
    crates, never_report, blocked_names, skipped_tracks, missing = _crate_payloads(
        preset, never_export=never_export
    )
    blocked_paths = {f"{music}/{name}" for name in blocked_names}
    writes: list[dict[str, object]] = []
    deletes: list[dict[str, object]] = []
    kept: list[str] = []
    copies: list[dict[str, str]] = []
    kept_tracks: list[dict[str, str]] = []
    for crate in crates:
        for track in crate["tracks"]:
            source = Path(str(track["source"]))
            dest_name = str(track["dest_name"])
            dest = root / music / dest_name
            _assert_allowed(root, dest, music)
            rel = dest.relative_to(root).as_posix()
            copies.append({
                "source": str(source),
                "dest": rel,
                "crate": str(crate["name"]),
                "id": str(track.get("id") or ""),
            })
            if _same_hash(source, dest):
                kept_tracks.append({
                    "rel": rel,
                    "title": str(track.get("title") or dest_name),
                    "reason": "hash",
                })
                continue
            writes.append({
                "kind": "music",
                "rel": rel,
                "source": str(source),
            })
        relatives = [f"{music}/{track['dest_name']}" for track in crate["tracks"]]
        if not relatives:
            continue
        if layout.get("serato") is True:
            filename = drive_crates._crate_filename(str(crate["name"]))
            dest = root / SERATO_DIR / "Subcrates" / filename
            _assert_allowed(root, dest, music)
            writes.append({
                "kind": "crate",
                "rel": dest.relative_to(root).as_posix(),
                "members": relatives,
            })
        if layout.get("rekordbox") is True:
            dest = root / PIONEER_DIR / "Playlists" / (str(crate["name"]) + ".m3u")
            _assert_allowed(root, dest, music)
            writes.append({
                "kind": "playlist",
                "rel": dest.relative_to(root).as_posix(),
                "members": relatives,
            })
    existing_by_fold = {str(item["rel"]).casefold(): item for item in existing}
    updated: list[dict[str, str]] = []
    added: list[dict[str, str]] = []
    stick_key = str(root)
    for item in writes:
        kind = str(item.get("kind") or "")
        if kind not in {"crate", "playlist"}:
            continue
        rel = str(item["rel"])
        held = existing_by_fold.get(rel.casefold())
        if held is not None:
            rel = str(held["rel"])
            item["rel"] = rel
        dest = root / rel
        wanted = [str(path) for path in item.get("members") or [] if isinstance(path, str)]
        # Remember the library membership this export wanted, not the merged
        # stick file. Saving the stick list would treat a DJ removal as never
        # written and a DJ-added track as one crateCraft wrote.
        item["record_as"] = wanted
        if dest.is_file() and not dest.is_symlink():
            current = _read_playlist_members(dest, kind)
            base = last_written.usb_members(stick_key, rel)
            item["members"] = _without_never_export(
                _merged_members(base, current, wanted),
                blocked_paths,
                wanted,
            )
            updated.append({"name": dest.stem, "rel": rel})
        else:
            added.append({"name": dest.stem, "rel": rel})
        if kind == "crate":
            item["bytes"] = _crate_bytes(list(item["members"])).hex()
        else:
            lines = ["#EXTM3U", *[str(path) for path in item["members"]]]
            item["text"] = "\n".join(lines) + "\n"
        item.pop("members", None)
    planned_rels = {str(item["rel"]) for item in writes}
    planned_folds = {rel.casefold() for rel in planned_rels}
    if clear_playlists:
        for item in existing:
            rel = str(item["rel"])
            if rel.casefold() in planned_folds:
                continue
            dest = root / rel
            _assert_allowed(root, dest, music)
            deletes.append({"rel": rel, "name": item["name"]})
    else:
        for item in existing:
            if str(item["rel"]).casefold() in planned_folds:
                continue
            kept.append(str(item["name"]))
    stick_facts = inspect_stick(root)
    notes = [NOTE_SETTINGS]
    for warning in stick_facts.get("warnings") or []:
        if isinstance(warning, str):
            notes.append(warning)
    pioneer = root / PIONEER_DIR
    pdb = pioneer / "rekordbox" / "export.pdb"
    if not pioneer.is_symlink() and pdb.is_file() and not pdb.is_symlink():
        notes.append(NOTE_PDB)
    drop_sync = _should_drop_sync(root, preset)
    leftover = _leftover_sync(root) if drop_sync else []
    if leftover:
        notes.extend([NOTE_SYNC_REMOVED, NOTE_SYNC_PLUG, NOTE_SYNC_UNVERIFIED])
    fingerprint = _fingerprint(
        root, preset, writes, deletes, clear_playlists, leftover, kept_tracks
    )
    return {
        "writes": writes,
        "deletes": deletes,
        "copies": copies,
        "existing_playlists": existing,
        "kept_playlists": kept,
        "kept_tracks": kept_tracks,
        "skipped_tracks": skipped_tracks,
        "filesystem": stick_facts.get("filesystem"),
        "partition_map": stick_facts.get("partition_map"),
        "clear_playlists": clear_playlists,
        "updated": updated,
        "added": added,
        "updated_count": len(updated),
        "added_count": len(added),
        "suffixed": [],
        "notes": notes,
        "fingerprint": fingerprint,
        "music_folder": music,
        "drop_sync": drop_sync,
        "leftover_sync": leftover,
        "loss_report": _sync_loss_report(leftover),
        "never_export": never_report,
        "missing": missing,
    }


def _sync_partial(partial: Path) -> None:
    """Flush a staged side file before it replaces the previous bytes."""
    with partial.open("r+b") as handle:
        handle.flush()
        os.fsync(handle.fileno())


def _publish(journal: "_Journal", root: Path, preset: Mapping[str, object], plan: Mapping[str, object]) -> None:
    """Stage each new file, read it back, then replace the previous bytes."""
    music = str(plan.get("music_folder") or "")
    if not music:
        layout = preset.get("layout") if isinstance(preset, dict) else None
        music = DEFAULT_MUSIC
        if isinstance(layout, dict):
            music = str(layout.get("music_folder") or DEFAULT_MUSIC)
    deletes = plan.get("deletes")
    writes = plan.get("writes")
    if not isinstance(deletes, list) or not isinstance(writes, list):
        raise LibraryError(INVALID, 400)
    published = {str(row.get("rel") or "") for row in journal.published}
    staged: list[tuple[Path, Path, dict[str, object]]] = []
    seen: set[str] = set()
    for item in writes:
        if not isinstance(item, dict):
            continue
        rel = str(item["rel"])
        if rel in seen or rel in published:
            continue
        seen.add(rel)
        dest = root / rel
        _assert_allowed(root, dest, music)
        if dest.is_file() and not dest.is_symlink() and _write_matches(dest, item):
            journal.note_published(dest)
            journal.save()
            continue
        journal.note_dirs(dest.parent, root)
        dest.parent.mkdir(parents=True, exist_ok=True)
        partial = dest.with_name(dest.name + ".partial")
        if partial.is_symlink():
            raise LibraryError(STICK_SHORTCUT, 400)
        kind = str(item.get("kind") or "")
        if kind == "music":
            source = Path(str(item.get("source") or ""))
            if not source.is_file() or source.is_symlink():
                raise LibraryError(VERIFY, 409)
            shutil.copyfile(source, partial)
            if _hash_file(partial) != _hash_file(source):
                partial.unlink(missing_ok=True)
                raise LibraryError(VERIFY, 409)
        elif kind == "crate":
            payload = bytes.fromhex(str(item.get("bytes") or ""))
            partial.write_bytes(payload)
            if partial.read_bytes() != payload:
                partial.unlink(missing_ok=True)
                raise LibraryError(VERIFY, 409)
        elif kind == "playlist":
            text = str(item.get("text") or "")
            partial.write_text(text, encoding="utf-8")
            if partial.read_text(encoding="utf-8") != text:
                partial.unlink(missing_ok=True)
                raise LibraryError(VERIFY, 409)
        else:
            raise LibraryError(INVALID, 400)
        _sync_partial(partial)
        staged.append((dest, partial, item))
        journal.staged.append(rel)
        journal.save()
    deleted = set(journal.deleted)
    for item in deletes:
        if not isinstance(item, dict):
            continue
        rel = str(item["rel"])
        if rel in deleted:
            continue
        dest = root / rel
        _assert_allowed(root, dest, music)
        journal.remember(dest)
        journal.save()
        if dest.is_symlink():
            raise LibraryError(STICK_SHORTCUT, 400)
        if dest.is_file():
            dest.unlink()
            journal.note_deleted(dest)
            journal.save()
    for dest, partial, _item in staged:
        journal.remember(dest)
        journal.save()
        os.replace(partial, dest)
        journal.note_published(dest)
        journal.save()


def _verify(root: Path, plan: Mapping[str, object]) -> None:
    """Read published files back. A mismatch raises so the journal rolls back."""
    writes = plan.get("writes")
    deletes = plan.get("deletes")
    if not isinstance(writes, list) or not isinstance(deletes, list):
        raise LibraryError(VERIFY, 409)
    for item in deletes:
        if isinstance(item, dict) and (root / str(item["rel"])).exists():
            raise LibraryError(VERIFY, 409)
    for item in writes:
        if not isinstance(item, dict):
            continue
        dest = root / str(item["rel"])
        kind = str(item.get("kind") or "")
        if kind == "music":
            source = Path(str(item.get("source") or ""))
            if not dest.is_file() or _hash_file(dest) != _hash_file(source):
                raise LibraryError(VERIFY, 409)
        elif kind == "crate":
            if not dest.is_file() or dest.read_bytes() != bytes.fromhex(str(item.get("bytes") or "")):
                raise LibraryError(VERIFY, 409)
        elif kind == "playlist":
            if not dest.is_file() or dest.read_text(encoding="utf-8") != str(item.get("text") or ""):
                raise LibraryError(VERIFY, 409)
    kept_tracks = plan.get("kept_tracks")
    if isinstance(kept_tracks, list):
        copies = plan.get("copies")
        by_rel: dict[str, str] = {}
        if isinstance(copies, list):
            for row in copies:
                if isinstance(row, dict):
                    by_rel[str(row.get("dest") or "")] = str(row.get("source") or "")
        for item in kept_tracks:
            if not isinstance(item, dict):
                continue
            rel = str(item.get("rel") or "")
            dest = root / rel
            source = Path(by_rel.get(rel) or "")
            if not dest.is_file() or not source.is_file() or _hash_file(dest) != _hash_file(source):
                raise LibraryError(VERIFY, 409)


def _report(
    root: Path,
    preset: Mapping[str, object],
    plan: Mapping[str, object],
    *,
    preview: bool,
    written: bool,
    snapshot_id: str,
) -> dict[str, object]:
    """Shape the JSON the page reads."""
    return {
        "preview": preview,
        "written": written,
        "stick": str(root),
        "preset": _public(preset),
        "fingerprint": plan.get("fingerprint"),
        "clear_playlists": plan.get("clear_playlists") is True,
        "existing_playlists": plan.get("existing_playlists"),
        "kept_playlists": plan.get("kept_playlists"),
        "kept_tracks": plan.get("kept_tracks"),
        "skipped_tracks": plan.get("skipped_tracks"),
        "filesystem": plan.get("filesystem"),
        "partition_map": plan.get("partition_map"),
        "updated": plan.get("updated"),
        "added": plan.get("added"),
        "updated_count": plan.get("updated_count"),
        "added_count": plan.get("added_count"),
        "suffixed": plan.get("suffixed"),
        "writes": [
            {"kind": row.get("kind"), "rel": row.get("rel")}
            for row in plan.get("writes", [])
            if isinstance(row, dict)
        ],
        "deletes": plan.get("deletes"),
        "copies": plan.get("copies"),
        "notes": plan.get("notes"),
        "music_folder": plan.get("music_folder"),
        "snapshot_id": snapshot_id,
        "player_settings": preset.get("player_settings"),
        "formatted": False,
        "drop_sync": plan.get("drop_sync") is True,
        "leftover_sync": plan.get("leftover_sync"),
        "loss_report": plan.get("loss_report"),
        "never_export": plan.get("never_export"),
        "missing": plan.get("missing"),
    }


def _crate_payloads(
    preset: Mapping[str, object],
    *,
    never_export: bool = True,
) -> tuple[
    list[dict[str, object]],
    dict[str, object],
    set[str],
    list[dict[str, str]],
    list[dict[str, str]],
]:
    """Read crate members and resolve each track file. The library is not written."""
    import never_export as never_export_list

    space = str(preset.get("space") or library.LIBRARY_SPACE)
    raw_crates = preset.get("crates")
    if not isinstance(raw_crates, list) or not raw_crates:
        raise LibraryError(CHOOSE_CRATES, 400)
    database = Path(library.MASTER)
    if not database.is_file():
        raise LibraryError("No Serato library was found on this computer.", 404)
    conn = gig_check.open_read_only(database)
    try:
        found: list[dict[str, object]] = []
        missing: list[dict[str, str]] = []
        used_names: set[str] = set()
        seen_rows: list[sqlite3.Row] = []
        seen_ids: set[int] = set()
        skipped: list[dict[str, str]] = []
        for item in raw_crates:
            crate_id = _crate_id(item)
            row = library.container_in_space(conn, crate_id, space)
            name = library.display_name(str(row["name"] or ""))
            try:
                drive_crates._crate_filename(name)
            except ValueError as exc:
                raise LibraryError(INVALID, 400) from exc
            members = _members(conn, [crate_id])
            tracks: list[dict[str, str]] = []
            for asset_id in members:
                asset = conn.execute(
                    "SELECT id, portable_id, file_name, name, artist, genre, grouping, comments FROM asset WHERE id = ?",
                    (asset_id,),
                ).fetchone()
                if asset is None:
                    continue
                if int(asset["id"]) not in seen_ids:
                    seen_ids.add(int(asset["id"]))
                    seen_rows.append(asset)
                source = _source_file(str(asset["portable_id"] or ""), str(asset["file_name"] or ""))
                if source is None:
                    title = str(asset["name"] or asset["file_name"] or "")
                    skipped.append({
                        "title": title,
                        "reason": "missing",
                    })
                    missing.append({
                        "id": str(int(asset["id"])),
                        "title": title,
                        "crate": name,
                        "source": str(asset["portable_id"] or asset["file_name"] or ""),
                    })
                    continue
                dest_name = _dest_name(source.name, used_names)
                used_names.add(dest_name.casefold())
                tracks.append({
                    "source": str(source),
                    "dest_name": dest_name,
                    "title": str(asset["name"] or source.name),
                    "id": str(int(asset["id"])),
                })
            found.append({"id": crate_id, "name": name, "tracks": tracks})
        classified = never_export_list.classify(conn, space, seen_rows, enabled=never_export)
        blocked = {int(item["id"]) for item in classified["excluded"]}  # type: ignore[union-attr]
        blocked_names: set[str] = set()
        if blocked:
            for crate in found:
                kept: list[dict[str, str]] = []
                for track in crate["tracks"]:  # type: ignore[union-attr]
                    if int(str(track.get("id") or "0")) in blocked:
                        name = str(track.get("dest_name") or "")
                        if name:
                            blocked_names.add(name)
                        skipped.append({
                            "title": str(track.get("title") or name),
                            "reason": "never_export",
                        })
                        continue
                    kept.append(track)
                crate["tracks"] = kept
            missing = [
                row for row in missing if int(str(row.get("id") or "0")) not in blocked
            ]
        return found, classified, blocked_names, skipped, missing
    finally:
        conn.close()


def _source_file(portable_id: str, file_name: str) -> Path | None:
    """Return a readable audio path, or None when the file is not here."""
    candidates: list[Path] = []
    text = portable_id.strip()
    if text and "\x00" not in text:
        path = Path(text)
        candidates.append(path)
        if not path.is_absolute():
            candidates.append(Path(library.MASTER).parent / text)
    if file_name and "\x00" not in file_name and "/" not in file_name and "\\" not in file_name:
        candidates.append(Path(library.MASTER).parent / file_name)
    for candidate in candidates:
        try:
            if candidate.is_symlink():
                continue
            if candidate.is_file():
                return candidate
        except OSError:
            continue
    return None


def _dest_name(name: str, used: set[str]) -> str:
    """Return a single file name that does not collide in the music folder."""
    cleaned = Path(name).name
    if not cleaned or cleaned in {".", ".."} or "\x00" in cleaned:
        raise LibraryError(MUSIC_BAD, 400)
    if cleaned.casefold() not in used:
        return cleaned
    stem = Path(cleaned).stem
    suffix = Path(cleaned).suffix
    index = 2
    while True:
        candidate = f"{stem}-{index}{suffix}"
        if candidate.casefold() not in used:
            return candidate
        index += 1


def _existing_playlists(root: Path) -> list[dict[str, str]]:
    """List playlist files already on the stick. Nothing is written."""
    found: list[dict[str, str]] = []
    serato = root / SERATO_DIR
    if serato.is_dir() and not serato.is_symlink():
        for folder_name in ("Subcrates", "SmartCrates"):
            folder = serato / folder_name
            if not folder.is_dir() or folder.is_symlink():
                continue
            for child in sorted(folder.iterdir()):
                if child.is_symlink() or not child.is_file():
                    continue
                if child.suffix.lower() not in PLAYLIST_SUFFIX:
                    continue
                found.append({
                    "name": child.stem,
                    "rel": child.relative_to(root).as_posix(),
                    "kind": "serato",
                })
    pioneer = root / PIONEER_DIR
    playlists = pioneer / "Playlists"
    if pioneer.is_dir() and not pioneer.is_symlink() and playlists.is_dir() and not playlists.is_symlink():
        for child in sorted(playlists.iterdir()):
            if child.is_symlink() or not child.is_file():
                continue
            if child.suffix.lower() not in REKORDBOX_PLAYLIST_SUFFIX:
                continue
            found.append({
                "name": child.stem,
                "rel": child.relative_to(root).as_posix(),
                "kind": "rekordbox",
            })
    return found


def _normalize_preset(payload: Mapping[str, object], *, existing_id: str | None) -> dict[str, object]:
    """Return a stored preset object, or refuse the request."""
    name = str(payload.get("name") or "").strip()
    if not name or len(name) > NAME_MAX or _NAME_OK.match(name) is None:
        raise LibraryError(NAME_BAD, 400)
    raw_crates = payload.get("crates")
    if not isinstance(raw_crates, list) or not raw_crates:
        raise LibraryError(CHOOSE_CRATES, 400)
    crates: list[dict[str, object]] = []
    seen: set[int] = set()
    for item in raw_crates:
        crate_id = _crate_id(item)
        if crate_id in seen:
            continue
        seen.add(crate_id)
        label = ""
        if isinstance(item, dict):
            label = str(item.get("name") or "")
        crates.append({"id": crate_id, "name": label})
    layout_raw = payload.get("layout")
    layout_in = layout_raw if isinstance(layout_raw, dict) else {}
    music = str(layout_in.get("music_folder") or DEFAULT_MUSIC).strip() or DEFAULT_MUSIC
    _require_music_folder(music)
    serato = layout_in.get("serato") is not False
    rekordbox = layout_in.get("rekordbox") is True
    settings_raw = payload.get("player_settings")
    settings_in = settings_raw if isinstance(settings_raw, dict) else {}
    tempo = str(settings_in.get("tempo_range") or "").strip()
    if len(tempo) > TEMPO_MAX or "\x00" in tempo:
        raise LibraryError(INVALID, 400)
    space = str(payload.get("space") or library.LIBRARY_SPACE)
    if space not in library.ALLOWED_SPACES:
        raise LibraryError("That space is not available here.")
    preset_id = existing_id or uuid.uuid4().hex
    return {
        "id": preset_id,
        "name": name,
        "space": space,
        "crates": crates,
        "layout": {
            "music_folder": music,
            "serato": serato,
            "rekordbox": rekordbox,
        },
        "player_settings": {
            "quantize": settings_in.get("quantize") is True,
            "tempo_range": tempo,
            "hot_cue_colors": settings_in.get("hot_cue_colors") is True,
        },
    }


def _crate_id(item: object) -> int:
    """Return a crate id from an int or a ``{id}`` object."""
    if isinstance(item, bool) or item is None:
        raise LibraryError(INVALID, 400)
    if isinstance(item, int):
        if item <= 0:
            raise LibraryError(INVALID, 400)
        return item
    if isinstance(item, dict):
        return _crate_id(item.get("id"))
    if isinstance(item, str) and item.isdigit():
        return _crate_id(int(item))
    raise LibraryError(INVALID, 400)


def _optional_id(raw: object) -> str | None:
    """Return a saved id, or None when the caller is creating one."""
    if raw is None or raw == "":
        return None
    text = str(raw)
    if "/" in text or "\\" in text or text.startswith("."):
        raise LibraryError(INVALID, 400)
    return text


def _symlink_on_path(stick: Path, dest: Path) -> bool:
    """Return True when ``dest`` or a parent inside the stick is a shortcut."""
    try:
        current = dest
        root = stick
        while True:
            if current.is_symlink():
                return True
            if current == root or current.parent == current:
                return False
            current = current.parent
    except OSError:
        return True


def _require_plain_folder(root: Path, music_folder: str) -> None:
    """Refuse a music folder that is a shortcut on the stick."""
    folder = root / music_folder
    try:
        if folder.is_symlink() or _symlink_on_path(root, folder):
            raise LibraryError(MUSIC_LINK, 400)
    except OSError as exc:
        raise LibraryError(MUSIC_LINK, 400) from exc


def _require_music_folder(name: str) -> str:
    """Return a single folder name that cannot escape the stick."""
    cleaned = name.strip()
    if (
        not cleaned
        or cleaned in {".", "..", SERATO_DIR, PIONEER_DIR}
        or "/" in cleaned
        or "\\" in cleaned
        or "\x00" in cleaned
        or _FOLDER_OK.match(cleaned) is None
    ):
        raise LibraryError(MUSIC_BAD, 400)
    return cleaned


def _library_dir() -> Path:
    """Return the live Serato library folder."""
    library_file = Path(library.MASTER).expanduser()
    try:
        return library_file.resolve(strict=False).parent
    except OSError:
        return library_file.parent


def _refuse_library_target(dest: Path) -> None:
    """Refuse a stick path that is, contains, or sits inside the library folder.

    Args:
        dest: Candidate stick path.

    Raises:
        LibraryError: When the path overlaps the live library folder.
    """
    library_dir = _library_dir()
    try:
        resolved = dest.resolve(strict=False)
    except OSError:
        resolved = dest
    for path in (dest, resolved):
        if folder_sync.rel_parts(library_dir.parts, path.parts) is not None:
            raise LibraryError(LIBRARY_TARGET, 400)
        if folder_sync.rel_parts(path.parts, library_dir.parts) is not None:
            raise LibraryError(LIBRARY_TARGET, 400)


def _require_stick(stick: Path) -> Path:
    """Return the stick root after the role and shortcut checks."""
    text = str(stick).strip()
    if not text or text == "." or "\x00" in text:
        raise LibraryError(CHOOSE_STICK, 400)
    absolute = os.path.abspath(text)
    key = drive_roles.volume_key(absolute)
    root = os.path.abspath(key)
    if absolute != root and not absolute.startswith(root + os.sep) and not absolute.startswith(root + "/"):
        # Windows drive roots end with a separator already.
        if not (root.endswith("\\") or root.endswith("/")):
            raise LibraryError(drive_roles.NOT_A_DRIVE, 400)
        if not absolute.startswith(root):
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
    _refuse_library_target(candidate)
    facts = inspect_stick(candidate)
    if facts.get("readonly") is True:
        raise LibraryError(STICK_READONLY, 400)
    if facts.get("blocked") == "filesystem":
        raise LibraryError(FS_BLOCKED, 400)
    for folder, message in ((SERATO_DIR, SERATO_LINK), (PIONEER_DIR, PIONEER_LINK)):
        path = candidate / folder
        try:
            if path.is_symlink():
                raise LibraryError(message, 400)
        except OSError as exc:
            raise LibraryError(message, 400) from exc
    return candidate


def _assert_allowed(root: Path, dest: Path, music_folder: str) -> None:
    """Refuse a destination outside the DJ folders and the music folder."""
    if dest.is_symlink() or _symlink_on_path(root, dest):
        raise LibraryError(STICK_SHORTCUT, 400)
    _require_plain_folder(root, music_folder)
    if not allowed_write(root, dest, music_folder):
        raise LibraryError(OUTSIDE, 400)


def _require_apps(serato_running: RunningFn | None, rekordbox_open: RunningFn | None) -> None:
    """Refuse a write while Serato DJ or rekordbox is open."""
    running = snapshots.serato_dj_running if serato_running is None else serato_running
    if running():
        raise LibraryError(drive_roles.SERATO_MESSAGE, 409)
    if rekordbox_open is None:
        rekordbox = bool(other_dj.apps_open(["rekordbox"]))
    else:
        rekordbox = rekordbox_open()
    if rekordbox:
        raise LibraryError(REKORDBOX, 409)


def _take(take: TakeFn | None) -> str:
    """Take the library snapshot, or call the injected function."""
    try:
        return _default_take() if take is None else take()
    except (snapshots.SnapshotError, LibraryError, OSError) as exc:
        message = exc.message if isinstance(exc, LibraryError) else SNAPSHOT_FAILED
        status = exc.status if isinstance(exc, LibraryError) else 409
        raise LibraryError(message, status) from exc


def _default_take() -> str:
    """Snapshot the open library when the database file exists."""
    database = Path(library.MASTER)
    if not database.is_file():
        return ""
    info = snapshots.current_store().take("before-write", SNAPSHOT_REASON)
    return str(info["id"])


def _require_preset(preset_id: str) -> dict[str, object]:
    """Return one saved preset."""
    for row in _load():
        if row["id"] == preset_id:
            return row
    raise LibraryError(PRESET_MISSING, 404)


def _public_presets() -> list[dict[str, object]]:
    return [_public(row) for row in _load()]


def _public(preset: Mapping[str, object]) -> dict[str, object]:
    return {
        "id": preset.get("id"),
        "name": preset.get("name"),
        "space": preset.get("space"),
        "crates": preset.get("crates"),
        "layout": preset.get("layout"),
        "player_settings": preset.get("player_settings"),
    }


def _backup_corrupt(path: Path) -> None:
    """Copy a damaged sidecar aside before a later save replaces it."""
    try:
        stamp = str(int(path.stat().st_mtime))
        backup = path.with_name(f"{path.name}.corrupt-{stamp}")
        if not backup.exists():
            shutil.copyfile(path, backup)
    except OSError:
        return


def _load() -> list[dict[str, object]]:
    """Read saved presets. A missing file is empty. A damaged file is backed up."""
    path = store_path()
    if not path.is_file():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeError):
        _backup_corrupt(path)
        return []
    if not isinstance(payload, dict):
        _backup_corrupt(path)
        return []
    rows = payload.get("presets")
    if not isinstance(rows, list):
        _backup_corrupt(path)
        return []
    found: list[dict[str, object]] = []
    for item in rows:
        if isinstance(item, dict) and isinstance(item.get("id"), str) and isinstance(item.get("name"), str):
            found.append(item)
    return found


def _save(presets: Sequence[Mapping[str, object]]) -> None:
    """Replace the sidecar through a temporary file."""
    directory = app_config.config_dir()
    directory.mkdir(parents=True, exist_ok=True)
    path = store_path()
    payload = json.dumps({"presets": list(presets)}, indent=2) + "\n"
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(payload, encoding="utf-8")
    os.replace(temporary, path)


def _members(conn: sqlite3.Connection, crate_ids: list[int]) -> list[int]:
    """Return asset ids in these crates, in crate order, each once."""
    marks = ",".join("?" for _ in crate_ids)
    columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(container_asset)")}
    found: list[tuple[int, int, int, int]] = []
    if "location_container_id" in columns:
        query = (
            "SELECT lc.container_id, ca.list_order, ca.id, ca.asset_id FROM container_asset ca "
            f"JOIN location_container lc ON lc.id = ca.location_container_id WHERE lc.container_id IN ({marks})"
        )
        found.extend((int(r[0]), int(r[1] or 0), int(r[2]), int(r[3])) for r in conn.execute(query, crate_ids) if r[3] is not None)
    if "container_id" in columns:
        query = f"SELECT container_id, list_order, id, asset_id FROM container_asset WHERE container_id IN ({marks})"
        found.extend((int(r[0]), int(r[1] or 0), int(r[2]), int(r[3])) for r in conn.execute(query, crate_ids) if r[3] is not None)
    rank = {crate_id: index for index, crate_id in enumerate(crate_ids)}
    found.sort(key=lambda item: (rank[item[0]], item[1], item[2]))
    ordered: list[int] = []
    seen: set[int] = set()
    for _crate, _order, _row, asset in found:
        if asset not in seen:
            seen.add(asset)
            ordered.append(asset)
    return ordered


def _space_id(conn: sqlite3.Connection, space: str) -> int:
    row = conn.execute("SELECT id FROM space WHERE name = ?", (space,)).fetchone()
    if row is None:
        raise LibraryError("That space is not available here.")
    return int(row[0])


def _read_playlist_members(path: Path, kind: str) -> list[str]:
    """Read the track paths in one stick playlist.

    Args:
        path: Crate or M3U file already on the stick.
        kind: ``crate`` or ``playlist``.

    Returns:
        Member paths in file order.

    Raises:
        LibraryError: When the file cannot be read.
    """
    try:
        if kind == "crate":
            data = path.read_bytes()
            _chunks, error = snapshots.parse_chunks(data)
            if error is not None:
                raise LibraryError(UNREADABLE, 409)
            return [item.replace("\\", "/") for item in snapshots.parse_serato_bytes(data)]
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise LibraryError(UNREADABLE, 409) from exc
    members: list[str] = []
    for line in text.splitlines():
        cleaned = line.strip()
        if not cleaned or cleaned.startswith("#"):
            continue
        members.append(cleaned.replace("\\", "/"))
    return members


def _merged_members(
    base: set[str] | None,
    current: Sequence[str],
    wanted: Sequence[str],
) -> list[str]:
    """Keep a DJ removal out and leave a DJ-added track in place.

    With no last-written record, the stick playlist stays as it is. A
    track already missing there is not added back, and a track the DJ
    put there is not removed.

    Args:
        base: Path keys crateCraft last wrote, or None with no record.
        current: Paths in the playlist on the stick now.
        wanted: Paths this export would write from the library.

    Returns:
        Paths to write, current order first, then new wanted tracks.
    """
    if base is None:
        return list(current)
    current_keys = [last_written.path_key(item) for item in current]
    wanted_keys = [last_written.path_key(item) for item in wanted]
    plan = last_written.plan_membership(
        base, current_keys, wanted_keys, remove_extra=True
    )
    by_key = {last_written.path_key(item): item for item in current}
    for item in wanted:
        by_key.setdefault(last_written.path_key(item), item)
    kept = [by_key[key] for key in current_keys if key not in set(plan.remove)]
    seen = {last_written.path_key(item) for item in kept}
    for key in plan.add:
        if key in seen:
            continue
        kept.append(by_key[key])
        seen.add(key)
    return kept


def _without_never_export(
    members: Sequence[str],
    blocked_paths: set[str],
    wanted: Sequence[str],
) -> list[str]:
    """Drop Never export tracks from a playlist that is updated in place.

    A DJ-added track that is not on the Never export list stays, including
    a track in another folder that shares a file name. A Never export track
    is removed even when there is no last-written record and even when the
    DJ added it on the stick. Paths are compared after ``.``, ``..``, and
    repeated slashes are collapsed.

    Args:
        members: Paths after the in-place merge.
        blocked_paths: Stick-relative paths of Never export tracks.
        wanted: Paths this export would write from the library.

    Returns:
        Members with Never export tracks removed, in the same order.
    """
    if not blocked_paths:
        return list(members)
    blocked_keys = {_stick_member_key(path) for path in blocked_paths}
    wanted_keys = {_stick_member_key(path) for path in wanted}
    kept: list[str] = []
    for member in members:
        key = _stick_member_key(member)
        if key in wanted_keys or key not in blocked_keys:
            kept.append(member)
    return kept


def _stick_member_key(path: str) -> str:
    """Return a comparable stick-relative playlist path.

    ``.``, ``..``, and repeated slashes do not make a second path. Case
    folds on macOS and Windows, matching ``last_written.path_key``.

    Args:
        path: A playlist member, relative to the stick root.

    Returns:
        The normalized key. A blank path stays blank.
    """
    import posixpath

    text = path.replace("\\", "/").strip()
    if not text:
        return ""
    collapsed = posixpath.normpath(text)
    if text.startswith("/") and not collapsed.startswith("/"):
        collapsed = "/" + collapsed.lstrip("/")
    return last_written.path_key(collapsed)


def _written_members(root: Path, plan: Mapping[str, object]) -> dict[str, list[str]]:
    """Read the playlist members this plan just published.

    Args:
        root: Stick root.
        plan: Apply plan.

    Returns:
        Relative playlist path to member paths.
    """
    writes = plan.get("writes")
    found: dict[str, list[str]] = {}
    if not isinstance(writes, list):
        return found
    for item in writes:
        if not isinstance(item, dict):
            continue
        kind = str(item.get("kind") or "")
        if kind not in {"crate", "playlist"}:
            continue
        rel = str(item.get("rel") or "")
        recorded = item.get("record_as")
        if isinstance(recorded, list):
            found[rel] = [str(path) for path in recorded if isinstance(path, str)]
            continue
        dest = root / rel
        if dest.is_file() and not dest.is_symlink():
            found[rel] = _read_playlist_members(dest, kind)
    return found


def _crate_bytes(paths: list[str]) -> bytes:
    """Encode a crate file the same way drive crates do."""
    parts = [_text("vrsn", CRATE_VERSION)]
    for path in paths:
        parts.append(_chunk("otrk", _text("ptrk", path)))
    return b"".join(parts)


def _chunk(tag: str, data: bytes) -> bytes:
    return tag.encode("ascii") + struct.pack(">I", len(data)) + data


def _text(tag: str, value: str) -> bytes:
    return _chunk(tag, value.encode("utf-16-be"))


def _should_drop_sync(root: Path, preset: Mapping[str, object]) -> bool:
    """Return True when this rekordbox stick write should drop leftover sync files."""
    layout = preset.get("layout")
    if not isinstance(layout, dict) or layout.get("rekordbox") is not True:
        return False
    import stick_rekordbox

    return stick_rekordbox.export_databases_present(str(root))


def _leftover_sync(root: Path) -> list[str]:
    import stick_rekordbox

    return stick_rekordbox.leftover_sync_names(str(root))


def _sync_loss_report(leftover: Sequence[str]) -> list[str]:
    import stick_rekordbox

    if not leftover:
        return []
    return stick_rekordbox.export_write_loss_report(removed=leftover)


def _export_hashes(root: Path) -> dict[str, str]:
    import stick_rekordbox

    rekordbox = stick_rekordbox._rekordbox_dir(root)
    if rekordbox is None:
        return {}
    return stick_rekordbox._export_hashes(rekordbox)


def _drop_leftover_sync(journal: "_Journal", root: Path) -> None:
    import stick_rekordbox

    rekordbox = stick_rekordbox._rekordbox_dir(root)
    if rekordbox is None:
        return
    for name in stick_rekordbox.SYNC_SIDECARS:
        dest = stick_rekordbox._child(rekordbox, name)
        if dest is None:
            continue
        if dest.is_symlink():
            raise LibraryError(STICK_SHORTCUT, 400)
        if not dest.is_file():
            continue
        journal.remember(dest)
        journal.note_deleted(dest)
    stick_rekordbox.drop_leftover_sync(str(root))


def _verify_exports_kept(root: Path, hashes: Mapping[str, str]) -> None:
    import stick_rekordbox

    rekordbox = stick_rekordbox._rekordbox_dir(root)
    if rekordbox is None:
        raise LibraryError(VERIFY, 409)
    for name, digest in hashes.items():
        path = stick_rekordbox._present_file(rekordbox, name)
        if path is None or stick_rekordbox._hash_file(path) != digest:
            raise LibraryError(VERIFY, 409)


def _verify_sync_gone(root: Path) -> None:
    import stick_rekordbox

    if stick_rekordbox.leftover_sync_names(str(root)):
        raise LibraryError(VERIFY, 409)


def _fingerprint(
    root: Path,
    preset: Mapping[str, object],
    writes: Sequence[Mapping[str, object]],
    deletes: Sequence[Mapping[str, object]],
    clear_playlists: bool,
    leftover: Sequence[str] = (),
    kept_tracks: Sequence[Mapping[str, object]] = (),
) -> str:
    body = {
        "stick": str(root),
        "preset": preset.get("id"),
        "writes": [
            {"kind": row.get("kind"), "rel": row.get("rel"), "source": row.get("source"), "bytes": row.get("bytes"), "text": row.get("text")}
            for row in writes
        ],
        "deletes": [{"rel": row.get("rel")} for row in deletes],
        "clear": clear_playlists,
        "leftover_sync": list(leftover),
        "kept_tracks": [
            {"rel": row.get("rel"), "reason": row.get("reason")}
            for row in kept_tracks
        ],
    }
    encoded = json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def inspect_stick(root: Path) -> dict[str, object]:
    """Return filesystem, partition map, and whether a stick write is blocked.

    Detection uses ``drive_check.detect_filesystem`` and
    ``stick_health.partition_map_of`` / ``volume_readonly``. Nothing is written.

    Args:
        root: Stick root.

    Returns:
        ``filesystem``, ``partition_map``, ``readonly``, ``blocked``, and
        ``warnings``. ``blocked`` is ``readonly``, ``filesystem``, or blank.
    """
    filesystem = drive_check.detect_filesystem(root)
    partition = stick_health.partition_map_of(root)
    readonly = stick_health.volume_readonly(root)
    folded = (filesystem or "").casefold()
    blocked = ""
    if readonly:
        blocked = "readonly"
    elif folded in BLOCKED_FS or "ntfs" in folded or folded.startswith("apfs"):
        blocked = "filesystem"
    warnings: list[str] = []
    if folded in EXFAT_FS:
        warnings.append(NOTE_EXFAT)
    if drive_check.is_fat_filesystem(filesystem) and partition == "guid":
        warnings.append(NOTE_FAT32_GUID)
    if "hfs" in folded:
        warnings.append(NOTE_HFS)
    if not filesystem:
        warnings.append(NOTE_FORMAT_UNKNOWN)
    if partition == "unknown":
        warnings.append(NOTE_PARTITION_UNKNOWN)
    return {
        "filesystem": filesystem,
        "partition_map": partition,
        "readonly": readonly,
        "blocked": blocked,
        "warnings": warnings,
    }


def unfinished_writes() -> list[dict[str, str]]:
    """Return USB preset writes that were cut off. Nothing is written."""
    folder = app_config.config_dir() / JOURNAL_NAME
    if not folder.is_dir():
        return []
    found: list[dict[str, str]] = []
    for child in sorted(folder.iterdir()):
        journal = _Journal.load(child.name)
        if journal is None or journal.complete:
            continue
        found.append({
            "stick": str(journal.root),
            "snapshot_id": journal.snapshot_id,
            "preset_id": journal.preset_id,
        })
    return found


def _refuse_unfinished(root: Path) -> None:
    """Refuse a new plan while this stick still has a cut-off write."""
    resolved = str(root.resolve())
    for row in unfinished_writes():
        if row.get("stick") == resolved:
            raise LibraryError(UNFINISHED, 409)


def resume_preset(
    stick: Path,
    snapshot_id: str,
    *,
    confirm: bool,
    serato_running: RunningFn | None = None,
    rekordbox_open: RunningFn | None = None,
) -> dict[str, object]:
    """Finish a USB preset write that was cut off.

    Args:
        stick: Stick root.
        snapshot_id: Journal id from the unfinished list.
        confirm: True continues the write. False describes it.
        serato_running: None asks the operating system.
        rekordbox_open: None asks the operating system.

    Returns:
        The report. ``written`` is true only when the stick matches.

    Raises:
        LibraryError: When the journal is missing or the stick is refused.
    """
    root = _require_stick(stick)
    journal = _Journal.load(snapshot_id)
    if journal is None or journal.root != root.resolve() or journal.complete:
        raise LibraryError(RESUME_MISSING, 404)
    plan = journal.plan
    music = str(plan.get("music_folder") or DEFAULT_MUSIC)
    try:
        preset = _require_preset(journal.preset_id) if journal.preset_id else {"id": "", "layout": {"music_folder": music}}
    except LibraryError:
        preset = {"id": journal.preset_id, "layout": {"music_folder": music}}
    if not confirm:
        return {
            "preview": True,
            "written": False,
            "snapshot_id": snapshot_id,
            "stick": str(root),
            "kept_tracks": plan.get("kept_tracks"),
            "skipped_tracks": plan.get("skipped_tracks"),
        }
    _require_apps(serato_running, rekordbox_open)
    try:
        _publish(journal, root, preset, plan)
        if plan.get("drop_sync") is True:
            _drop_leftover_sync(journal, root)
        _verify(root, plan)
        if plan.get("drop_sync") is True:
            _verify_exports_kept(root, journal.export_hashes)
            _verify_sync_gone(root)
    except LibraryError:
        journal.rollback()
        journal.mark_undone()
        raise
    except Exception as exc:
        journal.rollback()
        journal.mark_undone()
        raise LibraryError(VERIFY, 409) from exc
    journal.complete = True
    journal.save()
    last_written.remember_usb(str(root), _written_members(root, plan))
    return _report(
        root,
        preset if isinstance(preset, dict) else {"id": journal.preset_id},
        plan,
        preview=False,
        written=True,
        snapshot_id=journal.snapshot_id,
    )


def _same_hash(source: Path, dest: Path) -> bool:
    """Return whether ``dest`` is a regular file with the same SHA-256."""
    try:
        if dest.is_symlink() or not dest.is_file() or not source.is_file():
            return False
        return _hash_file(dest) == _hash_file(source)
    except OSError:
        return False


def _write_matches(dest: Path, item: Mapping[str, object]) -> bool:
    """Return whether ``dest`` already holds the planned bytes."""
    kind = str(item.get("kind") or "")
    try:
        if kind == "music":
            return _same_hash(Path(str(item.get("source") or "")), dest)
        if kind == "crate":
            return dest.read_bytes() == bytes.fromhex(str(item.get("bytes") or ""))
        if kind == "playlist":
            return dest.read_text(encoding="utf-8") == str(item.get("text") or "")
    except (OSError, ValueError, UnicodeError):
        return False
    return False


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


class _Journal:
    """Preimages for one stick write, stored beside settings."""

    def __init__(self, root: Path):
        self.root = root.resolve()
        self.snapshot_id = uuid.uuid4().hex
        self.folder = app_config.config_dir() / JOURNAL_NAME / self.snapshot_id
        self.preimages: list[dict[str, object]] = []
        self.published: list[dict[str, str]] = []
        self.created_dirs: list[str] = []
        self.deleted: list[str] = []
        self.usb_before: dict[str, list[str]] = {}
        self.complete = True
        self.plan: dict[str, object] = {}
        self.preset_id = ""
        self.export_hashes: dict[str, str] = {}
        self.staged: list[str] = []

    def remember(self, dest: Path) -> None:
        """Copy an existing stick file into the journal before it is replaced."""
        rel = dest.resolve().relative_to(self.root).as_posix()
        if any(row.get("rel") == rel for row in self.preimages):
            return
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

    def note_published(self, dest: Path) -> None:
        rel = dest.resolve().relative_to(self.root).as_posix()
        self.published.append({"rel": rel, "hash": _hash_file(dest)})

    def note_deleted(self, dest: Path) -> None:
        rel = dest.resolve().relative_to(self.root).as_posix()
        self.deleted.append(rel)
        self.published.append({"rel": rel, "hash": ""})

    def save(self) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        body = {
            "stick": str(self.root),
            "preimages": self.preimages,
            "published": self.published,
            "created_dirs": self.created_dirs,
            "deleted": self.deleted,
            "usb_before": self.usb_before,
            "undone": False,
            "complete": self.complete,
            "plan": self.plan,
            "preset_id": self.preset_id,
            "export_hashes": self.export_hashes,
            "staged": self.staged,
        }
        (self.folder / "manifest.json").write_text(json.dumps(body), encoding="utf-8")

    def matches_published(self) -> bool:
        for item in self.published:
            path = self.root / str(item["rel"])
            expected = item.get("hash") or ""
            if expected == "":
                if path.exists():
                    return False
                continue
            digest = _hash_file(path) if path.is_file() else None
            if digest != expected:
                return False
        return True

    def rollback(self) -> None:
        """Restore preimages and delete files this write created."""
        published_rels = {str(item["rel"]) for item in self.published}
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
        for item in self.preimages:
            rel = str(item["rel"])
            if rel in published_rels:
                continue
            dest = self.root / rel
            stored = self.folder / "preimage" / rel
            if item.get("existed") is True and stored.is_file():
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(stored, dest)
            elif item.get("existed") is not True and dest.is_file() and not dest.is_symlink():
                dest.unlink()
        partial_rels = set(self.staged)
        partial_rels.update(str(item["rel"]) for item in self.preimages)
        writes = self.plan.get("writes")
        if isinstance(writes, list):
            for item in writes:
                if isinstance(item, dict) and item.get("rel"):
                    partial_rels.add(str(item["rel"]))
        for rel in partial_rels:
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
    def load(cls, snapshot_id: str) -> "_Journal | None":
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
        # A finished journal stays loadable for Undo. Only complete false is unfinished.
        stick = body.get("stick")
        if not isinstance(stick, str):
            return None
        journal = cls(Path(stick))
        journal.snapshot_id = snapshot_id
        journal.folder = folder
        preimages = body.get("preimages")
        published = body.get("published")
        created = body.get("created_dirs")
        deleted = body.get("deleted")
        journal.preimages = [row for row in preimages if isinstance(row, dict)] if isinstance(preimages, list) else []
        journal.published = [row for row in published if isinstance(row, dict)] if isinstance(published, list) else []
        journal.created_dirs = [row for row in created if isinstance(row, str)] if isinstance(created, list) else []
        journal.deleted = [row for row in deleted if isinstance(row, str)] if isinstance(deleted, list) else []
        journal.complete = body.get("complete") is not False
        plan = body.get("plan")
        journal.plan = dict(plan) if isinstance(plan, dict) else {}
        journal.preset_id = str(body.get("preset_id") or "")
        hashes = body.get("export_hashes")
        if isinstance(hashes, dict):
            journal.export_hashes = {str(key): str(value) for key, value in hashes.items()}
        staged = body.get("staged")
        journal.staged = [row for row in staged if isinstance(row, str)] if isinstance(staged, list) else []
        usb_before = body.get("usb_before")
        if isinstance(usb_before, dict):
            journal.usb_before = {
                str(rel): [str(item) for item in items if isinstance(item, str)]
                for rel, items in usb_before.items()
                if isinstance(items, list)
            }
        return journal
