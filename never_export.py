"""Global Never export list (#651).

The DJ names crates, folders, or tags whose tracks stay out of every USB
stick export, rekordbox XML export, M3U export, and refreshable copy crate.
The list lives in ``never-export.json`` beside settings. Adding or removing
a rule never opens ``master.sqlite`` for writing, never edits a crate, and
never deletes a track.

A crate rule remembers the crate id, its added time, and the name it had
when it was added. A rename still matches by id and is reported. A deleted
crate, or an id Serato reused, is reported and does not match. A folder
rule matches a stored path under that folder after ``.`` and ``..``
segments are removed. Letter case is ignored on Windows and macOS. A tag
rule matches genre, grouping, or comments. Another stored spelling of the
same file counts as the same track. A folder or tag that currently
matches no track is reported.

``apply`` False on one export or copy leaves the list unused for that
output and says so. The source library is not changed.
"""

from __future__ import annotations

import json
import logging
import os
import posixpath
import sqlite3
import sys
import threading
import unicodedata
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path

import library

logger = logging.getLogger("serato.library.never_export")

STORE_NAME = "never-export.json"
RULE_LIMIT = 50
NAME_LIMIT = 512
PATH_LIMIT = 1024
VALUE_LIMIT = 512
TAG_FIELDS = frozenset({"genre", "grouping", "comments"})
KINDS = frozenset({"crate", "folder", "tag"})

INVALID = "That request is not valid."
SAVE_FAILED = "The Never export list could not be saved."
TOO_MANY = "That is the most Never export rules that can be saved."
KIND_BAD = "A Never export rule is a crate, a folder, or a tag."
FOLDER_BAD = "That folder path is not valid."
TAG_BAD = "A tag rule needs genre, grouping, or comments, and a value."

_lock = threading.Lock()

Rule = dict[str, object]
Excluded = dict[str, object]
Stale = dict[str, object]


def store_path() -> Path:
    """Return the list file beside settings.

    Returns:
        ``never-export.json``. The file is not created.
    """
    import app_config

    return app_config.config_dir() / STORE_NAME


def _library_key() -> str:
    """Key the list by the open library file.

    Returns:
        The resolved path of ``library.MASTER``. The file is not opened.
    """
    return str(Path(library.MASTER).resolve())


def _text(value: object, limit: int) -> str | None:
    """Return a stripped string, or None when it cannot be stored."""
    if not isinstance(value, str):
        return None
    if "\x00" in value:
        return None
    cleaned = value.strip()
    if not cleaned or len(cleaned) > limit:
        return None
    return cleaned


def _clean_rule(raw: object) -> Rule | None:
    """Return one stored rule, or None when it is damaged.

    Args:
        raw: One list entry read from the file.

    Returns:
        A rule dict, or None.
    """
    if not isinstance(raw, Mapping):
        return None
    kind = raw.get("kind")
    rule_id = raw.get("id")
    if kind not in KINDS or not isinstance(rule_id, str) or not rule_id or len(rule_id) > 64:
        return None
    rule: Rule = {"id": rule_id, "kind": kind}
    if kind == "crate":
        crate_id = raw.get("crate_id")
        if isinstance(crate_id, bool) or not isinstance(crate_id, int) or crate_id < 1:
            return None
        added = raw.get("added")
        if added is not None and (isinstance(added, bool) or not isinstance(added, int)):
            added = None
        name = raw.get("name")
        if not isinstance(name, str):
            name = ""
        rule["crate_id"] = crate_id
        rule["added"] = added
        rule["name"] = name[:NAME_LIMIT]
        return rule
    if kind == "folder":
        path = _text(raw.get("path"), PATH_LIMIT)
        if path is None:
            return None
        rule["path"] = path
        return rule
    field = raw.get("field")
    value = _text(raw.get("value"), VALUE_LIMIT)
    if field not in TAG_FIELDS or value is None:
        return None
    rule["field"] = field
    rule["value"] = value
    return rule


def _read_store() -> dict[str, dict[str, list[Rule]]]:
    """Read every library's rules.

    A missing or damaged file reads as empty and is not rewritten.

    Returns:
        Library key, then space, then rules in saved order.
    """
    try:
        data = json.loads(store_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    libraries = data.get("libraries")
    if not isinstance(libraries, dict):
        return {}
    store: dict[str, dict[str, list[Rule]]] = {}
    for key, spaces in libraries.items():
        if not isinstance(key, str) or not isinstance(spaces, dict):
            continue
        kept: dict[str, list[Rule]] = {}
        for space, raw_rules in spaces.items():
            if not isinstance(space, str) or not isinstance(raw_rules, list):
                continue
            rules: list[Rule] = []
            seen: set[str] = set()
            for raw in raw_rules:
                rule = _clean_rule(raw)
                if rule is None:
                    continue
                rule_id = str(rule["id"])
                if rule_id in seen:
                    continue
                seen.add(rule_id)
                rules.append(rule)
            kept[space] = rules[:RULE_LIMIT]
        store[key] = kept
    return store


def _write_store(store: Mapping[str, Mapping[str, list[Rule]]]) -> None:
    """Replace the list file beside settings.

    Args:
        store: Every library's rules. Empty spaces and libraries are dropped.

    Raises:
        LibraryError: If the file cannot be replaced.
    """
    libraries: dict[str, dict[str, list[Rule]]] = {}
    for key, spaces in store.items():
        kept = {space: list(rules) for space, rules in spaces.items() if rules}
        if kept:
            libraries[key] = kept
    path = store_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps({"version": 1, "libraries": libraries}, indent=2, sort_keys=True) + "\n"
        temporary = path.with_suffix(".json.tmp")
        temporary.write_text(text, encoding="utf-8")
        os.replace(temporary, path)
    except OSError:
        logger.exception("Never export list failed")
        raise library.LibraryError(SAVE_FAILED, 500) from None


def rules_for(space: str) -> list[Rule]:
    """Return the saved rules for one space of the open library.

    Does not open the library database.

    Args:
        space: Serato space name.

    Returns:
        Rules in saved order.
    """
    with _lock:
        rules = _read_store().get(_library_key(), {}).get(space, [])
    return [dict(rule) for rule in rules]


def report(space: str) -> dict[str, object]:
    """Return the Never export list, with stale rules named.

    Opens the library read-only when the file exists, so a renamed or
    deleted crate can be reported. Does not write the library.

    Args:
        space: Serato space name.

    Returns:
        ``space``, ``rules``, and ``stale``.
    """
    rules = rules_for(space)
    stale: list[Stale] = []
    database = Path(library.MASTER)
    if database.is_file() and rules:
        import gig_check

        try:
            conn = gig_check.open_read_only(database)
        except (library.LibraryError, OSError, sqlite3.Error):
            conn = None
        if conn is not None:
            try:
                stale = stale_rules(conn, space, rules)
            except sqlite3.Error:
                stale = []
            finally:
                conn.close()
    return {"space": space, "rules": rules, "stale": stale}


def _require_space(space: object) -> str:
    if not isinstance(space, str) or space not in library.ALLOWED_SPACES:
        raise library.LibraryError("That space is not available here.")
    return space


def _new_id() -> str:
    return uuid.uuid4().hex


def _crate_rule(payload: Mapping[str, object]) -> Rule:
    crate_id = payload.get("crate_id")
    if crate_id is None:
        crate_id = payload.get("id")
    if isinstance(crate_id, bool) or not isinstance(crate_id, int) or crate_id < 1:
        raise library.LibraryError(INVALID)
    added = payload.get("added")
    if added is not None and (isinstance(added, bool) or not isinstance(added, int)):
        raise library.LibraryError(INVALID)
    name = payload.get("name", "")
    if not isinstance(name, str) or "\x00" in name or len(name) > NAME_LIMIT:
        raise library.LibraryError(INVALID)
    return {
        "id": _new_id(),
        "kind": "crate",
        "crate_id": crate_id,
        "added": added,
        "name": name,
    }


def _folder_rule(payload: Mapping[str, object]) -> Rule:
    path = _text(payload.get("path"), PATH_LIMIT)
    if path is None:
        raise library.LibraryError(FOLDER_BAD)
    return {"id": _new_id(), "kind": "folder", "path": path}


def _tag_rule(payload: Mapping[str, object]) -> Rule:
    field = payload.get("field")
    value = _text(payload.get("value"), VALUE_LIMIT)
    if field not in TAG_FIELDS or value is None:
        raise library.LibraryError(TAG_BAD)
    return {"id": _new_id(), "kind": "tag", "field": field, "value": value}


def update(payload: Mapping[str, object], space: str) -> dict[str, object]:
    """Add or remove one rule, then return the space's list.

    Nothing in Serato is written.

    Args:
        payload: ``action`` ``add`` or ``remove``. ``add`` takes ``kind``
            ``crate`` (``crate_id``, optional ``added`` and ``name``),
            ``folder`` (``path``), or ``tag`` (``field`` and ``value``).
            ``remove`` takes the rule ``id``.
        space: Serato space name, already checked by the caller.

    Returns:
        The same object as :func:`report`.

    Raises:
        LibraryError: The request is not valid, the list is full, or the
            file could not be saved. Nothing is written on a refusal.
    """
    checked = _require_space(space)
    action = payload.get("action")
    if action not in {"add", "remove"}:
        raise library.LibraryError(INVALID)
    rule: Rule | None = None
    remove_id = ""
    if action == "add":
        kind = payload.get("kind")
        if kind == "crate":
            rule = _crate_rule(payload)
        elif kind == "folder":
            rule = _folder_rule(payload)
        elif kind == "tag":
            rule = _tag_rule(payload)
        else:
            raise library.LibraryError(KIND_BAD)
    else:
        raw_id = payload.get("id")
        if not isinstance(raw_id, str) or not raw_id or "\x00" in raw_id:
            raise library.LibraryError(INVALID)
        remove_id = raw_id
    with _lock:
        store = _read_store()
        key = _library_key()
        spaces = store.setdefault(key, {})
        rules = list(spaces.get(checked, []))
        if rule is not None:
            if _duplicate(rules, rule):
                spaces[checked] = rules
            else:
                if len(rules) >= RULE_LIMIT:
                    raise library.LibraryError(TOO_MANY)
                rules.append(rule)
                spaces[checked] = rules
                _write_store(store)
        else:
            kept = [item for item in rules if item.get("id") != remove_id]
            if len(kept) != len(rules):
                spaces[checked] = kept
                _write_store(store)
    return report(checked)


def _duplicate(rules: Sequence[Rule], rule: Rule) -> bool:
    """Return whether this crate, folder, or tag is already listed."""
    kind = rule.get("kind")
    for item in rules:
        if item.get("kind") != kind:
            continue
        if kind == "crate" and item.get("crate_id") == rule.get("crate_id"):
            return True
        if kind == "folder" and _norm_path(str(item.get("path") or "")) == _norm_path(
            str(rule.get("path") or "")
        ):
            return True
        if (
            kind == "tag"
            and item.get("field") == rule.get("field")
            and str(item.get("value") or "").casefold() == str(rule.get("value") or "").casefold()
        ):
            return True
    return False


def _fold_path_case() -> bool:
    """Return whether folder and file identity ignore letter case.

    Windows folds case. A default Mac volume does too. Linux stays
    case-sensitive.
    """
    return sys.platform in {"win32", "darwin"}


def _collapse_dots(text: str) -> str:
    """Return ``text`` with ``.`` and ``..`` segments removed.

    Args:
        text: A path that already uses forward slashes.

    Returns:
        The collapsed path. A leading slash stays.
    """
    absolute = text.startswith("/")
    collapsed = posixpath.normpath(text)
    if absolute and not collapsed.startswith("/"):
        collapsed = "/" + collapsed.lstrip("/")
    if len(collapsed) > 1:
        collapsed = collapsed.rstrip("/")
    return collapsed


def _file_key(path: object) -> str:
    """Return the identity of one stored path.

    NFC, slash direction, and ``.`` or ``..`` segments do not make a
    second file. Letter case is ignored on Windows and macOS. A blank
    path or a path with a null character stays ungrouped.

    Args:
        path: ``asset.portable_id`` or a folder rule.

    Returns:
        The comparable key, or ``""`` when the path must stay ungrouped.
    """
    if not isinstance(path, str) or "\x00" in path or not path.strip():
        return ""
    text = unicodedata.normalize("NFC", path.replace("\\", "/").strip())
    text = _collapse_dots(text)
    if not text or text == ".":
        return ""
    if _fold_path_case():
        return text.casefold()
    return text


def _norm_path(value: str) -> str:
    """Return a comparable path spelling."""
    return _file_key(value)


def _under_folder(portable_id: str, folder: str) -> bool:
    """Return whether a stored path sits in ``folder``.

    Both sides drop ``.`` and ``..`` segments first. The rule still has
    to match the stored path from its start.
    """
    path = _norm_path(portable_id)
    root = _norm_path(folder)
    if not path or not root:
        return False
    return path == root or path.startswith(root + "/")


def _asset_label(row: Mapping[str, object] | sqlite3.Row) -> tuple[str, str]:
    name = row["name"] if "name" in row.keys() else ""  # type: ignore[union-attr]
    artist = row["artist"] if "artist" in row.keys() else ""  # type: ignore[union-attr]
    title = name if isinstance(name, str) and name else "Untitled"
    who = artist if isinstance(artist, str) else ""
    return title, who


def _row_get(row: Mapping[str, object] | sqlite3.Row, name: str) -> object:
    if isinstance(row, sqlite3.Row):
        if name not in row.keys():
            return None
        return row[name]
    if name not in row:
        return None
    return row.get(name)


def _hydrate(
    conn: sqlite3.Connection,
    row: Mapping[str, object] | sqlite3.Row,
) -> dict[str, object]:
    """Return the columns a Never export match needs.

    Args:
        conn: Open connection.
        row: Asset row. Missing columns are read from ``asset``.

    Returns:
        ``id``, ``name``, ``artist``, ``portable_id``, ``genre``,
        ``grouping``, and ``comments``.
    """
    data = {
        "id": _row_get(row, "id"),
        "name": _row_get(row, "name"),
        "artist": _row_get(row, "artist"),
        "portable_id": _row_get(row, "portable_id"),
        "genre": _row_get(row, "genre"),
        "grouping": _row_get(row, "grouping"),
        "comments": _row_get(row, "comments"),
    }
    missing = [
        name
        for name in ("portable_id", "genre", "grouping", "comments", "name", "artist")
        if isinstance(row, sqlite3.Row) and name not in row.keys()
        or not isinstance(row, sqlite3.Row) and name not in row
    ]
    asset_id = data["id"]
    if missing and isinstance(asset_id, int):
        present = {str(item[1]) for item in conn.execute("PRAGMA table_info(asset)")}
        columns = [name for name in missing if name in present]
        if columns:
            fetched = conn.execute(
                f"SELECT {', '.join(columns)} FROM asset WHERE id = ?",
                (asset_id,),
            ).fetchone()
            if fetched is not None:
                for name in columns:
                    data[name] = fetched[name]
    return data


def _crate_members(conn: sqlite3.Connection, crate_id: int) -> set[int]:
    ids = library.descendant_ids(conn, crate_id)
    if not ids:
        return set()
    marks = ",".join("?" * len(ids))
    found: set[int] = set()
    for row in conn.execute(
        f"""
        SELECT ca.asset_id
        FROM container_asset ca
        JOIN location_container lc ON lc.id = ca.location_container_id
        WHERE lc.container_id IN ({marks})
        """,
        ids,
    ):
        found.add(int(row[0]))
    return found


def _crate_row(conn: sqlite3.Connection, crate_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT id, name, time_added FROM container WHERE id = ?",
        (crate_id,),
    ).fetchone()


def stale_rules(
    conn: sqlite3.Connection,
    space: str,
    rules: Sequence[Rule] | None = None,
) -> list[Stale]:
    """Name rules whose crate, folder, or tag no longer matches as saved.

    Args:
        conn: Open read connection.
        space: Space name.
        rules: Rules to check. None reads the saved list.

    Returns:
        One dict per stale rule: ``id``, ``kind``, ``reason``, and the
        saved name, path, or tag. ``reason`` is ``renamed``, ``deleted``,
        or ``unmatched``.
    """
    chosen = list(rules) if rules is not None else rules_for(space)
    stale: list[Stale] = []
    for rule in chosen:
        kind = rule.get("kind")
        if kind == "crate":
            crate_id = rule.get("crate_id")
            if not isinstance(crate_id, int):
                continue
            row = _crate_row(conn, crate_id)
            saved_name = str(rule.get("name") or "")
            if row is None:
                stale.append({
                    "id": rule["id"],
                    "kind": "crate",
                    "reason": "deleted",
                    "name": saved_name,
                    "crate_id": crate_id,
                })
                continue
            added = rule.get("added")
            live_added = row["time_added"]
            if (
                isinstance(added, int)
                and isinstance(live_added, int)
                and added != live_added
            ):
                stale.append({
                    "id": rule["id"],
                    "kind": "crate",
                    "reason": "deleted",
                    "name": saved_name,
                    "crate_id": crate_id,
                })
                continue
            live_name = library.display_name(str(row["name"] or ""))
            if saved_name and live_name != saved_name:
                stale.append({
                    "id": rule["id"],
                    "kind": "crate",
                    "reason": "renamed",
                    "name": saved_name,
                    "live_name": live_name,
                    "crate_id": crate_id,
                })
        elif kind == "folder":
            path = str(rule.get("path") or "")
            if not _folder_matches(conn, space, path):
                stale.append({
                    "id": rule["id"],
                    "kind": "folder",
                    "reason": "unmatched",
                    "path": path,
                })
        elif kind == "tag":
            field = str(rule.get("field") or "")
            value = str(rule.get("value") or "")
            if field in TAG_FIELDS and not _tag_matches(conn, space, field, value):
                stale.append({
                    "id": rule["id"],
                    "kind": "tag",
                    "reason": "unmatched",
                    "field": field,
                    "value": value,
                })
    return stale


def _folder_matches(conn: sqlite3.Connection, space: str, folder: str) -> bool:
    for row in conn.execute(
        """
        SELECT a.portable_id
        FROM asset a
        JOIN space_asset sa ON sa.asset_id = a.id
        JOIN space s ON s.id = sa.space_id
        WHERE s.name = ?
        """,
        (space,),
    ):
        stored = row[0] if isinstance(row[0], str) else ""
        if stored and _under_folder(stored, folder):
            return True
    return False


def _tag_matches(conn: sqlite3.Connection, space: str, field: str, value: str) -> bool:
    if field not in TAG_FIELDS:
        return False
    present = {str(item[1]) for item in conn.execute("PRAGMA table_info(asset)")}
    if field not in present:
        return False
    wanted = value.casefold()
    for row in conn.execute(
        f"""
        SELECT a.{field}
        FROM asset a
        JOIN space_asset sa ON sa.asset_id = a.id
        JOIN space s ON s.id = sa.space_id
        WHERE s.name = ?
        """,
        (space,),
    ):
        stored = row[0] if isinstance(row[0], str) else ""
        if stored.casefold() == wanted:
            return True
    return False


def _crate_active(conn: sqlite3.Connection, rule: Rule) -> bool:
    """Return whether a crate rule still names the same crate."""
    crate_id = rule.get("crate_id")
    if not isinstance(crate_id, int):
        return False
    row = _crate_row(conn, crate_id)
    if row is None:
        return False
    added = rule.get("added")
    live_added = row["time_added"]
    if isinstance(added, int) and isinstance(live_added, int) and added != live_added:
        return False
    return True


def match_rule(
    conn: sqlite3.Connection,
    space: str,
    row: Mapping[str, object] | sqlite3.Row,
    rule: Rule,
    crate_members: Mapping[str, set[int]] | None = None,
) -> str | None:
    """Return the rule label when this track matches, or None.

    Args:
        conn: Open connection.
        space: Space name. Unused except for the caller's checks.
        row: Asset row.
        rule: One saved rule.
        crate_members: Cached crate id to member ids.

    Returns:
        A short reason such as ``crate Incoming``, or None.
    """
    del space
    kind = rule.get("kind")
    hydrated = _hydrate(conn, row)
    asset_id = int(hydrated.get("id") or 0)  # type: ignore[arg-type]
    if kind == "crate":
        if not _crate_active(conn, rule):
            return None
        crate_id = int(rule["crate_id"])  # type: ignore[arg-type]
        members = None if crate_members is None else crate_members.get(str(rule["id"]))
        if members is None:
            members = _crate_members(conn, crate_id)
        if asset_id in members:
            name = str(rule.get("name") or crate_id)
            live = _crate_row(conn, crate_id)
            if live is not None:
                name = library.display_name(str(live["name"] or "")) or name
            return f"crate {name}"
        return None
    if kind == "folder":
        stored = hydrated.get("portable_id")
        path = stored if isinstance(stored, str) else ""
        folder = str(rule.get("path") or "")
        if path and _under_folder(path, folder):
            return f"folder {folder}"
        return None
    if kind == "tag":
        field = str(rule.get("field") or "")
        value = str(rule.get("value") or "")
        stored = hydrated.get(field)
        text = stored if isinstance(stored, str) else ""
        if field in TAG_FIELDS and text.casefold() == value.casefold():
            return f"tag {field} {value}"
        return None
    return None


def _space_assets(conn: sqlite3.Connection, space: str) -> list[sqlite3.Row]:
    """Return the columns a Never export match needs for one space.

    Args:
        conn: Open connection.
        space: Space name.

    Returns:
        Asset rows in id order. Missing tag columns are left out.
    """
    present = {str(item[1]) for item in conn.execute("PRAGMA table_info(asset)")}
    columns = ["a.id", "a.name", "a.artist", "a.portable_id"]
    for name in ("genre", "grouping", "comments"):
        if name in present:
            columns.append(f"a.{name}")
    return list(
        conn.execute(
            f"""
            SELECT {", ".join(columns)}
            FROM asset a
            JOIN space_asset sa ON sa.asset_id = a.id
            JOIN space s ON s.id = sa.space_id
            WHERE s.name = ?
            ORDER BY a.id
            """,
            (space,),
        )
    )


def _spelling_groups(
    rows: Sequence[Mapping[str, object] | sqlite3.Row],
) -> dict[str, list[Mapping[str, object] | sqlite3.Row]]:
    """Group stored spellings of one file.

    A blank path stays on its own and is absent from the result.

    Args:
        rows: Asset rows with ``portable_id``.

    Returns:
        File key to the rows that share it.
    """
    groups: dict[str, list[Mapping[str, object] | sqlite3.Row]] = {}
    for row in rows:
        key = _file_key(_row_get(row, "portable_id"))
        if not key:
            continue
        groups.setdefault(key, []).append(row)
    return groups


def _rule_fields(reason: str, rule: Rule) -> dict[str, object]:
    """Return the structured rule beside the English report label.

    Args:
        reason: English label already used by the loss report.
        rule: The rule that matched.

    Returns:
        ``rule`` plus the kind and the saved name, path, or tag.
    """
    kind = str(rule.get("kind") or "")
    fields: dict[str, object] = {"rule": reason, "rule_kind": kind}
    if kind == "crate":
        fields["rule_name"] = str(rule.get("name") or "")
        live = reason.removeprefix("crate ").strip()
        if live:
            fields["rule_name"] = live
    elif kind == "folder":
        fields["rule_path"] = str(rule.get("path") or "")
    elif kind == "tag":
        fields["rule_field"] = str(rule.get("field") or "")
        fields["rule_value"] = str(rule.get("value") or "")
    return fields


def classify(
    conn: sqlite3.Connection,
    space: str,
    rows: Sequence[Mapping[str, object] | sqlite3.Row],
    *,
    enabled: bool = True,
) -> dict[str, object]:
    """Split tracks into kept and excluded, and name stale rules.

    Another stored spelling of the same file counts as the same track.
    A crate, folder, or tag match on one spelling leaves every spelling
    of that file out.

    Args:
        conn: Open read connection.
        space: Space name.
        rows: Asset rows already limited to this output.
        enabled: False leaves every track and reports that the list was
            turned off for this output.

    Returns:
        ``kept`` ids, ``excluded`` rows with ``id``, ``name``, ``artist``,
        ``rule``, and the structured rule fields, ``stale``, and ``enabled``.
    """
    rules = rules_for(space)
    stale = stale_rules(conn, space, rules) if rules else []
    if not enabled:
        kept = [int(_row_get(row, "id") or 0) for row in rows]  # type: ignore[arg-type]
        return {
            "kept": kept,
            "excluded": [],
            "stale": stale,
            "enabled": False,
            "skipped": True,
        }
    members: dict[str, set[int]] = {}
    for rule in rules:
        if rule.get("kind") == "crate" and _crate_active(conn, rule):
            members[str(rule["id"])] = _crate_members(conn, int(rule["crate_id"]))  # type: ignore[arg-type]
    groups = _spelling_groups(_space_assets(conn, space)) if rules else {}
    kept_ids: list[int] = []
    excluded: list[Excluded] = []
    for row in rows:
        hydrated = _hydrate(conn, row)
        asset_id = int(hydrated.get("id") or 0)  # type: ignore[arg-type]
        key = _file_key(hydrated.get("portable_id"))
        spellings = groups.get(key, [hydrated]) if key else [hydrated]
        reason = None
        matched: Rule | None = None
        for rule in rules:
            for spelling in spellings:
                reason = match_rule(conn, space, spelling, rule, members)
                if reason:
                    matched = rule
                    break
            if reason:
                break
        if reason and matched is not None:
            title, artist = _asset_label(hydrated)
            item: Excluded = {
                "id": asset_id,
                "name": title,
                "artist": artist,
            }
            item.update(_rule_fields(reason, matched))
            excluded.append(item)
            continue
        kept_ids.append(asset_id)
    return {
        "kept": kept_ids,
        "excluded": excluded,
        "stale": stale,
        "enabled": True,
        "skipped": False,
    }


def filter_ids(
    conn: sqlite3.Connection,
    space: str,
    ids: Sequence[int],
    *,
    enabled: bool = True,
) -> list[int]:
    """Return ``ids`` with Never export matches removed.

    Args:
        conn: Open connection.
        space: Space name.
        ids: Asset ids in the order they should stay.
        enabled: False returns ``ids`` unchanged.

    Returns:
        The kept ids, in the incoming order.
    """
    if not enabled or not ids:
        return [int(asset_id) for asset_id in ids]
    rules = rules_for(space)
    if not rules:
        return [int(asset_id) for asset_id in ids]
    wanted = [int(asset_id) for asset_id in ids]
    marks = ",".join("?" * len(wanted))
    rows = list(
        conn.execute(
            f"SELECT id, name, artist, portable_id, genre, grouping, comments FROM asset WHERE id IN ({marks})",
            wanted,
        )
    )
    by_id = {int(row["id"]): row for row in rows}
    ordered = [by_id[asset_id] for asset_id in wanted if asset_id in by_id]
    classified = classify(conn, space, ordered, enabled=True)
    kept = set(int(asset_id) for asset_id in classified["kept"])  # type: ignore[union-attr]
    return [asset_id for asset_id in wanted if asset_id in kept]


def omit_tracks(
    conn: sqlite3.Connection,
    space: str,
    tracks: Sequence[Mapping[str, object]],
    membership: Mapping[int, Sequence[int]],
    *,
    enabled: bool = True,
) -> tuple[list[Mapping[str, object]], dict[int, list[int]], dict[str, object]]:
    """Drop Never export tracks from an export list and from every crate.

    Args:
        conn: Open connection.
        space: Space name.
        tracks: Asset rows already limited to this export.
        membership: Crate id to asset ids, in playlist order.
        enabled: False keeps every track.

    Returns:
        Kept tracks, membership with those ids removed, and the classify
        report.
    """
    classified = classify(conn, space, tracks, enabled=enabled)
    blocked = {int(item["id"]) for item in classified["excluded"]}  # type: ignore[union-attr]
    kept = [row for row in tracks if int(row["id"]) not in blocked]  # type: ignore[arg-type]
    cleaned = {
        int(crate_id): [int(asset_id) for asset_id in asset_ids if int(asset_id) not in blocked]
        for crate_id, asset_ids in membership.items()
    }
    return kept, cleaned, classified


def report_lines(classified: Mapping[str, object]) -> list[str]:
    """Return preview sentences for excluded tracks and stale rules.

    Args:
        classified: Result of :func:`classify` or :func:`omit_tracks`.

    Returns:
        English sentences for the export report. The page shows the same
        facts through ``t()``.
    """
    lines: list[str] = []
    if classified.get("skipped") is True:
        lines.append("The Never export list was turned off for this export.")
    excluded = classified.get("excluded")
    if isinstance(excluded, list) and excluded:
        lines.append(f"{len(excluded)} tracks were left out by the Never export list.")
        for item in excluded:
            if not isinstance(item, Mapping):
                continue
            artist = str(item.get("artist") or "")
            name = str(item.get("name") or "Untitled")
            label = f"{artist} - {name}" if artist else name
            rule = str(item.get("rule") or "")
            lines.append(f"Left out ({rule}): {label}.")
    stale = classified.get("stale")
    if isinstance(stale, list):
        for item in stale:
            if not isinstance(item, Mapping):
                continue
            reason = item.get("reason")
            kind = item.get("kind")
            if kind == "crate" and reason == "renamed":
                lines.append(
                    f"Never export crate {item.get('name')} was renamed to {item.get('live_name')}."
                )
            elif kind == "crate" and reason == "deleted":
                lines.append(
                    f"Never export crate {item.get('name')} is missing. Tracks from that crate were not matched by id."
                )
            elif kind == "folder":
                lines.append(
                    f"Never export folder {item.get('path')} matches no track."
                )
            elif kind == "tag":
                lines.append(
                    f"Never export tag {item.get('field')} {item.get('value')} matches no track."
                )
    return lines


def m3u_omit_line(item: Mapping[str, object]) -> str:
    """Return the M3U comment for one Never export track.

    Args:
        item: One excluded row from :func:`classify`.

    Returns:
        A comment line, without a trailing newline.
    """
    artist = str(item.get("artist") or "")
    name = str(item.get("name") or "Untitled")
    label = f"{artist} - {name}" if artist else name
    rule = str(item.get("rule") or "never export")
    return f"# omitted, never export ({rule}): {label}"


def enabled_from(raw: object, *, default: bool = True) -> bool:
    """Return whether the Never export list applies.

    Args:
        raw: Query or JSON value. ``0``, ``false``, and ``no`` turn it off.
        default: Used when ``raw`` is missing.

    Returns:
        True when the list should leave tracks out.
    """
    if raw is None or raw == "":
        return default
    if raw is True or raw == 1:
        return True
    if raw is False or raw == 0:
        return False
    if isinstance(raw, str):
        text = raw.strip().casefold()
        if text in {"1", "true", "yes"}:
            return True
        if text in {"0", "false", "no"}:
            return False
    return default
