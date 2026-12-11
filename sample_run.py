"""Remember a 5-item sample and the crates and folders bulk tools must leave alone.

``left-alone.json`` and ``sample-runs.json`` sit beside ``settings.json``,
keyed by the library file. They are never inside the Serato folder. The
sample itself is written by the existing safe-write path. This module only
stores the receipt and the left-alone list.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import uuid
from collections.abc import Mapping, Sequence
from contextlib import closing
from pathlib import Path

import app_config
import library
import unfinished_writes

SAMPLE_SIZE = 5
FILE_TOOLS = frozenset({"rename_from_tags", "move", "move_folder"})
MERGE_TOOL = "merge"
LEFT = "Left alone."
MISSING = "That sample run is not in the list."
STALE = "The library changed since the sample. Run the sample again."
NEEDS_ACCEPT = "Accept the sample receipt before the rest runs."
HELD = "The sample is already saved. Accept it before the rest runs."
FINISHED = "That sample already finished."
NOTHING = "Left alone. Nothing was written."
CHOOSE_FOLDER = "Choose a folder."
SHORTCUT = "Shortcuts are left alone."
INVALID = "That request is not valid."

_LEFT_NAME = "left-alone.json"
_RUN_NAME = "sample-runs.json"
_LOCK = threading.Lock()
_PUBLIC = ("id", "tool", "status", "snapshot_id", "changed", "left_alone", "remaining_count")


def fingerprint() -> dict[str, object]:
    """Return the library fingerprint the sample receipt compares.

    Returns:
        The same size and mtime pair :func:`unfinished_writes.fingerprint` uses.
    """
    return unfinished_writes.fingerprint()


def same_fingerprint(left: object, right: object) -> bool:
    """Return whether two fingerprints name the same database bytes.

    Args:
        left: A fingerprint from :func:`fingerprint`, or a stored copy.
        right: The other fingerprint.

    Returns:
        True when both sides match, including a missing wal on both sides.
    """
    return unfinished_writes.same_fingerprint(left, right)


def file_request_key(payload: Mapping[str, object]) -> str:
    """Return the stable key for one bulk file request.

    A crate rename uses the crate id, which wins over a path list. Move and
    folder move include the destination. Paths are sorted so order does not
    matter. The key uses the path string as sent, not a resolve of a file
    the sample already moved.

    Args:
        payload: File action body.

    Returns:
        The key, or an empty string when the action is not a bulk file tool.
    """
    action = payload.get("action")
    if action not in FILE_TOOLS:
        return ""
    if action == "rename_from_tags":
        crate = payload.get("crate")
        if crate is not None and crate != "" and not isinstance(crate, bool):
            space = str(payload.get("space") or "")
            return f"rename_from_tags|crate:{crate}|{space}"
        paths = _path_list(payload.get("paths"))
        if paths:
            return "rename_from_tags|" + "|".join(sorted(paths))
    elif action == "move":
        dest = _path_key(payload.get("destination"))
        paths = _path_list(payload.get("paths"))
        if dest and paths:
            return "move|" + dest + "|" + "|".join(sorted(paths))
    elif action == "move_folder":
        src = _path_key(payload.get("path"))
        dest = _path_key(payload.get("destination"))
        if src and dest:
            return f"move_folder|{src}|{dest}"
    paths = _path_list(payload.get("paths"))
    if not paths:
        one = _path_key(payload.get("path"))
        if one:
            paths = [one]
    if paths:
        return f"{action}|" + "|".join(sorted(paths))
    return ""


def merge_request_key(space: str, keep_id: int) -> str:
    """Return the stable key for one duplicate merge.

    Args:
        space: Library space name.
        keep_id: Asset id the DJ keeps.

    Returns:
        ``merge``, the space, and the kept id.
    """
    return f"merge|{space}|{int(keep_id)}"


def has_rules() -> bool:
    """Return whether this library has a left-alone crate or folder.

    Returns:
        False when both lists are empty. Callers then skip the library read.
    """
    saved = _rules()
    return bool(saved["crates"] or saved["folders"])


def saved_crate_ids() -> set[int]:
    """Return left-alone crate ids for this library.

    Returns:
        A set of positive crate ids. Empty when none are saved.
    """
    return set(_rules()["crates"])


def saved_folders() -> list[str]:
    """Return left-alone folder paths for this library.

    Returns:
        Absolute folder paths. Empty when none are saved.
    """
    return list(_rules()["folders"])


def held_flags(items: Sequence[tuple[str, Sequence[int]]]) -> list[bool]:
    """Return whether each file change is left alone.

    Args:
        items: Source path and the asset ids on that path.

    Returns:
        One flag per item. A path inside a left-alone folder, or an asset
        in a left-alone crate, is true. A relative path does not match a folder.
    """
    saved = _rules()
    if not saved["crates"] and not saved["folders"]:
        return [False for _item in items]
    crate_map: dict[int, set[int]] = {}
    if saved["crates"]:
        ids: list[int] = []
        for _path, assets in items:
            ids.extend(int(asset) for asset in assets)
        crate_map = _crate_ids(ids)
    alone = set(saved["crates"])
    flags: list[bool] = []
    for path, assets in items:
        held = path_left_alone(path, saved["folders"])
        if not held and alone:
            held = any(crate in alone for asset in assets for crate in crate_map.get(int(asset), ()))
        flags.append(held)
    return flags


def row_held(
    row: Mapping[str, object],
    conn: object,
    crates: set[int],
    folders: Sequence[str],
) -> bool:
    """Return whether one duplicate row is left alone.

    Args:
        row: Asset row with ``id`` and a stored path.
        conn: Open read connection.
        crates: Left-alone crate ids.
        folders: Left-alone folder paths.

    Returns:
        True when the stored path is inside a left-alone folder, or the
        row sits in a left-alone crate. A relative path is resolved the
        same way the library finds the file. The space root does not count.
        Stored members of a smart crate do.
    """
    path = _absolute_stored(row)
    if path and path_left_alone(path, folders):
        return True
    if not crates:
        return False
    asset_id = row.get("id")
    if isinstance(asset_id, bool) or not isinstance(asset_id, int):
        return False
    for crate in library._asset_crates(conn, asset_id):  # type: ignore[arg-type]
        if int(crate["type"]) == 0:
            continue
        if int(crate["crate_id"]) in crates:
            return True
    return False


def path_left_alone(path: str, folders: Sequence[str]) -> bool:
    """Return whether a path sits inside a left-alone folder.

    Args:
        path: File path. A relative path is never inside a folder.
        folders: Absolute folder paths.

    Returns:
        True when ``path`` resolves under one of those folders.
    """
    raw = Path(path)
    if not path or not raw.is_absolute():
        return False
    try:
        resolved = raw.resolve()
    except OSError:
        return False
    for folder in folders:
        root = Path(folder)
        if not root.is_absolute():
            continue
        try:
            resolved.relative_to(root.resolve())
        except (OSError, ValueError):
            continue
        return True
    return False


def status() -> dict[str, object]:
    """Return left-alone rules and sample receipts for this library.

    Returns:
        ``left_alone`` crates and folders, and public sample rows.
        Remaining pairs and fingerprints stay off this list.
    """
    with _LOCK:
        rules = _copy_rules(_read_left())
        runs = [_public_run(item) for item in _run_items(_read_runs())]
    return {"left_alone": rules, "runs": runs}


def get(item_id: str) -> dict[str, object] | None:
    """Return one sample row, including the pairs the full run still owes.

    Args:
        item_id: Id from :func:`status`.

    Returns:
        A copy of the row, or None when this library has no such id.
    """
    with _LOCK:
        for item in _run_items(_read_runs()):
            if item.get("id") == item_id:
                return _copy_run(item)
        return None


def open_for(request_key: str) -> dict[str, object] | None:
    """Return the open sample or finished run for one request key.

    Args:
        request_key: Key from :func:`file_request_key` or :func:`merge_request_key`.

    Returns:
        The newest matching row, including private fields. A path-list key
        matches ``sample`` or ``full``. A crate-scoped rename matches only
        ``sample``, so a later run of that crate is not blocked after accept.
        None when the key is empty or unused.
    """
    if not request_key:
        return None
    statuses = {"sample", "full"}
    if request_key.startswith("rename_from_tags|crate:"):
        statuses = {"sample"}
    with _LOCK:
        match = None
        for item in _run_items(_read_runs()):
            if item.get("request_key") == request_key and item.get("status") in statuses:
                match = item
        if match is None:
            return None
        return _copy_run(match)


def remember(
    *,
    tool: str,
    request_key: str,
    snapshot_id: str,
    finger: object,
    changed: list[object],
    left_alone: list[object],
    remaining: list[object] | None = None,
    remaining_ids: list[int] | None = None,
    keep_id: int | None = None,
    space: str | None = None,
    delete_files: bool = False,
) -> str:
    """Store a sample receipt and replace an older row with the same key.

    Args:
        tool: ``rename_from_tags``, ``move``, ``move_folder``, or ``merge``.
        request_key: Stable key for a later confirm of the same request.
        snapshot_id: Pre-write snapshot of the sample.
        finger: Fingerprint taken after the sample committed.
        changed: Public receipt of what the sample wrote.
        left_alone: Items listed and not written.
        remaining: Exact file pairs the full run still owes.
        remaining_ids: Duplicate ids the full merge still owes.
        keep_id: Asset id a merge keeps.
        space: Space a merge belongs to.
        delete_files: Whether the sample moved audio to the trash.

    Returns:
        The new sample id.

    Raises:
        library.LibraryError: If the snapshot id is empty.
        OSError: If the store cannot be replaced.
    """
    if not isinstance(snapshot_id, str) or not snapshot_id:
        raise library.LibraryError(STALE, 409)
    row: dict[str, object] = {
        "id": uuid.uuid4().hex,
        "tool": tool,
        "status": "sample",
        "request_key": request_key,
        "snapshot_id": snapshot_id,
        "remainder_snapshot_id": "",
        "fingerprint": finger if isinstance(finger, dict) else {},
        "changed": list(changed),
        "left_alone": list(left_alone),
        "remaining": list(remaining or []),
        "remaining_ids": [int(item) for item in (remaining_ids or [])],
        "remaining_count": len(remaining if remaining is not None else (remaining_ids or [])),
        "delete_files": bool(delete_files),
    }
    if keep_id is not None:
        row["keep_id"] = int(keep_id)
    if space is not None:
        row["space"] = space
    with _LOCK:
        store = _read_runs()
        current = [item for item in _run_items(store) if item.get("request_key") != request_key]
        current.append(row)
        _save_runs(store, current)
    return str(row["id"])


def complete(item_id: str, remainder_snapshot_id: str | None, finger: object) -> None:
    """Mark a sample finished and remember the full-run snapshot.

    Args:
        item_id: Sample id.
        remainder_snapshot_id: Snapshot taken before the rest of the run.
            None when the rest was already empty.
        finger: Fingerprint taken after the full run, or the sample
            fingerprint when nothing more was written.

    Raises:
        library.LibraryError: If the id is missing or is not an open sample.
        OSError: If the store cannot be replaced.
    """
    with _LOCK:
        store = _read_runs()
        current = _run_items(store)
        found = None
        for item in current:
            if item.get("id") == item_id:
                found = item
                break
        if found is None or found.get("status") != "sample":
            raise library.LibraryError(MISSING, 404)
        found["status"] = "full"
        found["remainder_snapshot_id"] = remainder_snapshot_id or ""
        found["fingerprint"] = finger if isinstance(finger, dict) else {}
        found["remaining"] = []
        found["remaining_ids"] = []
        found["remaining_count"] = 0
        _save_runs(store, current)


def drop(item_id: str) -> None:
    """Remove one sample row.

    Args:
        item_id: Sample id. A missing id leaves the list.

    Raises:
        OSError: If the store cannot be replaced.
    """
    with _LOCK:
        store = _read_runs()
        current = _run_items(store)
        kept = [item for item in current if item.get("id") != item_id]
        if len(kept) == len(current):
            return
        _save_runs(store, kept)


def update(payload: Mapping[str, object]) -> dict[str, object]:
    """Save a left-alone choice or return the current list.

    Args:
        payload: ``action`` of ``list``, ``leave-crate``, or ``leave-folder``.

    Returns:
        :func:`status`.

    Raises:
        library.LibraryError: If the action or the id is not valid.
    """
    action = payload.get("action") or "list"
    if action == "list":
        return status()
    if action == "leave-crate":
        _leave_crate(payload.get("crate_id"), payload.get("leave") is not False)
        return status()
    if action == "leave-folder":
        _leave_folder(payload.get("path"), payload.get("leave") is not False)
        return status()
    raise library.LibraryError(INVALID)


def restore(payload: Mapping[str, object]) -> dict[str, object]:
    """Put a sample snapshot back, and the full-run snapshot first when it exists.

    A library change after the last write is refused until ``overwrite`` is true.
    The confirm on this call is that confirmation. The row is removed only
    after both restores return.

    Args:
        payload: ``id`` or ``sample_id``, ``confirm`` true, and ``overwrite``
            true when the library changed after that write.

    Returns:
        ``ok``, ``restored``, and the current :func:`status`.

    Raises:
        library.LibraryError: If confirm is missing, the id is gone, or a
            later change would be overwritten.
    """
    if payload.get("confirm") is not True:
        raise library.LibraryError("Confirm the change before it is saved.")
    item_id = str(payload.get("id") or payload.get("sample_id") or "")
    row = get(item_id)
    if row is None:
        raise library.LibraryError(MISSING, 404)
    if not same_fingerprint(fingerprint(), row.get("fingerprint")) and payload.get("overwrite") is not True:
        raise library.LibraryError(unfinished_writes.LATER, 409)
    import safe_write

    target = str(row.get("tool") or "sample")
    remainder = row.get("remainder_snapshot_id")
    if isinstance(remainder, str) and remainder:
        safe_write.undo_preimage(remainder, operation="sample-restore", target=target)
    safe_write.undo_preimage(str(row.get("snapshot_id") or ""), operation="sample-restore", target=target)
    drop(item_id)
    body = status()
    body["ok"] = True
    body["restored"] = True
    return body


def held_files(row: Mapping[str, object]) -> dict[str, object]:
    """Return a file dialog body for a sample that is already saved.

    Args:
        row: Stored sample or finished run.

    Returns:
        A confirm-shaped body. ``wrote`` is false. Nothing new is listed
        as a change beyond the saved receipt.
    """
    status_name = str(row.get("status") or "")
    changed = row.get("changed") if isinstance(row.get("changed"), list) else []
    changes: list[dict[str, object]] = []
    for item in changed:
        if not isinstance(item, dict):
            continue
        assets = item.get("assets") if isinstance(item.get("assets"), list) else []
        changes.append(
            {
                "from": str(item.get("from") or ""),
                "to": str(item.get("to") or ""),
                "effect": "move",
                "assets": list(assets),
                "crates": [],
                "spaces": [],
                "missing": False,
            }
        )
    return {
        "ok": True,
        "wrote": False,
        "action": row.get("tool"),
        "needs_confirm": False,
        "summary": HELD if status_name == "sample" else FINISHED,
        "error": None,
        "changes": changes,
        "more": 0,
        "count": len(changes),
        "warnings": [],
        "warning": None,
        "cues": None,
        "browse": None,
        "skipped": [],
        "stems": {"files": [], "file_count": 0, "crates": [], "crate_entries": 0},
        "unfinished": [],
        "preview": False,
        "sample": status_name == "sample",
        "full_locked": status_name == "sample",
        "sample_id": row.get("id"),
        "left_alone": list(row.get("left_alone") or []) if isinstance(row.get("left_alone"), list) else [],
        "remaining_count": int(row.get("remaining_count") or 0),
    }


def held_merge(row: Mapping[str, object]) -> dict[str, object]:
    """Return a merge dialog body for a sample that is already saved.

    Args:
        row: Stored sample or finished run.

    Returns:
        A merge-shaped body. ``wrote`` is false.
    """
    status_name = str(row.get("status") or "")
    changed = row.get("changed") if isinstance(row.get("changed"), list) else []
    return {
        "ok": True,
        "wrote": False,
        "preview": False,
        "keep_id": row.get("keep_id"),
        "space": row.get("space"),
        "remove_ids": list(changed),
        "kept": {},
        "removed": [],
        "crates_added": [],
        "crates_kept": [],
        "spaces_added": [],
        "fields": [],
        "history_entries": 0,
        "history_repointed": False,
        "cue_warning": None,
        "cue_copy": None,
        "files": [],
        "warning": None,
        "summary": HELD if status_name == "sample" else FINISHED,
        "sample": status_name == "sample",
        "full_locked": status_name == "sample",
        "sample_id": row.get("id"),
        "left_alone": list(row.get("left_alone") or []) if isinstance(row.get("left_alone"), list) else [],
        "remaining_count": int(row.get("remaining_count") or 0),
        "stems": {"trashed": [], "crate_entries": 0},
    }


def _leave_crate(crate_id: object, leave: bool) -> None:
    """Add or remove one left-alone crate id.

    Args:
        crate_id: Positive crate id. A boolean is refused.
        leave: True adds the crate. False removes it.

    Raises:
        library.LibraryError: If the id is not a positive integer.
        OSError: If the store cannot be replaced.
    """
    if isinstance(crate_id, bool) or not isinstance(crate_id, int) or crate_id <= 0:
        raise library.LibraryError(INVALID)
    with _LOCK:
        store = _read_left()
        rules = _library_rules(store)
        crates = [int(item) for item in rules["crates"] if int(item) != crate_id]
        if leave:
            crates.append(crate_id)
        rules["crates"] = crates
        _save_left(store, rules)


def _leave_folder(path: object, leave: bool) -> None:
    """Add or remove one left-alone folder.

    Args:
        path: Absolute folder path. A shortcut is refused.
        leave: True adds the folder. False removes it.

    Raises:
        library.LibraryError: If the path is not an absolute folder.
        OSError: If the store cannot be replaced.
    """
    if not isinstance(path, str) or not path or not Path(path).is_absolute():
        raise library.LibraryError(CHOOSE_FOLDER)
    folder = Path(path)
    if folder.is_symlink():
        raise library.LibraryError(SHORTCUT)
    if leave and not folder.is_dir():
        raise library.LibraryError(CHOOSE_FOLDER)
    stored = str(folder.resolve()) if leave else str(folder)
    with _LOCK:
        store = _read_left()
        rules = _library_rules(store)
        folders = [item for item in rules["folders"] if Path(item) != Path(stored) and Path(item).resolve() != Path(stored)]
        if leave:
            folders.append(stored)
        rules["folders"] = folders
        _save_left(store, rules)


def _rules() -> dict[str, list[int] | list[str]]:
    """Return a detached copy of this library's left-alone rules.

    Returns:
        ``crates`` and ``folders``.
    """
    with _LOCK:
        return _copy_rules(_read_left())


def _crate_ids(asset_ids: Sequence[int]) -> dict[int, set[int]]:
    """Return crate ids for each asset.

    Args:
        asset_ids: Asset ids. The space root is skipped. A smart crate's
        stored members count. Smart-rule evaluation is not invented.

    Returns:
        Asset id to crate ids. An empty input does not open the library.
    """
    unique = [int(item) for item in asset_ids if isinstance(item, int) and not isinstance(item, bool)]
    found: dict[int, set[int]] = {}
    if not unique:
        return found
    with closing(library.read_conn()) as conn:
        for asset_id in unique:
            crates = found.setdefault(asset_id, set())
            for crate in library._asset_crates(conn, asset_id):
                if int(crate["type"]) == 0:
                    continue
                crates.add(int(crate["crate_id"]))
    return found


def _absolute_stored(row: Mapping[str, object]) -> str:
    """Return an absolute stored path, or an empty string.

    Args:
        row: Asset row.

    Returns:
        ``portable_id`` or ``file_path`` when that string is already
        absolute. A relative id is resolved the same way the library
        finds the file (home, then filesystem root), not against the
        current directory.
    """
    for key in ("portable_id", "file_path"):
        raw = row.get(key)
        if not isinstance(raw, str) or not raw:
            continue
        if Path(raw).is_absolute():
            return raw
        resolved = library._resolved(raw)
        if resolved and Path(resolved).is_absolute():
            return resolved
    return ""


def _path_key(item: object) -> str:
    """Return a path string without resolving it.

    Args:
        item: JSON path.

    Returns:
        ``str(Path(item))``, or an empty string when the value is not a path.
    """
    if not isinstance(item, str) or not item or "\x00" in item:
        return ""
    return str(Path(item))


def _path_list(value: object) -> list[str]:
    """Return path strings from a JSON list.

    Args:
        value: ``paths`` field.

    Returns:
        Non-empty path strings. Anything else is dropped.
    """
    if not isinstance(value, list):
        return []
    found: list[str] = []
    for item in value:
        key = _path_key(item)
        if key:
            found.append(key)
    return found


def _public_run(item: Mapping[str, object]) -> dict[str, object]:
    """Return the sample fields the page is allowed to see.

    Args:
        item: Stored row.

    Returns:
        Public fields, plus ``keep_id`` and ``space`` when a merge stored them.
    """
    shown = {key: item.get(key) for key in _PUBLIC}
    if "keep_id" in item:
        shown["keep_id"] = item.get("keep_id")
    if "space" in item:
        shown["space"] = item.get("space")
    return shown


def _copy_run(item: Mapping[str, object]) -> dict[str, object]:
    """Return a detached copy of a sample row.

    Args:
        item: Stored row.

    Returns:
        A copy. Nested lists and the fingerprint are copied too.
    """
    copied = dict(item)
    for key in ("changed", "left_alone", "remaining", "remaining_ids"):
        value = copied.get(key)
        if isinstance(value, list):
            copied[key] = [dict(entry) if isinstance(entry, dict) else entry for entry in value]
    finger = copied.get("fingerprint")
    if isinstance(finger, dict):
        copied["fingerprint"] = dict(finger)
    return copied


def _copy_rules(store: Mapping[str, object]) -> dict[str, list[int] | list[str]]:
    """Return this library's crates and folders.

    Args:
        store: Parsed ``left-alone.json``.

    Returns:
        Integer crate ids and folder strings.
    """
    rules = _library_rules(store)
    return {"crates": list(rules["crates"]), "folders": list(rules["folders"])}


def _library_rules(store: Mapping[str, object]) -> dict[str, list[int] | list[str]]:
    """Return the raw rule lists for this library.

    Args:
        store: Parsed ``left-alone.json``.

    Returns:
        ``crates`` and ``folders``. Malformed entries are dropped.
    """
    raw = store.get(_library_key())
    rec = raw if isinstance(raw, dict) else {}
    crates: list[int] = []
    folders: list[str] = []
    for item in rec.get("crates") or []:
        if isinstance(item, int) and not isinstance(item, bool) and item > 0:
            crates.append(item)
    for item in rec.get("folders") or []:
        if isinstance(item, str) and item:
            folders.append(item)
    return {"crates": crates, "folders": folders}


def _run_items(store: Mapping[str, object]) -> list[dict[str, object]]:
    """Return this library's sample rows.

    Args:
        store: Parsed ``sample-runs.json``.

    Returns:
        Dict rows. Anything else is dropped.
    """
    raw = store.get(_library_key())
    rec = raw if isinstance(raw, dict) else {}
    items = rec.get("items")
    if not isinstance(items, list):
        return []
    return [item for item in items if isinstance(item, dict)]


def _save_runs(store: dict[str, object], items: list[dict[str, object]]) -> None:
    """Replace this library's sample rows.

    Args:
        store: All libraries.
        items: Rows to keep.

    Raises:
        OSError: If the store cannot be replaced.
    """
    store[_library_key()] = {"items": items}
    _write_store(_RUN_NAME, ".sample-runs-", store)


def _save_left(store: dict[str, object], rules: Mapping[str, list[int] | list[str]]) -> None:
    """Replace this library's left-alone rules.

    Args:
        store: All libraries.
        rules: Crates and folders to keep.

    Raises:
        OSError: If the store cannot be replaced.
    """
    store[_library_key()] = {"crates": list(rules["crates"]), "folders": list(rules["folders"])}
    _write_store(_LEFT_NAME, ".left-alone-", store)


def _library_key() -> str:
    """Return the resolved library path used as the store key.

    Returns:
        ``library.MASTER`` resolved to a string.
    """
    return str(Path(library.MASTER).resolve())


def _read_left() -> dict[str, object]:
    """Read every library's left-alone rules.

    Returns:
        Object keyed by library path. A missing file is empty.
    """
    return _read_store(_LEFT_NAME)


def _read_runs() -> dict[str, object]:
    """Read every library's sample rows.

    Returns:
        Object keyed by library path. A missing file is empty.
    """
    return _read_store(_RUN_NAME)


def _read_store(name: str) -> dict[str, object]:
    """Read one JSON store. A missing or damaged file is empty.

    Args:
        name: File name beside settings.

    Returns:
        Object keyed by library path.
    """
    try:
        data = json.loads((app_config.config_dir() / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(key): value for key, value in data.items() if isinstance(value, dict)}


def _write_store(name: str, prefix: str, data: Mapping[str, object]) -> None:
    """Replace one JSON store in one step.

    Args:
        name: File name beside settings.
        prefix: Temporary-file prefix.
        data: All library records.

    Raises:
        OSError: If the file cannot be replaced.
    """
    path = app_config.config_dir() / name
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp = tempfile.mkstemp(prefix=prefix, suffix=".json", dir=path.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            json.dump(data, out, indent=2, sort_keys=True, ensure_ascii=False)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise
