#!/usr/bin/env python3
"""Snapshot rekordbox 7.3 stick databases and restore them in official order.

Before a stick write, and when the DJ asks, crateCraft copies
``export.pdb``, ``exportExt.pdb``, ``exportLibrary.db``, and
``exportSyncCore.db`` (plus ``-wal`` / ``-shm`` when they exist) into
``rekordbox-stick-snapshots/`` beside settings. The stick is not written
by a snapshot. Restore follows rekordbox's own steps: delete
``exportSyncCore.db`` and its sidecars, then put back the export files
the snapshot recorded as present and remove the ones it recorded as
absent. Restore needs Serato and rekordbox closed, a fresh library
snapshot when ``master.sqlite`` exists, confirmation, a SHA-256 check
of ``manifest.json``, a read-back, and an undo id.

When crateCraft writes ``export.pdb`` or ``exportLibrary.db``, leftover
``exportSyncCore.db`` and its ``-wal`` / ``-shm`` files are removed after
that snapshot. ``export.pdb``, ``exportExt.pdb``, and ``exportLibrary.db``
are not deleted by that step. Whether a leftover sync file resurrects,
deletes, or renames playlists stays unverified.

rekordbox's ``DeviceLibBackupPreMerge`` folder is an extra restore
source. It is listed when it exists and is never written. It is not the
default. Audio files are not copied or restored by this path.

``python3 stick_rekordbox.py DRIVE`` prints the status as JSON.
``--snapshot`` copies the four files. Restore needs ``--restore`` and
``--confirm``. ``--write-pdb`` and ``--write-library`` replace those
export files, then drop a leftover sync file.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

import app_config
import library
import other_dj
import snapshots
from library import LibraryError

SNAPSHOT_DIR = "rekordbox-stick-snapshots"
INDEX_NAME = "rekordbox-stick.json"
EXPORT_NAMES = ("export.pdb", "exportExt.pdb", "exportLibrary.db")
LIBRARY_SIDECARS = ("exportLibrary.db-wal", "exportLibrary.db-shm")
SYNC_NAME = "exportSyncCore.db"
SYNC_SIDECARS = (SYNC_NAME, f"{SYNC_NAME}-wal", f"{SYNC_NAME}-shm")
SNAPSHOT_NAMES = EXPORT_NAMES + LIBRARY_SIDECARS + SYNC_SIDECARS
PIONEER_NAMES = ("PIONEER", ".PIONEER")
REKORDBOX_DIR = "rekordbox"
PREMERGE_LEAF = "DeviceLibBackupPreMerge"
AUDIO_COVERED = False

CHOOSE_STICK = "Choose a rekordbox stick."
NOT_CONNECTED = "This drive is not connected."
NO_REKORDBOX = "This stick has no PIONEER/rekordbox folder."
SHORTCUT = "That stick path is a shortcut. Nothing was written."
SNAPSHOT_FAILED = "The stick snapshot could not be saved. Nothing was written."
NEEDS_CONFIRM = "Confirm before the stick databases are restored."
NEEDS_SNAPSHOT = "Snapshot this stick before a restore."
SNAPSHOT_INCOMPLETE = (
    "That stick snapshot is incomplete or does not match. Nothing was written."
)
NEEDS_PREMERGE = "Choose a DeviceLibBackupPreMerge folder."
PREMERGE_MISSING = "That DeviceLibBackupPreMerge folder was not found."
PREMERGE_INCOMPLETE = "That DeviceLibBackupPreMerge folder is missing an export file."
SERATO_RUNNING = "Quit Serato DJ Pro first. Nothing was changed."
REKORDBOX_RUNNING = "Quit rekordbox first. Nothing was changed."
VERIFY_FAILED = "The restore did not match. The stick was put back."
PUT_BACK_INCOMPLETE = "The stick was not fully put back."
UNDO_MISSING = "That stick restore cannot be undone."
UNDO_CHANGED = "The stick changed after the restore. Nothing was written."
SNAPSHOT_REASON = "before rekordbox stick restore"
EXPORT_WRITE_REASON = "before rekordbox stick export write"
NEEDS_EXPORT_BYTES = "Write export.pdb. Nothing was written."
NO_ONELIBRARY = "crateCraft does not write OneLibrary. Nothing was written."
EXPORT_WRITE_FAILED = "The stick write did not match. The stick was put back."
LOSS_SYNC_REMOVED = (
    "exportSyncCore.db was removed. Plug this stick into rekordbox 7.3 once."
)
LOSS_SYNC_UNVERIFIED = (
    "Whether a leftover sync file resurrects, deletes, or renames playlists "
    "is unverified."
)
LOSS_EXPORTS_KEPT = (
    "export.pdb, exportExt.pdb, and exportLibrary.db were not deleted."
)
ACTIONS = frozenset({"preview", "snapshot", "restore", "undo", "write_exports"})

RunningFn = Callable[[], bool]
TakeFn = Callable[[], str]


def snapshot_root() -> Path:
    """Return the snapshot folder beside settings.

    Returns:
        ``rekordbox-stick-snapshots`` in the app config directory. The
        folder is not created. It is not inside ``_Serato_`` or a
        Pioneer Application Support folder.
    """
    return app_config.config_dir() / SNAPSHOT_DIR


def index_path() -> Path:
    """Return the remembered-snapshot file beside settings.

    Returns:
        ``rekordbox-stick.json``. The file is not created.
    """
    return app_config.config_dir() / INDEX_NAME


def premerge_root(
    *,
    platform: str | None = None,
    home: Path | None = None,
    appdata: str | None = None,
) -> Path:
    """Return rekordbox's DeviceLibBackupPreMerge folder for this computer.

    Args:
        platform: ``darwin``, ``win32``, or another name. None uses
            ``sys.platform``.
        home: Home folder. None uses ``Path.home()``.
        appdata: Windows ``APPDATA``. None reads the environment.

    Returns:
        The official folder path. The folder is not created and is not
        opened for writing.
    """
    system = sys.platform if platform is None else platform
    root_home = Path.home() if home is None else home
    if system == "darwin":
        return (
            root_home
            / "Library"
            / "Application Support"
            / "Pioneer"
            / "rekordbox6"
            / PREMERGE_LEAF
        )
    if system == "win32" or os.name == "nt" and platform is None:
        raw = os.environ.get("APPDATA", "") if appdata is None else appdata
        base = Path(raw) if raw else root_home / "AppData" / "Roaming"
        return base / "Pioneer" / "rekordbox6" / PREMERGE_LEAF
    return (
        root_home
        / "Library"
        / "Application Support"
        / "Pioneer"
        / "rekordbox6"
        / PREMERGE_LEAF
    )


def drive_key(drive: Path) -> str:
    """Return a stable id for one stick root.

    Args:
        drive: Resolved stick path.

    Returns:
        SHA-256 hex of the path text. The stick is not opened.
    """
    return hashlib.sha256(str(drive).encode("utf-8")).hexdigest()


def status(
    drive: object,
    *,
    premerge: Path | None = None,
) -> dict[str, object]:
    """Describe the stick databases and any extra restore source.

    Args:
        drive: Volume root.
        premerge: Override for the PreMerge folder. None uses
            :func:`premerge_root`.

    Returns:
        Read-only status. ``audio_covered`` is false. An unplugged drive
        is ``not_connected``. DeviceLibBackupPreMerge is listed when the
        folder exists and is never the default source.
    """
    root, blocked = _stick_root(drive)
    folder = premerge_root() if premerge is None else premerge
    extra = _premerge_listing(folder)
    if blocked is not None:
        blocked["premerge"] = extra
        blocked["premerge_available"] = extra["available"]
        return blocked
    assert root is not None
    rekordbox = _rekordbox_dir(root)
    files = _file_rows(rekordbox) if rekordbox is not None else []
    remembered = _remembered(root)
    return {
        "drive": str(root),
        "status": "ready" if rekordbox is not None else "no_rekordbox",
        "preview": True,
        "written": False,
        "audio_covered": AUDIO_COVERED,
        "audio_note": _audio_note(),
        "files": files,
        "has_sync": any(row["name"] == SYNC_NAME and row["present"] for row in files),
        "snapshot_id": remembered.get("snapshot_id", ""),
        "undo_id": remembered.get("undo_id", ""),
        "premerge": extra,
        "premerge_available": extra["available"],
        "default_source": "snapshot",
    }


def snapshot(
    drive: object,
    *,
    reason: str = "manual",
) -> dict[str, object]:
    """Copy the four stick databases into crateCraft's snapshot folder.

    The stick is not written. A missing file is listed and skipped. A
    shortcut is refused. A failed copy leaves the previous snapshot.

    Args:
        drive: Volume root.
        reason: Why the copy ran. Stored on the manifest.

    Returns:
        The snapshot report. ``written`` is true when the copy verified.

    Raises:
        LibraryError: When the stick cannot be read or the copy fails.
    """
    root = _require_stick(drive)
    rekordbox = _require_rekordbox(root)
    snap_id, dest = _fresh_dir(
        snapshot_root() / drive_key(root),
        f"{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}-{drive_key(root)[:12]}",
    )
    try:
        copied = _copy_present(rekordbox, dest)
        _verify_copy(rekordbox, dest, copied)
        present = [row["name"] for row in copied]
        manifest = {
            "id": snap_id,
            "drive": str(root),
            "reason": reason,
            "files": copied,
            "present": present,
            "absent": [name for name in SNAPSHOT_NAMES if name not in present],
            "audio_covered": AUDIO_COVERED,
        }
        (dest / "manifest.json").write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
    except (OSError, LibraryError) as exc:
        shutil.rmtree(dest, ignore_errors=True)
        if isinstance(exc, LibraryError):
            raise
        raise LibraryError(SNAPSHOT_FAILED, 409) from exc
    _remember(root, snapshot_id=snap_id)
    report = status(str(root))
    report.update({
        "preview": False,
        "written": True,
        "snapshot_id": snap_id,
        "copied": copied,
        "verified": True,
    })
    return report


def snapshot_before_write(drive: object) -> str:
    """Copy rekordbox databases when a stick write is about to start.

    A stick with no rekordbox folder, or with none of the four files, is
    left alone and returns an empty id. A failed copy raises so the
    caller does not write the stick.

    Args:
        drive: Volume root.

    Returns:
        The snapshot id, or ``""`` when there was nothing to copy.

    Raises:
        LibraryError: When files exist and the copy cannot be saved.
    """
    root, blocked = _stick_root(drive)
    if blocked is not None or root is None:
        return ""
    rekordbox = _rekordbox_dir(root)
    if rekordbox is None:
        return ""
    if not any(_present_file(rekordbox, name) is not None for name in EXPORT_NAMES + (SYNC_NAME,)):
        return ""
    report = snapshot(str(root), reason="before-write")
    snap_id = report.get("snapshot_id")
    return snap_id if isinstance(snap_id, str) else ""


def leftover_sync_names(drive: object) -> list[str]:
    """Return leftover sync file names present on the stick.

    The stick is not written. A missing rekordbox folder is an empty list.
    A shortcut is omitted here; a write refuses it.

    Args:
        drive: Volume root.

    Returns:
        Names from ``SYNC_SIDECARS`` that are present as files.
    """
    root, blocked = _stick_root(str(drive) if isinstance(drive, Path) else drive)
    if blocked is not None or root is None:
        return []
    rekordbox = _rekordbox_dir(root)
    if rekordbox is None:
        return []
    found: list[str] = []
    for name in SYNC_SIDECARS:
        if _present_file(rekordbox, name) is not None:
            found.append(name)
    return found


def export_databases_present(drive: object) -> bool:
    """Return True when ``export.pdb`` or ``exportLibrary.db`` is on the stick.

    Args:
        drive: Volume root.

    Returns:
        True when either export database is a real file.
    """
    root, blocked = _stick_root(str(drive) if isinstance(drive, Path) else drive)
    if blocked is not None or root is None:
        return False
    rekordbox = _rekordbox_dir(root)
    if rekordbox is None:
        return False
    return (
        _present_file(rekordbox, "export.pdb") is not None
        or _present_file(rekordbox, "exportLibrary.db") is not None
    )


def export_write_loss_report(*, removed: Sequence[str]) -> list[str]:
    """Return the loss-report lines for a leftover sync-file removal.

    Args:
        removed: Sync file names that the write removed. Empty means the
            stick had no leftover sync file.

    Returns:
        Sentences for the export loss report. The playlist-drift claim
        stays marked unverified.
    """
    lines = [LOSS_EXPORTS_KEPT]
    if removed:
        lines.append(LOSS_SYNC_REMOVED)
        lines.append(LOSS_SYNC_UNVERIFIED)
    return lines


def drop_leftover_sync(drive: object) -> list[str]:
    """Delete leftover ``exportSyncCore.db`` and its sidecars.

    Only those three names are removed. ``export.pdb``, ``exportExt.pdb``,
    and ``exportLibrary.db`` stay. A shortcut is refused. The caller
    snapshots first and reads the stick back.

    Args:
        drive: Volume root.

    Returns:
        Names that were present and are now gone.

    Raises:
        LibraryError: When the stick cannot be written or a shortcut is
            on one of those paths.
    """
    root = _require_stick(str(drive) if isinstance(drive, Path) else drive)
    rekordbox = _rekordbox_dir(root)
    if rekordbox is None:
        return []
    present = leftover_sync_names(str(root))
    for name in SYNC_SIDECARS:
        path = _child(rekordbox, name)
        if path is None:
            continue
        if path.is_symlink():
            raise LibraryError(SHORTCUT, 400)
        if not path.is_file():
            raise LibraryError(EXPORT_WRITE_FAILED, 409)
    _delete_sync(rekordbox)
    for name in SYNC_SIDECARS:
        if _child(rekordbox, name) is not None:
            raise LibraryError(EXPORT_WRITE_FAILED, 409)
    return present


def preview_export_write(
    drive: object,
    *,
    export_pdb: bytes | None = None,
    export_library: bytes | None = None,
) -> dict[str, object]:
    """Describe an export-database write. Nothing on the stick is changed.

    Args:
        drive: Volume root.
        export_pdb: New ``export.pdb`` bytes, or None to leave that file.
        export_library: New ``exportLibrary.db`` bytes, or None to leave
            that file.

    Returns:
        The plan, leftover sync names, and the loss report.
    """
    writes = _export_write_names(export_pdb, export_library)
    root, blocked = _stick_root(drive)
    if blocked is not None:
        blocked["writes"] = writes
        blocked["removed"] = []
        blocked["loss_report"] = export_write_loss_report(removed=[])
        return blocked
    assert root is not None
    leftover = leftover_sync_names(str(root))
    report = status(str(root))
    report.update({
        "preview": True,
        "written": False,
        "writes": writes,
        "removed": leftover,
        "loss_report": export_write_loss_report(removed=leftover),
        "unverified": True,
        "audio_covered": AUDIO_COVERED,
    })
    return report


def write_export_databases(
    drive: object,
    *,
    export_pdb: bytes | None = None,
    export_library: bytes | None = None,
    confirm: bool,
    serato_running: RunningFn | None = None,
    rekordbox_open: RunningFn | None = None,
    take: TakeFn | None = None,
) -> dict[str, object]:
    """Write ``export.pdb`` and/or ``exportLibrary.db``, then drop leftover sync files.

    Confirm false returns the preview and writes nothing. Confirm true
    refuses while Serato or rekordbox is open, snapshots the stick
    databases, takes a library snapshot when ``master.sqlite`` exists,
    writes only the supplied export files, deletes leftover
    ``exportSyncCore.db`` and its sidecars, and reads the stick back.
    ``exportExt.pdb`` is not written. Audio files are not written.
    A failed read-back puts the previous stick bytes back.

    Args:
        drive: Volume root.
        export_pdb: New ``export.pdb`` bytes, or None to leave that file.
        export_library: New ``exportLibrary.db`` bytes, or None to leave
            that file.
        confirm: True performs the write.
        serato_running: None asks the operating system.
        rekordbox_open: None asks the operating system.
        take: None takes a library snapshot when ``master.sqlite`` exists.

    Returns:
        The write report, including ``loss_report`` and ``undo_id``.

    Raises:
        LibraryError: When a guard refuses or the read-back fails.
    """
    plan = preview_export_write(
        drive,
        export_pdb=export_pdb,
        export_library=export_library,
    )
    if not confirm:
        return plan
    if export_library is not None:
        raise LibraryError(NO_ONELIBRARY, 409)
    writes = _export_write_names(export_pdb, None)
    if not writes:
        raise LibraryError(NEEDS_EXPORT_BYTES, 400)
    if plan.get("status") not in {None, "ready"} or plan.get("ready") is False:
        raise LibraryError(str(plan.get("error") or NOT_CONNECTED), 409)
    _require_apps(serato_running, rekordbox_open)
    root = _require_stick(drive)
    rekordbox = _require_rekordbox(root)
    kept = _export_hashes(rekordbox)
    snapshot_before_write(str(root))
    library_snapshot = _take(take)
    undo_id = _save_undo(root, rekordbox)
    try:
        if export_pdb is not None:
            _publish_bytes(rekordbox, "export.pdb", export_pdb)
        removed = drop_leftover_sync(str(root))
        _read_back_export_write(
            rekordbox,
            kept=kept,
            export_pdb=export_pdb,
            export_library=export_library,
        )
    except (OSError, LibraryError) as exc:
        _rollback_stick(root, rekordbox, undo_id)
        if isinstance(exc, LibraryError) and exc.message in {SHORTCUT, EXPORT_WRITE_FAILED}:
            raise
        raise LibraryError(EXPORT_WRITE_FAILED, 409) from exc
    _remember(root, undo_id=undo_id)
    report = status(str(root))
    report.update({
        "preview": False,
        "written": True,
        "verified": True,
        "undo_id": undo_id,
        "library_snapshot_id": library_snapshot,
        "writes": writes,
        "removed": removed,
        "loss_report": export_write_loss_report(removed=removed),
        "unverified": True,
        "audio_covered": AUDIO_COVERED,
        "reason": EXPORT_WRITE_REASON,
    })
    return report


def preview_restore(
    drive: object,
    *,
    source: str = "snapshot",
    premerge_folder: str = "",
    premerge: Path | None = None,
) -> dict[str, object]:
    """Describe a restore. Nothing on the stick is changed.

    Args:
        drive: Volume root.
        source: ``snapshot`` (default) or ``premerge``.
        premerge_folder: Dated folder name when source is ``premerge``.
        premerge: Override for the PreMerge root.

    Returns:
        The plan, including restore order and that audio is not covered.
    """
    plan = _restore_plan(
        drive,
        source=source,
        premerge_folder=premerge_folder,
        premerge=premerge,
    )
    plan["preview"] = True
    plan["written"] = False
    return plan


def restore(
    drive: object,
    *,
    confirm: bool,
    source: str = "snapshot",
    premerge_folder: str = "",
    snapshot_id: str = "",
    premerge: Path | None = None,
    serato_running: RunningFn | None = None,
    rekordbox_open: RunningFn | None = None,
    take: TakeFn | None = None,
) -> dict[str, object]:
    """Restore the snapshotted export files in rekordbox's official order.

    Confirm false returns the preview and writes nothing. Confirm true
    refuses while Serato or rekordbox is open, takes a fresh library
    snapshot when the database exists, copies the current stick files
    for undo, deletes ``exportSyncCore.db`` and its sidecars, then
    copies the export files the snapshot recorded as present, removes
    the ones it recorded as absent, and reads them back.

    Args:
        drive: Volume root.
        confirm: True performs the restore.
        source: ``snapshot`` or ``premerge``. PreMerge is never the
            default.
        premerge_folder: Dated folder when source is ``premerge``.
        snapshot_id: CrateCraft snapshot to restore. Empty uses the last
            snapshot for this stick.
        premerge: Override for the PreMerge root.
        serato_running: None asks the operating system.
        rekordbox_open: None asks the operating system.
        take: None takes a library snapshot when ``master.sqlite`` exists.

    Returns:
        The restore report. ``undo_id`` puts the previous stick bytes
        back.

    Raises:
        LibraryError: When a guard refuses or the read-back fails.
    """
    plan = preview_restore(
        drive,
        source=source,
        premerge_folder=premerge_folder,
        premerge=premerge,
    )
    if not confirm:
        return plan
    if plan.get("status") != "ready" or plan.get("ready") is False:
        raise LibraryError(str(plan.get("error") or NOT_CONNECTED), 409)
    _require_apps(serato_running, rekordbox_open)
    root = _require_stick(drive)
    rekordbox = _require_rekordbox(root)
    origin = _restore_origin(
        root,
        source=source,
        premerge_folder=premerge_folder,
        snapshot_id=snapshot_id,
        premerge=premerge,
    )
    plan = _origin_plan(origin, source=source)
    library_snapshot = _take(take)
    undo_id = _save_undo(root, rekordbox)
    try:
        _delete_sync(rekordbox)
        _publish_exports(origin, rekordbox, plan)
        _read_back(origin, rekordbox, plan)
    except (OSError, LibraryError) as exc:
        _rollback_stick(root, rekordbox, undo_id)
        if isinstance(exc, LibraryError) and exc.message == VERIFY_FAILED:
            raise
        raise LibraryError(VERIFY_FAILED, 409) from exc
    _remember(root, undo_id=undo_id)
    report = status(str(root), premerge=premerge)
    report.update({
        "preview": False,
        "written": True,
        "verified": True,
        "undo_id": undo_id,
        "library_snapshot_id": library_snapshot,
        "source": source,
        "order": ["delete_sync", "restore_exports"],
        "audio_covered": AUDIO_COVERED,
    })
    return report


def undo(
    drive: object,
    undo_id: str,
    *,
    confirm: bool,
    serato_running: RunningFn | None = None,
    rekordbox_open: RunningFn | None = None,
) -> dict[str, object]:
    """Put the stick databases back to the bytes saved before restore.

    Args:
        drive: Volume root.
        undo_id: Id returned by :func:`restore`.
        confirm: True writes. False describes the undo.
        serato_running: None asks the operating system.
        rekordbox_open: None asks the operating system.

    Returns:
        The undo report.

    Raises:
        LibraryError: When the undo id is missing or the stick changed.
    """
    root = _require_stick(drive)
    rekordbox = _require_rekordbox(root)
    folder = _undo_dir(root, undo_id)
    if not folder.is_dir():
        raise LibraryError(UNDO_MISSING, 409)
    if not confirm:
        report = status(str(root))
        report.update({"preview": True, "written": False, "undo_id": undo_id})
        return report
    _require_apps(serato_running, rekordbox_open)
    _put_undo(root, rekordbox, undo_id)
    _remember(root, undo_id="")
    report = status(str(root))
    report.update({"preview": False, "written": True, "verified": True, "undo_id": ""})
    return report


def action(payload: Mapping[str, object]) -> dict[str, object]:
    """Run one ``POST /api/stick-rekordbox`` request.

    Args:
        payload: ``action`` is ``preview``, ``snapshot``, ``restore``,
            ``undo``, or ``write_exports``. Restore, undo, and
            ``write_exports`` write only when ``confirm`` is true.
            ``source`` ``premerge`` is opt-in.

    Returns:
        That action's result.
    """
    kind = payload.get("action")
    drive = payload.get("drive")
    if kind not in ACTIONS or not isinstance(kind, str):
        raise LibraryError("That action is not available.")
    if kind == "preview":
        return preview_restore(
            drive,
            source=_source(payload.get("source")),
            premerge_folder=_text(payload.get("premerge_folder")),
        )
    if kind == "snapshot":
        return snapshot(drive)
    if kind == "restore":
        return restore(
            drive,
            confirm=payload.get("confirm") is True,
            source=_source(payload.get("source")),
            premerge_folder=_text(payload.get("premerge_folder")),
            snapshot_id=_text(payload.get("snapshot_id")),
        )
    if kind == "write_exports":
        return write_export_databases(
            drive,
            export_pdb=_payload_bytes(payload.get("export_pdb")),
            export_library=_payload_bytes(payload.get("export_library")),
            confirm=payload.get("confirm") is True,
        )
    return undo(
        drive,
        _text(payload.get("undo_id")),
        confirm=payload.get("confirm") is True,
    )


def main(argv: Sequence[str] | None = None) -> int:
    """Print stick status, or snapshot / restore from the command line."""
    parser = argparse.ArgumentParser(
        description="Snapshot or restore rekordbox stick databases."
    )
    parser.add_argument("drive")
    parser.add_argument("--snapshot", action="store_true")
    parser.add_argument("--restore", action="store_true")
    parser.add_argument("--write-pdb", default="")
    parser.add_argument("--write-library", default="")
    parser.add_argument("--confirm", action="store_true")
    parser.add_argument("--source", default="snapshot")
    parser.add_argument("--premerge-folder", default="")
    args = parser.parse_args(argv)
    try:
        if args.snapshot:
            result = snapshot(args.drive)
        elif args.restore:
            result = restore(
                args.drive,
                confirm=args.confirm,
                source=args.source,
                premerge_folder=args.premerge_folder,
            )
        elif args.write_pdb or args.write_library:
            result = write_export_databases(
                args.drive,
                export_pdb=_read_cli_bytes(args.write_pdb),
                export_library=_read_cli_bytes(args.write_library),
                confirm=args.confirm,
            )
        else:
            result = status(args.drive)
    except LibraryError as exc:
        print(exc.message, file=sys.stderr)
        return 1
    json.dump(result, sys.stdout, indent=2, ensure_ascii=False)
    sys.stdout.write("\n")
    return 0


def _audio_note() -> str:
    """Sentence that audio files are not covered by this path."""
    return "Audio files are not copied or restored by this path."


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _source(value: object) -> str:
    text = _text(value) or "snapshot"
    if text not in {"snapshot", "premerge"}:
        raise LibraryError("That action is not available.")
    return text


def _absolute_under_drive(value: str) -> str:
    """Normalize a caller path and require it stay on its drive root.

    Same guard as :func:`stick_backup._absolute_under_drive` so CodeQL
    treats the path as contained before any join or open.

    Args:
        value: Non-empty path string (already stripped).

    Returns:
        Absolute normalized path string.

    Raises:
        LibraryError: When the path escapes its drive root.
    """
    if "\x00" in value or len(value) > 4096:
        raise LibraryError(NOT_CONNECTED, 409)
    expanded = os.path.expanduser(value)
    normalized = os.path.normpath(os.path.abspath(expanded))
    root = os.path.abspath(os.path.splitdrive(normalized)[0] + os.sep)
    if not normalized.startswith(root):
        raise LibraryError(NOT_CONNECTED, 409)
    return normalized


def _safe_id(value: str) -> str:
    """Return ``value`` when it is a snapshot or undo id, else empty."""
    safe = "".join(ch for ch in value if ch.isalnum() or ch in {"-", "_"})
    if not safe or safe != value:
        return ""
    return safe


def _stick_root(drive: object) -> tuple[Path | None, dict[str, object] | None]:
    """Resolve the stick root, or a not-connected / missing status."""
    raw = _text(drive)
    if not raw:
        return None, {
            "drive": "",
            "status": "missing",
            "error": CHOOSE_STICK,
            "preview": True,
            "written": False,
            "audio_covered": AUDIO_COVERED,
            "audio_note": _audio_note(),
        }
    try:
        raw = _absolute_under_drive(raw)
    except LibraryError:
        return None, {
            "drive": "",
            "status": "not_connected",
            "error": NOT_CONNECTED,
            "preview": True,
            "written": False,
            "audio_covered": AUDIO_COVERED,
            "audio_note": _audio_note(),
            "missing_drive": True,
        }
    path = Path(raw)
    if path.is_symlink():
        return None, {
            "drive": raw,
            "status": "shortcut",
            "error": SHORTCUT,
            "preview": True,
            "written": False,
            "audio_covered": AUDIO_COVERED,
            "audio_note": _audio_note(),
        }
    if not path.is_dir():
        return None, {
            "drive": raw,
            "status": "not_connected",
            "error": NOT_CONNECTED,
            "preview": True,
            "written": False,
            "audio_covered": AUDIO_COVERED,
            "audio_note": _audio_note(),
            "missing_drive": True,
        }
    try:
        resolved = path.resolve(strict=True)
    except OSError:
        return None, {
            "drive": raw,
            "status": "not_connected",
            "error": NOT_CONNECTED,
            "preview": True,
            "written": False,
            "audio_covered": AUDIO_COVERED,
            "audio_note": _audio_note(),
            "missing_drive": True,
        }
    return resolved, None


def _require_stick(drive: object) -> Path:
    root, blocked = _stick_root(drive)
    if blocked is not None or root is None:
        message = CHOOSE_STICK if not _text(drive) else str(blocked.get("error") if blocked else NOT_CONNECTED)
        status_code = 400 if message == CHOOSE_STICK else 409
        if blocked and blocked.get("status") == "shortcut":
            status_code = 400
        raise LibraryError(message, status_code)
    return root


def _child(folder: Path, name: str) -> Path | None:
    """Return a real child whose name matches ``name``, ignoring case."""
    try:
        entries = list(folder.iterdir())
    except OSError:
        return None
    wanted = name.casefold()
    for entry in entries:
        if entry.name.casefold() == wanted:
            return entry
    return None


def _rekordbox_dir(root: Path) -> Path | None:
    """Find ``PIONEER/rekordbox`` or ``.PIONEER/rekordbox`` on the stick."""
    for pioneer_name in PIONEER_NAMES:
        pioneer = _child(root, pioneer_name)
        if pioneer is None or pioneer.is_symlink() or not pioneer.is_dir():
            continue
        rekordbox = _child(pioneer, REKORDBOX_DIR)
        if rekordbox is None or rekordbox.is_symlink() or not rekordbox.is_dir():
            continue
        try:
            base = root.resolve(strict=True)
            resolved = rekordbox.resolve(strict=True)
        except OSError:
            continue
        if base not in resolved.parents and resolved != base:
            continue
        return resolved
    return None


def _require_rekordbox(root: Path) -> Path:
    found = _rekordbox_dir(root)
    if found is None:
        raise LibraryError(NO_REKORDBOX, 404)
    return found


def _present_file(folder: Path, name: str) -> Path | None:
    path = _child(folder, name)
    if path is None:
        return None
    if path.is_symlink() or not path.is_file():
        return None
    try:
        base = folder.resolve(strict=True)
        resolved = path.resolve(strict=True)
    except OSError:
        return None
    if base not in resolved.parents:
        return None
    return resolved


def _file_rows(folder: Path | None) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    if folder is None:
        return rows
    for name in EXPORT_NAMES + (SYNC_NAME,):
        path = _present_file(folder, name)
        rows.append({
            "name": name,
            "present": path is not None,
            "sha256": _hash_file(path) if path is not None else "",
        })
    return rows


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _copy_present(source: Path, dest: Path) -> list[dict[str, str]]:
    copied: list[dict[str, str]] = []
    for name in SNAPSHOT_NAMES:
        path = _present_file(source, name)
        if path is None:
            continue
        target = dest / name
        shutil.copy2(path, target)
        copied.append({"name": name, "sha256": _hash_file(target)})
    return copied


def _verify_copy(source: Path, dest: Path, copied: Sequence[Mapping[str, str]]) -> None:
    for row in copied:
        name = row["name"]
        live = _present_file(source, name)
        saved = dest / name
        if live is None or not saved.is_file():
            raise LibraryError(SNAPSHOT_FAILED, 409)
        if _hash_file(live) != row["sha256"] or _hash_file(saved) != row["sha256"]:
            raise LibraryError(SNAPSHOT_FAILED, 409)


def _load_index() -> dict[str, object]:
    path = index_path()
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"version": 1, "drives": {}}
    if not isinstance(payload, dict):
        return {"version": 1, "drives": {}}
    drives = payload.get("drives")
    if not isinstance(drives, dict):
        payload["drives"] = {}
    return payload


def _save_index(payload: Mapping[str, object]) -> None:
    path = index_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def _remember(drive: Path, *, snapshot_id: str | None = None, undo_id: str | None = None) -> None:
    payload = _load_index()
    drives = payload.get("drives")
    if not isinstance(drives, dict):
        drives = {}
    key = drive_key(drive)
    row = drives.get(key)
    if not isinstance(row, dict):
        row = {}
    if snapshot_id is not None:
        row["snapshot_id"] = snapshot_id
    if undo_id is not None:
        row["undo_id"] = undo_id
    row["drive"] = str(drive)
    drives[key] = row
    payload = {"version": 1, "drives": drives}
    _save_index(payload)


def _remembered(drive: Path) -> dict[str, str]:
    payload = _load_index()
    drives = payload.get("drives")
    if not isinstance(drives, dict):
        return {}
    row = drives.get(drive_key(drive))
    if not isinstance(row, dict):
        return {}
    snap = row.get("snapshot_id")
    undo_id = row.get("undo_id")
    return {
        "snapshot_id": snap if isinstance(snap, str) else "",
        "undo_id": undo_id if isinstance(undo_id, str) else "",
    }


def _premerge_listing(folder: Path) -> dict[str, object]:
    """List dated PreMerge folders. The folder is not written."""
    listing: dict[str, object] = {
        "available": False,
        "path": str(folder),
        "folders": [],
        "default": False,
    }
    if folder.is_symlink() or not folder.is_dir():
        return listing
    try:
        resolved = folder.resolve(strict=True)
    except OSError:
        return listing
    rows: list[dict[str, object]] = []
    try:
        children = sorted(resolved.iterdir(), key=lambda item: item.name)
    except OSError:
        return listing
    for child in children:
        if child.is_symlink() or not child.is_dir():
            continue
        try:
            inside = child.resolve(strict=True)
        except OSError:
            continue
        if resolved not in inside.parents:
            continue
        names = [name for name in EXPORT_NAMES if _present_file(inside, name) is not None]
        rows.append({
            "name": child.name,
            "complete": names == list(EXPORT_NAMES),
            "files": names,
        })
    listing["available"] = True
    listing["folders"] = rows
    return listing


def _restore_plan(
    drive: object,
    *,
    source: str,
    premerge_folder: str,
    premerge: Path | None,
) -> dict[str, object]:
    report = status(drive, premerge=premerge)
    report["source"] = source
    report["order"] = ["delete_sync", "restore_exports"]
    report["audio_covered"] = AUDIO_COVERED
    report["audio_note"] = _audio_note()
    if report.get("status") != "ready":
        return report
    try:
        root = _require_stick(drive)
        origin = _restore_origin(
            root,
            source=source,
            premerge_folder=premerge_folder,
            snapshot_id="",
            premerge=premerge,
        )
    except LibraryError as exc:
        report["error"] = exc.message
        report["ready"] = False
        return report
    report["ready"] = True
    report["origin"] = str(origin)
    plan = _origin_plan(origin, source=source)
    report["restore_files"] = list(plan["present_exports"])
    report["remove_files"] = list(plan["absent_exports"])
    return report


def _restore_origin(
    drive: Path,
    *,
    source: str,
    premerge_folder: str,
    snapshot_id: str,
    premerge: Path | None,
) -> Path:
    if source == "premerge":
        return _premerge_folder(premerge_folder, premerge)
    snap_id = _safe_id(snapshot_id or _remembered(drive).get("snapshot_id", ""))
    if not snap_id:
        raise LibraryError(NEEDS_SNAPSHOT, 409)
    folder = snapshot_root() / drive_key(drive) / snap_id
    try:
        resolved = folder.resolve(strict=False)
        base = snapshot_root().resolve(strict=False)
    except OSError as exc:
        raise LibraryError(NEEDS_SNAPSHOT, 409) from exc
    if base not in resolved.parents and resolved != base:
        raise LibraryError(NEEDS_SNAPSHOT, 409)
    if not folder.is_dir():
        raise LibraryError(NEEDS_SNAPSHOT, 409)
    _verify_snapshot(folder)
    return folder


def _premerge_folder(name: str, premerge: Path | None) -> Path:
    if not name or "/" in name or "\\" in name or name in {".", ".."}:
        raise LibraryError(NEEDS_PREMERGE, 400)
    root = premerge_root() if premerge is None else premerge
    if root.is_symlink() or not root.is_dir():
        raise LibraryError(PREMERGE_MISSING, 404)
    try:
        base = root.resolve(strict=True)
    except OSError as exc:
        raise LibraryError(PREMERGE_MISSING, 404) from exc
    child = _child(base, name)
    if child is None or child.is_symlink() or not child.is_dir():
        raise LibraryError(PREMERGE_MISSING, 404)
    try:
        resolved = child.resolve(strict=True)
    except OSError as exc:
        raise LibraryError(PREMERGE_MISSING, 404) from exc
    if base not in resolved.parents:
        raise LibraryError(PREMERGE_MISSING, 404)
    missing = [item for item in EXPORT_NAMES if _present_file(resolved, item) is None]
    if missing:
        raise LibraryError(PREMERGE_INCOMPLETE, 409)
    return resolved


def _require_apps(serato_running: RunningFn | None, rekordbox_open: RunningFn | None) -> None:
    running = snapshots.serato_dj_running if serato_running is None else serato_running
    if running():
        raise LibraryError(SERATO_RUNNING, 409)
    if rekordbox_open is None:
        rekordbox = bool(other_dj.apps_open(["rekordbox"]))
    else:
        rekordbox = rekordbox_open()
    if rekordbox:
        raise LibraryError(REKORDBOX_RUNNING, 409)


def _take(take: TakeFn | None) -> str:
    try:
        return _default_take() if take is None else take()
    except (snapshots.SnapshotError, LibraryError, OSError) as exc:
        message = exc.message if isinstance(exc, LibraryError) else SNAPSHOT_FAILED
        status = exc.status if isinstance(exc, LibraryError) else 409
        raise LibraryError(message, status) from exc


def _default_take() -> str:
    master = Path(library.MASTER)
    if not master.is_file():
        return ""
    info = snapshots.current_store().take("before-write", SNAPSHOT_REASON)
    return str(info["id"])


def _fresh_dir(parent: Path, stem: str) -> tuple[str, Path]:
    """Create a unique snapshot or undo folder.

    Args:
        parent: Drive snapshot folder. Created when missing.
        stem: Time and drive prefix. A nanosecond suffix is added.

    Returns:
        The new id and its folder.

    Raises:
        LibraryError: When a unique folder cannot be created.
    """
    parent.mkdir(parents=True, exist_ok=True)
    for _ in range(8):
        snap_id = f"{stem}-{time.time_ns():x}"
        dest = parent / snap_id
        try:
            dest.mkdir(exist_ok=False)
        except FileExistsError:
            continue
        return snap_id, dest
    raise LibraryError(SNAPSHOT_FAILED, 409)


def _undo_dir(drive: Path, undo_id: str) -> Path:
    safe = _safe_id(undo_id)
    if not safe:
        return snapshot_root() / "missing"
    return snapshot_root() / drive_key(drive) / f"undo-{safe}"


def _save_undo(drive: Path, rekordbox: Path) -> str:
    folder_id, dest = _fresh_dir(
        snapshot_root() / drive_key(drive),
        f"undo-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}",
    )
    undo_id = folder_id.removeprefix("undo-")
    _copy_present(rekordbox, dest)
    return undo_id


def _export_write_names(
    export_pdb: bytes | None,
    export_library: bytes | None,
) -> list[str]:
    names: list[str] = []
    if export_pdb is not None:
        names.append("export.pdb")
    if export_library is not None:
        names.append("exportLibrary.db")
    return names


def _payload_bytes(raw: object) -> bytes | None:
    if raw is None:
        return None
    if isinstance(raw, bytes):
        return raw
    raise LibraryError(NEEDS_EXPORT_BYTES, 400)


def _read_cli_bytes(path: str) -> bytes | None:
    if not path:
        return None
    source = Path(path)
    if source.is_symlink() or not source.is_file():
        raise LibraryError(NEEDS_EXPORT_BYTES, 400)
    return source.read_bytes()


def _export_hashes(rekordbox: Path) -> dict[str, str]:
    found: dict[str, str] = {}
    for name in EXPORT_NAMES + LIBRARY_SIDECARS:
        path = _present_file(rekordbox, name)
        if path is not None:
            found[name] = _hash_file(path)
    return found


def _live_target(rekordbox: Path, name: str) -> Path:
    """Return the on-disk name for ``name``, keeping an existing spelling."""
    found = _child(rekordbox, name)
    return found if found is not None else rekordbox / name


def _partial_path(target: Path) -> Path:
    """Return the sibling partial path, refusing a shortcut or a folder.

    ``shutil.copy2`` copies into a folder at that name. A later replace
    can then move the folder onto the live export file, and rollback
    cannot put the file back on Windows.
    """
    tmp = target.with_name(f".{target.name}.partial")
    if tmp.is_symlink():
        raise LibraryError(SHORTCUT, 400)
    if tmp.exists() and not tmp.is_file():
        raise IsADirectoryError(str(tmp))
    return tmp


def _rollback_tmp(target: Path) -> Path:
    """Return a writable rollback path that is not a shortcut or a folder.

    A shortcut at the usual partial name is removed without following it.
    A folder at that name is left, and a fresh sibling name is used.
    """
    preferred = target.with_name(f".{target.name}.partial")
    if preferred.is_symlink():
        preferred.unlink()
    if preferred.exists() and (preferred.is_symlink() or not preferred.is_file()):
        handle, raw = tempfile.mkstemp(
            prefix=f".{target.name}.",
            suffix=".rollback",
            dir=str(target.parent),
        )
        os.close(handle)
        path = Path(raw)
        if path.is_symlink():
            path.unlink()
            raise LibraryError(SHORTCUT, 400)
        return path
    return preferred


def _rollback_stick(drive: Path, rekordbox: Path, undo_id: str) -> None:
    """Put the pre-write stick bytes back, or say the put-back did not finish."""
    try:
        _put_undo(drive, rekordbox, undo_id)
    except (OSError, LibraryError) as exc:
        raise LibraryError(PUT_BACK_INCOMPLETE, 409) from exc


def _publish_bytes(rekordbox: Path, name: str, data: bytes) -> None:
    if name != "export.pdb":
        raise LibraryError(NEEDS_EXPORT_BYTES, 400)
    target = _live_target(rekordbox, name)
    if target.is_symlink():
        raise LibraryError(SHORTCUT, 400)
    tmp = _partial_path(target)
    tmp.write_bytes(data)
    tmp.replace(target)


def _read_back_export_write(
    rekordbox: Path,
    *,
    kept: Mapping[str, str],
    export_pdb: bytes | None,
    export_library: bytes | None,
) -> None:
    if export_pdb is not None:
        live = _present_file(rekordbox, "export.pdb")
        if live is None or live.read_bytes() != export_pdb:
            raise LibraryError(EXPORT_WRITE_FAILED, 409)
    if export_library is not None:
        live = _present_file(rekordbox, "exportLibrary.db")
        if live is None or live.read_bytes() != export_library:
            raise LibraryError(EXPORT_WRITE_FAILED, 409)
    for name, digest in kept.items():
        if name == "export.pdb" and export_pdb is not None:
            continue
        if name == "exportLibrary.db" and export_library is not None:
            continue
        path = _present_file(rekordbox, name)
        if path is None or _hash_file(path) != digest:
            raise LibraryError(EXPORT_WRITE_FAILED, 409)
    for name in SYNC_SIDECARS:
        if _child(rekordbox, name) is not None:
            raise LibraryError(EXPORT_WRITE_FAILED, 409)


def _delete_named(rekordbox: Path, names: Sequence[str]) -> None:
    for name in names:
        path = _child(rekordbox, name)
        if path is None:
            continue
        if path.is_symlink():
            raise LibraryError(SHORTCUT, 400)
        if path.is_file():
            path.unlink()


def _delete_sync(rekordbox: Path) -> None:
    """Delete the sync database and its WAL files. Official restore order."""
    _delete_named(rekordbox, SYNC_SIDECARS)


def _origin_plan(origin: Path, *, source: str) -> dict[str, tuple[str, ...]]:
    """Files a restore copies, and files it removes.

    A crateCraft snapshot restores what the manifest recorded as present
    and removes what it recorded as absent. DeviceLibBackupPreMerge still
    needs the three export files.
    """
    if source == "premerge":
        return {
            "present_exports": EXPORT_NAMES,
            "absent_exports": (),
            "present_sidecars": (),
            "absent_sidecars": LIBRARY_SIDECARS,
        }
    manifest = _verify_snapshot(origin)
    present = set(manifest["present"])
    return {
        "present_exports": tuple(name for name in EXPORT_NAMES if name in present),
        "absent_exports": tuple(name for name in EXPORT_NAMES if name not in present),
        "present_sidecars": tuple(name for name in LIBRARY_SIDECARS if name in present),
        "absent_sidecars": tuple(name for name in LIBRARY_SIDECARS if name not in present),
    }


def _verify_snapshot(folder: Path) -> dict[str, object]:
    """Require ``manifest.json`` and matching SHA-256 hashes.

    Args:
        folder: CrateCraft snapshot directory.

    Returns:
        The manifest. ``present`` lists copied names.

    Raises:
        LibraryError: When the manifest is missing, a listed file is
            gone, or a hash does not match.
    """
    path = folder / "manifest.json"
    if path.is_symlink() or not path.is_file():
        raise LibraryError(SNAPSHOT_INCOMPLETE, 409)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise LibraryError(SNAPSHOT_INCOMPLETE, 409) from exc
    if not isinstance(payload, dict):
        raise LibraryError(SNAPSHOT_INCOMPLETE, 409)
    rows = payload.get("files")
    if not isinstance(rows, list) or not rows:
        raise LibraryError(SNAPSHOT_INCOMPLETE, 409)
    present: list[str] = []
    for row in rows:
        if not isinstance(row, dict):
            raise LibraryError(SNAPSHOT_INCOMPLETE, 409)
        name = row.get("name")
        digest = row.get("sha256")
        if not isinstance(name, str) or name not in SNAPSHOT_NAMES:
            raise LibraryError(SNAPSHOT_INCOMPLETE, 409)
        if not isinstance(digest, str) or len(digest) != 64:
            raise LibraryError(SNAPSHOT_INCOMPLETE, 409)
        saved = _present_file(folder, name)
        if saved is None or _hash_file(saved) != digest:
            raise LibraryError(SNAPSHOT_INCOMPLETE, 409)
        present.append(name)
    if not any(name in EXPORT_NAMES for name in present):
        raise LibraryError(SNAPSHOT_INCOMPLETE, 409)
    recorded = payload.get("present")
    if isinstance(recorded, list) and [item for item in recorded if isinstance(item, str)] != present:
        raise LibraryError(SNAPSHOT_INCOMPLETE, 409)
    listed = set(present)
    for name in SNAPSHOT_NAMES:
        if name not in listed and _present_file(folder, name) is not None:
            raise LibraryError(SNAPSHOT_INCOMPLETE, 409)
    return {"present": present, "files": rows}


def _publish_one(origin: Path, rekordbox: Path, name: str) -> None:
    source = _present_file(origin, name)
    if source is None:
        raise LibraryError(VERIFY_FAILED, 409)
    target = _live_target(rekordbox, name)
    if target.is_symlink():
        raise LibraryError(SHORTCUT, 400)
    tmp = _partial_path(target)
    shutil.copy2(source, tmp)
    tmp.replace(target)


def _publish_exports(
    origin: Path,
    rekordbox: Path,
    plan: Mapping[str, Sequence[str]],
) -> None:
    for name in plan["present_exports"]:
        _publish_one(origin, rekordbox, name)
    for name in plan["present_sidecars"]:
        _publish_one(origin, rekordbox, name)
    _delete_named(rekordbox, list(plan["absent_exports"]) + list(plan["absent_sidecars"]))


def _read_back(
    origin: Path,
    rekordbox: Path,
    plan: Mapping[str, Sequence[str]],
) -> None:
    for name in list(plan["present_exports"]) + list(plan["present_sidecars"]):
        live = _present_file(rekordbox, name)
        saved = _present_file(origin, name)
        if live is None or saved is None or _hash_file(live) != _hash_file(saved):
            raise LibraryError(VERIFY_FAILED, 409)
    for name in list(plan["absent_exports"]) + list(plan["absent_sidecars"]) + list(SYNC_SIDECARS):
        if _child(rekordbox, name) is not None:
            raise LibraryError(VERIFY_FAILED, 409)


def _put_undo_one(folder: Path, rekordbox: Path, name: str) -> None:
    """Restore one snapshotted stick file, or remove a file the undo did not save."""
    live = _child(rekordbox, name)
    saved = folder / name
    target = live if live is not None else rekordbox / name
    if saved.is_file():
        if target.is_symlink():
            raise LibraryError(SHORTCUT, 400)
        if target.exists() and target.is_dir():
            preferred = target.with_name(f".{target.name}.partial")
            if preferred.exists() or preferred.is_symlink():
                raise IsADirectoryError(str(target))
            target.replace(preferred)
        tmp = _rollback_tmp(target)
        try:
            if tmp.is_symlink():
                raise LibraryError(SHORTCUT, 400)
            shutil.copy2(saved, tmp)
            if tmp.is_symlink():
                raise LibraryError(SHORTCUT, 400)
            tmp.replace(target)
        except (OSError, LibraryError):
            if tmp.is_symlink() or (tmp.exists() and tmp.is_file()):
                try:
                    tmp.unlink()
                except OSError:
                    pass
            raise
    elif live is not None and live.is_file() and not live.is_symlink():
        live.unlink()


def _put_undo(drive: Path, rekordbox: Path, undo_id: str) -> None:
    folder = _undo_dir(drive, undo_id)
    if not folder.is_dir():
        raise LibraryError(UNDO_MISSING, 409)
    failed = False
    for name in SNAPSHOT_NAMES:
        try:
            _put_undo_one(folder, rekordbox, name)
        except (OSError, LibraryError):
            failed = True
    if failed:
        raise LibraryError(PUT_BACK_INCOMPLETE, 409)


if __name__ == "__main__":
    raise SystemExit(main())
