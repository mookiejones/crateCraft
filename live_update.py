#!/usr/bin/env python3
"""List smart-crate Live Update flags and toggle them while Serato is closed (#504).

The flag is the boolean ``live_updates`` key inside ``smart_crate_rules.rules``.
Serato also stores the same flag as the ``rlut`` tag in a ``.scrate`` file.
There is no separate column and no plist key. A missing key, a value that
is not a boolean, rules that are not a JSON object, or a missing rules row
is ``unknown``. This module does not invent a flag for those crates and
does not write one.

A heavy live crate has Live Update on and either at least
:data:`HEAVY_RULES` rules or at least :data:`HEAVY_MATCHES` stored matches.
The match count is the tracks Serato last stored on that crate. It is not
a fresh evaluation of the rules.

A confirmed toggle writes only the selected crates whose flag is already a
boolean, through ``safe_write``, and only while Serato is quit. The flag
is read back. A miss rolls the snapshot back. Other rule fields, crate
rows, and memberships stay as they were. Undo puts that snapshot back.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from pathlib import Path

import gig_check
import library
from library import LibraryError

HEAVY_RULES = 8
HEAVY_MATCHES = 1000
FLAG_DID_NOT_STICK = "The Live Update flag did not read back."
_ACTIONS = frozenset({"preview", "apply", "undo"})


def _text(value: object) -> str:
    """Return a stripped string, or an empty one.

    Args:
        value: A stored column.

    Returns:
        The stripped text, or ``""``.
    """
    return value.strip() if isinstance(value, str) else ""


def _parse_ids(raw: object) -> list[int] | None:
    """Return unique crate ids, or None when the request names none.

    Args:
        raw: Request ``ids``. Missing or null is None.

    Returns:
        Deduplicated ids in first-seen order, or None.

    Raises:
        LibraryError: The value is present and is not a list of whole
            numbers (400).
    """
    if raw is None:
        return None
    if not isinstance(raw, list):
        raise LibraryError("That request is not valid.", 400)
    unique: list[int] = []
    seen: set[int] = set()
    for item in raw:
        if isinstance(item, bool) or not isinstance(item, int):
            raise LibraryError("That request is not valid.", 400)
        if item in seen:
            continue
        seen.add(item)
        unique.append(item)
    return unique


def _parse_rules(raw: object) -> dict[str, object] | None:
    """Parse rules text into an object, or None when it is not one.

    Args:
        raw: ``smart_crate_rules.rules``.

    Returns:
        The object, or None when the text is missing, blank, or not a
        JSON object. A missing ``live_updates`` key is still an object.
    """
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(parsed, dict):
        return None
    return parsed


def _flag(parsed: Mapping[str, object] | None) -> bool | None:
    """Return the Live Update flag, or None when it is not a boolean.

    Args:
        parsed: Rules object from :func:`_parse_rules`.

    Returns:
        True or False. None when the key is missing or is not a boolean.
        A missing key is not treated as on.
    """
    if parsed is None:
        return None
    live = parsed.get("live_updates")
    if isinstance(live, bool):
        return live
    return None


def _rule_count(parsed: Mapping[str, object] | None) -> int | None:
    """Return how many rules the object lists.

    Args:
        parsed: Rules object, or None.

    Returns:
        The length of ``rules`` when that value is a list. None when the
        rules cannot be counted. An empty list is 0.
    """
    if parsed is None:
        return None
    rules = parsed.get("rules")
    if isinstance(rules, list):
        return len(rules)
    return None


def _match_count(conn: sqlite3.Connection, crate_id: int) -> int | None:
    """Count tracks Serato stored on one crate.

    Args:
        conn: Open connection. It is not written.
        crate_id: Container id.

    Returns:
        The number of ``container_asset`` rows for that crate. None when
        the membership table is missing, so a missing table is not reported
        as zero tracks. Rows are counted once whether they point at the
        crate directly or through ``location_container``.
    """
    tables = library._tables(conn)  # pyright: ignore[reportPrivateUsage]
    if "container_asset" not in tables:
        return None
    columns = library._columns(conn, "container_asset")  # pyright: ignore[reportPrivateUsage]
    if "id" not in columns:
        return None
    direct = "container_id" in columns
    joined = (
        "location_container_id" in columns
        and "location_container" in tables
        and "container_id" in library._columns(conn, "location_container")  # pyright: ignore[reportPrivateUsage]
    )
    if direct and joined:
        row = conn.execute(
            """
            SELECT COUNT(DISTINCT ca.id) FROM container_asset ca
            LEFT JOIN location_container lc ON lc.id = ca.location_container_id
            WHERE ca.container_id = ? OR lc.container_id = ?
            """,
            (crate_id, crate_id),
        ).fetchone()
    elif joined:
        row = conn.execute(
            """
            SELECT COUNT(DISTINCT ca.id) FROM container_asset ca
            JOIN location_container lc ON lc.id = ca.location_container_id
            WHERE lc.container_id = ?
            """,
            (crate_id,),
        ).fetchone()
    elif direct:
        row = conn.execute(
            "SELECT COUNT(*) FROM container_asset WHERE container_id = ?",
            (crate_id,),
        ).fetchone()
    else:
        return None
    return int(row[0]) if row is not None else 0


def _heavy(live: bool | None, rules: int | None, matches: int | None) -> bool:
    """Return whether a live crate is heavy.

    Args:
        live: Live Update flag. None is unknown.
        rules: Rule count, or None.
        matches: Stored match count, or None.

    Returns:
        True only when Live Update is on and the crate has at least
        :data:`HEAVY_RULES` rules or at least :data:`HEAVY_MATCHES` matches.
        An unknown flag is not heavy.
    """
    if live is not True:
        return False
    many_rules = rules is not None and rules >= HEAVY_RULES
    many_matches = matches is not None and matches >= HEAVY_MATCHES
    return many_rules or many_matches


def _rows(conn: sqlite3.Connection, space: str) -> list[dict[str, object]]:
    """List every type-2 crate in one space.

    Args:
        conn: Open connection. It is not written.
        space: Space name.

    Returns:
        One dict per smart crate, in list order. ``live_updates`` is True,
        False, or None. ``rules_text`` is the stored text for a later write
        in this process and is not sent to the page.
    """
    tables = library._tables(conn)  # pyright: ignore[reportPrivateUsage]
    if "container" not in tables or "space" not in tables:
        return []
    has_rules = "smart_crate_rules" in tables
    rows = conn.execute(
        """
        SELECT c.id, c.name
        FROM container c
        JOIN space s ON s.id = c.space_id
        WHERE s.name = ? AND c.type = 2
        ORDER BY c.list_order, c.id
        """,
        (space,),
    ).fetchall()
    found: list[dict[str, object]] = []
    for row in rows:
        crate_id = int(row["id"])
        stored: object = None
        if has_rules and "rules" in library._columns(conn, "smart_crate_rules"):  # pyright: ignore[reportPrivateUsage]
            rules_row = conn.execute(
                "SELECT rules FROM smart_crate_rules WHERE container_id = ?",
                (crate_id,),
            ).fetchone()
            stored = None if rules_row is None else rules_row["rules"]
        parsed = _parse_rules(stored)
        live = _flag(parsed)
        rules = _rule_count(parsed)
        matches = _match_count(conn, crate_id)
        names: list[str] = []
        try:
            names = library._ancestry(conn, crate_id)  # pyright: ignore[reportPrivateUsage]
        except (LibraryError, sqlite3.Error, TypeError, ValueError):
            names = []
        if not names:
            names = [library.display_name(_text(row["name"]))]
        found.append(
            {
                "id": crate_id,
                "name": names[-1],
                "path": " / ".join(names),
                "live_updates": live,
                "rule_count": rules,
                "match_count": matches,
                "heavy": _heavy(live, rules, matches),
                "toggleable": live is not None,
                "rules_text": stored if isinstance(stored, str) else None,
            }
        )
    return found


def _public(row: Mapping[str, object]) -> dict[str, object]:
    """Drop the rules text before a crate is sent to the page.

    Args:
        row: A row from :func:`_rows`.

    Returns:
        The page fields. ``rules_text`` is omitted.
    """
    return {key: value for key, value in row.items() if key != "rules_text"}


def _open(database: Path, space: str) -> list[dict[str, object]]:
    """Read smart crates without creating ``-wal`` or ``-shm``.

    Args:
        database: ``master.sqlite``.
        space: Space name.

    Returns:
        The rows from :func:`_rows`.

    Raises:
        LibraryError: The space is unknown, or the database is missing or
            cannot be opened read-only.
    """
    if space not in library.ALLOWED_SPACES:
        raise LibraryError("That space is not available here.")
    conn = gig_check.open_read_only(database)
    try:
        return _rows(conn, space)
    finally:
        conn.close()


def _report(rows: list[dict[str, object]], *, preview: bool, written: bool, snapshot_id: str | None, changed: int) -> dict[str, object]:
    """Build the JSON object the page reads.

    Args:
        rows: Smart crates, including ``rules_text``.
        preview: True when this answer is a plan.
        written: True when a flag was saved.
        snapshot_id: Preimage id, or None when nothing was written.
        changed: How many flags were written.

    Returns:
        The public report. ``heavy_rules`` and ``heavy_matches`` are the
        thresholds. ``checked`` is every smart crate before an id filter.
    """
    public = [_public(row) for row in rows]
    return {
        "checked": len(public),
        "heavy": sum(1 for row in public if row["heavy"]),
        "heavy_rules": HEAVY_RULES,
        "heavy_matches": HEAVY_MATCHES,
        "crates": public,
        "preview": preview,
        "written": written,
        "changed": changed,
        "snapshot_id": snapshot_id,
    }


def scan(database: Path, space: str, ids: list[int] | None = None) -> dict[str, object]:
    """List every smart crate's Live Update flag, rule count, and match count.

    Args:
        database: ``master.sqlite``.
        space: Space name, such as ``Serato Library``.
        ids: Crate ids to keep, or None for every smart crate. ``checked``
            stays the unfiltered count.

    Returns:
        The report. ``preview`` and ``written`` are false. ``changed`` is 0.

    Raises:
        LibraryError: The space is unknown, or the database cannot be read.
    """
    rows = _open(database, space)
    checked = len(rows)
    if ids is not None:
        wanted = set(ids)
        rows = [row for row in rows if int(row["id"]) in wanted]
    report = _report(rows, preview=False, written=False, snapshot_id=None, changed=0)
    report["checked"] = checked
    return report


def _rewrite(text: str, live: bool) -> str | None:
    """Set ``live_updates`` on rules text that already has a boolean flag.

    Args:
        text: Stored rules JSON.
        live: The flag to store.

    Returns:
        Compact JSON, or None when the text is not an object or the key is
        missing or not a boolean. None means this write must not invent a
        flag. Other keys stay, in their stored order.
    """
    parsed = _parse_rules(text)
    if _flag(parsed) is None or parsed is None:
        return None
    parsed["live_updates"] = live
    return json.dumps(parsed, ensure_ascii=False, separators=(",", ":"))


def _put_rules(conn: sqlite3.Connection, crate_id: int, rules: str) -> None:
    """Replace the rules text of one smart crate.

    Args:
        conn: Open write connection.
        crate_id: Smart crate id.
        rules: Rules JSON that already contains a boolean ``live_updates``.

    Raises:
        LibraryError: The rules table has no rules column.

    ``needs_refresh`` is set when that column exists, so Serato notices the
    flag. ``version`` is left as stored. The crate is marked for refresh
    when ``updated_smart_crate`` exists.
    """
    columns = library._columns(conn, "smart_crate_rules")  # pyright: ignore[reportPrivateUsage]
    if "rules" not in columns or "container_id" not in columns:
        raise LibraryError("This library has no smart-crate rules table.", 409)
    sets = ["rules = ?"]
    values: list[object] = [rules]
    if "needs_refresh" in columns:
        sets.append("needs_refresh = ?")
        values.append(1)
    values.append(crate_id)
    conn.execute(
        f"UPDATE smart_crate_rules SET {', '.join(sets)} WHERE container_id = ?",
        values,
    )
    library._mark_smart(conn, crate_id)  # pyright: ignore[reportPrivateUsage]


def _mirror(conn: sqlite3.Connection, crate_id: int, live: bool) -> str | None:
    """Flip the same flag on the main drive database when that copy has one.

    Args:
        conn: Open master write connection.
        crate_id: Master container id.
        live: The flag to store.

    Returns:
        None when the drive copy was updated or there was nothing to update.
        A fixed warning when the drive database could not be written. A
        drive copy whose flag is missing or not a boolean is left as it was.
    """
    external = library._external_ids(conn, [crate_id])  # pyright: ignore[reportPrivateUsage]
    root_path = library._location_paths(conn).get(3)  # pyright: ignore[reportPrivateUsage]
    if not external or root_path is None:
        return None
    target = external[0]

    def apply(root: sqlite3.Connection) -> None:
        """Update the location rules when its flag is already a boolean.

        Args:
            root: Location database connection.
        """
        if "smart_crate_rules" not in library._tables(root):  # pyright: ignore[reportPrivateUsage]
            return
        columns = library._columns(root, "smart_crate_rules")  # pyright: ignore[reportPrivateUsage]
        if "rules" not in columns or "container_id" not in columns:
            return
        row = root.execute(
            "SELECT rules FROM smart_crate_rules WHERE container_id = ?",
            (target,),
        ).fetchone()
        if row is None or not isinstance(row["rules"], str):
            return
        rewritten = _rewrite(row["rules"], live)
        if rewritten is None:
            return
        sets = ["rules = ?"]
        values: list[object] = [rewritten]
        if "needs_refresh" in columns:
            sets.append("needs_refresh = ?")
            values.append(1)
        if "revision" in columns:
            sets.append("revision = ?")
            values.append(library._next_revision(root))  # pyright: ignore[reportPrivateUsage]
        values.append(target)
        root.execute(
            f"UPDATE smart_crate_rules SET {', '.join(sets)} WHERE container_id = ?",
            values,
        )

    warning = library._with_location(root_path, apply)  # pyright: ignore[reportPrivateUsage]
    if warning:
        return "Saved in the main library. The drive copy of this smart crate was left as it was."
    return None


def _fingerprint(conn: sqlite3.Connection) -> tuple[object, ...]:
    """Capture containers, members, and rules a toggle must not change.

    Args:
        conn: Open connection.

    Returns:
        Container rows, member rows, and rules rows, in id order. A missing
        membership or rules table is an empty list.
    """
    containers = conn.execute(
        """
        SELECT id, parent_id, name, type, list_order
        FROM container
        ORDER BY id
        """
    ).fetchall()
    members: list[object] = []
    tables = library._tables(conn)  # pyright: ignore[reportPrivateUsage]
    if "container_asset" in tables:
        columns = library._columns(conn, "container_asset")  # pyright: ignore[reportPrivateUsage]
        if "container_id" in columns:
            members = conn.execute(
                """
                SELECT id, container_id, asset_id, list_order
                FROM container_asset
                ORDER BY id
                """
            ).fetchall()
    rules: list[object] = []
    if "smart_crate_rules" in tables:
        rules = conn.execute(
            "SELECT container_id, rules FROM smart_crate_rules ORDER BY container_id"
        ).fetchall()
    return (
        [tuple(row) for row in containers],
        [tuple(row) for row in members],
        [(int(row[0]), row[1]) for row in rules],
    )


def apply(space: str, ids: list[int], live: bool) -> dict[str, object]:
    """Set Live Update on the selected crates through ``safe_write``.

    Args:
        space: Space name.
        ids: Crate ids. An empty list writes nothing.
        live: The flag to store. Only a crate whose current flag is a
            boolean, and different from ``live``, is written.

    Returns:
        The report for the selected ids. ``written`` is true only when a
        flag was saved. ``snapshot_id`` is set then. ``checked`` is every
        smart crate in the space.

    Raises:
        LibraryError: The space is unknown, the flag did not read back, or
            the version gate refuses the library.
        SeratoOpen: If Serato still has the library open.
    """
    import safe_write

    database = Path(library.MASTER)
    rows = _open(database, space)
    checked = len(rows)
    wanted = set(ids)
    selected = [row for row in rows if int(row["id"]) in wanted]
    changing = [
        row
        for row in selected
        if row["toggleable"] and row["live_updates"] is not live and isinstance(row["rules_text"], str)
    ]
    if not ids or not changing:
        report = _report(selected, preview=False, written=False, snapshot_id=None, changed=0)
        report["checked"] = checked
        return report

    def run(conn: sqlite3.Connection, write: safe_write.Session) -> dict[str, object]:
        """Flip the flag and register the read-back.

        Args:
            conn: Open write connection.
            write: Session that records the expected rows.

        Returns:
            The result dict. ``written`` is false when every selected crate
            already has the requested flag or has no boolean flag.
        """
        live_rows = {int(row["id"]): row for row in _rows(conn, space)}
        before = _fingerprint(conn)
        previous: dict[int, dict[str, object]] = {}
        expected: dict[int, str] = {}
        warning: str | None = None
        for crate_id in ids:
            row = live_rows.get(crate_id)
            if row is None or row["live_updates"] is live or not isinstance(row["rules_text"], str):
                continue
            parsed = _parse_rules(row["rules_text"])
            if parsed is None or _flag(parsed) is None:
                continue
            rewritten = _rewrite(row["rules_text"], live)
            if rewritten is None:
                continue
            _put_rules(conn, crate_id, rewritten)
            mirror_warning = _mirror(conn, crate_id, live)
            if mirror_warning:
                warning = mirror_warning
            previous[crate_id] = parsed
            expected[crate_id] = rewritten
        if not expected:
            report = _report(selected, preview=False, written=False, snapshot_id=None, changed=0)
            report["checked"] = checked
            return report
        write.set_target("Live Update")

        def check(
            copied: sqlite3.Connection,
            expected: dict[int, str] = expected,
            previous: dict[int, dict[str, object]] = previous,
            before: tuple[object, ...] = before,
        ) -> None:
            """Fail when the flag did not stick or another crate changed.

            Args:
                copied: Read-only connection to the temporary database copy.
                expected: Crate id to the rules text this write asked for.
                previous: Rules object from before the flag was set.
                before: Containers, members, and rules from before the write.

            Raises:
                VerifyMismatch: The read-back does not match.
            """
            for crate_id, rules in expected.items():
                row = copied.execute(
                    "SELECT rules FROM smart_crate_rules WHERE container_id = ?",
                    (crate_id,),
                ).fetchone()
                if row is None or row[0] != rules:
                    raise safe_write.VerifyMismatch(FLAG_DID_NOT_STICK)
                parsed = _parse_rules(row[0])
                if _flag(parsed) is not live or parsed is None:
                    raise safe_write.VerifyMismatch(FLAG_DID_NOT_STICK)
                restored = dict(parsed)
                restored["live_updates"] = previous[crate_id].get("live_updates")
                if restored != previous[crate_id]:
                    raise safe_write.VerifyMismatch(FLAG_DID_NOT_STICK)
            after = _fingerprint(copied)
            if after[0] != before[0] or after[1] != before[1]:
                raise safe_write.VerifyMismatch(FLAG_DID_NOT_STICK)
            previous_rules = {int(item[0]): item[1] for item in before[2]}  # type: ignore[index,union-attr]
            current_rules = {int(item[0]): item[1] for item in after[2]}  # type: ignore[index,union-attr]
            for crate_id, rules in previous_rules.items():
                if crate_id in expected:
                    continue
                if current_rules.get(crate_id) != rules:
                    raise safe_write.VerifyMismatch(FLAG_DID_NOT_STICK)

        write.check(check)
        changed_rows = []
        for row in selected:
            item = dict(row)
            if int(row["id"]) in expected:
                item["live_updates"] = live
                item["heavy"] = _heavy(live, row["rule_count"] if isinstance(row["rule_count"], int) else None, row["match_count"] if isinstance(row["match_count"], int) else None)
                item["toggleable"] = True
            changed_rows.append(item)
        report = _report(changed_rows, preview=False, written=True, snapshot_id=write.snapshot_id, changed=len(expected))
        report["checked"] = checked
        if warning:
            report["warning"] = warning
        return report

    return safe_write.run("live_update", "Live Update", run)


def undo(snapshot_id: object) -> dict[str, object]:
    """Put one Live Update preimage back.

    Args:
        snapshot_id: Id returned by a toggle that wrote.

    Returns:
        The undo result. ``written`` is true.

    Raises:
        LibraryError: The id is missing or the preimage cannot be restored.
        SeratoOpen: If Serato DJ is open.
    """
    import safe_write

    if not isinstance(snapshot_id, str) or not snapshot_id.strip():
        raise LibraryError("The pre-write snapshot is missing.", 409)
    record = safe_write.undo_preimage(
        snapshot_id,
        operation="live_update_undo",
        target="Live Update",
    )
    return {
        "ok": True,
        "action": "undo",
        "checked": 0,
        "heavy": 0,
        "heavy_rules": HEAVY_RULES,
        "heavy_matches": HEAVY_MATCHES,
        "crates": [],
        "preview": False,
        "written": True,
        "changed": 0,
        "snapshot_id": snapshot_id,
        "operation": record,
    }


def action(payload: Mapping[str, object]) -> dict[str, object]:
    """Run one ``POST /api/live-update`` request.

    Args:
        payload: ``action`` is ``preview``, ``apply``, or ``undo``.
            ``preview`` and ``apply`` take ``space`` and optional ``ids``.
            ``apply`` writes only when ``confirm`` is true, ``ids`` is a
            list, and ``live_updates`` is a boolean. ``undo`` takes
            ``snapshot_id`` and ``confirm`` true.

    Returns:
        That action's result.

    Raises:
        LibraryError: The action or a field is not valid.
        SeratoOpen: If a write runs while Serato DJ is open.
    """
    kind = payload.get("action")
    if kind == "undo":
        if payload.get("confirm") is not True:
            raise LibraryError("That request is not valid.", 400)
        return undo(payload.get("snapshot_id"))
    space = payload.get("space") or library.LIBRARY_SPACE
    if not isinstance(space, str):
        raise LibraryError("That space is not available here.")
    if kind not in _ACTIONS or not isinstance(kind, str):
        raise LibraryError("That action is not available.")
    ids = _parse_ids(payload.get("ids"))
    if kind == "preview" or payload.get("confirm") is not True:
        report = scan(Path(library.MASTER), space, ids)
        report["preview"] = True
        report["written"] = False
        return report
    if ids is None:
        raise LibraryError("That request is not valid.", 400)
    live = payload.get("live_updates")
    if not isinstance(live, bool):
        raise LibraryError("That request is not valid.", 400)
    return apply(space, ids, live)
