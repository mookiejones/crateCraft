#!/usr/bin/env python3
"""Roll back Serato safely: snapshot, warn, then point at the archive (#384).

The helper never uninstalls or downgrades Serato. Detection and the
Flexible-only warning are read-only. A snapshot runs only after confirm,
only while Serato DJ is closed, and only through ``SnapshotStore.take``,
which copies both databases, each present drive's ``_Serato_`` folder,
and the Serato frames inside audio files.

Lucid and Flexible beatgrid storage has no confirmed layout, so this
module does not parse those bytes. A present local file with no classic
BeatGrid that ``tags.read_file_health`` can see is listed as a
Flexible-only candidate: older Serato shows no Beatgrid when a track
only has a Flexible grid. The report never calls a downgrade safe for
those tracks. Serato's own note is quoted, and the snapshot still runs
first, because that note covers grids and not edits made in the newer
version.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from collections.abc import Callable, Mapping
from pathlib import Path

import cloud_files
import gig_check
import library
import snapshots
import tags
import unplayable
import volumes
from serato_web.completeness import is_complete
from update_safety import SERATO_ARCHIVE

RunningFn = Callable[[], bool]
StoreFn = Callable[[], snapshots.SnapshotStore]

ARCHIVE_URL = SERATO_ARCHIVE
PROMISE_SOURCE = (
    "https://support.serato.com/hc/en-us/articles/17557222838543-Fixed-and-Flexible-beatgrids"
)
PROMISE = (
    "If you open a track in an earlier version of Serato DJ Pro, it uses "
    "your previous Beatgrid. If the track only has a Flexible Beatgrid, "
    "no Beatgrid will show."
)
SERATO_RUNNING = (
    "Quit Serato DJ Pro before this snapshot. "
    "Serato DJ is still running, so nothing was copied."
)
SNAPSHOT_UNFINISHED = "The snapshot was not finished."
SNAPSHOT_INCOMPLETE = "The snapshot did not include both databases and every connected drive's _Serato_ folder."
LIBRARY_UNREADABLE = "The library could not be read for the rollback check."
UNKNOWN_ACTION = "That action is not available."
_EXCLUDED_FOLDED = frozenset({"export backups", "lexicon"})
ROW_CAP = 50
SNAPSHOT_REASON = "Before rolling Serato back."
HARDWARE_NOTE = (
    "Discontinued hardware last supported on Serato DJ Pro 2.5.5 "
    "(Rane SL2, SL3, SL4, and SIXTY-ONE, TWO, FOUR, and EIGHT) also uses this archive."
)


def preview(
    space: str,
    *,
    serato_running: RunningFn | None = None,
) -> dict[str, object]:
    """Return the read-only rollback report for one space.

    Args:
        space: Serato space name.
        serato_running: Replacement for the process check. Tests pass one.

    Returns:
        The warning, the quoted promise, the archive URL, whether Serato
        is running, and Flexible-only candidates. Nothing is written.

    Raises:
        library.LibraryError: Unknown space, a library that cannot be
            opened read-only, or a corrupt ``master.sqlite``.
    """
    running = _running(serato_running)
    tracks, skipped = _flexible_candidates(space)
    return {
        "preview": True,
        "written": False,
        "uninstalls": False,
        "downgrade_safe": False,
        "flexible_only_safe": False,
        "lucid_parsed": snapshots.LUCID_BEATGRID_VERIFIED,
        "serato_running": running,
        "snapshot_allowed": not running,
        "archive_url": ARCHIVE_URL,
        "promise": PROMISE,
        "promise_source": PROMISE_SOURCE,
        "hardware_note": HARDWARE_NOTE,
        "flexible_only": tracks[:ROW_CAP],
        "flexible_only_count": len(tracks),
        "skipped_count": skipped,
        "snapshot_id": None,
        "complete": False,
        "master": False,
        "root": False,
        "drives": [],
    }


def take_snapshot(
    space: str,
    *,
    confirm: bool,
    serato_running: RunningFn | None = None,
    store: snapshots.SnapshotStore | None = None,
) -> dict[str, object]:
    """Save a complete snapshot, then return the archive pointer.

    Args:
        space: Serato space name. The preview is rebuilt after the snapshot.
        confirm: True saves the snapshot. Any other value writes nothing.
        serato_running: Replacement for the process check. Tests pass one.
        store: Snapshot store. None uses the store for the open library.

    Returns:
        The preview fields plus ``snapshot_id`` and completeness flags
        when the snapshot finished. ``confirm`` not true returns the
        preview and writes nothing.

    Raises:
        library.LibraryError: Serato is running, confirm is missing on a
            write path that requires it, the space is unknown, or the
            snapshot did not finish.
        snapshots.SnapshotError: The snapshot store refused the save.
    """
    report = preview(space, serato_running=serato_running)
    if not confirm:
        return report
    if report["serato_running"] is True:
        raise library.LibraryError(SERATO_RUNNING, status=409)
    opened = store if store is not None else snapshots.current_store()
    info = opened.take("manual", SNAPSHOT_REASON)
    if _running(serato_running):
        raise library.LibraryError(SERATO_RUNNING, status=409)
    snapshot_id = str(info.get("id") or "")
    if not snapshot_id:
        raise library.LibraryError(SNAPSHOT_UNFINISHED, status=500)
    complete = _completeness(opened, snapshot_id)
    if not complete["complete"]:
        raise library.LibraryError(SNAPSHOT_INCOMPLETE, status=500)
    report.update(complete)
    report["preview"] = False
    report["written"] = True
    report["snapshot_id"] = snapshot_id
    return report


def action(
    payload: Mapping[str, object],
    *,
    serato_running: RunningFn | None = None,
    store: snapshots.SnapshotStore | None = None,
) -> dict[str, object]:
    """Handle POST ``/api/serato-rollback``.

    Args:
        payload: JSON body with ``action`` ``preview`` or ``snapshot``.
            ``snapshot`` needs ``confirm`` true to write.
        serato_running: Replacement for the process check.
        store: Snapshot store. None uses the store for the open library.

    Returns:
        The preview, or the snapshot result.

    Raises:
        library.LibraryError: Unknown action, Serato running, or an
            unfinished snapshot.
    """
    space = str(payload.get("space") or library.LIBRARY_SPACE)
    if space not in library.ALLOWED_SPACES:
        raise library.LibraryError("That space is not available here.")
    chosen = payload.get("action")
    if chosen in (None, "", "preview"):
        return preview(space, serato_running=serato_running)
    if chosen == "snapshot":
        return take_snapshot(
            space,
            confirm=payload.get("confirm") is True,
            serato_running=serato_running,
            store=store,
        )
    raise library.LibraryError(UNKNOWN_ACTION, status=400)


def _running(serato_running: RunningFn | None) -> bool:
    """Return whether Serato DJ is running.

    Args:
        serato_running: Replacement check, or None for the process list.

    Returns:
        True when Serato is running or the process list could not be read.
    """
    check = snapshots.serato_dj_running if serato_running is None else serato_running
    return bool(check())


def _flexible_candidates(space: str) -> tuple[list[dict[str, object]], int]:
    """List present local files with no classic BeatGrid this parser can see.

    Offline drives, missing files, streaming tracks, and cloud placeholders
    are skipped and counted. Those files are not opened. A BeatGrid this
    parser cannot read still counts as a classic grid.

    Args:
        space: Serato space name.

    Returns:
        Candidate rows and the number of tracks that were not opened.

    Raises:
        library.LibraryError: Unknown space or a library that cannot be read.
    """
    if space not in library.ALLOWED_SPACES:
        raise library.LibraryError("That space is not available here.")
    database = Path(library.MASTER)
    if not database.is_file():
        raise library.LibraryError(
            "No Serato library was found on this computer.",
            status=404,
        )
    try:
        conn = gig_check.open_read_only(database)
    except sqlite3.DatabaseError as exc:
        raise library.LibraryError(LIBRARY_UNREADABLE, status=409) from exc
    try:
        space_row = conn.execute("SELECT id FROM space WHERE name = ?", (space,)).fetchone()
        if space_row is None:
            raise library.LibraryError("That space is not available here.")
        rows = conn.execute(
            """
            SELECT a.id, a.name, a.artist, a.portable_id, a.third_party_type
            FROM asset a
            JOIN space_asset sa ON sa.asset_id = a.id
            JOIN space s ON s.id = sa.space_id
            WHERE s.name = ?
            ORDER BY a.name COLLATE NOCASE, a.id
            """,
            (space,),
        ).fetchall()
    except sqlite3.DatabaseError as exc:
        raise library.LibraryError(LIBRARY_UNREADABLE, status=409) from exc
    finally:
        conn.close()
    mounts = volumes.Mounts()
    roots = cloud_files.discover_roots()
    found: list[dict[str, object]] = []
    skipped = 0
    for row in rows:
        portable = row["portable_id"] if isinstance(row["portable_id"], str) else ""
        third = row["third_party_type"]
        third_party = int(third) if isinstance(third, int) else None
        outcome = unplayable.unplayable_reason(
            portable,
            third_party=third_party,
            mounts=mounts,
            roots=roots,
        )
        if outcome.reason is not None:
            skipped += 1
            continue
        if outcome.availability is not None and outcome.availability.status == "cloud":
            skipped += 1
            continue
        path = outcome.path
        if not path:
            skipped += 1
            continue
        health = tags.read_file_health(path)
        if health["beatgrid"]:
            continue
        found.append({
            "id": int(row["id"]),
            "title": str(row["name"] or ""),
            "artist": str(row["artist"] or ""),
        })
    return found, skipped


def _completeness(
    store: snapshots.SnapshotStore,
    snapshot_id: str,
) -> dict[str, object]:
    """Check that a finished snapshot holds both databases and each drive.

    Args:
        store: Store that just saved the snapshot.
        snapshot_id: Id returned by ``take``.

    Returns:
        ``complete``, ``master``, ``root``, and ``drives``. ``root`` is
        true only when ``root.sqlite`` is absent or was copied. A symlink
        at ``root.sqlite``, at a drive's ``_Serato_`` folder, or at a
        crate file inside that folder is incomplete. Each drive row names
        the drive and whether it was present and copied.
    """
    folder = store._snapshot_dir(snapshot_id) if snapshot_id else Path()
    finished = bool(snapshot_id) and is_complete(folder)
    manifest = _manifest(folder)
    database = manifest.get("database") if isinstance(manifest.get("database"), dict) else {}
    master_ok = isinstance(database, dict) and isinstance(database.get("master"), dict)
    root_path = store.master.resolve().parent / "root.sqlite"
    root_linked = root_path.is_symlink()
    root_present = root_path.is_file() and not root_linked
    root_ok = (not root_linked) and (
        (not root_present)
        or (isinstance(database, dict) and isinstance(database.get("root"), dict))
    )
    recorded = {
        str(item.get("drive_id")): item
        for item in manifest.get("drives", [])
        if isinstance(item, dict)
    }
    drives: list[dict[str, object]] = []
    drives_ok = not _discovered_symlink_serato(store)
    for spec in store._drive_specs():
        row = recorded.get(spec.drive_id)
        root = spec.serato_root
        linked = root is not None and root.is_symlink()
        skipped = (
            spec.present
            and root is not None
            and not linked
            and root.is_dir()
            and _folder_has_symlink(root)
        )
        copied = (
            isinstance(row, dict)
            and (not spec.present or bool(row.get("present")))
            and not linked
            and not skipped
            and (not spec.present or _copied_drive_files(root, row))
        )
        if spec.present and not copied:
            drives_ok = False
        drives.append({
            "id": spec.drive_id,
            "label": spec.label,
            "present": spec.present,
            "copied": copied,
        })
    complete = finished and master_ok and root_ok and drives_ok
    return {
        "complete": complete,
        "master": master_ok,
        "root": root_ok,
        "drives": drives,
    }


def _copied_drive_files(root: Path | None, row: Mapping[str, object]) -> bool:
    """Return whether the manifest lists every regular file the snapshot copies.

    Args:
        root: The drive's ``_Serato_`` folder.
        row: The drive record from the snapshot manifest.

    Returns:
        True when the root is a real directory and every file
        ``snapshots._iter_serato_files`` would copy is in the record.
    """
    if root is None or root.is_symlink() or not root.is_dir():
        return False
    recorded = {
        str(item.get("path"))
        for item in row.get("files", [])
        if isinstance(item, dict)
    }
    expected = {rel for rel, _path in snapshots._iter_serato_files(root)}
    return expected <= recorded


def _folder_has_symlink(root: Path) -> bool:
    """Return whether a real ``_Serato_`` tree contains a skipped symlink.

    Export Backups and Lexicon are not entered, matching the snapshot copy.

    Args:
        root: A ``_Serato_`` directory that is not itself a symlink.

    Returns:
        True when a file or folder inside the tree is a symlink.
    """
    if root.is_symlink() or not root.is_dir():
        return root.is_symlink()
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        current = Path(dirpath)
        kept: list[str] = []
        for name in dirnames:
            child = current / name
            if name.casefold() in _EXCLUDED_FOLDED:
                continue
            if child.is_symlink():
                return True
            kept.append(name)
        dirnames[:] = kept
        for name in filenames:
            if (current / name).is_symlink():
                return True
    return False


def _discovered_symlink_serato(store: snapshots.SnapshotStore) -> bool:
    """Return whether drive discovery skipped a symlink ``_Serato_`` folder.

    Discovery omits a ``_Serato_`` folder that is a symlink, so that drive
    never appears in the snapshot specs. The live library is the only
    process that discovers drives. A relocated test library does not scan
    the host.

    Args:
        store: Store that just saved the snapshot.

    Returns:
        True when a connected volume's ``_Serato_`` folder is a symlink.
    """
    if store.drives is not None or not snapshots._using_live_library():
        return False
    music = Path.home() / "Music" / "_Serato_"
    if music.is_symlink():
        return True
    candidates: list[Path] = []
    if sys.platform == "darwin":
        volumes = Path("/Volumes")
        if volumes.is_dir():
            candidates.extend(path / "_Serato_" for path in volumes.iterdir() if path.is_dir())
    elif sys.platform == "win32":
        for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
            candidates.append(Path(f"{letter}:/") / "_Serato_")
    else:
        for base in (Path("/media"), Path("/mnt"), Path("/run/media")):
            if not base.is_dir():
                continue
            for owner in base.iterdir():
                if owner.is_dir():
                    candidates.extend(path / "_Serato_" for path in owner.iterdir() if path.is_dir())
                candidates.append(owner / "_Serato_")
    for path in candidates:
        try:
            if path.is_symlink():
                return True
        except OSError:
            continue
    return False


def _manifest(folder: Path) -> dict[str, object]:
    """Read one snapshot manifest.

    Args:
        folder: Snapshot directory.

    Returns:
        The manifest object, or an empty dict when it cannot be read.
    """
    path = folder / "manifest.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def main(argv: list[str] | None = None) -> int:
    """Print the read-only rollback report.

    Args:
        argv: Command line. None uses ``sys.argv``.

    Returns:
        0 after printing JSON. The command does not snapshot unless
        ``--snapshot`` and ``--confirm`` are both set.
    """
    parser = argparse.ArgumentParser(description="Roll back Serato safely.")
    parser.add_argument("--space", default=library.LIBRARY_SPACE)
    parser.add_argument("--snapshot", action="store_true")
    parser.add_argument("--confirm", action="store_true")
    args = parser.parse_args(argv)
    if args.snapshot:
        report = take_snapshot(args.space, confirm=args.confirm)
    else:
        report = preview(args.space)
    json.dump(report, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
