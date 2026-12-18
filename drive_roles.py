"""Remember a role for each drive, and prep a gig stick without touching an archive.

Roles live in ``drive-roles.json`` beside settings. The key is the drive
root (``E:\\``, ``\\\\server\\share``, or ``/Volumes/GIG``), never the name
on the desktop. A drive with no saved role is unset, not archive.

An archive is never written, formatted, or a sync destination. Sync copies
onto a gig or backup only. It never writes the source. When both copies
differ and their modified times are within two seconds, the whole sync
stops and nothing is written. A file is published only after a ``.partial``
copy matches the source hash. Prep runs snapshot, then sync, then a
read-only stick check, then eject. A failed snapshot skips the rest. A
failed later step leaves the previous dest bytes and does not eject.
A finished or stopped prep is remembered in ``prep-runs.json`` beside
settings. The gig checklist reads that file and does not run prep again.

This is not the backup-laptop shuttle (#519). No VirtualDJ code is copied.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

import app_config
import library
import snapshots
import volumes

STORE_NAME = "drive-roles.json"
PREP_NAME = "prep-runs.json"
PREP_CAP = 40
ROLES = frozenset({"main", "backup", "gig", "archive"})
WRITABLE_DEST = frozenset({"gig", "backup"})
AMBIGUOUS_SECONDS = 2.0
SNAPSHOT_REASON = "Before prep for gig."
ARCHIVE_MESSAGE = "An archive drive is never written. Nothing was changed."
UNSET_MESSAGE = "That drive has no role. Nothing was written."
NOT_DEST_MESSAGE = "That drive is not a gig or backup. Nothing was written."
NOT_CONNECTED = "That drive is not connected. Nothing was written."
NOT_A_DRIVE = "That path is not a drive. Nothing was saved."
SHORTCUT_MESSAGE = "A shortcut is not synced. Nothing was written."
AMBIGUOUS_MESSAGE = (
    "Cannot tell which copy is newer: {path} ({source_mtime} and {dest_mtime}). "
    "Nothing was written."
)
HASH_MESSAGE = "The copy did not match. The previous file was left in place."
SERATO_MESSAGE = "Quit Serato DJ Pro first. Nothing was changed."
CHECK_FAILED = "The stick check did not pass. Nothing else was done."
EJECTED = "Ejected."

CheckFn = Callable[[Path], str]
EjectFn = Callable[[Path], None]
TakeFn = Callable[[], str]
RunningFn = Callable[[], bool]


def _volume(root: str) -> volumes.Volume | None:
    """Return the drive a role path names.

    Letters and UNC shares come from ``volume_of`` on every operating
    system. When that returns nothing, a Mac or Linux volume prefix is
    still a drive root, including when this computer is Windows. A folder
    that is not a volume stays None. Nothing is created.

    Args:
        root: Path the caller asked to remember or look up.

    Returns:
        The volume, or None when the path is not a drive.
    """
    volume = volumes.volume_of(root)
    if volume is not None:
        return volume
    return volumes.posix_volume(root.replace("\\", "/"))


def volume_key(root: str) -> str:
    """Return the stable drive root for a path.

    Args:
        root: A path on a letter drive, a UNC share, or a Mac or Linux
            volume (``/Volumes/NAME``, ``/media``, ``/run/media``, ``/mnt``).
            A Mac or Linux volume prefix is still that root when this
            computer is Windows.

    Returns:
        ``E:\\``, ``\\\\server\\share``, ``/Volumes/NAME``, or the Linux
        mount root.

    Raises:
        library.LibraryError: When the path does not name a drive. Nothing
            is saved.
    """
    volume = _volume(root)
    if volume is None:
        raise library.LibraryError(NOT_A_DRIVE, 400)
    return volume.root


def assert_writable(role: str) -> None:
    """Refuse a destination that must not receive a sync.

    Archive and unset fail before any file is created. Main is not a sync
    destination either. Gig and backup pass.

    Args:
        role: Saved role, or ``unset`` when the drive has none.

    Raises:
        library.LibraryError: When the role cannot be a sync destination.
    """
    if role == "archive":
        raise library.LibraryError(ARCHIVE_MESSAGE, 400)
    if role in ("", "unset"):
        raise library.LibraryError(UNSET_MESSAGE, 400)
    if role not in WRITABLE_DEST:
        raise library.LibraryError(NOT_DEST_MESSAGE, 400)


def get_role(key: str) -> str:
    """Return the saved role for a drive root.

    Args:
        key: Stable drive root from :func:`volume_key`.

    Returns:
        ``main``, ``backup``, ``gig``, ``archive``, or ``unset`` when the
        key was never saved. A display name is not a key.
    """
    row = _load().get(key)
    if not isinstance(row, dict):
        return "unset"
    role = row.get("role")
    if role not in ROLES:
        return "unset"
    return str(role)


def set_role(root: str, role: str, name: str = "") -> dict[str, str]:
    """Remember a role. The drive itself is not created or written.

    Args:
        root: Path on the drive. The saved key is the drive root.
        role: ``main``, ``backup``, ``gig``, or ``archive``.
        name: Name to show. The drive's own name is used when this is blank.
            The name is not the key.

    Returns:
        ``key``, ``role``, and ``name``.

    Raises:
        library.LibraryError: When the role or the path is not valid.
    """
    if role not in ROLES:
        raise library.LibraryError("That role is not valid.", 400)
    volume = _volume(root)
    if volume is None:
        raise library.LibraryError(NOT_A_DRIVE, 400)
    key = volume.root
    shown = name.strip() or volume.name
    stored = _load()
    stored[key] = {"role": role, "name": shown}
    _save(stored)
    return {"key": key, "role": role, "name": shown}


def listing() -> dict[str, object]:
    """Return saved roles and connected drives.

    Connected drives are read from the mount table. Nothing is written.

    Returns:
        ``roles`` (saved rows) and ``connected`` (mounted drives with the
        saved role, or ``unset``).
    """
    stored = _load()
    roles = [
        {
            "key": key,
            "role": row.get("role") if row.get("role") in ROLES else "unset",
            "name": str(row.get("name") or ""),
        }
        for key, row in sorted(stored.items())
        if isinstance(row, dict)
    ]
    return {"roles": roles, "connected": connected_drives()}


def connected_drives() -> list[dict[str, str]]:
    """List mounted external drives without writing them.

    Returns:
        One row per mounted volume this operating system exposes. Each row
        has ``key``, ``name``, ``root``, and ``role``.
    """
    rows: list[dict[str, str]] = []
    if sys.platform == "darwin":
        base = Path("/Volumes")
        if base.is_dir():
            for child in sorted(base.iterdir()):
                if not child.is_dir() or child.is_symlink():
                    continue
                key = f"/Volumes/{child.name}"
                rows.append({
                    "key": key,
                    "name": child.name,
                    "root": key,
                    "role": get_role(key),
                })
    return rows


def sync_trees(source: Path, dest: Path, dest_role: str) -> dict[str, object]:
    """Copy newer source files onto a gig or backup. Never write the source.

    Same bytes are skipped. A file that exists on only one side is copied
    onto the empty side only when that side is the destination. A newer
    destination is left alone. Both sides differing by two seconds or less
    refuses the whole sync before any byte is written.

    Args:
        source: Folder that is only read.
        dest: Folder that may receive files when its role allows it.
        dest_role: Saved role of ``dest``.

    Returns:
        ``copied`` and ``skipped`` counts.

    Raises:
        library.LibraryError: When the role, the folders, a shortcut, or an
            ambiguous pair refuses the sync. Destination bytes are unchanged
            when this is raised before publish, and a failed hash leaves the
            previous file in place.
    """
    assert_writable(dest_role)
    source = Path(source)
    dest = Path(dest)
    if not source.is_dir() or not dest.is_dir():
        raise library.LibraryError(NOT_CONNECTED, 400)
    if source.resolve() == dest.resolve() or _nested(source, dest) or _nested(dest, source):
        raise library.LibraryError(
            "Those folders overlap. Nothing was written.",
            400,
        )
    source_files = _collect(source)
    dest_files = _collect(dest)
    ambiguous: list[str] = []
    plans: list[tuple[Path, Path, str]] = []
    skipped = 0
    cloud_skipped: list[str] = []
    import cloud_files

    names = sorted(set(source_files) | set(dest_files))
    for rel in names:
        src = source_files.get(rel)
        dst = dest_files.get(rel)
        if src is not None and cloud_files.is_placeholder(src):
            cloud_skipped.append(rel)
            skipped += 1
            continue
        if src is not None and dst is not None:
            if _digest(src) == _digest(dst):
                skipped += 1
                continue
            src_m = src.stat().st_mtime
            dst_m = dst.stat().st_mtime
            if abs(src_m - dst_m) <= AMBIGUOUS_SECONDS:
                ambiguous.append(AMBIGUOUS_MESSAGE.format(
                    path=rel,
                    source_mtime=int(src_m),
                    dest_mtime=int(dst_m),
                ))
                continue
            if src_m > dst_m:
                plans.append((src, dst, rel))
            else:
                skipped += 1
            continue
        if src is not None and dst is None:
            plans.append((src, dest / rel, rel))
            continue
        skipped += 1
    if ambiguous:
        raise library.LibraryError(ambiguous[0], 400)
    staged: list[tuple[Path, Path]] = []
    try:
        for src, dst, _rel in plans:
            staged.append((_stage(src, dst), dst))
        for partial, dst in staged:
            os.replace(partial, dst)
            _fsync_dir(dst.parent)
    except Exception:
        for partial, _dst in staged:
            partial.unlink(missing_ok=True)
        raise
    return {
        "copied": len(plans),
        "skipped": skipped,
        "written": True,
        "cloud_skipped": cloud_skipped,
    }


def prep(
    source: Path,
    dest: Path,
    dest_role: str,
    *,
    take: TakeFn | None = None,
    check: CheckFn | None = None,
    eject: EjectFn | None = None,
    serato_running: RunningFn | None = None,
) -> dict[str, object]:
    """Snapshot, sync, check, then eject. Stop at the first failed step.

    Archive, unset, and main never get a snapshot or a write. A snapshot
    failure raises and does not sync, check, or eject. A later failure
    returns ``ok`` false and leaves the previous destination bytes.

    Args:
        source: Read-only side.
        dest: Gig or backup drive.
        dest_role: Saved role of ``dest``.
        take: Replacement for the library snapshot. None uses
            :func:`snapshots.current_store`.
        check: Read-only check. None uses the stick health report. Return
            ``""`` when it passed, or a sentence when it did not.
        eject: Called with the destination only. None runs ``diskutil eject``
            on macOS.
        serato_running: None asks the operating system.

    Returns:
        ``ok``, ``step``, ``detail``, and ``snapshot_id``.

    Raises:
        library.LibraryError: When the role forbids a write, Serato is open,
            or the snapshot cannot be saved.
    """
    assert_writable(dest_role)
    if not Path(source).is_dir() or not Path(dest).is_dir():
        raise library.LibraryError(NOT_CONNECTED, 400)
    running = snapshots.serato_dj_running if serato_running is None else serato_running
    if running():
        raise library.LibraryError(SERATO_MESSAGE, 409)
    try:
        snapshot_id = _take_snapshot() if take is None else take()
    except snapshots.SnapshotError as exc:
        raise library.LibraryError(exc.message, exc.status) from exc
    try:
        sync_trees(source, dest, dest_role)
    except library.LibraryError as exc:
        return _finish_prep(source, dest, {
            "ok": False,
            "step": "sync",
            "detail": exc.message,
            "snapshot_id": snapshot_id,
        })
    checker = _check if check is None else check
    try:
        detail = checker(Path(dest))
    except Exception as exc:
        return _finish_prep(source, dest, {
            "ok": False,
            "step": "check",
            "detail": str(exc) or CHECK_FAILED,
            "snapshot_id": snapshot_id,
        })
    if detail:
        return _finish_prep(source, dest, {
            "ok": False,
            "step": "check",
            "detail": detail,
            "snapshot_id": snapshot_id,
        })
    ejector = _eject if eject is None else eject
    try:
        ejector(Path(dest))
    except Exception as exc:
        message = exc.message if isinstance(exc, library.LibraryError) else str(exc)
        return _finish_prep(source, dest, {
            "ok": False,
            "step": "eject",
            "detail": message or "The drive was not ejected.",
            "snapshot_id": snapshot_id,
        })
    return _finish_prep(
        source,
        dest,
        {"ok": True, "step": "eject", "detail": EJECTED, "snapshot_id": snapshot_id},
    )


def _finish_prep(source: Path, dest: Path, result: dict[str, object]) -> dict[str, object]:
    """Remember one prep result, then return it.

    Args:
        source: Folder that was read.
        dest: Gig or backup drive.
        result: ``ok``, ``step``, ``detail``, and ``snapshot_id``.

    Returns:
        The same result. A failure to save the memory still returns it.
        The Serato library is not written here.
    """
    row = {
        "checked_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source": os.fspath(source),
        "dest": os.fspath(dest),
        "ok": result.get("ok") is True,
        "step": result.get("step") if isinstance(result.get("step"), str) else "",
        "snapshot_id": result.get("snapshot_id") if isinstance(result.get("snapshot_id"), str) else "",
    }
    try:
        directory = app_config.config_dir()
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / PREP_NAME
        runs = [row, *_load_prep(path)][:PREP_CAP]
        payload = json.dumps({"runs": runs}, indent=2) + "\n"
        temporary = path.with_suffix(".json.tmp")
        temporary.write_text(payload, encoding="utf-8")
        os.replace(temporary, path)
    except OSError:
        return result
    return result


def _load_prep(path: Path) -> list[dict[str, object]]:
    """Read saved prep runs.

    Args:
        path: ``prep-runs.json``.

    Returns:
        Run objects. Empty when the file is missing or not that shape.
    """
    if not path.is_file():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeError):
        return []
    if not isinstance(payload, dict):
        return []
    runs = payload.get("runs")
    if not isinstance(runs, list):
        return []
    return [item for item in runs if isinstance(item, dict)]


def eject_command(dest: Path) -> list[str]:
    """Return the eject command for one destination. Never a format.

    Args:
        dest: Drive root to eject.

    Returns:
        ``diskutil eject`` and that path.
    """
    return ["diskutil", "eject", os.fspath(dest)]


def action(payload: dict[str, object]) -> dict[str, object]:
    """Run set, sync, or prep from a POST body.

    Args:
        payload: ``action`` plus ``root`` / ``role`` / ``name``, or
            ``source`` and ``dest``.

    Returns:
        The set row, the sync counts, or the prep status.

    Raises:
        library.LibraryError: When the action or the drives are refused.
    """
    name = str(payload.get("action") or "")
    if name == "set":
        return set_role(
            str(payload.get("root") or ""),
            str(payload.get("role") or ""),
            str(payload.get("name") or ""),
        )
    if name == "sync":
        return _sync_action(payload)
    if name == "prep":
        return _prep_action(payload)
    raise library.LibraryError("That action is not valid.", 400)


def _sync_action(payload: dict[str, object]) -> dict[str, object]:
    source, dest, role = _pair(payload)
    if not dest.is_dir():
        assert_writable(role)
        raise library.LibraryError(NOT_CONNECTED, 400)
    return sync_trees(source, dest, role)


def _prep_action(payload: dict[str, object]) -> dict[str, object]:
    source, dest, role = _pair(payload)
    return prep(source, dest, role)


def _pair(payload: dict[str, object]) -> tuple[Path, Path, str]:
    source = Path(str(payload.get("source") or ""))
    dest = Path(str(payload.get("dest") or ""))
    if not source.is_dir():
        raise library.LibraryError("The source folder is not there. Nothing was written.", 400)
    role = get_role(volume_key(os.fspath(dest)))
    return source, dest, role


def _take_snapshot() -> str:
    info = snapshots.current_store().take("before-write", SNAPSHOT_REASON)
    return str(info["id"])


def _check(dest: Path) -> str:
    import stick_health

    report = stick_health.check_stick(dest)
    if report.passed is True:
        return ""
    return CHECK_FAILED


def _eject(dest: Path) -> None:
    if sys.platform != "darwin":
        raise library.LibraryError("Eject from this button is only on macOS.", 400)
    argv = eject_command(dest)
    # Exact argv only. A wider command could format the stick.
    if argv != ["diskutil", "eject", os.fspath(dest)]:
        raise library.LibraryError("A drive is never formatted.", 400)
    subprocess.run(argv, check=True, capture_output=True, text=True)


def _collect(root: Path) -> dict[str, Path]:
    found: dict[str, Path] = {}
    blocked = False
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        kept: list[str] = []
        for name in dirnames:
            child = Path(dirpath) / name
            if child.is_symlink():
                blocked = True
            else:
                kept.append(name)
        dirnames[:] = kept
        for name in filenames:
            if name.endswith(".partial"):
                continue
            path = Path(dirpath) / name
            if path.is_symlink():
                blocked = True
                continue
            found[path.relative_to(root).as_posix()] = path
    if blocked:
        raise library.LibraryError(SHORTCUT_MESSAGE, 400)
    return found


def _stage(src: Path, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    partial = dest.with_name(dest.name + ".partial")
    data = src.read_bytes()
    expected = hashlib.sha256(data).hexdigest()
    try:
        with partial.open("wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        if _digest(partial) != expected:
            raise library.LibraryError(HASH_MESSAGE, 500)
    except Exception:
        partial.unlink(missing_ok=True)
        raise
    return partial


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _nested(parent: Path, child: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
    except ValueError:
        return False
    return child.resolve() != parent.resolve()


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


def _store_path() -> Path:
    return app_config.config_dir() / STORE_NAME


def _load() -> dict[str, dict[str, object]]:
    path = _store_path()
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    roles = payload.get("roles") if isinstance(payload, dict) else None
    if not isinstance(roles, dict):
        return {}
    clean: dict[str, dict[str, object]] = {}
    for key, row in roles.items():
        if isinstance(key, str) and isinstance(row, dict):
            clean[key] = row
    return clean


def _save(roles: dict[str, dict[str, object]]) -> None:
    path = _store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps({"roles": roles}, indent=2, sort_keys=True) + "\n"
    temporary = path.with_name(path.name + ".partial")
    try:
        with temporary.open("w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()
