"""Remember file writes that did not finish.

The list lives in ``unfinished-writes.json`` beside ``settings.json``, keyed
by the library file. It is never inside the Serato folder. A failed file
stays in the list until Retry or Restore. The store does not open the
library and does not move audio.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import uuid
from collections.abc import Mapping
from pathlib import Path

import app_config
import library

STORE_NAME = "unfinished-writes.json"
LATER = "A later change is not overwritten until you confirm."
MISSING = "That unfinished write is not in the list."

_LOCK = threading.Lock()
_PUBLIC = ("id", "file", "attempted", "reason", "action", "snapshot_id")


def fingerprint() -> dict[str, object]:
    """Return size and mtime for the master database and its wal.

    Returns:
        ``master`` and ``wal``. A missing file is None. This does not open
        the database.
    """
    master = Path(library.MASTER)
    return {"master": _stat(master), "wal": _stat(Path(str(master) + "-wal"))}


def same_fingerprint(left: object, right: object) -> bool:
    """Return whether two fingerprints name the same database bytes.

    Args:
        left: A fingerprint from :func:`fingerprint`, or a stored copy.
        right: The other fingerprint.

    Returns:
        True when both sides are well-formed and equal. A missing
        fingerprint, or a malformed pair, is not a match. A missing wal
        is a match when both sides omit it.
    """
    a = _norm(left)
    b = _norm(right)
    if a is None or b is None:
        return False
    return a == b


def public_list() -> list[dict[str, object]]:
    """Return unfinished writes for this library.

    Returns:
        Rows the page can show. Retry payloads and fingerprints stay off
        this list.
    """
    with _LOCK:
        rows = _items(_read_store())
        return [_public_row(item) for item in rows]


def get(item_id: str) -> dict[str, object] | None:
    """Return one stored row, including its retry payload.

    Args:
        item_id: Id from :func:`public_list`.

    Returns:
        A copy of the row, or None when this library has no such id.
    """
    with _LOCK:
        for item in _items(_read_store()):
            if item.get("id") == item_id:
                return _copy_row(item)
        return None


def record(rows: list[Mapping[str, object]], finger: object) -> None:
    """Append unfinished writes for this library.

    Args:
        rows: File, attempted write, reason, action, retry payload, and
            snapshot id. An empty snapshot id is skipped.
        finger: Fingerprint taken after the batch committed.

    Raises:
        OSError: If the store cannot be replaced.
    """
    import error_codes

    if not rows:
        return
    with _LOCK:
        store = _read_store()
        current = _items(store)
        added = False
        for row in rows:
            snapshot_id = row.get("snapshot_id")
            file = row.get("file")
            if not isinstance(snapshot_id, str) or not snapshot_id:
                continue
            if not isinstance(file, str) or not file:
                continue
            item: dict[str, object] = {
                "id": uuid.uuid4().hex,
                "file": file,
                "attempted": str(row.get("attempted") or ""),
                "reason": str(row.get("reason") or ""),
                "action": str(row.get("action") or ""),
                "retry": dict(row["retry"]) if isinstance(row.get("retry"), dict) else {},
                "snapshot_id": snapshot_id,
                "fingerprint": finger,
            }
            code = error_codes.code_for(item["reason"])
            if code:
                item["code"] = code
            current.append(item)
            added = True
        if not added:
            return
        _save_items(store, current)


def drop(item_id: str) -> None:
    """Remove one unfinished write.

    Args:
        item_id: Id from :func:`public_list`. A missing id leaves the list.

    Raises:
        OSError: If the store cannot be replaced.
    """
    with _LOCK:
        store = _read_store()
        current = _items(store)
        kept = [item for item in current if item.get("id") != item_id]
        if len(kept) == len(current):
            return
        _save_items(store, kept)


def drop_snapshot(snapshot_id: str) -> None:
    """Remove every unfinished write that shares one snapshot.

    Args:
        snapshot_id: Pre-write snapshot id. An empty id removes nothing.

    Raises:
        OSError: If the store cannot be replaced.
    """
    if not snapshot_id:
        return
    with _LOCK:
        store = _read_store()
        current = _items(store)
        kept = [item for item in current if item.get("snapshot_id") != snapshot_id]
        if len(kept) == len(current):
            return
        _save_items(store, kept)


def _public_row(item: Mapping[str, object]) -> dict[str, object]:
    """Return the fields the page is allowed to see.

    Args:
        item: Stored row.

    Returns:
        The public fields, plus ``code`` when one was stored.
    """
    shown = {key: item.get(key) for key in _PUBLIC}
    code = item.get("code")
    if isinstance(code, str):
        shown["code"] = code
    return shown


def _copy_row(item: Mapping[str, object]) -> dict[str, object]:
    """Return a detached copy of a stored row.

    Args:
        item: Stored row.

    Returns:
        A copy. Nested retry and fingerprint dicts are copied too.
    """
    copied = dict(item)
    retry = copied.get("retry")
    if isinstance(retry, dict):
        copied["retry"] = dict(retry)
    finger = copied.get("fingerprint")
    if isinstance(finger, dict):
        copied["fingerprint"] = dict(finger)
    return copied


def _items(store: Mapping[str, object]) -> list[dict[str, object]]:
    """Return this library's stored rows.

    Args:
        store: Parsed ``unfinished-writes.json``.

    Returns:
        Dict rows. Anything else is dropped.
    """
    raw = store.get(_library_key())
    rec = raw if isinstance(raw, dict) else {}
    items = rec.get("items")
    if not isinstance(items, list):
        return []
    return [item for item in items if isinstance(item, dict)]


def _save_items(store: dict[str, object], items: list[dict[str, object]]) -> None:
    """Replace this library's rows.

    Args:
        store: All libraries.
        items: Rows to keep.

    Raises:
        OSError: If the store cannot be replaced.
    """
    store[_library_key()] = {"items": items}
    _write_store(store)


def _library_key() -> str:
    """Return the resolved library path used as the store key.

    Returns:
        ``library.MASTER`` resolved to a string.
    """
    return str(Path(library.MASTER).resolve())


def _stat(path: Path) -> list[int] | None:
    """Return size and mtime, or None when the file is missing.

    Args:
        path: File to stat. A shortcut is treated as missing.

    Returns:
        ``[size, mtime_ns]``, or None.
    """
    if path.is_symlink() or not path.is_file():
        return None
    st = path.stat()
    return [st.st_size, st.st_mtime_ns]


def _norm(value: object) -> dict[str, list[int] | None] | None:
    """Return a fingerprint both sides can compare.

    Args:
        value: Stored or fresh fingerprint.

    Returns:
        ``master`` and ``wal`` pairs, or None when the value is missing
        or a pair is malformed. A bool is malformed.
    """
    if not isinstance(value, dict):
        return None
    try:
        master = _pair(value.get("master"))
        wal = _pair(value.get("wal"))
    except ValueError:
        return None
    return {"master": master, "wal": wal}


def _pair(value: object) -> list[int] | None:
    """Return one size and mtime pair.

    Args:
        value: None, or a two-int list.

    Returns:
        The pair, or None when the file was missing.

    Raises:
        ValueError: If the value is not None and not two ints.
    """
    if value is None:
        return None
    if isinstance(value, list) and len(value) == 2:
        size, mtime = value
        if (
            isinstance(size, int)
            and not isinstance(size, bool)
            and isinstance(mtime, int)
            and not isinstance(mtime, bool)
        ):
            return [int(size), int(mtime)]
    raise ValueError(value)


def _store_path() -> Path:
    """Return ``unfinished-writes.json`` beside ``settings.json``.

    Returns:
        A path under :func:`app_config.config_dir`. Not inside the Serato folder.
    """
    return app_config.config_dir() / STORE_NAME


def _read_store() -> dict[str, object]:
    """Read every library's list. A missing or damaged file is empty.

    Returns:
        Object keyed by library path.
    """
    try:
        data = json.loads(_store_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(key): value for key, value in data.items() if isinstance(value, dict)}


def _write_store(data: Mapping[str, object]) -> None:
    """Replace ``unfinished-writes.json`` in one step.

    Args:
        data: All library records.

    Raises:
        OSError: If the file cannot be replaced.
    """
    path = _store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp = tempfile.mkstemp(prefix=".unfinished-writes-", suffix=".json", dir=path.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            json.dump(data, out, indent=2, sort_keys=True, ensure_ascii=False)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise
