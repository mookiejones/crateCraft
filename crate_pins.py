"""Pinned crates for quick jumps on a gig night (#545).

The pin list lives in ``crate-pins.json`` beside ``settings.json``. It is a
UI preference: pinning or unpinning never opens ``master.sqlite``, never
writes a ``.crate`` file, and never renames or deletes a crate.

Pins are kept per library file and per space. Each pin remembers the crate
id, its added time, and the name it had when it was pinned. The page drops a
pin whose crate id is gone, or whose added time no longer matches, so a crate
id that Serato reused for another crate is not mistaken for the pinned one.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from collections.abc import Mapping
from pathlib import Path

import library

logger = logging.getLogger("serato.library.crate_pins")

PINS_NAME = "crate-pins.json"
PIN_LIMIT = 50
NAME_LIMIT = 512
INVALID = "That request is not valid."
SAVE_FAILED = "The pinned crates could not be saved."
TOO_MANY = "That is the most crates that can be pinned."

_lock = threading.Lock()

Pin = dict[str, object]


def pins_path() -> Path:
    """Return the pin file beside settings.

    Returns:
        ``crate-pins.json``. The file is not created.
    """
    import app_config

    return app_config.config_dir() / PINS_NAME


def _library_key() -> str:
    """Key pins by the open library file.

    Returns:
        The resolved path of ``library.MASTER``. The file is not opened.
    """
    return str(Path(library.MASTER).resolve())


def _clean_pin(raw: object) -> Pin | None:
    """Return one stored pin, or None when it is damaged.

    Args:
        raw: One list entry read from the file.

    Returns:
        ``id``, ``added`` (int or None), and ``name``.
    """
    if not isinstance(raw, Mapping):
        return None
    crate_id = raw.get("id")
    if isinstance(crate_id, bool) or not isinstance(crate_id, int) or crate_id < 1:
        return None
    added = raw.get("added")
    if isinstance(added, bool) or not isinstance(added, int):
        added = None
    name = raw.get("name")
    if not isinstance(name, str):
        name = ""
    return {"id": crate_id, "added": added, "name": name[:NAME_LIMIT]}


def _read_store() -> dict[str, dict[str, list[Pin]]]:
    """Read every library's pins.

    A missing or damaged file reads as empty and is not rewritten.

    Returns:
        Library key, then space, then pins in pinned order.
    """
    try:
        data = json.loads(pins_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    libraries = data.get("libraries")
    if not isinstance(libraries, dict):
        return {}
    store: dict[str, dict[str, list[Pin]]] = {}
    for key, spaces in libraries.items():
        if not isinstance(key, str) or not isinstance(spaces, dict):
            continue
        kept: dict[str, list[Pin]] = {}
        for space, raw_pins in spaces.items():
            if not isinstance(space, str) or not isinstance(raw_pins, list):
                continue
            pins: list[Pin] = []
            seen: set[int] = set()
            for raw in raw_pins:
                pin = _clean_pin(raw)
                if pin is None:
                    continue
                pin_id = pin["id"]
                if not isinstance(pin_id, int) or pin_id in seen:
                    continue
                seen.add(pin_id)
                pins.append(pin)
            kept[space] = pins[:PIN_LIMIT]
        store[key] = kept
    return store


def _write_store(store: Mapping[str, Mapping[str, list[Pin]]]) -> None:
    """Replace the pin file beside settings.

    Args:
        store: Every library's pins. Empty spaces and libraries are dropped.

    Raises:
        LibraryError: If the file cannot be replaced.
    """
    libraries: dict[str, dict[str, list[Pin]]] = {}
    for key, spaces in store.items():
        kept = {space: list(pins) for space, pins in spaces.items() if pins}
        if kept:
            libraries[key] = kept
    path = pins_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps({"version": 1, "libraries": libraries}, indent=2, sort_keys=True) + "\n"
        temporary = path.with_suffix(".json.tmp")
        temporary.write_text(text, encoding="utf-8")
        os.replace(temporary, path)
    except OSError:
        logger.exception("Crate pin file failed")
        raise library.LibraryError(SAVE_FAILED, 500) from None


def report(space: str) -> dict[str, object]:
    """Return the pins for one space of the open library.

    Does not open the library database.

    Args:
        space: Serato space name.

    Returns:
        ``space`` and ``pins`` in pinned order.
    """
    with _lock:
        pins = _read_store().get(_library_key(), {}).get(space, [])
    return {"space": space, "pins": [dict(pin) for pin in pins]}


def _crate_id(payload: Mapping[str, object]) -> int:
    value = payload.get("id")
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise library.LibraryError(INVALID)
    return value


def update(payload: Mapping[str, object], space: str) -> dict[str, object]:
    """Pin or unpin one crate, then return the space's pins.

    ``pin`` with an id already pinned refreshes its name and added time and
    keeps its place. ``unpin`` of an id that is not pinned is not an error,
    so a stale pin can always be removed. Nothing in Serato is written.

    Args:
        payload: ``action`` ``pin`` or ``unpin`` and integer ``id``. ``pin``
            also takes integer ``added`` (or null) and string ``name``.
        space: Serato space name, already checked by the caller.

    Returns:
        The same object as :func:`report`.

    Raises:
        LibraryError: The request is not valid, too many crates are pinned,
            or the file could not be saved. Nothing is written on a refusal.
    """
    action = payload.get("action")
    if action not in {"pin", "unpin"}:
        raise library.LibraryError(INVALID)
    crate_id = _crate_id(payload)
    pin: Pin | None = None
    if action == "pin":
        added = payload.get("added")
        if added is not None and (isinstance(added, bool) or not isinstance(added, int)):
            raise library.LibraryError(INVALID)
        name = payload.get("name", "")
        if not isinstance(name, str) or "\x00" in name or len(name) > NAME_LIMIT:
            raise library.LibraryError(INVALID)
        pin = {"id": crate_id, "added": added, "name": name}
    with _lock:
        store = _read_store()
        key = _library_key()
        spaces = store.setdefault(key, {})
        pins = list(spaces.get(space, []))
        index = next((at for at, item in enumerate(pins) if item["id"] == crate_id), None)
        if pin is not None:
            if index is not None:
                pins[index] = pin
            else:
                if len(pins) >= PIN_LIMIT:
                    raise library.LibraryError(TOO_MANY)
                pins.append(pin)
        elif index is not None:
            del pins[index]
        else:
            return {"space": space, "pins": [dict(item) for item in pins]}
        spaces[space] = pins
        _write_store(store)
    return {"space": space, "pins": [dict(item) for item in pins]}
