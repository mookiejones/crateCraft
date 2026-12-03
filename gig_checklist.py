"""Gig checklist that ticks itself from checks already saved on this computer.

Week-out, day-before, and tonight steps are one list. A step ticks only
when a saved result says it passed. Stale stick writes ``stick-checks.json``.
Stick check writes ``stick-health.json``. Prep for gig writes
``prep-runs.json``. This module reads those files and the stick-backup
memory. It does not import ``stale_stick``, and it does not run those
checks again.

Manual steps (confirm the decks, pack a spare stick) are the only ones a
person can tick. Notes stay in ``gig-checklist.json`` beside settings.
Nothing here writes the Serato library, a stick, or a format of a drive.
There is no network call, and no audio is decoded.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import app_config
import library
import stick_backup

STORE_NAME = "gig-checklist.json"
STALE_NAME = "stick-checks.json"
HEALTH_NAME = "stick-health.json"
PREP_NAME = "prep-runs.json"
NOTE_LIMIT = 240
PATH_LIMIT = 4096
_WHEN = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
_COVERAGE = ("export_pdb", "onelibrary", "serato")

AUTO = "That step is filled in by a check."
UNKNOWN = "That checklist step is not on this list."
NOTE = "That note is too long."
SAVE = "That checklist change could not be saved."

# id, phase, kind. Order is the order the page walks.
ITEMS: tuple[tuple[str, str, str], ...] = (
    ("backup", "week", "auto"),
    ("export", "day", "auto"),
    ("read_back", "day", "auto"),
    ("second", "day", "auto"),
    ("prep", "day", "auto"),
    ("decks", "tonight", "manual"),
    ("spare", "tonight", "manual"),
)
_IDS = {item[0] for item in ITEMS}
_KINDS = {item[0]: item[2] for item in ITEMS}
_PHASES = {item[0]: item[1] for item in ITEMS}
_VIEWS = {
    "backup": "portable",
    "export": "stale",
    "read_back": "stick",
    "second": "stale",
    "prep": "prep",
    "decks": "",
    "spare": "",
}


def report(stick: str = "", second: str = "") -> dict[str, object]:
    """Build the checklist from saved results and manual ticks.

    Args:
        stick: Stick the auto steps follow. Empty leaves those steps open.
        second: A different stick for the match step. Empty leaves it open.

    Returns:
        Phases, a readiness count, and the next open step. ``writes`` is
        false. Unverified steps are ``open``, never ``done``.
    """
    primary = _path(stick)
    other = _path(second)
    manual = _load_manual()
    notes = manual["notes"]
    ticks = manual["ticks"]
    stale = _reports(STALE_NAME, "reports")
    health = _reports(HEALTH_NAME, "reports")
    preps = _reports(PREP_NAME, "runs")
    backup = _backup(primary)
    export_row = _match_stick(stale, primary)
    health_row = _match_stick(health, primary)
    second_row = _match_stick(stale, other)
    prep_row = _match_dest(preps, primary)
    built = [
        _item(
            "backup",
            _backup_status(backup),
            notes,
            checked_at=_when(backup.get("at") if backup else None),
            dest_name=_dest_name(backup.get("dest") if backup else None),
        ),
        _item("export", _export_status(export_row), notes, **_export_fields(export_row)),
        _item("read_back", _health_status(health_row), notes, **_health_fields(health_row)),
        _item(
            "second",
            _second_status(primary, other, export_row, second_row),
            notes,
        ),
        _item("prep", _prep_status(prep_row), notes, **_prep_fields(prep_row)),
        _item("decks", _manual_status(ticks, "decks"), notes),
        _item("spare", _manual_status(ticks, "spare"), notes),
    ]
    done = sum(1 for row in built if row["status"] == "done")
    total = len(built)
    nxt = next((row for row in built if row["status"] != "done"), None)
    phases: list[dict[str, object]] = []
    for phase in ("week", "day", "tonight"):
        phases.append({
            "id": phase,
            "items": [row for row in built if row["phase"] == phase],
        })
    return {
        "writes": False,
        "offline": True,
        "ready": done,
        "total": total,
        "percent": (done * 100) // total,
        "next": None
        if nxt is None
        else {"id": nxt["id"], "view": nxt["view"]},
        "phases": phases,
    }


def update(payload: dict[str, object]) -> dict[str, object]:
    """Save a manual tick or a note, then return the checklist.

    Args:
        payload: ``action`` ``tick`` or ``note``, plus ``id``. ``tick``
            also takes boolean ``done``. ``note`` takes ``note``.
            ``stick`` and ``second`` only choose which saved results the
            returned list reads.

    Returns:
        The same object as :func:`report`.

    Raises:
        library.LibraryError: The step is automatic, unknown, or the
            note is too long. Nothing is written in those cases.
    """
    action = payload.get("action")
    if action not in {"tick", "note"}:
        raise library.LibraryError("That request is not valid.")
    item_id = payload.get("id")
    if not isinstance(item_id, str) or item_id not in _IDS:
        raise library.LibraryError(UNKNOWN)
    stick = payload.get("stick", "")
    second = payload.get("second", "")
    if not isinstance(stick, str) or not isinstance(second, str):
        raise library.LibraryError("That request is not valid.")
    if len(stick) > PATH_LIMIT or len(second) > PATH_LIMIT or "\x00" in stick or "\x00" in second:
        raise library.LibraryError("That request is not valid.")
    manual = _load_manual()
    if action == "tick":
        if _KINDS[item_id] != "manual":
            raise library.LibraryError(AUTO)
        done = payload.get("done")
        if not isinstance(done, bool):
            raise library.LibraryError("That request is not valid.")
        manual["ticks"][item_id] = done
    else:
        note = payload.get("note")
        if not isinstance(note, str):
            raise library.LibraryError("That request is not valid.")
        text = note.replace("\r", " ").replace("\n", " ").strip()
        if len(text) > NOTE_LIMIT:
            raise library.LibraryError(NOTE)
        if text:
            manual["notes"][item_id] = text
        else:
            manual["notes"].pop(item_id, None)
    _save_manual(manual)
    return report(stick, second)


def _item(
    item_id: str,
    status: tuple[str, str],
    notes: dict[str, str],
    *,
    checked_at: str | None = None,
    missing_count: int | None = None,
    dest_name: str | None = None,
    coverage: list[dict[str, str]] | None = None,
) -> dict[str, object]:
    """Return one checklist row.

    Args:
        item_id: Stable id.
        status: ``status`` and ``reason``.
        notes: Saved notes keyed by id.
        checked_at: ISO time from a saved result, or None.
        missing_count: Tracks the stale report named, or None.
        dest_name: Folder name of a backup, or None.
        coverage: Stale coverage words. Empty when that step has none.

    Returns:
        The row the page paints. ``status`` is ``done``, ``open``, or
        ``attention``.
    """
    state, reason = status
    return {
        "id": item_id,
        "phase": _PHASES[item_id],
        "kind": _KINDS[item_id],
        "status": state,
        "reason": reason,
        "checked_at": checked_at,
        "missing_count": missing_count,
        "dest_name": dest_name,
        "coverage": coverage or [],
        "note": notes.get(item_id, ""),
        "view": _VIEWS[item_id],
    }


def _backup(stick: str) -> dict[str, object] | None:
    """Return the remembered backup for one absolute stick, or None.

    Args:
        stick: Normalized stick path. Empty or relative is not a backup.

    Returns:
        ``dest``, ``at``, and ``verified`` from the stick-backup memory.
        None when this module will not treat a backup as verified.
    """
    if not stick or not os.path.isabs(stick):
        return None
    found = stick_backup.last_backup(Path(stick))
    if found is None or found.get("verified") is not True:
        return None
    return found


def _backup_status(row: dict[str, object] | None) -> tuple[str, str]:
    """Return the backup step status.

    Args:
        row: A verified backup, or None.

    Returns:
        ``done`` only when the memory says the backup verified.
    """
    if row is None:
        return "open", "open"
    return "done", "verified"


def _export_status(row: dict[str, object] | None) -> tuple[str, str]:
    """Return the export step status from one stale-stick report.

    Args:
        row: A saved report, or None.

    Returns:
        ``done`` only when the count is zero and a format was checked.
        A missing count is open. A positive count is attention.
    """
    if row is None:
        return "open", "open"
    count = _count(row.get("missing_count"))
    checked = _checked(row.get("coverage"))
    if count is None:
        return "open", "open"
    if count > 0:
        return "attention", "missing"
    if not checked:
        return "open", "unchecked"
    return "done", "current"


def _export_fields(row: dict[str, object] | None) -> dict[str, object]:
    """Return the export fields the page prints.

    Args:
        row: A saved report, or None.

    Returns:
        Time, count, and coverage. A format that is not ``checked`` is
        reported as ``not_checked``.
    """
    if row is None:
        return {}
    return {
        "checked_at": _when(row.get("checked_at")),
        "missing_count": _count(row.get("missing_count")),
        "coverage": _coverage(row.get("coverage")),
    }


def _health_status(row: dict[str, object] | None) -> tuple[str, str]:
    """Return the read-back step status.

    Args:
        row: A saved stick-health summary, or None.

    Returns:
        ``done`` only when the saved check passed, the sample read back,
        and there was a sample. Anything not checked stays open.
    """
    if row is None:
        return "open", "open"
    status = row.get("status")
    samples = row.get("sample_count")
    if row.get("missing_drive") is True or status == "unavailable":
        return "attention", "unavailable"
    if status == "no_sample" or samples == 0 or not isinstance(samples, int) or isinstance(samples, bool):
        return "attention", "no_sample"
    if (
        row.get("passed") is True
        and row.get("read_back") is True
        and row.get("read_errors") == 0
        and status == "ok"
        and samples > 0
    ):
        return "done", "matched"
    return "attention", "failed"


def _health_fields(row: dict[str, object] | None) -> dict[str, object]:
    """Return the read-back time.

    Args:
        row: A saved summary, or None.

    Returns:
        ``checked_at`` when the summary has a real timestamp.
    """
    if row is None:
        return {}
    return {"checked_at": _when(row.get("checked_at"))}


def _second_status(
    primary: str,
    other: str,
    first: dict[str, object] | None,
    second: dict[str, object] | None,
) -> tuple[str, str]:
    """Return the second-stick step status.

    Args:
        primary: Normalized first stick.
        other: Normalized second stick.
        first: Newest stale report for the first stick.
        second: Newest stale report for the second stick.

    Returns:
        ``done`` only when the sticks differ and both exports are current.
        A missing report stays open.
    """
    if not primary or not other:
        return "open", "open"
    if primary == other:
        return "open", "same"
    first_state, _reason = _export_status(first)
    second_state, _second_reason = _export_status(second)
    if first is None or second is None or first_state == "open" or second_state == "open":
        return "open", "open"
    if first_state == "done" and second_state == "done":
        return "done", "match"
    return "attention", "differ"


def _prep_status(row: dict[str, object] | None) -> tuple[str, str]:
    """Return the prep step status.

    Args:
        row: A saved prep run for this stick, or None.

    Returns:
        ``done`` only when that run ejected after a passing check.
    """
    if row is None:
        return "open", "open"
    if row.get("ok") is True and row.get("step") == "eject":
        return "done", "ejected"
    return "attention", "stopped"


def _prep_fields(row: dict[str, object] | None) -> dict[str, object]:
    """Return the prep time.

    Args:
        row: A saved run, or None.

    Returns:
        ``checked_at`` when the run has a real timestamp.
    """
    if row is None:
        return {}
    return {"checked_at": _when(row.get("checked_at"))}


def _manual_status(ticks: dict[str, bool], item_id: str) -> tuple[str, str]:
    """Return a manual step status.

    Args:
        ticks: Saved ticks. An automatic id in this file is ignored.
        item_id: Manual step id.

    Returns:
        ``done`` only when the saved tick is the boolean true.
    """
    if ticks.get(item_id) is True:
        return "done", "done"
    return "open", "open"


def _path(value: str) -> str:
    """Normalize a stick path for comparison.

    Args:
        value: Caller path.

    Returns:
        An absolute normalized path, or empty when it cannot be used.
        A trailing slash is dropped. Windows letter case is folded.
        The path is not opened and a link is not followed. It is only
        compared with a path already saved beside settings. The stick
        check also stores the spelling that was asked for, so a Windows
        resolve does not hide a finished check.
    """
    text = value.strip()
    if not text or "\x00" in text or len(text) > PATH_LIMIT or not os.path.isabs(text):
        return ""
    try:
        normalized = os.path.normpath(text)
    except (TypeError, ValueError):
        return ""
    if not os.path.isabs(normalized):
        return ""
    return os.path.normcase(normalized)


def _match_stick(rows: list[dict[str, object]], stick: str) -> dict[str, object] | None:
    """Return the newest saved row for one stick.

    Args:
        rows: Newest first.
        stick: Normalized path. Empty matches nothing.

    Returns:
        The first row whose ``stick`` or ``drive`` is that path.
    """
    if not stick:
        return None
    for row in rows:
        for key in ("stick", "drive", "asked"):
            saved = row.get(key)
            if isinstance(saved, str) and _path(saved) == stick:
                return row
    return None


def _match_dest(rows: list[dict[str, object]], stick: str) -> dict[str, object] | None:
    """Return the newest prep run whose destination is this stick.

    Args:
        rows: Newest first.
        stick: Normalized path.

    Returns:
        That run, or None.
    """
    if not stick:
        return None
    for row in rows:
        dest = row.get("dest")
        if isinstance(dest, str) and _path(dest) == stick:
            return row
    return None


def _reports(name: str, key: str) -> list[dict[str, object]]:
    """Read a saved result list.

    Args:
        name: File beside settings.
        key: ``reports`` or ``runs``.

    Returns:
        Dict rows. Empty when the file is missing or not that shape.
    """
    path = app_config.config_dir() / name
    if not path.is_file():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeError):
        return []
    if not isinstance(payload, dict):
        return []
    rows = payload.get(key)
    if not isinstance(rows, list):
        return []
    return [row for row in rows if isinstance(row, dict)]


def _checked(value: object) -> bool:
    """Return whether any known format was checked.

    Args:
        value: Coverage map from a stale report.

    Returns:
        True when a known id is exactly ``checked``. Any other word,
        including a missing format, is not a pass.
    """
    if not isinstance(value, dict):
        return False
    return any(value.get(item_id) == "checked" for item_id in _COVERAGE)


def _coverage(value: object) -> list[dict[str, str]]:
    """Return coverage words the page can show.

    Args:
        value: Coverage map.

    Returns:
        One row per known format. Anything other than ``checked`` is
        ``not_checked``.
    """
    raw = value if isinstance(value, dict) else {}
    rows: list[dict[str, str]] = []
    for item_id in _COVERAGE:
        state = "checked" if raw.get(item_id) == "checked" else "not_checked"
        rows.append({"id": item_id, "state": state})
    return rows


def _count(value: object) -> int | None:
    """Return a non-negative count.

    Args:
        value: JSON number.

    Returns:
        The count, or None for a bool or any other type.
    """
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _when(value: object) -> str | None:
    """Return a UTC timestamp, or None.

    Args:
        value: Saved time.

    Returns:
        The timestamp when it matches ``YYYY-MM-DDTHH:MM:SSZ``.
    """
    if isinstance(value, str) and _WHEN.fullmatch(value):
        return value
    return None


def _dest_name(value: object) -> str | None:
    """Return the last folder name of a backup destination.

    Args:
        value: Destination path.

    Returns:
        The folder name, or None when it is empty or contains a null.
    """
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        return None
    name = Path(value).name
    return name or None


def _load_manual() -> dict[str, dict[str, object]]:
    """Read manual ticks and notes.

    Returns:
        ``ticks`` and ``notes`` limited to known ids. A tick counts only
        when it is the boolean true. An automatic id is dropped.
    """
    path = app_config.config_dir() / STORE_NAME
    ticks: dict[str, bool] = {}
    notes: dict[str, str] = {}
    if not path.is_file():
        return {"ticks": ticks, "notes": notes}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeError):
        return {"ticks": ticks, "notes": notes}
    if not isinstance(payload, dict):
        return {"ticks": ticks, "notes": notes}
    raw_ticks = payload.get("ticks")
    raw_notes = payload.get("notes")
    if isinstance(raw_ticks, dict):
        for item_id, done in raw_ticks.items():
            if item_id in _IDS and _KINDS[item_id] == "manual" and done is True:
                ticks[item_id] = True
    if isinstance(raw_notes, dict):
        for item_id, note in raw_notes.items():
            if item_id in _IDS and isinstance(note, str):
                text = note.strip()
                if text and len(text) <= NOTE_LIMIT and "\x00" not in text:
                    notes[item_id] = text
    return {"ticks": ticks, "notes": notes}


def _save_manual(manual: dict[str, dict[str, object]]) -> None:
    """Write manual ticks and notes beside settings.

    Args:
        manual: ``ticks`` and ``notes`` from :func:`_load_manual`.

    Raises:
        library.LibraryError: The file could not be replaced.
    """
    directory = app_config.config_dir()
    try:
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / STORE_NAME
        payload = json.dumps(
            {"ticks": manual["ticks"], "notes": manual["notes"]},
            indent=2,
            sort_keys=True,
        ) + "\n"
        temporary = path.with_suffix(".json.tmp")
        temporary.write_text(payload, encoding="utf-8")
        os.replace(temporary, path)
    except OSError as exc:
        raise library.LibraryError(SAVE, 500) from exc
