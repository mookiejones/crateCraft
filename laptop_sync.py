#!/usr/bin/env python3
"""One-way backup-laptop sync: main Mac, then a backup drive, then the backup Mac (#519).

The main computer is the only source. A later run on the backup Mac copies
that drive onto the backup Mac and does not copy backup-only changes back.
Nothing is written until the DJ confirms a preview. The preview counts new
files, changed files, and files that would go to the Trash, and it checks
free space on the drive and on this Mac.

An archive drive is never a destination. The drive's saved role must be
backup (#516). On the destination, Trash is offered only for files this
app previously copied, and never for a path a library row still names.
``/Users/<name>`` is the only path prefix that is rewritten, and the
preview lists those rewrites.

Copies land through a ``.partial`` file that is hash-checked before it
replaces the previous file, so a cut-off leaves the previous library file
readable. Pointer rewrites on the backup Mac go through ``safe_write``
while Serato is quit and can be undone from that snapshot. The Mac is
kept awake with ``caffeinate`` for the copy. This is not an automatic
mirror, and it does not use the LAN staged copy (#467) or Prep for gig.

No VirtualDJ code is copied.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import uuid
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path

import app_config
import drive_roles
import library
import path_forms
from library import LibraryError

CHUNK = 1024 * 1024
ROW_CAP = 200
SHUTTLE_DIR = "crateCraft-shuttle"
MANIFEST_NAME = "manifest.json"
LIBRARY_REL = "library/master.sqlite"
MUSIC_PREFIX = "music/"
LOCAL_NAME = "laptop-sync.json"
PROTOCOL = 1
MACHINE_RE = r"^[0-9a-f]{32}$"
ACTIONS = frozenset({"preview", "to-drive", "to-mac", "undo"})
AWAKE_ARGV = ["caffeinate", "-i", "-m"]

ARCHIVE = drive_roles.ARCHIVE_MESSAGE
UNSET = drive_roles.UNSET_MESSAGE
NOT_A_DRIVE = drive_roles.NOT_A_DRIVE
NOT_CONNECTED = drive_roles.NOT_CONNECTED
SERATO = drive_roles.SERATO_MESSAGE
OVERLAP = "Those folders overlap. Nothing was written."
NOT_BACKUP = "That drive is not a backup. Nothing was written."
NO_SPACE_DRIVE = "There is not enough free space on the drive. Nothing was copied."
NO_SPACE_MAC = "There is not enough free space on this Mac. Nothing was copied."
SPACE_UNREADABLE = "Free space could not be checked. Nothing was copied."
ONE_WAY_PUBLISH = "This drive was filled from another Mac. Nothing was written."
ONE_WAY_PULL = "This Mac is the source. Changes are not copied back."
NO_SHUTTLE = "That drive has no backup-laptop copy. Nothing was written."
BAD_SHUTTLE = "That shuttle record could not be read. Nothing was written."
NOT_ONE_WAY = "That shuttle is not a one-way backup. Nothing was written."
FINGERPRINT = "The library changed since the preview. Preview again."
LIBRARY_COPY = "The library copy could not be read. Nothing was replaced."
UNDO_MISSING = "There is no backup-laptop snapshot to undo."
CHOOSE_DRIVE = "Choose a backup drive."
ACTION = "That action is not valid."
NO_LIBRARY = "No Serato library was found on this computer."
LOCATION_WARNING = "Saved in the main library. The location database was not updated."
LOCATION_CODE = "laptop_location"
DEST_SERATO = "A backup laptop copy cannot go into the Serato folder."

_DEVICE = (
    "con", "prn", "aux", "nul",
    "com1", "com2", "com3", "com4", "com5", "com6", "com7", "com8", "com9",
    "lpt1", "lpt2", "lpt3", "lpt4", "lpt5", "lpt6", "lpt7", "lpt8", "lpt9",
)
Starter = Callable[[], subprocess.Popen[bytes] | None]


def home_dir() -> Path:
    """Return this computer's home directory.

    Returns:
        The home directory. Tests replace this to use a temporary account.
    """
    return Path.home()


def awake_argv() -> list[str] | None:
    """Return the macOS keep-awake command, or None on other systems.

    Returns:
        ``caffeinate -i -m``, which prevents idle sleep and disk sleep.
        Nothing else is returned, and a non-Mac system returns None.
    """
    if sys.platform != "darwin":
        return None
    return list(AWAKE_ARGV)


def _start_awake() -> subprocess.Popen[bytes] | None:
    """Start ``caffeinate`` when this is a Mac.

    Returns:
        The process, or None when this is not a Mac or the command
        cannot be started. A failed start does not raise.
    """
    argv = awake_argv()
    if argv != AWAKE_ARGV:
        return None
    try:
        return subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        return None


@contextmanager
def keep_awake() -> Iterator[bool]:
    """Keep the Mac awake for one copy, then stop that assertion.

    Yields:
        True when ``caffeinate`` is running. False when this system has
        no keep-awake command or it did not start. The copy still runs.
    """
    proc = _start_awake()
    try:
        yield proc is not None
    finally:
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()


def account_name(value: object) -> str | None:
    """Return a single account segment, or None when it cannot be a path piece.

    Args:
        value: Candidate account name. Slashes, a blank, ``.``, ``..``,
            a trailing dot or space, and a name longer than 64 characters
            are refused.

    Returns:
        The name, or None.
    """
    if not isinstance(value, str) or not value or len(value) > 64:
        return None
    if value in {".", ".."} or "/" in value or "\\" in value or "\x00" in value:
        return None
    if value.endswith(".") or value.endswith(" "):
        return None
    return value


def rewrite_users_path(path: str, source: str, dest: str) -> str | None:
    """Rewrite a ``/Users/<source>/`` prefix, or return None.

    Args:
        path: Stored path. Only a POSIX ``/Users/<source>/`` prefix is
            rewritten. A Windows path, another account, and a same-account
            path are left alone.
        source: Account the path was written for.
        dest: Account on the computer receiving the copy.

    Returns:
        The rewritten path, or None when this path is not rewritten.
    """
    source_name = account_name(source)
    dest_name = account_name(dest)
    if source_name is None or dest_name is None or source_name == dest_name:
        return None
    prefix = f"/Users/{source_name}/"
    if not path.startswith(prefix):
        return None
    suffix = path[len(prefix):]
    if _safe_suffix(suffix) is None:
        return None
    return f"/Users/{dest_name}/{suffix}"


def receive_target(portable: str, source: str, home: Path) -> tuple[str, Path] | None:
    """Map one stored path onto a file inside ``home``.

    A ``/Users/<source>/`` path is rewritten when the home folder's name
    differs. A relative path keeps its stored pointer and lands under
    ``home``. Any other absolute path is refused.

    Args:
        portable: Path stored in the library or the shuttle record.
        source: Account name recorded when the drive was filled.
        home: Home directory on the computer receiving the copy.

    Returns:
        The pointer to store and the destination file, or None when the
        path must not be written.
    """
    source_name = account_name(source)
    dest_name = account_name(home.name)
    if source_name is None or dest_name is None:
        return None
    text = portable.replace("\\", "/")
    prefix = f"/Users/{source_name}/"
    if text.startswith(prefix):
        suffix = text[len(prefix):]
        stored = text if source_name == dest_name else f"/Users/{dest_name}/{suffix}"
    elif _absolute(text):
        return None
    else:
        suffix = text
        stored = portable
    if _safe_suffix(suffix) is None:
        return None
    dest = home.joinpath(*suffix.split("/"))
    if not _contained(home, dest):
        return None
    return stored, dest


def action(payload: Mapping[str, object]) -> dict[str, object]:
    """Run preview, to-drive, to-mac, or undo from a POST body.

    Args:
        payload: ``action``, ``drive``, ``direction``, ``confirm``,
            ``verify``, ``fingerprint``, ``snapshot_id``, and ``space``.

    Returns:
        The preview or the result of the confirmed copy.

    Raises:
        LibraryError: When the action, the drive, or the library is refused.
            Nothing is written for a preview or for a refused confirm.
    """
    name = payload.get("action")
    if name in (None, "", "preview", "to-drive", "to-mac"):
        if name == "to-mac":
            direction = "to-mac"
        elif name == "to-drive":
            direction = "to-drive"
        else:
            direction = "to-mac" if payload.get("direction") == "to-mac" else "to-drive"
        confirm = name in {"to-drive", "to-mac"} and payload.get("confirm") is True
        return run(
            str(payload.get("drive") or ""),
            direction,
            space=str(payload.get("space") or library.LIBRARY_SPACE),
            confirm=confirm,
            verify=payload.get("verify") is True,
            fingerprint=str(payload.get("fingerprint") or ""),
        )
    if name == "undo":
        return undo(str(payload.get("snapshot_id") or ""), confirm=payload.get("confirm") is True)
    raise LibraryError(ACTION, 400)


def run(
    drive: str,
    direction: str,
    *,
    space: str = library.LIBRARY_SPACE,
    confirm: bool = False,
    verify: bool = False,
    fingerprint: str = "",
) -> dict[str, object]:
    """Preview or perform one leg of the shuttle.

    Args:
        drive: Path on the backup drive. The saved key is the drive root.
        direction: ``to-drive`` or ``to-mac``.
        space: Library space whose tracks are copied to the drive.
        confirm: True performs the copy. Anything else is a preview.
        verify: True reads each published file back and compares it.
        fingerprint: Preview fingerprint. A confirm with a different
            fingerprint writes nothing.

    Returns:
        Counts, free space, path rewrites, and whether anything was written.

    Raises:
        LibraryError: When the drive, the direction, the space check, or
            the fingerprint refuses the copy. A preview raises only when
            the drive or the shuttle record is refused.
    """
    if direction not in {"to-drive", "to-mac"}:
        raise LibraryError(ACTION, 400)
    key, root = open_drive(drive)
    if direction == "to-drive":
        report = _plan_to_drive(key, root, space)
    else:
        report = _plan_to_mac(key, root, space)
    report["verify"] = verify
    report["awake"] = False
    if not confirm:
        report["preview"] = True
        report["written"] = False
        return _public(report)
    _require_quit()
    if fingerprint != report["fingerprint"]:
        raise LibraryError(FINGERPRINT, 400)
    if direction == "to-drive" and report["drive_ok"] is not True:
        raise LibraryError(NO_SPACE_DRIVE, 400)
    if direction == "to-mac" and report["mac_ok"] is not True:
        raise LibraryError(NO_SPACE_MAC, 400)
    if (
        report["new_count"] == 0
        and report["changed_count"] == 0
        and report["trash_count"] == 0
        and report["rewrite_count"] == 0
    ):
        report["preview"] = False
        report["written"] = False
        return _public(report)
    _recheck_space(report, direction)
    with keep_awake() as awake:
        report["awake"] = awake
        if direction == "to-drive":
            _commit_drive(root, report, verify=verify)
        else:
            _commit_mac(report, verify=verify)
    report["preview"] = False
    return _public(report)


def undo(snapshot_id: str, *, confirm: bool) -> dict[str, object]:
    """Put a backup-Mac pointer rewrite back, then trash files that apply added.

    Args:
        snapshot_id: Snapshot ``safe_write`` saved before the rewrite.
        confirm: True performs the undo.

    Returns:
        ``preview`` or the restore result. ``written`` is true only after
        the snapshot is put back.

    Raises:
        LibraryError: When the id is missing, Serato is open, or the
            snapshot cannot be restored. Files are not trashed in that case.
    """
    if not snapshot_id:
        raise LibraryError(UNDO_MISSING, 400)
    if not confirm:
        return {
            "action": "undo",
            "preview": True,
            "written": False,
            "auto_mirror": False,
            "snapshot_id": snapshot_id,
        }
    _require_quit()
    import safe_write

    try:
        restored = safe_write.undo_preimage(
            snapshot_id,
            operation="laptop_sync_undo",
            target="backup laptop",
        )
    except LibraryError:
        raise
    created = _take_created(snapshot_id)
    parked = _take_parked(snapshot_id)
    restored_paths = _restore_parked(parked)
    referenced = _referenced_paths(library.LIBRARY_SPACE)
    trashed = 0
    failed: list[dict[str, str]] = []
    for raw in created:
        if raw in restored_paths:
            continue
        path = Path(raw)
        if not _trash_allowed(path, created, referenced, home_dir()):
            continue
        try:
            _trash(path)
        except LibraryError:
            failed.append({"path": path.name, "reason": "unreadable"})
            continue
        trashed += 1
        _forget_copied(path)
    return {
        "action": "undo",
        "preview": False,
        "written": True,
        "auto_mirror": False,
        "snapshot_id": snapshot_id,
        "restore_id": restored.get("restore_id"),
        "trashed_count": trashed,
        "failed": failed[:ROW_CAP],
        "failed_count": len(failed),
    }


def open_drive(drive: str) -> tuple[str, Path]:
    """Resolve a backup-role drive and refuse anything else before a write.

    Args:
        drive: Path the caller named. Blank is refused. The key is the
            drive root, never the desktop name.

    Returns:
        The stable drive root and that directory.

    Raises:
        LibraryError: When the path is not a drive, the role is not
            backup, or the drive is not connected. No shuttle folder is
            created.
    """
    if not isinstance(drive, str) or not drive.strip():
        raise LibraryError(CHOOSE_DRIVE, 400)
    try:
        key = drive_roles.volume_key(drive.strip())
    except LibraryError:
        raise LibraryError(NOT_A_DRIVE, 400) from None
    role = drive_roles.get_role(key)
    if role == "archive":
        raise LibraryError(ARCHIVE, 400)
    if role in ("", "unset"):
        raise LibraryError(UNSET, 400)
    if role != "backup":
        raise LibraryError(NOT_BACKUP, 400)
    root = Path(key)
    try:
        connected = root.is_dir() and not root.is_symlink()
    except OSError as exc:
        raise LibraryError(NOT_CONNECTED, 400) from exc
    if not connected:
        raise LibraryError(NOT_CONNECTED, 400)
    shuttle = root / SHUTTLE_DIR
    _assert_shuttle(shuttle)
    return key, root


def _assert_shuttle(shuttle: Path) -> None:
    """Refuse a shuttle inside Serato or the live library folder.

    Args:
        shuttle: Folder that would hold the copy. It is not created.

    Raises:
        LibraryError: When the folder overlaps the library or a path
            part is ``_Serato_``.
    """
    if any(part.casefold() == "_serato_" for part in shuttle.parts):
        raise LibraryError(DEST_SERATO, 400)
    library_file = Path(library.MASTER)
    try:
        library_dir = library_file.resolve(strict=False)
    except OSError:
        library_dir = library_file
    try:
        root = shuttle.resolve(strict=False)
    except OSError as exc:
        raise LibraryError(NOT_CONNECTED, 400) from exc
    if root == library_dir or _nested(root, library_dir) or _nested(library_dir, root):
        raise LibraryError(OVERLAP, 400)
    parent = library_dir.parent
    if root == parent or _nested(root, parent) or _nested(parent, root):
        raise LibraryError(OVERLAP, 400)


def _plan_to_drive(key: str, root: Path, space: str) -> dict[str, object]:
    """Build the main-Mac-to-drive plan. Nothing is written.

    Args:
        key: Drive root.
        root: Connected drive directory.
        space: Space whose tracks are the source.

    Returns:
        The full plan, including rows past the response cap.

    Raises:
        LibraryError: When the library is missing, the shuttle record is
            not one-way, or this Mac is not the source.
    """
    database = Path(library.MASTER)
    if not database.is_file() or database.is_symlink():
        raise LibraryError(NO_LIBRARY, 404)
    shuttle = root / SHUTTLE_DIR
    manifest = _load_manifest(shuttle / MANIFEST_NAME)
    machine = machine_id()
    if manifest is not None and manifest["source_install"] != machine:
        raise LibraryError(ONE_WAY_PUBLISH, 400)
    source_account = account_name(home_dir().name) or ""
    if manifest is not None:
        source_account = str(manifest["source_account"])
    assets = _assets(space)
    referenced = _pointer_set(assets)
    items, skipped = _drive_items(assets, source_account, shuttle, referenced)
    library_item = _library_item(database, shuttle)
    previous = manifest["files"] if manifest is not None else {}
    new: list[dict[str, object]] = []
    changed: list[dict[str, object]] = []
    same_items: list[dict[str, object]] = []
    for item in [*items, library_item]:
        kind = _classify_drive(item, previous)
        if kind == "new":
            new.append(item)
        elif kind == "changed":
            changed.append(item)
        else:
            same_items.append(item)
    trash, kept = _drive_trash(previous, [*items, library_item], shuttle, referenced)
    needed = sum(int(item["size"]) for item in [*new, *changed])
    space_info = _space(root, _mac_space_path(), needed)
    report = _base(key, "to-drive", source_account, account_name(home_dir().name) or "")
    report.update(space_info)
    report["new"] = new
    report["changed"] = changed
    report["trash"] = trash
    report["kept"] = kept
    report["skipped"] = skipped
    report["rewrites"] = []
    report["new_count"] = len(new)
    report["changed_count"] = len(changed)
    report["trash_count"] = len(trash)
    report["kept_count"] = len(kept)
    report["skipped_count"] = len(skipped)
    report["rewrite_count"] = 0
    report["same_items"] = same_items
    report["same_count"] = len(same_items)
    report["failed"] = []
    report["failed_count"] = 0
    report["fingerprint"] = _fingerprint(report)
    return report


def _plan_to_mac(key: str, root: Path, space: str) -> dict[str, object]:
    """Build the drive-to-this-Mac plan. Nothing is written.

    Args:
        key: Drive root.
        root: Connected drive directory.
        space: Space whose pointers may be rewritten.

    Returns:
        The full plan.

    Raises:
        LibraryError: When the shuttle is missing, damaged, not one-way,
            or was filled by this same Mac.
    """
    shuttle = root / SHUTTLE_DIR
    manifest = _load_manifest(shuttle / MANIFEST_NAME)
    if manifest is None:
        raise LibraryError(NO_SHUTTLE, 400)
    if manifest["source_install"] == machine_id():
        raise LibraryError(ONE_WAY_PULL, 400)
    source_account = str(manifest["source_account"])
    home = home_dir()
    dest_account = account_name(home.name) or ""
    new, changed, same, skipped, keeping = _mac_items(manifest, shuttle, source_account, home)
    rewrites = _local_rewrites(space, source_account, dest_account) if _library_present() else []
    referenced = _referenced_paths(space)
    for rewrite in rewrites:
        referenced.add(str(rewrite["to"]))
    trash, kept = _mac_trash(home, keeping, referenced)
    needed = sum(int(item["size"]) for item in [*new, *changed])
    space_info = _space(root, home if home.is_dir() else _mac_space_path(), needed)
    report = _base(key, "to-mac", source_account, dest_account)
    report.update(space_info)
    report["new"] = new
    report["changed"] = changed
    report["trash"] = trash
    report["kept"] = kept
    report["skipped"] = skipped
    report["rewrites"] = rewrites
    report["new_count"] = len(new)
    report["changed_count"] = len(changed)
    report["trash_count"] = len(trash)
    report["kept_count"] = len(kept)
    report["skipped_count"] = len(skipped)
    report["rewrite_count"] = len(rewrites)
    report["same_count"] = same
    report["failed"] = []
    report["failed_count"] = 0
    report["library_present"] = _library_present()
    report["fingerprint"] = _fingerprint(report)
    return report


def _local_rewrites(space: str, source_account: str, dest_account: str) -> list[dict[str, object]]:
    """List ``/Users/<source>`` pointers on this Mac that would change.

    Args:
        space: Space to read.
        source_account: Account recorded on the shuttle.
        dest_account: This computer's account name.

    Returns:
        One row per pointer. Asset ids are this library's ids.
    """
    rows: list[dict[str, object]] = []
    for asset in _assets(space):
        asset_id = asset.get("id")
        if not isinstance(asset_id, int):
            continue
        for field in ("portable_id", "video_portable_id"):
            old = asset.get(field)
            if not isinstance(old, str):
                continue
            new = rewrite_users_path(old, source_account, dest_account)
            if new is None:
                continue
            rows.append({
                "asset_id": asset_id,
                "field": field,
                "from": old,
                "to": new,
                "file": Path(old).name,
            })
    return rows


def _commit_drive(root: Path, report: dict[str, object], *, verify: bool) -> None:
    """Copy files, then the library, then the shuttle record.

    A failed file leaves the previous library file and the previous
    record in place and does not trash anything.

    Args:
        root: Drive root.
        report: Plan from :func:`_plan_to_drive`. Updated in place.
        verify: True reads each published file back.
    """
    import cloud_files

    shuttle = root / SHUTTLE_DIR
    failed: list[dict[str, str]] = []
    cloud_skipped: list[dict[str, str]] = []
    published: list[dict[str, object]] = []
    for item in [*_rows(report, "new"), *_rows(report, "changed")]:
        if item.get("kind") == "library":
            continue
        try:
            _publish(Path(str(item["source"])), Path(str(item["dest"])), verify=verify)
        except cloud_files.PlaceholderSkip:
            cloud_skipped.append({
                "rel": str(item["rel"]),
                "file": Path(str(item["rel"])).name,
                "reason": "cloud",
            })
            continue
        except (LibraryError, OSError):
            failed.append({
                "rel": str(item["rel"]),
                "file": Path(str(item["rel"])).name,
                "reason": "mismatch",
            })
            continue
        published.append(item)
    report["cloud_skipped"] = cloud_skipped
    report["cloud_skipped_count"] = len(cloud_skipped)
    if failed:
        report["failed"] = failed
        report["failed_count"] = len(failed)
        report["written"] = False
        return
    library_dest = shuttle / LIBRARY_REL
    try:
        digest, size = _publish_library(Path(library.MASTER), library_dest, verify=verify)
    except (LibraryError, OSError) as exc:
        raise LibraryError(LIBRARY_COPY, 500) from exc
    trash_failed = _perform_trash(_rows(report, "trash"))
    source_hash = ""
    for item in [*_rows(report, "new"), *_rows(report, "changed"), *_rows(report, "same_items")]:
        if item.get("kind") == "library":
            source_hash = str(item.get("sha256") or "")
    files = _manifest_files(
        shuttle,
        [*published, *_rows(report, "same_items")],
        digest,
        size,
        source_hash,
    )
    for item in trash_failed:
        rel = str(item["rel"])
        files[rel] = {
            "rel": rel,
            "portable_id": item.get("portable_id") or "",
            "sha256": item.get("sha256") or "",
            "size": item.get("size") or 0,
            "kind": "music",
        }
    _write_manifest(
        shuttle / MANIFEST_NAME,
        source_install=machine_id(),
        source_account=str(report["source_account"]),
        files=files,
    )
    report["failed"] = [
        {"rel": str(item["rel"]), "file": Path(str(item["rel"])).name, "reason": "unreadable"}
        for item in trash_failed
    ]
    report["failed_count"] = len(trash_failed)
    report["written"] = True


def _commit_mac(report: dict[str, object], *, verify: bool) -> None:
    """Copy onto this Mac, then rewrite ``/Users/<name>`` pointers.

    A destination file this app did not copy is moved to the Trash before
    it is replaced, so Undo can put those bytes back. A snapshot is taken
    even when the account names match and no pointer changes.

    Args:
        report: Plan from :func:`_plan_to_mac`. Updated in place.
        verify: True reads each published file back.
    """
    import cloud_files

    created: list[Path] = []
    published: list[Path] = []
    parked: list[dict[str, str]] = []
    cloud_skipped: list[dict[str, str]] = []
    try:
        rewrites = _rows(report, "rewrites")
        snapshot_id = ""
        warning = ""
        if report.get("library_present") is True and not rewrites:
            snapshot_id = _hold_snapshot()
        for item in [*_rows(report, "new"), *_rows(report, "changed")]:
            source = Path(str(item["source"]))
            dest = Path(str(item["dest"]))
            if cloud_files.is_placeholder(source):
                cloud_skipped.append({
                    "rel": str(item.get("rel") or source.name),
                    "file": source.name,
                    "reason": "cloud",
                })
                continue
            existed = dest.is_file() and not dest.is_symlink()
            parked_one: dict[str, str] | None = None
            if existed and not _copied_by_us(dest):
                parked_one = _park(dest)
                parked.append(parked_one)
                existed = False
            try:
                _publish(source, dest, verify=verify)
            except cloud_files.PlaceholderSkip:
                if parked_one is not None:
                    _restore_parked([parked_one])
                    parked.remove(parked_one)
                cloud_skipped.append({
                    "rel": str(item.get("rel") or source.name),
                    "file": source.name,
                    "reason": "cloud",
                })
                continue
            published.append(dest)
            if not existed:
                created.append(dest)
        if rewrites and report.get("library_present") is True:
            outcome = _rewrite_pointers(rewrites)
            snapshot_id = str(outcome.get("snapshot_id") or "")
            warning = str(outcome.get("warning") or "")
        if snapshot_id:
            _remember_undo(snapshot_id, created, parked)
        for path in published:
            _remember_copied(path)
        trash_failed = _perform_trash(_rows(report, "trash"))
        for path in _rows(report, "trash"):
            if path not in trash_failed:
                _forget_copied(Path(str(path["path"])))
        report["snapshot_id"] = snapshot_id
        report["warning"] = warning
        report["warning_code"] = LOCATION_CODE if warning else ""
        report["failed"] = [
            {"rel": str(item["rel"]), "file": Path(str(item["rel"])).name, "reason": "unreadable"}
            for item in trash_failed
        ]
        report["failed_count"] = len(trash_failed)
        report["cloud_skipped"] = cloud_skipped
        report["cloud_skipped_count"] = len(cloud_skipped)
        report["written"] = True
    except (LibraryError, OSError):
        _restore_parked(parked)
        _cleanup_created(created)
        raise


def _hold_snapshot() -> str:
    """Save a preimage when this copy does not rewrite a pointer.

    Returns:
        The ``safe_write`` snapshot id. Undo uses that same id.

    Raises:
        LibraryError: When Serato or the version gate refuses the snapshot.
            No file has been replaced yet.
    """
    import safe_write

    def apply(_conn: sqlite3.Connection, session: safe_write.Session) -> dict[str, object]:
        return {"snapshot_id": session.snapshot_id, "written": True}

    result = safe_write.run("laptop_sync", "backup laptop", apply)
    return str(result.get("snapshot_id") or "")


def _rewrite_pointers(rewrites: Sequence[Mapping[str, object]]) -> dict[str, object]:
    """Rewrite path pointers through ``safe_write``.

    Args:
        rewrites: ``asset_id``, ``field``, ``from``, and ``to``.

    Returns:
        ``snapshot_id`` and a fixed warning when the location database
        was not updated.

    Raises:
        LibraryError: When Serato or the version gate refuses the write.
            The library is unchanged.
    """
    import safe_write

    grouped: dict[int, dict[str, str]] = {}
    before: dict[int, dict[str, object]] = {}
    for item in rewrites:
        asset_id = item.get("asset_id")
        field = item.get("field")
        if not isinstance(asset_id, int) or field not in {"portable_id", "video_portable_id"}:
            continue
        grouped.setdefault(asset_id, {})[str(field)] = str(item["to"])

    def apply(conn: sqlite3.Connection, session: safe_write.Session) -> dict[str, object]:
        revision = library._next_revision(conn)  # pyright: ignore[reportPrivateUsage]
        expected: dict[int, dict[str, str]] = {}
        for asset_id, fields in grouped.items():
            row = conn.execute(
                "SELECT name, artist, color, file_name, portable_id, video_portable_id FROM asset WHERE id = ?",
                (asset_id,),
            ).fetchone()
            if row is None:
                raise LibraryError(FINGERPRINT, 400)
            prior = {
                "name": row["name"],
                "artist": row["artist"],
                "color": row["color"],
                "file_name": row["file_name"],
            }
            for field, new in fields.items():
                old = row[field]
                if not isinstance(old, str) or not isinstance(new, str):
                    raise LibraryError(FINGERPRINT, 400)
                if rewrite_users_path(old, _account_from(old), _account_from(new)) != new:
                    raise LibraryError(FINGERPRINT, 400)
            before[asset_id] = prior
            values: dict[str, object] = dict(fields)
            values["revision"] = revision
            library._assign(conn, "asset", values, "id = ?", asset_id)  # pyright: ignore[reportPrivateUsage]
            expected[asset_id] = fields

        def check(copied: sqlite3.Connection) -> None:
            for asset_id, fields in expected.items():
                row = copied.execute(
                    "SELECT name, artist, color, file_name, portable_id, video_portable_id FROM asset WHERE id = ?",
                    (asset_id,),
                ).fetchone()
                if row is None:
                    raise safe_write.VerifyMismatch("The track is missing.")
                prior = before[asset_id]
                if row["name"] != prior["name"] or row["artist"] != prior["artist"]:
                    raise safe_write.VerifyMismatch("The track name changed.")
                if row["color"] != prior["color"] or row["file_name"] != prior["file_name"]:
                    raise safe_write.VerifyMismatch("The track file name changed.")
                for field, new in fields.items():
                    if row[field] != new:
                        raise safe_write.VerifyMismatch("The path did not stick.")

        session.check(check)
        return {"snapshot_id": session.snapshot_id, "written": True}

    result = safe_write.run("laptop_sync", "backup laptop", apply)
    warning = _mirror(grouped)
    result["warning"] = warning
    return result


def _mirror(grouped: Mapping[int, Mapping[str, str]]) -> str:
    """Copy rewritten pointers into a connected location database.

    Args:
        grouped: Asset id to the columns that were saved.

    Returns:
        A fixed warning when a location database was not updated, or ``""``.
    """
    if not grouped:
        return ""
    warned = False
    try:
        read = library.read_conn()
    except (LibraryError, OSError, sqlite3.Error):
        return LOCATION_WARNING
    try:
        for asset_id, fields in grouped.items():
            note = library._mirror_asset(read, asset_id, dict(fields))  # pyright: ignore[reportPrivateUsage]
            if note:
                warned = True
    except (LibraryError, OSError, sqlite3.Error):
        warned = True
    finally:
        read.close()
    return LOCATION_WARNING if warned else ""


def _account_from(path: object) -> str:
    """Return the account in a ``/Users/<name>/`` path, or ``""``."""
    if not isinstance(path, str) or not path.startswith("/Users/"):
        return ""
    rest = path[len("/Users/"):]
    name = rest.split("/", 1)[0]
    return account_name(name) or ""


def _drive_items(
    assets: Sequence[Mapping[str, object]],
    source_account: str,
    shuttle: Path,
    referenced: set[str],
) -> tuple[list[dict[str, object]], list[dict[str, str]]]:
    """Pair library files with shuttle destinations.

    Args:
        assets: Library rows.
        source_account: Account used to build the relative path.
        shuttle: Shuttle folder. It is not created.
        referenced: Stored pointers. Unused here; kept so the caller can
            pass the same set into the trash step.

    Returns:
        Items to consider, and skipped rows. A shortcut, a missing file,
        an unsafe name, a collision, or a file already inside the shuttle
        is skipped.
    """
    del referenced
    items: list[dict[str, object]] = []
    skipped: list[dict[str, str]] = []
    seen: dict[str, str] = {}
    for asset in assets:
        for field in ("portable_id", "video_portable_id"):
            portable = asset.get(field)
            if not isinstance(portable, str) or not portable.strip():
                continue
            rel = _shuttle_rel(portable, source_account)
            if rel is None:
                skipped.append({"file": Path(portable).name, "reason": "unsafe_name"})
                continue
            identity = path_forms.form_key(rel, fold_case=False)
            if not identity:
                skipped.append({"file": Path(portable).name, "reason": "unsafe_name"})
                continue
            if identity in seen:
                if seen[identity] != portable:
                    skipped.append({"file": Path(portable).name, "reason": "collision"})
                continue
            source = resolve_source(portable)
            if source is None:
                skipped.append({"file": Path(portable).name, "reason": "missing"})
                continue
            if source.is_symlink():
                skipped.append({"file": source.name, "reason": "shortcut"})
                continue
            try:
                if _contained(shuttle, source):
                    skipped.append({"file": source.name, "reason": "outside"})
                    continue
            except OSError:
                skipped.append({"file": source.name, "reason": "unreadable"})
                continue
            dest = shuttle / rel
            if not _contained(shuttle, dest):
                skipped.append({"file": source.name, "reason": "unsafe_name"})
                continue
            size = _size(source)
            digest = _hash_file(source)
            if size is None or digest is None:
                skipped.append({"file": source.name, "reason": "unreadable"})
                continue
            seen[identity] = portable
            items.append({
                "rel": rel,
                "portable_id": portable,
                "source": str(source),
                "dest": str(dest),
                "sha256": digest,
                "size": size,
                "kind": "music",
                "asset_id": asset.get("id"),
                "field": field,
            })
    return items, skipped


def _library_item(database: Path, shuttle: Path) -> dict[str, object]:
    """Describe the library file copy. The live file is only read.

    Args:
        database: Live ``master.sqlite``.
        shuttle: Shuttle folder.

    Returns:
        One plan row of kind ``library``.
    """
    size = _size(database) or 0
    digest = _hash_file(database) or ""
    dest = shuttle / LIBRARY_REL
    return {
        "rel": LIBRARY_REL,
        "portable_id": "",
        "source": str(database),
        "dest": str(dest),
        "sha256": digest,
        "size": size,
        "kind": "library",
    }


def _classify_drive(item: Mapping[str, object], previous: Mapping[str, Mapping[str, object]]) -> str:
    """Return ``new``, ``changed``, or ``same`` for one shuttle file."""
    rel = str(item["rel"])
    dest = Path(str(item["dest"]))
    prev = previous.get(rel)
    if item.get("kind") == "library" and isinstance(prev, Mapping):
        dest_hash = _hash_file(dest) if dest.is_file() and not dest.is_symlink() else None
        if dest_hash == prev.get("sha256") and item.get("sha256") == prev.get("source_sha256"):
            return "same"
        return "changed" if dest.is_file() else "new"
    dest_hash = _hash_file(dest) if dest.is_file() and not dest.is_symlink() else None
    if dest_hash is not None and dest_hash == item["sha256"] and _size(dest) == item["size"]:
        return "same"
    if rel in previous or dest.is_file():
        return "changed"
    return "new"


def _drive_trash(
    previous: Mapping[str, Mapping[str, object]],
    keeping: Sequence[Mapping[str, object]],
    shuttle: Path,
    referenced: set[str],
) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    """List shuttle files this app copied that the new plan does not keep.

    Args:
        previous: Manifest files.
        keeping: Files the new plan still wants.
        shuttle: Shuttle folder.
        referenced: Pointers that must not be trashed.

    Returns:
        Trash rows and rows kept because a library pointer still names them.
    """
    keep = {str(item["rel"]) for item in keeping}
    trash: list[dict[str, object]] = []
    kept: list[dict[str, object]] = []
    for rel, row in previous.items():
        if rel in keep or rel == LIBRARY_REL or row.get("kind") == "library":
            continue
        if not rel.startswith(MUSIC_PREFIX):
            continue
        dest = shuttle / rel
        if not _contained(shuttle, dest):
            continue
        record = {
            "rel": rel,
            "path": str(dest),
            "portable_id": row.get("portable_id") or "",
            "sha256": row.get("sha256") or "",
            "size": row.get("size") or 0,
        }
        portable = str(row.get("portable_id") or "")
        if portable and portable in referenced:
            continue
        names = {str(dest), dest.as_posix()}
        try:
            names.add(str(dest.resolve(strict=False)))
        except OSError:
            pass
        if names & referenced:
            kept.append(record)
            continue
        if not dest.is_file() or dest.is_symlink():
            continue
        trash.append(record)
    return trash, kept


def _mac_items(
    manifest: Mapping[str, object],
    shuttle: Path,
    source_account: str,
    home: Path,
) -> tuple[list[dict[str, object]], list[dict[str, object]], int, list[dict[str, str]], set[str]]:
    """Pair shuttle music with files under ``home``.

    Returns:
        New rows, changed rows, the same-file count, skipped rows, and
        destination paths the new plan still needs.
    """
    new: list[dict[str, object]] = []
    changed: list[dict[str, object]] = []
    skipped: list[dict[str, str]] = []
    keeping: set[str] = set()
    same = 0
    files = manifest["files"]
    assert isinstance(files, dict)
    for rel, row in files.items():
        if not isinstance(row, dict) or row.get("kind") == "library" or rel == LIBRARY_REL:
            continue
        portable = row.get("portable_id")
        if not isinstance(portable, str) or not portable:
            skipped.append({"file": Path(rel).name, "reason": "unsafe_name"})
            continue
        target = receive_target(portable, source_account, home)
        if target is None:
            skipped.append({"file": Path(portable).name, "reason": "outside"})
            continue
        _stored, dest = target
        source = shuttle / rel
        if not _contained(shuttle, source) or source.is_symlink() or not source.is_file():
            skipped.append({"file": Path(rel).name, "reason": "missing"})
            continue
        size = _size(source)
        digest = _hash_file(source)
        if size is None or digest is None or digest != row.get("sha256"):
            skipped.append({"file": source.name, "reason": "mismatch"})
            continue
        item = {
            "rel": rel,
            "portable_id": portable,
            "source": str(source),
            "dest": str(dest),
            "sha256": digest,
            "size": size,
            "kind": "music",
        }
        if dest.is_symlink():
            skipped.append({"file": dest.name, "reason": "shortcut"})
            continue
        keeping.add(str(dest))
        keeping.add(dest.as_posix())
        dest_hash = _hash_file(dest) if dest.is_file() else None
        if dest_hash == digest and _size(dest) == size:
            same += 1
            continue
        if dest.is_file():
            changed.append(item)
        else:
            new.append(item)
    return new, changed, same, skipped, keeping


def _mac_trash(
    home: Path,
    keeping: set[str],
    referenced: set[str],
) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    """List files this Mac previously received that the new plan drops.

    Args:
        home: Home directory. Trash paths must stay inside it.
        keeping: Destination paths the new plan still copies.
        referenced: Pointers that must not be trashed.

    Returns:
        Trash rows and referenced rows that stay.
    """
    trash: list[dict[str, object]] = []
    kept: list[dict[str, object]] = []
    allowed = set(_copied_paths())
    for raw in sorted(allowed):
        path = Path(raw)
        if str(path) in keeping or path.as_posix() in keeping:
            continue
        record = {"rel": path.name, "path": str(path)}
        if not _trash_allowed(path, allowed, referenced, home):
            if path.is_file() and not path.is_symlink():
                kept.append(record)
            continue
        trash.append(record)
    return trash, kept


def _trash_allowed(path: Path, allowed: set[str], referenced: set[str], root: Path) -> bool:
    """Return whether one file may be trashed.

    The path must be one this app copied, must sit inside ``root``, must
    be a regular file, and must not be named by a library pointer.
    """
    try:
        resolved = path.resolve(strict=False)
    except OSError:
        return False
    if str(path) not in allowed and str(resolved) not in allowed and path.as_posix() not in allowed:
        return False
    if not _contained(root, path):
        return False
    if path.is_symlink() or not path.is_file():
        return False
    names = {str(path), path.as_posix(), str(resolved)}
    if names & referenced:
        return False
    return True


def _perform_trash(rows: Sequence[Mapping[str, object]]) -> list[Mapping[str, object]]:
    """Move trash rows aside. A failure is returned and does not raise.

    Args:
        rows: Rows with ``path``.

    Returns:
        Rows that could not be moved.
    """
    failed: list[Mapping[str, object]] = []
    for row in rows:
        path = Path(str(row.get("path") or ""))
        if not path.is_file() or path.is_symlink():
            continue
        try:
            _trash(path)
        except (LibraryError, OSError):
            failed.append(row)
    return failed


def _trash(path: Path) -> None:
    """Move one file into the crateCraft trash."""
    import files

    files.trash_file(path)


def _cleanup_created(created: Sequence[Path]) -> None:
    """Trash files this attempt created when the library write did not stick."""
    referenced = _referenced_paths(library.LIBRARY_SPACE) if _library_present() else set()
    home = home_dir()
    allowed = {str(path) for path in created}
    for path in created:
        if _trash_allowed(path, allowed, referenced, home):
            try:
                _trash(path)
            except (LibraryError, OSError):
                continue


def _publish(src: Path, dest: Path, *, verify: bool) -> None:
    """Copy ``src`` onto ``dest`` only after the partial hash matches.

    Args:
        src: File to read.
        dest: File to replace. A shortcut is refused.
        verify: True reads ``dest`` back. A mismatch puts the previous
            bytes back when they were saved.

    Raises:
        LibraryError: When the hash does not match. The previous ``dest``
            is left in place, or put back when verify already replaced it.
        cloud_files.PlaceholderSkip: When ``src`` is still only in the
            cloud. Nothing is created.
    """
    import cloud_files

    if cloud_files.is_placeholder(src):
        raise cloud_files.PlaceholderSkip(str(src))
    if src.is_symlink() or not src.is_file():
        raise LibraryError(LIBRARY_COPY, 500)
    if dest.is_symlink() or (dest.exists() and not dest.is_file()):
        raise LibraryError(LIBRARY_COPY, 500)
    if not _contained(dest.parent, dest):
        raise LibraryError(LIBRARY_COPY, 500)
    dest.parent.mkdir(parents=True, exist_ok=True)
    partial = dest.with_name(dest.name + ".partial")
    previous = dest.with_name(dest.name + ".previous")
    if partial.is_symlink():
        raise LibraryError(LIBRARY_COPY, 500)
    partial.unlink(missing_ok=True)
    try:
        expected = _copy_to(src, partial)
        if _hash_file(partial) != expected:
            raise LibraryError(LIBRARY_COPY, 500)
        if verify and dest.is_file():
            previous.unlink(missing_ok=True)
            shutil.copy2(dest, previous)
        os.replace(partial, dest)
        _fsync_dir(dest.parent)
        if verify and _hash_file(dest) != expected:
            if previous.is_file() and not previous.is_symlink():
                os.replace(previous, dest)
            else:
                dest.unlink(missing_ok=True)
            raise LibraryError(LIBRARY_COPY, 500)
    except Exception:
        partial.unlink(missing_ok=True)
        raise
    finally:
        if previous.exists():
            previous.unlink(missing_ok=True)


def _publish_library(src: Path, dest: Path, *, verify: bool) -> tuple[str, int]:
    """Write a readable SQLite copy without opening the live library.

    The previous ``dest`` stays until ``os.replace``. A failed integrity
    check deletes the partial and leaves ``dest`` alone.

    Args:
        src: Live library file. It is copied by :func:`library.read_conn`.
        dest: Shuttle library file.
        verify: True reads the published file back.

    Returns:
        The SHA-256 and size of the published file.

    Raises:
        LibraryError: When the copy cannot be checked. ``dest`` is the
            previous file when one existed.
    """
    if dest.is_symlink():
        raise LibraryError(LIBRARY_COPY, 500)
    dest.parent.mkdir(parents=True, exist_ok=True)
    partial = dest.with_name(dest.name + ".partial")
    partial.unlink(missing_ok=True)
    read = library.read_conn(src)
    try:
        out = sqlite3.connect(partial)
        try:
            read.backup(out)
            row = out.execute("PRAGMA integrity_check").fetchone()
            if row is None or row[0] != "ok":
                raise LibraryError(LIBRARY_COPY, 500)
            out.commit()
        finally:
            out.close()
        digest = _hash_file(partial)
        if digest is None:
            raise LibraryError(LIBRARY_COPY, 500)
        _publish_checked(partial, dest, digest, verify=verify)
    except Exception:
        partial.unlink(missing_ok=True)
        raise
    finally:
        read.close()
    size = _size(dest)
    if size is None or _hash_file(dest) != digest:
        raise LibraryError(LIBRARY_COPY, 500)
    return digest, size


def _publish_checked(partial: Path, dest: Path, digest: str, *, verify: bool) -> None:
    """Replace ``dest`` with a partial whose hash is already known."""
    previous = dest.with_name(dest.name + ".previous")
    try:
        if verify and dest.is_file() and not dest.is_symlink():
            previous.unlink(missing_ok=True)
            shutil.copy2(dest, previous)
        os.replace(partial, dest)
        _fsync_dir(dest.parent)
        if verify and _hash_file(dest) != digest:
            if previous.is_file() and not previous.is_symlink():
                os.replace(previous, dest)
            raise LibraryError(LIBRARY_COPY, 500)
    finally:
        if previous.exists():
            previous.unlink(missing_ok=True)


def _manifest_files(
    shuttle: Path,
    published: Sequence[Mapping[str, object]],
    library_hash: str,
    library_size: int,
    source_hash: str,
) -> dict[str, dict[str, object]]:
    """Build the manifest file map from what is on the shuttle now."""
    files: dict[str, dict[str, object]] = {}
    for item in published:
        rel = str(item["rel"])
        files[rel] = {
            "rel": rel,
            "portable_id": item.get("portable_id") or "",
            "sha256": item.get("sha256") or "",
            "size": item.get("size") or 0,
            "kind": "music",
            "asset_id": item.get("asset_id") if isinstance(item.get("asset_id"), int) else None,
            "field": item.get("field") if item.get("field") in {"portable_id", "video_portable_id"} else "portable_id",
        }
    existing = _load_manifest(shuttle / MANIFEST_NAME)
    if existing is not None:
        for rel, row in existing["files"].items():
            if rel in files or rel == LIBRARY_REL or not isinstance(row, dict):
                continue
            dest = shuttle / rel
            if dest.is_file() and not dest.is_symlink() and _contained(shuttle, dest):
                files[rel] = dict(row)
    files[LIBRARY_REL] = {
        "rel": LIBRARY_REL,
        "portable_id": "",
        "sha256": library_hash,
        "source_sha256": source_hash,
        "size": library_size,
        "kind": "library",
    }
    return files


def _write_manifest(
    path: Path,
    *,
    source_install: str,
    source_account: str,
    files: Mapping[str, Mapping[str, object]],
) -> None:
    """Atomically write the shuttle record. ``auto_mirror`` is always false."""
    payload = {
        "product": "crateCraft",
        "kind": "laptop-sync",
        "version": PROTOCOL,
        "auto_mirror": False,
        "source_install": source_install,
        "source_account": source_account,
        "files": files,
    }
    _atomic_json(path, payload)


def _load_manifest(path: Path) -> dict[str, object] | None:
    """Read a one-way shuttle record, or None when the file is absent.

    Args:
        path: ``manifest.json`` inside the shuttle folder.

    Returns:
        ``source_install``, ``source_account``, and ``files``.

    Raises:
        LibraryError: When the file exists and is not a one-way crateCraft
            shuttle record.
    """
    if not path.exists():
        return None
    if path.is_symlink() or not path.is_file():
        raise LibraryError(BAD_SHUTTLE, 400)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeError) as exc:
        raise LibraryError(BAD_SHUTTLE, 400) from exc
    if not isinstance(payload, dict):
        raise LibraryError(BAD_SHUTTLE, 400)
    if payload.get("auto_mirror") is not False:
        raise LibraryError(NOT_ONE_WAY, 400)
    if payload.get("product") != "crateCraft" or payload.get("kind") != "laptop-sync":
        raise LibraryError(BAD_SHUTTLE, 400)
    if payload.get("version") != PROTOCOL:
        raise LibraryError(BAD_SHUTTLE, 400)
    install = payload.get("source_install")
    account = account_name(payload.get("source_account"))
    files = payload.get("files")
    if not isinstance(install, str) or len(install) != 32 or any(ch not in "0123456789abcdef" for ch in install):
        raise LibraryError(BAD_SHUTTLE, 400)
    if account is None or not isinstance(files, dict):
        raise LibraryError(BAD_SHUTTLE, 400)
    clean: dict[str, dict[str, object]] = {}
    for rel, row in files.items():
        if not isinstance(rel, str) or not isinstance(row, dict):
            raise LibraryError(BAD_SHUTTLE, 400)
        if _safe_suffix(rel) is None or rel != path_forms.form_key(rel, fold_case=False):
            raise LibraryError(BAD_SHUTTLE, 400)
        clean[rel] = row
    return {"source_install": install, "source_account": account, "files": clean}


def machine_id() -> str:
    """Return this computer's shuttle id, creating it beside settings.

    Returns:
        32 hex characters. This is not the telemetry install id.
    """
    state = _load_local()
    current = state.get("machine_id")
    if isinstance(current, str) and len(current) == 32 and all(ch in "0123456789abcdef" for ch in current):
        return current
    current = uuid.uuid4().hex
    state["machine_id"] = current
    _save_local(state)
    return current


def _copied_paths() -> list[str]:
    copied = _load_local().get("copied")
    if not isinstance(copied, list):
        return []
    return [item for item in copied if isinstance(item, str)]


def _remember_copied(path: Path) -> None:
    state = _load_local()
    copied = [item for item in state.get("copied", []) if isinstance(item, str)]
    text = str(path)
    if text not in copied:
        copied.append(text)
    state["copied"] = copied
    _save_local(state)


def _forget_copied(path: Path) -> None:
    state = _load_local()
    text = str(path)
    state["copied"] = [item for item in state.get("copied", []) if isinstance(item, str) and item != text]
    _save_local(state)


def _copied_by_us(path: Path) -> bool:
    """Return whether this app already copied ``path`` onto this Mac."""
    allowed = set(_copied_paths())
    names = {str(path), path.as_posix()}
    try:
        names.add(str(path.resolve(strict=False)))
    except OSError:
        return False
    return bool(names & allowed)


def _park(dest: Path) -> dict[str, str]:
    """Move a file this app did not copy into the Trash before it is replaced.

    Args:
        dest: Existing regular file.

    Returns:
        ``path`` and ``trash``. Undo moves ``trash`` back to ``path``.

    Raises:
        LibraryError: When the file cannot be moved. It is still at ``dest``.
    """
    import files

    record = files.trash_file(dest)
    trash = record.get("dst")
    if not isinstance(trash, str) or not trash:
        raise LibraryError(LIBRARY_COPY, 500)
    return {"path": str(dest), "trash": trash}


def _restore_parked(rows: Sequence[Mapping[str, object]]) -> set[str]:
    """Put parked files back. Our replacement at that path goes to the Trash.

    Args:
        rows: ``path`` and ``trash`` from :func:`_park`.

    Returns:
        Paths whose original bytes were put back.
    """
    restored: set[str] = set()
    for row in rows:
        raw = row.get("path")
        trash = row.get("trash")
        if not isinstance(raw, str) or not isinstance(trash, str):
            continue
        src = Path(raw)
        saved = Path(trash)
        if saved.is_symlink() or not saved.is_file():
            continue
        if src.is_file() and not src.is_symlink():
            try:
                _trash(src)
            except LibraryError:
                continue
        src.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(saved, src)
        restored.add(str(src))
        _forget_copied(src)
    return restored


def _remember_undo(
    snapshot_id: str,
    created: Sequence[Path],
    parked: Sequence[Mapping[str, str]],
) -> None:
    state = _load_local()
    state["undo"] = {
        "snapshot_id": snapshot_id,
        "created": [str(path) for path in created],
        "parked": [dict(item) for item in parked],
    }
    _save_local(state)


def _take_created(snapshot_id: str) -> list[str]:
    undo_row = _load_local().get("undo")
    if not isinstance(undo_row, dict) or undo_row.get("snapshot_id") != snapshot_id:
        return []
    created = undo_row.get("created")
    if not isinstance(created, list):
        return []
    return [item for item in created if isinstance(item, str)]


def _take_parked(snapshot_id: str) -> list[dict[str, str]]:
    undo_row = _load_local().get("undo")
    if not isinstance(undo_row, dict) or undo_row.get("snapshot_id") != snapshot_id:
        return []
    parked = undo_row.get("parked")
    if not isinstance(parked, list):
        return []
    rows: list[dict[str, str]] = []
    for item in parked:
        if not isinstance(item, dict):
            continue
        path = item.get("path")
        trash = item.get("trash")
        if isinstance(path, str) and isinstance(trash, str):
            rows.append({"path": path, "trash": trash})
    return rows


def _load_local() -> dict[str, object]:
    path = app_config.config_dir() / LOCAL_NAME
    if not path.is_file() or path.is_symlink():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _save_local(state: Mapping[str, object]) -> None:
    _atomic_json(app_config.config_dir() / LOCAL_NAME, state)


def _atomic_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".partial")
    text = json.dumps(payload, indent=2, sort_keys=True) + "\n"
    try:
        with temporary.open("w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def _assets(space: str) -> list[dict[str, object]]:
    """Read path pointers from a copied database. The live file stays closed."""
    conn = library.read_conn()
    try:
        found = conn.execute("SELECT id FROM space WHERE name = ?", (space,)).fetchone()
        if found is None:
            raise LibraryError("That space is not available here.")
        rows = conn.execute(
            """
            SELECT a.id, a.portable_id, a.video_portable_id, a.file_name, a.name
            FROM asset a
            JOIN space_asset sa ON sa.asset_id = a.id
            JOIN space s ON s.id = sa.space_id
            WHERE s.name = ?
            ORDER BY a.id
            """,
            (space,),
        ).fetchall()
    finally:
        conn.close()
    return [dict(row) for row in rows]


def _pointer_set(assets: Sequence[Mapping[str, object]]) -> set[str]:
    found: set[str] = set()
    for asset in assets:
        for field in ("portable_id", "video_portable_id"):
            value = asset.get(field)
            if isinstance(value, str) and value:
                found.add(value)
                found.add(value.replace("\\", "/"))
                resolved = library.resolved_path(value)
                if resolved:
                    found.add(resolved)
                    found.add(resolved.replace("\\", "/"))
    return found


def _referenced_paths(space: str) -> set[str]:
    if not _library_present():
        return set()
    try:
        return _pointer_set(_assets(space))
    except LibraryError:
        return set()


def _library_present() -> bool:
    path = Path(library.MASTER)
    return path.is_file() and not path.is_symlink()


def resolve_source(portable: str) -> Path | None:
    """Return the regular file a stored path names, or None.

    Args:
        portable: ``asset.portable_id`` or a video path.

    Returns:
        The file, or None when it is missing. A shortcut is returned so
        the caller can skip it without following it.
    """
    found = library.resolved_path(portable)
    if not found:
        return None
    path = Path(found)
    try:
        if path.is_symlink():
            return path
        if path.is_file():
            return path
    except OSError:
        return None
    return None


def _shuttle_rel(portable: str, source_account: str) -> str | None:
    """Return a shuttle-relative music path, or None when it is unsafe."""
    text = portable.replace("\\", "/")
    account = account_name(source_account)
    prefix = f"/Users/{account}/" if account else ""
    if prefix and text.startswith(prefix):
        suffix = text[len(prefix):]
    elif _absolute(text):
        parts = [part for part in text.split("/") if part]
        if parts and len(parts[0]) == 2 and parts[0][1] == ":":
            parts = parts[1:]
        suffix = "/".join(parts)
    else:
        suffix = text
    safe = _safe_suffix(suffix)
    if safe is None:
        return None
    rel = MUSIC_PREFIX + safe
    identity = path_forms.form_key(rel, fold_case=False)
    if not identity or identity != rel:
        return None
    return rel


def _safe_suffix(suffix: str) -> str | None:
    """Return ``suffix`` when every segment can be joined under a root."""
    if not suffix or "\\" in suffix or "\x00" in suffix:
        return None
    parts = suffix.split("/")
    if any(not part or part in {".", ".."} for part in parts):
        return None
    for part in parts:
        if part.casefold() == "_serato_" or part.endswith(".") or part.endswith(" "):
            return None
        stem = part.split(".", 1)[0].casefold()
        if stem in _DEVICE:
            return None
    return suffix


def _absolute(text: str) -> bool:
    if text.startswith("/"):
        return True
    return len(text) >= 3 and text[1] == ":" and text[2] in {"/", "\\"}


def _space(drive: Path, mac: Path, needed: int) -> dict[str, object]:
    """Stat both filesystems. A missing stat refuses the numbers.

    Args:
        drive: Drive root.
        mac: A directory on this Mac.
        needed: Bytes the copy will write to the destination.

    Returns:
        Free-space fields. ``drive_ok`` and ``mac_ok`` compare free space
        with ``needed``.

    Raises:
        LibraryError: When either filesystem cannot be read.
    """
    drive_free = _free(drive)
    mac_free = _free(mac)
    if drive_free is None or mac_free is None:
        raise LibraryError(SPACE_UNREADABLE, 400)
    return {
        "drive_free_bytes": drive_free,
        "mac_free_bytes": mac_free,
        "needed_bytes": needed,
        "drive_ok": drive_free >= needed,
        "mac_ok": mac_free >= needed,
    }


def _recheck_space(report: Mapping[str, object], direction: str) -> None:
    """Read free space again immediately before the first copy."""
    drive = Path(str(report["drive"]))
    mac = home_dir() if direction == "to-mac" and home_dir().is_dir() else _mac_space_path()
    info = _space(drive, mac, int(report["needed_bytes"]))
    if direction == "to-drive" and info["drive_ok"] is not True:
        raise LibraryError(NO_SPACE_DRIVE, 400)
    if direction == "to-mac" and info["mac_ok"] is not True:
        raise LibraryError(NO_SPACE_MAC, 400)


def _mac_space_path() -> Path:
    home = home_dir()
    if home.is_dir():
        return home
    parent = Path(library.MASTER).parent
    if parent.is_dir():
        return parent
    return Path.cwd()


def _free(path: Path) -> int | None:
    try:
        target = path if path.exists() else path.parent
        return int(shutil.disk_usage(target).free)
    except OSError:
        return None


def _require_quit() -> None:
    import snapshots

    if snapshots.serato_dj_running():
        raise LibraryError(SERATO, 409)


def _base(drive: str, direction: str, source_account: str, dest_account: str) -> dict[str, object]:
    import snapshots

    return {
        "direction": direction,
        "drive": drive,
        "role": "backup",
        "preview": True,
        "written": False,
        "auto_mirror": False,
        "one_way": True,
        "source_account": source_account,
        "dest_account": dest_account,
        "serato_running": snapshots.serato_dj_running(),
        "snapshot_id": "",
        "warning": "",
    }


def _fingerprint(report: Mapping[str, object]) -> str:
    body = {
        "direction": report["direction"],
        "drive": report["drive"],
        "new": [str(item["rel"]) for item in _rows(report, "new")],
        "changed": [str(item["rel"]) for item in _rows(report, "changed")],
        "trash": [str(item.get("rel") or item.get("path")) for item in _rows(report, "trash")],
        "rewrites": [
            [item.get("asset_id"), item.get("field"), item.get("from"), item.get("to")]
            for item in _rows(report, "rewrites")
        ],
        "needed": report["needed_bytes"],
        "source_account": report["source_account"],
        "dest_account": report["dest_account"],
    }
    raw = json.dumps(body, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _public(report: dict[str, object]) -> dict[str, object]:
    """Return the plan with long lists capped. Counts stay complete."""
    shown = dict(report)
    shown.pop("same_items", None)
    for key in ("new", "changed", "trash", "kept", "skipped", "rewrites", "failed"):
        rows = report.get(key)
        if isinstance(rows, list):
            shown[key] = rows[:ROW_CAP]
    return shown


def _rows(report: Mapping[str, object], key: str) -> list[dict[str, object]]:
    rows = report.get(key)
    if not isinstance(rows, list):
        return []
    return [row for row in rows if isinstance(row, dict)]


def _copy_to(src: Path, dest: Path) -> str:
    digest = hashlib.sha256()
    with src.open("rb") as incoming, dest.open("wb") as outgoing:
        while True:
            chunk = incoming.read(CHUNK)
            if not chunk:
                break
            outgoing.write(chunk)
            digest.update(chunk)
        outgoing.flush()
        os.fsync(outgoing.fileno())
    return digest.hexdigest()


def _hash_file(path: Path) -> str | None:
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


def _size(path: Path) -> int | None:
    try:
        return path.stat().st_size
    except OSError:
        return None


def _contained(root: Path, child: Path) -> bool:
    try:
        child.resolve(strict=False).relative_to(root.resolve(strict=False))
    except (OSError, ValueError):
        return False
    return True


def _nested(parent: Path, child: Path) -> bool:
    try:
        child.resolve(strict=False).relative_to(parent.resolve(strict=False))
    except (OSError, ValueError):
        return False
    return child.resolve(strict=False) != parent.resolve(strict=False)


def _fsync_dir(path: Path) -> None:
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def main(argv: Sequence[str] | None = None) -> int:
    """Print a preview, or copy after ``--confirm``.

    Args:
        argv: Arguments without the program name. None reads the command line.

    Returns:
        ``0`` after a preview or a finished copy. ``2`` when the arguments
        are wrong. A refused drive raises :class:`LibraryError`.
    """
    parser = argparse.ArgumentParser(
        description="Preview a one-way backup-laptop sync. Nothing is copied without --confirm.",
    )
    parser.add_argument("drive", help="Backup-role drive")
    parser.add_argument("--to-drive", action="store_true", help="Main Mac to the drive")
    parser.add_argument("--to-mac", action="store_true", help="Drive to this Mac")
    parser.add_argument("--verify", action="store_true", help="Read every copy back")
    parser.add_argument("--confirm", action="store_true", help="Perform the previewed copy")
    parser.add_argument("--fingerprint", default="", help="Fingerprint from the preview")
    args = parser.parse_args(list(argv) if argv is not None else None)
    if args.to_drive and args.to_mac:
        parser.error("Choose --to-drive or --to-mac.")
    direction = "to-mac" if args.to_mac else "to-drive"
    report = run(
        args.drive,
        direction,
        confirm=args.confirm,
        verify=args.verify,
        fingerprint=args.fingerprint,
    )
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except LibraryError as exc:
        print(exc.message, file=sys.stderr)
        raise SystemExit(1) from exc
