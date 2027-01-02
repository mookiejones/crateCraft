#!/usr/bin/env python3
"""Rebuild tonight's stick on a blank USB from the last good layout (#203).

After a successful USB stick preset write, crateCraft records the preset,
the crates and playlists, the track list, and the target filesystem in
``last-good-layouts.json`` beside settings. That file stays on this
computer. It is never written on the stick and never inside the Serato
folder.

Rebuild picks one saved layout and writes it through the existing USB
preset export path. Preview is read-only and names source tracks that
are missing locally. Apply writes only while Serato DJ and rekordbox
are quit, and only onto a gig or backup stick. A failed write puts the
previous stick bytes back. Undo restores that journal when the stick
still matches. The original stick is not required. The stick is never
formatted.
"""

from __future__ import annotations

import json
import os
import time
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path

import app_config
import drive_check
import drive_roles
import library
import usb_presets
from library import LibraryError

STORE_NAME = "last-good-layouts.json"
KEEP = 8
ACTIONS = frozenset({"preview", "apply", "undo"})

LAYOUT_MISSING = "That saved stick layout is not on this computer."
CHOOSE_LAYOUT = "Choose a saved stick layout."


def store_path() -> Path:
    """Return ``last-good-layouts.json`` beside settings."""
    return app_config.config_dir() / STORE_NAME


def listing() -> dict[str, object]:
    """Return saved layouts and connected drives. Nothing is written.

    Returns:
        ``layouts``, ``connected``, ``preview`` true, and ``written`` false.
        The library is not opened.
    """
    return {
        "layouts": [_public(row) for row in _load()],
        "connected": drive_roles.connected_drives(),
        "preview": True,
        "written": False,
    }


def remember(
    root: Path,
    preset: Mapping[str, object],
    plan: Mapping[str, object],
) -> dict[str, object] | None:
    """Save the layout of one successful stick write.

    The stick is not opened for writing. A failure to record the layout
    does not undo the stick write that already succeeded.

    Args:
        root: Stick root that was just written.
        preset: Preset that was applied.
        plan: Plan that was published.

    Returns:
        The saved layout, or None when the sidecar could not be written.
    """
    try:
        layout = _from_write(root, preset, plan)
        stored = [row for row in _load() if row.get("id") != layout["id"]]
        stored.insert(0, layout)
        _save(stored[:KEEP])
        return _public(layout)
    except (OSError, TypeError, ValueError, LibraryError):
        return None


def preview(stick: Path, layout_id: str, *, never_export: bool = True) -> dict[str, object]:
    """Describe one rebuild without creating a file.

    Args:
        stick: Blank or replacement stick root.
        layout_id: Saved layout id.
        never_export: True leaves Never export tracks off the stick.

    Returns:
        The export preview plus missing local tracks and filesystem notes.

    Raises:
        LibraryError: When the stick, the layout, or a path is refused.
    """
    root = usb_presets._require_stick(stick)
    layout = _require_layout(layout_id)
    preset = _preset_of(layout)
    report = usb_presets.preview_row(
        root, preset, clear_playlists=False, never_export=never_export
    )
    return _rebuild_report(root, layout, report, preview=True, written=False)


def apply_layout(
    stick: Path,
    layout_id: str,
    *,
    confirm: bool,
    fingerprint: str,
    serato_running: usb_presets.RunningFn | None = None,
    rekordbox_open: usb_presets.RunningFn | None = None,
    take: usb_presets.TakeFn | None = None,
    never_export: bool = True,
) -> dict[str, object]:
    """Write one saved layout onto a gig or backup stick, or describe it.

    Confirm false returns the preview and does not create a file. The
    write goes through the USB preset export path.

    Args:
        stick: Stick root.
        layout_id: Saved layout id.
        confirm: True publishes after the checks.
        fingerprint: Value from the preview.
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
    if not confirm:
        return preview(stick, layout_id, never_export=never_export)
    root = usb_presets._require_stick(stick)
    layout = _require_layout(layout_id)
    preset = _preset_of(layout)
    report = usb_presets.apply_row(
        root,
        preset,
        confirm=True,
        fingerprint=fingerprint,
        clear_playlists=False,
        confirm_clear=False,
        serato_running=serato_running,
        rekordbox_open=rekordbox_open,
        take=take,
        never_export=never_export,
        remember_layout=False,
    )
    return _rebuild_report(
        root,
        layout,
        report,
        preview=False,
        written=report.get("written") is True,
    )


def undo(
    stick: Path,
    snapshot_id: str,
    *,
    confirm: bool,
    serato_running: usb_presets.RunningFn | None = None,
    rekordbox_open: usb_presets.RunningFn | None = None,
) -> dict[str, object]:
    """Put one rebuild write back through the USB preset undo path.

    Args:
        stick: Stick root.
        snapshot_id: Id returned by :func:`apply_layout`.
        confirm: True restores. False describes the journal.
        serato_running: None asks the operating system.
        rekordbox_open: None asks the operating system.

    Returns:
        ``written`` true when the previous stick bytes are back.

    Raises:
        LibraryError: When the journal is missing, the stick changed, or
            an app is open. Confirm false does not write.
    """
    return usb_presets.undo(
        stick,
        snapshot_id,
        confirm=confirm,
        serato_running=serato_running,
        rekordbox_open=rekordbox_open,
    )


def action(payload: Mapping[str, object]) -> dict[str, object]:
    """Run preview, apply, or undo from a POST body.

    Args:
        payload: ``action`` plus the fields that action needs.

    Returns:
        The report for that action.

    Raises:
        LibraryError: When the action, the layout, or the stick is refused.
    """
    name = str(payload.get("action") or "")
    if name not in ACTIONS:
        raise LibraryError("That action is not available.", 400)
    stick = Path(str(payload.get("stick") or ""))
    if name == "undo":
        return undo(
            stick,
            str(payload.get("snapshot_id") or ""),
            confirm=payload.get("confirm") is True,
        )
    layout_id = str(payload.get("id") or payload.get("layout") or "")
    if not layout_id:
        raise LibraryError(CHOOSE_LAYOUT, 400)
    import never_export as never_export_list

    apply_list = never_export_list.enabled_from(payload.get("never_export"), default=True)
    if name == "preview" or payload.get("confirm") is not True:
        return preview(stick, layout_id, never_export=apply_list)
    return apply_layout(
        stick,
        layout_id,
        confirm=True,
        fingerprint=str(payload.get("fingerprint") or ""),
        never_export=apply_list,
    )


def _from_write(
    root: Path,
    preset: Mapping[str, object],
    plan: Mapping[str, object],
) -> dict[str, object]:
    """Build one stored layout from a successful write."""
    copies = plan.get("copies")
    writes = plan.get("writes")
    tracks: list[dict[str, str]] = []
    if isinstance(copies, list):
        for item in copies:
            if not isinstance(item, dict):
                continue
            tracks.append({
                "source": str(item.get("source") or ""),
                "dest": str(item.get("dest") or ""),
                "crate": str(item.get("crate") or ""),
                "id": str(item.get("id") or ""),
            })
    playlists: list[dict[str, str]] = []
    if isinstance(writes, list):
        for item in writes:
            if not isinstance(item, dict):
                continue
            kind = str(item.get("kind") or "")
            if kind not in {"crate", "playlist"}:
                continue
            playlists.append({"kind": kind, "rel": str(item.get("rel") or "")})
    crates_raw = preset.get("crates")
    crates: list[dict[str, object]] = []
    if isinstance(crates_raw, list):
        for item in crates_raw:
            if isinstance(item, dict):
                crates.append({
                    "id": item.get("id"),
                    "name": str(item.get("name") or ""),
                })
            elif isinstance(item, int) and not isinstance(item, bool):
                crates.append({"id": item, "name": ""})
    layout_raw = preset.get("layout")
    layout = layout_raw if isinstance(layout_raw, dict) else {}
    settings_raw = preset.get("player_settings")
    settings = settings_raw if isinstance(settings_raw, dict) else {}
    filesystem = None
    try:
        filesystem = drive_check.detect_filesystem(root)
    except OSError:
        filesystem = None
    return {
        "id": uuid.uuid4().hex,
        "saved_at": int(time.time()),
        "preset": {
            "id": str(preset.get("id") or ""),
            "name": str(preset.get("name") or ""),
            "space": str(preset.get("space") or ""),
            "crates": crates,
            "layout": {
                "music_folder": str(layout.get("music_folder") or usb_presets.DEFAULT_MUSIC),
                "serato": layout.get("serato") is not False,
                "rekordbox": layout.get("rekordbox") is True,
            },
            "player_settings": {
                "quantize": settings.get("quantize") is True,
                "tempo_range": str(settings.get("tempo_range") or ""),
                "hot_cue_colors": settings.get("hot_cue_colors") is True,
            },
        },
        "crates": crates,
        "playlists": playlists,
        "tracks": tracks,
        "filesystem": filesystem or "",
        "stick": root.name,
        "music_folder": str(plan.get("music_folder") or layout.get("music_folder") or usb_presets.DEFAULT_MUSIC),
    }


def _rebuild_report(
    root: Path,
    layout: Mapping[str, object],
    report: Mapping[str, object],
    *,
    preview: bool,
    written: bool,
) -> dict[str, object]:
    """Add missing local tracks and filesystem notes to an export report."""
    missing = _missing_tracks(layout, report)
    notes = list(report.get("notes") or []) if isinstance(report.get("notes"), list) else []
    target_fs = ""
    try:
        detected = drive_check.detect_filesystem(root)
        target_fs = detected or ""
    except OSError:
        target_fs = ""
    saved_fs = str(layout.get("filesystem") or "")
    if saved_fs and target_fs and saved_fs.casefold() != target_fs.casefold():
        notes.append("filesystem_differs")
    blank = not _stick_has_library(root)
    if not blank:
        notes.append("stick_not_blank")
    out = dict(report)
    out["preview"] = preview
    out["written"] = written
    out["layout"] = _public(layout)
    out["missing"] = missing
    out["missing_count"] = len(missing)
    out["filesystem"] = target_fs
    out["saved_filesystem"] = saved_fs
    out["blank"] = blank
    out["notes"] = notes
    out["formatted"] = False
    return out


def _path_key(value: str) -> str:
    """Return a comparable local path key.

    A relative stored path is resolved under the live library folder so
    the same file is not counted twice.
    """
    text = value.strip()
    if not text:
        return ""
    path = Path(text).expanduser()
    if not path.is_absolute():
        path = Path(library.MASTER).parent / path
    try:
        return str(path.resolve(strict=False))
    except OSError:
        return str(path)


def _never_export_sources(blocked: set[str]) -> set[str]:
    """Return local paths for Never export ids. The library is not written."""
    if not blocked:
        return set()
    database = Path(library.MASTER)
    if not database.is_file():
        return set()
    import gig_check

    found: set[str] = set()
    conn = gig_check.open_read_only(database)
    try:
        for asset_id in blocked:
            if not asset_id.isdigit():
                continue
            row = conn.execute(
                "SELECT portable_id, file_name FROM asset WHERE id = ?",
                (int(asset_id),),
            ).fetchone()
            if row is None:
                continue
            portable = str(row[0] or "")
            file_name = str(row[1] or "")
            for value in (portable, file_name):
                key = _path_key(value)
                if key:
                    found.add(key)
            if file_name and "/" not in file_name and "\\" not in file_name:
                key = _path_key(str(Path(library.MASTER).parent / file_name))
                if key:
                    found.add(key)
    finally:
        conn.close()
    return found


def _never_export_ids(report: Mapping[str, object]) -> set[str]:
    """Return asset ids the Never export list left off this write."""
    found: set[str] = set()
    never = report.get("never_export")
    if not isinstance(never, dict):
        return found
    excluded = never.get("excluded")
    if not isinstance(excluded, list):
        return found
    for item in excluded:
        if isinstance(item, dict) and item.get("id") is not None:
            found.add(str(item.get("id")))
    return found


def _missing_tracks(
    layout: Mapping[str, object],
    report: Mapping[str, object],
) -> list[dict[str, str]]:
    """Name saved or planned tracks whose local source file is gone."""
    found: list[dict[str, str]] = []
    seen_ids: set[str] = set()
    seen_sources: set[str] = set()
    blocked = _never_export_ids(report)
    blocked_sources = _never_export_sources(blocked)
    report_missing = report.get("missing")
    if isinstance(report_missing, list):
        for item in report_missing:
            if not isinstance(item, dict):
                continue
            asset_id = str(item.get("id") or "")
            source = str(item.get("source") or "")
            source_key = _path_key(source)
            if asset_id and asset_id in blocked:
                continue
            if asset_id and asset_id in seen_ids:
                continue
            if source_key and source_key in seen_sources:
                continue
            if source_key and source_key in blocked_sources:
                continue
            if asset_id:
                seen_ids.add(asset_id)
            if source_key:
                seen_sources.add(source_key)
            found.append({
                "id": asset_id,
                "title": str(item.get("title") or ""),
                "crate": str(item.get("crate") or ""),
                "source": source,
            })
    tracks = layout.get("tracks")
    if isinstance(tracks, list):
        for item in tracks:
            if not isinstance(item, dict):
                continue
            asset_id = str(item.get("id") or "")
            source = str(item.get("source") or "")
            source_key = _path_key(source)
            if asset_id and asset_id in blocked:
                continue
            if asset_id and asset_id in seen_ids:
                continue
            if not source_key or source_key in seen_sources:
                continue
            if source_key in blocked_sources:
                continue
            path = Path(source)
            gone = True
            try:
                gone = path.is_symlink() or not path.is_file()
            except OSError:
                gone = True
            if not gone:
                continue
            if asset_id:
                seen_ids.add(asset_id)
            seen_sources.add(source_key)
            found.append({
                "id": asset_id,
                "title": Path(str(item.get("dest") or source)).name,
                "crate": str(item.get("crate") or ""),
                "source": source,
            })
    return found


def _stick_has_library(root: Path) -> bool:
    """Return True when the stick already has a Serato or rekordbox folder."""
    for name in (usb_presets.SERATO_DIR, usb_presets.PIONEER_DIR):
        folder = root / name
        try:
            if folder.is_dir() and not folder.is_symlink():
                return True
        except OSError:
            continue
    return False


def _preset_of(layout: Mapping[str, object]) -> dict[str, object]:
    """Return the stored preset snapshot used for the export path."""
    preset = layout.get("preset")
    if not isinstance(preset, dict):
        raise LibraryError(LAYOUT_MISSING, 404)
    crates = preset.get("crates")
    if not isinstance(crates, list) or not crates:
        raise LibraryError(usb_presets.CHOOSE_CRATES, 400)
    return preset


def _require_layout(layout_id: str) -> dict[str, object]:
    """Return one saved layout."""
    text = str(layout_id or "").strip()
    if not text or "/" in text or "\\" in text or text.startswith("."):
        raise LibraryError(CHOOSE_LAYOUT, 400)
    for row in _load():
        if row.get("id") == text:
            return row
    raise LibraryError(LAYOUT_MISSING, 404)


def _public(layout: Mapping[str, object]) -> dict[str, object]:
    """Return the listing fields the page reads. Source paths stay local."""
    preset = layout.get("preset")
    preset_map = preset if isinstance(preset, dict) else {}
    crates = layout.get("crates")
    tracks = layout.get("tracks")
    playlists = layout.get("playlists")
    return {
        "id": layout.get("id"),
        "saved_at": layout.get("saved_at"),
        "preset_id": preset_map.get("id"),
        "preset_name": preset_map.get("name"),
        "crates": crates if isinstance(crates, list) else [],
        "playlists": playlists if isinstance(playlists, list) else [],
        "track_count": len(tracks) if isinstance(tracks, list) else 0,
        "filesystem": layout.get("filesystem") or "",
        "stick": layout.get("stick") or "",
        "music_folder": layout.get("music_folder") or "",
    }


def _load() -> list[dict[str, object]]:
    """Read saved layouts. A missing or damaged file is an empty list.

    A read does not copy or replace the sidecar.
    """
    path = store_path()
    if not path.is_file():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeError):
        return []
    if not isinstance(payload, dict):
        return []
    rows = payload.get("layouts")
    if not isinstance(rows, list):
        return []
    found: list[dict[str, object]] = []
    for item in rows:
        if isinstance(item, dict) and isinstance(item.get("id"), str):
            found.append(item)
    return found


def _save(layouts: Sequence[Mapping[str, object]]) -> None:
    """Replace the sidecar through a temporary file."""
    directory = app_config.config_dir()
    directory.mkdir(parents=True, exist_ok=True)
    path = store_path()
    payload = json.dumps({"layouts": list(layouts)}, indent=2) + "\n"
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(payload, encoding="utf-8")
    os.replace(temporary, path)
