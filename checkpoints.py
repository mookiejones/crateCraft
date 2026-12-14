"""Checkpoint before Lexicon, rekordbox, or Engine DJ changes ``_Serato_``.

A checkpoint is a manual snapshot labelled with the tool name. Automatic
checkpoint stays off. A running process is not a write, and detecting a
write before it happens is unverified. The changes list is read-only.
Put-back refuses while Serato or that tool is open, and when the process
list cannot be read.
"""

from __future__ import annotations

import csv
import io
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

import drive_crates
import snapshots

TOOLS = ("Lexicon", "rekordbox", "Engine DJ")
# Process start is not a write. "About to write _Serato_" is unverified.
AUTOMATIC_CHECKPOINT = False

UNKNOWN_TOOL = "That tool is not one of Lexicon, rekordbox, or Engine DJ."
NOT_A_CHECKPOINT = "That backup is not a checkpoint."
PROCESS_LIST_UNREADABLE = (
    "The process list could not be read, so crates were not put back."
)
CRATE_MISSING = "That crate file is not on this drive."
PUT_BACK_MISMATCH = "The crate did not match after put-back."
_CRATE_SOURCES = frozenset({"crate", "smart-crate"})


def take_checkpoint(store: snapshots.SnapshotStore, tool: str) -> snapshots.SnapshotInfo:
    """Save a manual snapshot and label it with the tool name.

    This does not look at running processes. ``AUTOMATIC_CHECKPOINT`` is
    false, so a running tool does not take a snapshot.

    Args:
        store: Snapshot store for this library.
        tool: ``Lexicon``, ``rekordbox``, or ``Engine DJ``.

    Returns:
        The labelled snapshot summary.

    Raises:
        snapshots.SnapshotError: If the tool name is not one of the three,
            or the snapshot cannot be saved.
    """
    if tool not in TOOLS:
        raise snapshots.SnapshotError(UNKNOWN_TOOL)
    if AUTOMATIC_CHECKPOINT:
        raise snapshots.SnapshotError("Automatic checkpoint is not available.")
    info = store.take("manual", f"Checkpoint before {tool}.")
    return store.set_label(str(info["id"]), tool)


def changes_since(store: snapshots.SnapshotStore, snapshot_id: str) -> dict[str, object]:
    """List crate changes since one checkpoint. Nothing is written.

    Present crate files are compared by drive and path. A rename is one
    removed crate and one added crate on the same drive with the same
    non-empty track list. Several pairs that share a list are not guessed.
    An emptied crate keeps its path and has no tracks now. A moved track
    left one crate and sits in exactly one other crate on that drive.

    Args:
        store: Snapshot store for this library.
        snapshot_id: Checkpoint snapshot id.

    Returns:
        ``renamed``, ``emptied``, ``moved``, and ``added`` lists, with
        ``wrote`` false.

    Raises:
        snapshots.SnapshotError: If the snapshot cannot be read.
    """
    saved = _crate_rows(store.load(snapshot_id))
    live = _crate_rows(store._live_contents())
    report = _diff_crates(saved, live)
    report["snapshot_id"] = snapshot_id
    report["wrote"] = False
    return report


def put_back(
    store: snapshots.SnapshotStore,
    snapshot_id: str,
    crate_path: str | None = None,
) -> dict[str, object]:
    """Put a checkpoint back after Serato and that tool are quit.

    No path restores through ``SnapshotStore.restore`` and keeps crates and
    tracks added after the snapshot. That path also refuses when any of
    the three tools is open. A path rewrites that existing crate
    file to the checkpoint tracks plus tracks added since. A missing crate
    file is not created. Both paths refuse before any snapshot is saved
    when Serato is open, the tool is open, or the process list cannot be
    read.

    Args:
        store: Snapshot store for this library.
        snapshot_id: Checkpoint snapshot id.
        crate_path: Crate path relative to ``_Serato_``, or None for all.

    Returns:
        The restore result, or the one-crate result with ``wrote`` true.

    Raises:
        snapshots.SnapshotBlocked: If Serato or the checkpoint tool is
            open, or the process list cannot be read. Nothing is written.
        snapshots.SnapshotError: If the snapshot is not a checkpoint, the
            crate is missing, or the read-back does not match.
    """
    tool = _checkpoint_tool(store, snapshot_id)
    # One crate watches the labelled tool. Putting everything back also
    # refuses when another of the three tools is open.
    _refuse_open(store, tool, any_tool=not crate_path)
    if crate_path:
        return _put_back_crate(store, snapshot_id, crate_path)
    result = store.restore(snapshot_id)
    result["wrote"] = True
    return result


def handle_post(
    store: snapshots.SnapshotStore,
    payload: Mapping[str, object],
) -> dict[str, object]:
    """Run one checkpoint action from ``POST /api/snapshots``.

    ``checkpoint-put`` writes only when ``confirm`` is true. Any other
    value returns the changes list and writes nothing.

    Args:
        store: Snapshot store for this library.
        payload: JSON body with ``action``.

    Returns:
        The action result.

    Raises:
        snapshots.SnapshotError: If the action or the tool is not valid.
        snapshots.SnapshotBlocked: If put-back is refused before a write.
    """
    action = payload.get("action")
    if action == "checkpoint":
        tool = payload.get("tool")
        info = take_checkpoint(store, tool if isinstance(tool, str) else "")
        return {"ok": True, "snapshot": info, "automatic": AUTOMATIC_CHECKPOINT}
    if action == "checkpoint-changes":
        return changes_since(store, str(payload.get("id") or ""))
    if action == "checkpoint-put":
        snapshot_id = str(payload.get("id") or "")
        if payload.get("confirm") is not True:
            body = changes_since(store, snapshot_id)
            body["preview"] = True
            return body
        raw_path = payload.get("path")
        path = raw_path if isinstance(raw_path, str) and raw_path else None
        return put_back(store, snapshot_id, path)
    raise snapshots.SnapshotError("That action is not available.", 404)


def _checkpoint_tool(store: snapshots.SnapshotStore, snapshot_id: str) -> str:
    """Return the tool label stored on one checkpoint.

    Args:
        store: Snapshot store for this library.
        snapshot_id: Snapshot id.

    Returns:
        The tool name.

    Raises:
        snapshots.SnapshotError: If the snapshot is missing or the label
            is not one of the three tools.
    """
    match = next((item for item in store.list_snapshots() if item["id"] == snapshot_id), None)
    if match is None:
        raise snapshots.SnapshotError(NOT_A_CHECKPOINT, 404)
    label = match.get("label")
    if not isinstance(label, str) or label not in TOOLS:
        raise snapshots.SnapshotError(NOT_A_CHECKPOINT)
    return label


def _refuse_open(store: snapshots.SnapshotStore, tool: str, *, any_tool: bool = False) -> None:
    """Refuse put-back before a snapshot is saved.

    Args:
        store: Snapshot store for this library.
        tool: Checkpoint tool that must be quit.
        any_tool: When true, also refuse if another of the three tools
            is open. One-crate put-back leaves this false.

    Raises:
        snapshots.SnapshotBlocked: If Serato is open, a watched tool is
            open, or the process list cannot be read.
    """
    if store.serato_running():
        raise snapshots.SnapshotBlocked(snapshots.SERATO_RUNNING_MESSAGE)
    names = _process_names(store)
    watched = TOOLS if any_tool else (tool,)
    for item in watched:
        if _tool_open(names, item):
            raise snapshots.SnapshotBlocked(
                f"Quit Serato DJ Pro and {item} before putting crates back."
            )


def _process_names(store: snapshots.SnapshotStore) -> list[str]:
    """Return process names, refusing when the list cannot be read.

    The store default swallows a command error and looks like no tool is
    open. Put-back uses a read that fails closed instead. A test that
    replaces ``process_names`` still fails closed when that replacement
    raises.

    Args:
        store: Snapshot store for this library.

    Returns:
        Command base names.

    Raises:
        snapshots.SnapshotBlocked: If the list cannot be read.
    """
    reader = store.process_names
    if reader is snapshots.default_process_names:
        return _read_process_names()
    try:
        found = reader()
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise snapshots.SnapshotBlocked(PROCESS_LIST_UNREADABLE) from exc
    return [str(name) for name in found]


def _read_process_names() -> list[str]:
    """Read the process list and refuse when the command fails.

    Returns:
        Command base names from ``ps`` or image names from ``tasklist``.

    Raises:
        snapshots.SnapshotBlocked: If the command cannot be run.
    """
    try:
        if sys.platform == "win32":
            text = snapshots._run(snapshots.detection_command("win32"))
            return [row[0] for row in csv.reader(io.StringIO(text)) if row]
        text = snapshots._run(snapshots.detection_command(sys.platform))
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise snapshots.SnapshotBlocked(PROCESS_LIST_UNREADABLE) from exc
    return [line.strip() for line in text.splitlines() if line.strip()]


def _tool_open(names: Sequence[str], tool: str) -> bool:
    """Return whether one checkpoint tool is in the process list.

    Args:
        names: Process names from ``ps`` or ``tasklist``.
        tool: ``Lexicon``, ``rekordbox``, or ``Engine DJ``.

    Returns:
        True when a command basename matches that tool.
    """
    needles = {
        "Lexicon": ("lexicon",),
        "rekordbox": ("rekordbox",),
        "Engine DJ": ("enginedj", "engine dj"),
    }[tool]
    for name in names:
        base = Path(str(name)).name.casefold()
        stem = base.rsplit(".", 1)[0] if "." in base else base
        folded = stem.replace(" ", "")
        for needle in needles:
            if needle.replace(" ", "") in folded or needle in stem:
                return True
    return False


def _crate_rows(
    contents: snapshots.SnapshotContents,
) -> dict[tuple[str, str], snapshots.CrateView]:
    """Index present crate files by drive and path.

    Args:
        contents: Loaded snapshot or the live library.

    Returns:
        One crate per drive and path. Database V2 and library crates are
        left out. A drive that is not present is left out.
    """
    rows: dict[tuple[str, str], snapshots.CrateView] = {}
    for crate in contents["crates"]:
        if crate["source"] not in _CRATE_SOURCES or not crate["present"]:
            continue
        rows[(crate["drive_id"], crate["path"])] = crate
    return rows


def _diff_crates(
    saved: Mapping[tuple[str, str], snapshots.CrateView],
    live: Mapping[tuple[str, str], snapshots.CrateView],
) -> dict[str, object]:
    """Compare checkpoint crates with the live crate files.

    Args:
        saved: Crates from the checkpoint.
        live: Crates on disk now.

    Returns:
        Renamed, emptied, moved, and added rows.
    """
    removed = [saved[key] for key in saved if key not in live]
    added = [live[key] for key in live if key not in saved]
    renamed, renamed_added = _renames(removed, added)
    added_rows = [
        _added_row(crate)
        for crate in added
        if (crate["drive_id"], crate["path"]) not in renamed_added
    ]
    emptied = []
    moved = []
    for key in saved.keys() & live.keys():
        before = saved[key]
        after = live[key]
        if before["tracks"] and not after["tracks"]:
            emptied.append({
                "drive_id": after["drive_id"],
                "path": after["path"],
                "name": after["name"],
            })
            continue
        moved.extend(_moved_tracks(before, after, live))
    return {
        "renamed": renamed,
        "emptied": emptied,
        "moved": moved,
        "added": added_rows,
    }


def _renames(
    removed: Sequence[snapshots.CrateView],
    added: Sequence[snapshots.CrateView],
) -> tuple[list[dict[str, object]], set[tuple[str, str]]]:
    """Pair a unique removed crate with a unique added crate.

    Args:
        removed: Crates in the checkpoint whose path is gone.
        added: Crates on disk whose path is new.

    Returns:
        Rename rows, and the added paths those rows explain. A shared
        track list with more than one crate on either side is skipped.
    """
    removed_by: dict[tuple[str, tuple[str, ...]], list[snapshots.CrateView]] = {}
    added_by: dict[tuple[str, tuple[str, ...]], list[snapshots.CrateView]] = {}
    for crate in removed:
        if not crate["tracks"]:
            continue
        removed_by.setdefault((crate["drive_id"], tuple(crate["tracks"])), []).append(crate)
    for crate in added:
        if not crate["tracks"]:
            continue
        added_by.setdefault((crate["drive_id"], tuple(crate["tracks"])), []).append(crate)
    rows = []
    explained: set[tuple[str, str]] = set()
    for key in removed_by.keys() & added_by.keys():
        gone = removed_by[key]
        arrived = added_by[key]
        if len(gone) != 1 or len(arrived) != 1:
            continue
        old = gone[0]
        new = arrived[0]
        rows.append({
            "drive_id": old["drive_id"],
            "from_path": old["path"],
            "from_name": old["name"],
            "to_path": new["path"],
            "to_name": new["name"],
        })
        explained.add((new["drive_id"], new["path"]))
    rows.sort(key=lambda item: (str(item["drive_id"]), str(item["from_path"])))
    return rows, explained


def _moved_tracks(
    before: snapshots.CrateView,
    after: snapshots.CrateView,
    live: Mapping[tuple[str, str], snapshots.CrateView],
) -> list[dict[str, object]]:
    """List tracks that left one crate for exactly one other crate.

    Args:
        before: Checkpoint crate.
        after: The same path now.
        live: Present crate files.

    Returns:
        One row per track that has a single destination. Several
        destinations are not guessed.
    """
    current = set(after["tracks"])
    rows = []
    for track in before["tracks"]:
        if track in current:
            continue
        homes = [
            crate for (drive_id, path), crate in live.items()
            if drive_id == before["drive_id"]
            and path != before["path"]
            and track in crate["tracks"]
        ]
        if len(homes) != 1:
            continue
        dest = homes[0]
        rows.append({
            "drive_id": before["drive_id"],
            "track": track,
            "from_path": before["path"],
            "from_name": before["name"],
            "to_path": dest["path"],
            "to_name": dest["name"],
        })
    return rows


def _added_row(crate: snapshots.CrateView) -> dict[str, object]:
    """Copy the fields the changes list shows for a new crate.

    Args:
        crate: Live crate that was not in the checkpoint.

    Returns:
        Drive, path, and name.
    """
    return {
        "drive_id": crate["drive_id"],
        "path": crate["path"],
        "name": crate["name"],
    }


def _put_back_crate(
    store: snapshots.SnapshotStore,
    snapshot_id: str,
    crate_path: str,
) -> dict[str, object]:
    """Rewrite one existing crate and keep tracks added since the checkpoint.

    The file must already exist. A missing path is not created. The
    before-restore snapshot is saved only after that check.

    Args:
        store: Snapshot store for this library.
        snapshot_id: Checkpoint snapshot id.
        crate_path: Path relative to ``_Serato_``.

    Returns:
        The preimage id and the track list read back from the file.

    Raises:
        snapshots.SnapshotError: If the crate is not in the checkpoint,
            the file is missing, or the read-back does not match.
    """
    contents = store.load(snapshot_id)
    match = next(
        (
            crate for crate in contents["crates"]
            if crate["path"] == crate_path and crate["source"] in _CRATE_SOURCES and crate["present"]
        ),
        None,
    )
    if match is None:
        raise snapshots.SnapshotError(snapshots.CRATE_NOT_IN_BACKUP, 404)
    dest = _crate_file(store, match)
    live_tracks = snapshots.parse_serato_bytes(dest.read_bytes())
    merged = _union(list(match["tracks"]), live_tracks)
    pre = store.take("before-restore", f"Before putting back {match['name']}.")
    drive_crates._replace(dest, drive_crates._crate_bytes(merged))
    read = snapshots.parse_serato_bytes(dest.read_bytes())
    if read != merged:
        store.restore(str(pre["id"]), exact=True, exact_confirm=True)
        raise snapshots.SnapshotError(PUT_BACK_MISMATCH)
    return {
        "ok": True,
        "wrote": True,
        "snapshot_id": pre["id"],
        "source_id": snapshot_id,
        "path": match["path"],
        "name": match["name"],
        "tracks": read,
    }


def _crate_file(store: snapshots.SnapshotStore, crate: snapshots.CrateView) -> Path:
    """Resolve one present crate file under its ``_Serato_`` directory.

    Args:
        store: Snapshot store for this library.
        crate: Crate row from the checkpoint.

    Returns:
        The existing crate file.

    Raises:
        snapshots.SnapshotError: If the drive is absent, the path escapes
            the folder, or the file is missing or a shortcut.
    """
    root = None
    for spec in store._drive_specs():
        if spec.drive_id != crate["drive_id"] or not spec.present or spec.serato_root is None:
            continue
        if spec.serato_root.is_dir() and not spec.serato_root.is_symlink():
            root = spec.serato_root
            break
    if root is None:
        raise snapshots.SnapshotError("That drive is not available.")
    rel = snapshots._safe_relative(crate["path"])
    candidate = root / rel
    if candidate.is_symlink():
        raise snapshots.SnapshotError(CRATE_MISSING)
    dest = candidate.resolve()
    if not dest.is_relative_to(root.resolve()):
        raise snapshots.SnapshotError("A snapshot path is not valid.")
    if not dest.is_file():
        raise snapshots.SnapshotError(CRATE_MISSING)
    return dest


def _union(snapshot_tracks: Sequence[str], live_tracks: Sequence[str]) -> list[str]:
    """Keep checkpoint order, then tracks that appeared later.

    Args:
        snapshot_tracks: Tracks stored in the checkpoint.
        live_tracks: Tracks in the crate file now.

    Returns:
        The combined list. A track is listed once.
    """
    merged: list[str] = []
    seen: set[str] = set()
    for track in list(snapshot_tracks) + list(live_tracks):
        if not track or track in seen:
            continue
        merged.append(track)
        seen.add(track)
    return merged
