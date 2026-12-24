"""Swap streaming crate rows for matching local files in place (#646).

A stream and a local file count as the same track only when the artist
and the title are identical, including text in brackets, and their
lengths are within two seconds. A remix never matches its original.
A streaming row with two or more such local files is skipped and
reported. When the crate already holds the local file, the streaming
row stays so the DJ can remove it.

``plan`` is read-only. ``apply`` with ``confirm`` true swaps each
proposed membership in place through ``safe_write`` while Serato is
quit, keeping crate order, then reads the crate back. ``undo`` puts
that preimage back when the library still matches. Ideas only from
Rekord Ripper (MIT OR Apache-2.0); this module does not reuse that
source.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path

import library
from library import LibraryError

STORE_NAME = "crate-relink-undo.json"
DURATION_MS = 2000
NEEDS_CRATE = "Choose a crate to swap streaming tracks."
NOT_IN_SPACE = "That crate is not in this space."
NO_LIBRARY = "No Serato library was found on this computer."
UNDO_MISSING = "There is no streaming swap to undo."
UNDO_STALE = "The library changed since this streaming swap. Nothing was restored."
SMART_CRATE = "Smart crates choose their tracks from rules."
INVALID = "That request is not valid."
UNAVAILABLE = "That action is not available."
SPACE_UNAVAILABLE = "That space is not available here."
MISMATCH = "That streaming swap does not match the current list."
_MISSING_SNAPSHOT = "The pre-write snapshot is missing."

REASON_EXACT = "exact"
REASON_NO_MATCH = "no_match"
REASON_AMBIGUOUS = "ambiguous"
REASON_ALREADY = "already_present"
REASON_NO_DURATION = "no_duration"
REASON_DRIVE = "drive_mismatch"

Plan = dict[str, object]


def _text(value: object) -> str:
    """Return a stripped string, or an empty one."""
    return value.strip() if isinstance(value, str) else ""


def _int(value: object) -> int | None:
    """Return an int column, or None. A bool is not an int."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return None


def duration_ms(row: sqlite3.Row | Mapping[str, object]) -> int | None:
    """Return the stored length in milliseconds.

    Args:
        row: Asset row with ``length_ms`` and optionally ``length_sec``.

    Returns:
        Milliseconds when a positive length is stored, otherwise None.
    """
    import local_mirrors

    raw_ms = local_mirrors._field(row, "length_ms")
    millis = _int(raw_ms)
    if millis is not None and millis > 0:
        return millis
    raw_sec = local_mirrors._field(row, "length_sec")
    seconds = _int(raw_sec)
    if seconds is not None and seconds > 0:
        return seconds * 1000
    return None


def same_track(
    stream: sqlite3.Row | Mapping[str, object],
    local: sqlite3.Row | Mapping[str, object],
) -> bool:
    """Return whether artist, title, and duration identify one track.

    Artist and title must be identical after stripping, including
    bracketed remix text. Lengths must both be known and within two
    seconds. Punctuation is kept.

    Args:
        stream: Streaming asset.
        local: Local asset.

    Returns:
        True when the pair is a match.
    """
    import local_mirrors

    if _text(local_mirrors._field(stream, "artist")) != _text(
        local_mirrors._field(local, "artist")
    ):
        return False
    if _text(local_mirrors._field(stream, "name")) != _text(
        local_mirrors._field(local, "name")
    ):
        return False
    stream_ms = duration_ms(stream)
    local_ms = duration_ms(local)
    if stream_ms is None or local_ms is None:
        return False
    return abs(stream_ms - local_ms) <= DURATION_MS


def _crate_id(raw: object) -> int:
    """Return a positive crate id.

    Args:
        raw: JSON or query crate id. A bool is rejected.

    Returns:
        The crate id.

    Raises:
        LibraryError: Missing or not a positive int (400).
    """
    if isinstance(raw, bool) or raw is None or raw == "":
        raise LibraryError(NEEDS_CRATE, 400)
    if isinstance(raw, int) and raw > 0:
        return raw
    if isinstance(raw, str) and raw.isdigit() and int(raw) > 0:
        return int(raw)
    raise LibraryError(NEEDS_CRATE, 400)


def _crate_ids(payload: Mapping[str, object]) -> list[int]:
    """Return unique crate ids from ``crate`` or ``crates``.

    Args:
        payload: Request with ``crate`` and/or ``crates``.

    Returns:
        Crate ids in request order.

    Raises:
        LibraryError: No crate, or a value that is not a positive int.
    """
    found: list[int] = []
    seen: set[int] = set()
    raw_list = payload.get("crates")
    if raw_list is not None:
        if not isinstance(raw_list, list) or not raw_list:
            raise LibraryError(NEEDS_CRATE, 400)
        for item in raw_list:
            crate_id = _crate_id(item)
            if crate_id not in seen:
                seen.add(crate_id)
                found.append(crate_id)
    if payload.get("crate") is not None:
        crate_id = _crate_id(payload.get("crate"))
        if crate_id not in seen:
            found.append(crate_id)
    if not found:
        raise LibraryError(NEEDS_CRATE, 400)
    return found


def _require_space(space: object) -> str:
    """Return an allowed space name."""
    if not isinstance(space, str) or space not in library.ALLOWED_SPACES:
        raise LibraryError(SPACE_UNAVAILABLE)
    return space


def _require_library(path: Path) -> None:
    """Refuse a missing library without creating it or naming the path."""
    try:
        missing = path.is_symlink() or not path.is_file()
    except (OSError, ValueError):
        missing = True
    if missing:
        raise LibraryError(NO_LIBRARY, 404)


def _open_read(path: Path) -> sqlite3.Connection:
    """Open a read-only copy of the library."""
    _require_library(path)
    try:
        return library.read_conn(path)
    except LibraryError as exc:
        if "Serato library not found" in exc.message:
            raise LibraryError(NO_LIBRARY, 404) from None
        raise


def _source_row(conn: sqlite3.Connection, crate_id: int, space: str) -> sqlite3.Row:
    """Load a normal crate. The space root and a smart crate are refused."""
    try:
        row = library._container(conn, crate_id, space)
    except LibraryError as exc:
        if exc.message == NOT_IN_SPACE:
            raise LibraryError(NOT_IN_SPACE, 400) from None
        raise
    if int(row["type"]) == 0:
        raise LibraryError(NEEDS_CRATE, 400)
    if int(row["type"]) == 2:
        raise LibraryError(SMART_CRATE)
    return row


def _member_rows(conn: sqlite3.Connection, crate_id: int) -> list[sqlite3.Row]:
    """Return crate members in list order, with identity and length columns."""
    import local_mirrors

    columns = local_mirrors.asset_columns(conn)
    extra = []
    present = {str(row[1]) for row in conn.execute("PRAGMA table_info(asset)")}
    if "length_sec" in present:
        extra.append("a.length_sec")
    else:
        extra.append("NULL AS length_sec")
    select = columns + ", " + ", ".join(extra)
    ca_columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(container_asset)")}
    tables = {str(row[0]) for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if "location_container_id" in ca_columns and "location_container" in tables:
        return list(
            conn.execute(
                f"""
                SELECT ca.id AS membership_id, ca.list_order AS list_order, {select}
                FROM container_asset ca
                JOIN location_container lc ON lc.id = ca.location_container_id
                JOIN asset a ON a.id = ca.asset_id
                WHERE lc.container_id = ?
                ORDER BY ca.list_order, ca.id
                """,
                (crate_id,),
            )
        )
    if "container_id" in ca_columns:
        return list(
            conn.execute(
                f"""
                SELECT ca.id AS membership_id, ca.list_order AS list_order, {select}
                FROM container_asset ca
                JOIN asset a ON a.id = ca.asset_id
                WHERE ca.container_id = ?
                ORDER BY ca.list_order, ca.id
                """,
                (crate_id,),
            )
        )
    return []


def _space_assets(conn: sqlite3.Connection, space: str) -> list[sqlite3.Row]:
    """Return every asset in the space with identity and length columns."""
    import local_mirrors

    columns = local_mirrors.asset_columns(conn)
    present = {str(row[1]) for row in conn.execute("PRAGMA table_info(asset)")}
    length_sec = "a.length_sec" if "length_sec" in present else "NULL AS length_sec"
    return list(
        conn.execute(
            f"""
            SELECT {columns}, {length_sec}
            FROM asset a
            JOIN space_asset sa ON sa.asset_id = a.id
            JOIN space s ON s.id = sa.space_id
            WHERE s.name = ?
            ORDER BY a.id
            """,
            (space,),
        )
    )


def _is_local(row: sqlite3.Row | Mapping[str, object]) -> bool:
    """Return whether this row is a local file that opens."""
    import local_mirrors
    import streaming_swap

    if local_mirrors.service_of(row):
        return False
    stored = streaming_swap._text(local_mirrors._field(row, "portable_id"))
    return streaming_swap._opens(stored)


def _local_index(
    rows: Sequence[sqlite3.Row],
) -> dict[tuple[str, str], list[sqlite3.Row]]:
    """Index local files that open by exact artist and title."""
    index: dict[tuple[str, str], list[sqlite3.Row]] = {}
    for row in rows:
        if not _is_local(row):
            continue
        key = (_text(row["artist"]), _text(row["name"]))
        if not key[1]:
            continue
        index.setdefault(key, []).append(row)
    return index


def _matches(
    stream: sqlite3.Row,
    index: Mapping[tuple[str, str], Sequence[sqlite3.Row]],
) -> list[sqlite3.Row]:
    """Return local files whose artist, title, and duration match."""
    key = (_text(stream["artist"]), _text(stream["name"]))
    found: list[sqlite3.Row] = []
    for local in index.get(key, ()):
        if same_track(stream, local):
            found.append(local)
    return found


def _cannot_place(conn: sqlite3.Connection, crate_id: int, local_id: int) -> bool:
    """Return whether this crate cannot hold the local file's drive.

    ``_ensure_location_container`` refuses a crate that is not stored on a
    drive that has its own database. The dry run names that as
    ``drive_mismatch`` instead of proposing a swap that apply would refuse.
    """
    columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(container_asset)")}
    tables = {str(row[0]) for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if "location_container_id" not in columns or "location_container" not in tables:
        return False
    asset = library._asset_location(conn, local_id)
    location_id = int(asset["location_id"] or 0)
    found = conn.execute(
        """
        SELECT id FROM location_container
        WHERE container_id = ? AND location_id = ?
        """,
        (crate_id, location_id),
    ).fetchone()
    if found is not None:
        return False
    return location_id in library._location_paths(conn)


def _row_plan(
    conn: sqlite3.Connection,
    crate_id: int,
    stream: sqlite3.Row,
    members: set[int],
    claimed: set[int],
    index: Mapping[tuple[str, str], Sequence[sqlite3.Row]],
) -> dict[str, object]:
    """Describe one streaming row in crate order."""
    stream_id = int(stream["id"])
    title = _text(stream["name"])
    artist = _text(stream["artist"])
    import local_mirrors

    service = local_mirrors.service_of(stream) or ""
    base: dict[str, object] = {
        "membership_id": int(stream["membership_id"]),
        "list_order": _int(stream["list_order"]),
        "stream_id": stream_id,
        "title": title,
        "artist": artist,
        "service": service,
        "stream_ms": duration_ms(stream),
        "local_id": None,
        "local_title": None,
        "local_artist": None,
        "local_ms": None,
        "reason": REASON_NO_MATCH,
        "candidates": [],
    }
    if duration_ms(stream) is None:
        base["reason"] = REASON_NO_DURATION
        return base
    matches = _matches(stream, index)
    base["candidates"] = [
        {
            "id": int(item["id"]),
            "title": _text(item["name"]),
            "artist": _text(item["artist"]),
            "length_ms": duration_ms(item),
        }
        for item in matches
    ]
    if not matches:
        return base
    if len(matches) > 1:
        base["reason"] = REASON_AMBIGUOUS
        return base
    local = matches[0]
    local_id = int(local["id"])
    if local_id in members or local_id in claimed:
        base["reason"] = REASON_ALREADY
        base["local_id"] = local_id
        base["local_title"] = _text(local["name"])
        base["local_artist"] = _text(local["artist"])
        base["local_ms"] = duration_ms(local)
        return base
    if _cannot_place(conn, crate_id, local_id):
        base["reason"] = REASON_DRIVE
        base["local_id"] = local_id
        base["local_title"] = _text(local["name"])
        base["local_artist"] = _text(local["artist"])
        base["local_ms"] = duration_ms(local)
        return base
    base["reason"] = REASON_EXACT
    base["local_id"] = local_id
    base["local_title"] = _text(local["name"])
    base["local_artist"] = _text(local["artist"])
    base["local_ms"] = duration_ms(local)
    return base


def _crate_plan(
    conn: sqlite3.Connection,
    crate_id: int,
    space: str,
    index: Mapping[tuple[str, str], Sequence[sqlite3.Row]],
) -> dict[str, object]:
    """Plan swaps for one crate without writing."""
    source = _source_row(conn, crate_id, space)
    members_rows = _member_rows(conn, crate_id)
    members = {int(row["id"]) for row in members_rows}
    claimed: set[int] = set()
    rows: list[dict[str, object]] = []
    for row in members_rows:
        import local_mirrors

        if not local_mirrors.service_of(row):
            continue
        planned = _row_plan(conn, crate_id, row, members, claimed, index)
        if planned["reason"] == REASON_EXACT and isinstance(planned["local_id"], int):
            claimed.add(int(planned["local_id"]))
        rows.append(planned)
    swaps = [item for item in rows if item["reason"] == REASON_EXACT]
    stored = source["name"] if isinstance(source["name"], str) else ""
    return {
        "crate": crate_id,
        "name": library.display_name(stored),
        "rows": rows,
        "swaps": swaps,
        "order": [int(row["id"]) for row in members_rows],
    }


def plan(database: Path, space: str, crates: Sequence[int]) -> Plan:
    """List streaming rows in the chosen crates and the proposed local match.

    Args:
        database: ``master.sqlite``.
        space: Space name.
        crates: Crate ids.

    Returns:
        ``preview`` true, ``written`` false, and one plan per crate.
        Each streaming row names the match or why none was chosen.

    Raises:
        LibraryError: The library or a crate is missing, or the space
            is not available.
    """
    _require_space(space)
    conn = _open_read(database)
    try:
        library._space_id(conn, space)
        assets = _space_assets(conn, space)
        index = _local_index(assets)
        planned = [_crate_plan(conn, crate_id, space, index) for crate_id in crates]
    finally:
        conn.close()
    swap_count = sum(len(item["swaps"]) for item in planned)  # type: ignore[arg-type]
    return {
        "ok": True,
        "preview": True,
        "written": False,
        "undone": False,
        "space": space,
        "crates": planned,
        "swap_count": swap_count,
        "snapshot_id": None,
    }


def _swap_membership(
    conn: sqlite3.Connection,
    crate_id: int,
    membership_id: int,
    stream_id: int,
    local_id: int,
    space: str,
) -> str | None:
    """Point one membership row at the local asset and keep list order.

    Args:
        conn: Open write connection.
        crate_id: Container id.
        membership_id: ``container_asset`` row.
        stream_id: Streaming asset currently in that row.
        local_id: Local asset to put in the same place.
        space: Space name.

    Returns:
        A location-database warning, or None.

    Raises:
        LibraryError: The local track is not in the space, or the crate
            is not stored on that track's drive.
    """
    row = conn.execute(
        "SELECT id, asset_id, list_order FROM container_asset WHERE id = ?",
        (membership_id,),
    ).fetchone()
    if row is None or int(row["asset_id"]) != stream_id:
        raise LibraryError(MISMATCH, 400)
    already = _member_rows(conn, crate_id)
    if any(int(item["id"]) == local_id for item in already):
        raise LibraryError(MISMATCH, 400)
    space_asset_id = library._space_asset(conn, local_id, space, create=False)
    columns = {str(item[1]) for item in conn.execute("PRAGMA table_info(container_asset)")}
    values: dict[str, object] = {"asset_id": local_id}
    if "space_asset_id" in columns:
        values["space_asset_id"] = space_asset_id
    if "location_container_id" in columns:
        asset = library._asset_location(conn, local_id)
        location_id = int(asset["location_id"] or 0)
        values["location_container_id"] = library._ensure_location_container(
            conn, crate_id, location_id
        )
    if "revision" in columns:
        values["revision"] = library._next_revision(conn)
    library._assign(conn, "container_asset", values, "id = ?", membership_id)
    warning = library._mirror_membership(conn, crate_id, stream_id, space, False)
    added = library._mirror_membership(conn, crate_id, local_id, space, True)
    _restore_location_order(conn, crate_id, local_id, space, _int(row["list_order"]))
    return warning or added


def _restore_location_order(
    conn: sqlite3.Connection,
    crate_id: int,
    local_id: int,
    space: str,
    list_order: int | None,
) -> None:
    """Put the mirrored local membership back at the swapped list order.

    Only location 3 is mirrored into ``root.sqlite``. A file on another
    drive is left alone, matching ``library._mirror_membership``.
    """
    if list_order is None:
        return
    asset = library._asset_location(conn, local_id)
    if int(asset["location_id"] or 0) != 3:
        return
    external = library._external_ids(conn, [crate_id])
    if not external:
        return
    root_path = library._location_paths(conn).get(3)
    if not root_path or asset["external_id"] is None:
        return

    def apply(root: sqlite3.Connection) -> str | None:
        space_row = root.execute("SELECT id FROM space WHERE name = ?", (space,)).fetchone()
        if space_row is None:
            return None
        asset_row = root.execute(
            """
            SELECT sa.id FROM space_asset sa
            WHERE sa.asset_id = ? AND sa.space_id = ?
            """,
            (int(asset["external_id"]), int(space_row[0])),
        ).fetchone()
        if asset_row is None:
            return None
        columns = {str(item[1]) for item in root.execute("PRAGMA table_info(container_asset)")}
        if "list_order" not in columns or "container_id" not in columns:
            return None
        root.execute(
            """
            UPDATE container_asset SET list_order = ?
            WHERE container_id = ? AND space_asset_id = ?
            """,
            (list_order, external[0], int(asset_row[0])),
        )
        return None

    library._with_location(root_path, apply)


def _expected_order(
    members: Sequence[sqlite3.Row],
    swaps: Sequence[Mapping[str, object]],
) -> list[int]:
    """Return crate order after the proposed in-place swaps.

    The swap is keyed by membership row, so a streaming track listed
    twice changes only the planned row.
    """
    mapping: dict[int, int] = {}
    for item in swaps:
        membership_id = item.get("membership_id")
        local_id = item.get("local_id")
        if (
            isinstance(membership_id, bool)
            or not isinstance(membership_id, int)
            or isinstance(local_id, bool)
            or not isinstance(local_id, int)
        ):
            continue
        mapping[membership_id] = local_id
    return [
        mapping.get(int(row["membership_id"]), int(row["id"]))
        for row in members
    ]


def _introduced_duplicate(before: Sequence[int], after: Sequence[int]) -> bool:
    """Return whether the swap listed a track more times than before."""
    prior = Counter(before)
    now = Counter(after)
    return any(count > 1 and count > prior.get(asset_id, 0) for asset_id, count in now.items())


def apply(database: Path, space: str, crates: Sequence[int]) -> Plan:
    """Swap proposed streaming rows in place in one safe-write session.

    An empty plan does not write. The live plan is rebuilt first. A
    membership that is no longer the planned pair is refused.

    Args:
        database: ``master.sqlite``.
        space: Space name.
        crates: Crate ids.

    Returns:
        ``written`` true and ``snapshot_id`` when a crate changed.

    Raises:
        LibraryError: The library, a crate, or a pair is not usable.
        library.SeratoOpen: Serato holds the library.
    """
    preview = plan(database, space, crates)
    crates_plan = preview.get("crates")
    if not isinstance(crates_plan, list):
        raise LibraryError(INVALID)
    pending: list[tuple[int, list[dict[str, object]]]] = []
    for item in crates_plan:
        if not isinstance(item, dict):
            continue
        swaps = item.get("swaps")
        order = item.get("order")
        crate_id = item.get("crate")
        if not isinstance(crate_id, int) or not isinstance(swaps, list) or not isinstance(order, list):
            continue
        ready = [row for row in swaps if isinstance(row, dict)]
        if ready:
            pending.append((crate_id, ready))
    if not pending:
        preview["preview"] = False
        preview["written"] = False
        preview["snapshot_id"] = None
        return preview

    def write(copied: sqlite3.Connection, session: object) -> Plan:
        import safe_write

        warnings: list[str] = []
        expected: dict[int, tuple[list[int], list[int]]] = {}
        for crate_id, swaps in pending:
            _source_row(copied, crate_id, space)
            live_rows = _member_rows(copied, crate_id)
            live_order = [int(row["id"]) for row in live_rows]
            planned_order = next(
                (
                    [int(asset_id) for asset_id in item["order"]]
                    for item in crates_plan
                    if isinstance(item, dict) and item.get("crate") == crate_id and isinstance(item.get("order"), list)
                ),
                None,
            )
            if planned_order is None or live_order != planned_order:
                raise LibraryError(MISMATCH, 400)
            expected[crate_id] = (_expected_order(live_rows, swaps), live_order)
            for swap in swaps:
                membership_id = swap.get("membership_id")
                stream_id = swap.get("stream_id")
                local_id = swap.get("local_id")
                if (
                    isinstance(membership_id, bool)
                    or not isinstance(membership_id, int)
                    or isinstance(stream_id, bool)
                    or not isinstance(stream_id, int)
                    or isinstance(local_id, bool)
                    or not isinstance(local_id, int)
                ):
                    raise LibraryError(MISMATCH, 400)
                warning = _swap_membership(
                    copied, crate_id, membership_id, stream_id, local_id, space
                )
                if warning:
                    warnings.append(warning)

        def check(
            verify: sqlite3.Connection,
            expected: dict[int, tuple[list[int], list[int]]] = expected,
        ) -> None:
            for crate_id, (order, before) in expected.items():
                now = [int(row["id"]) for row in _member_rows(verify, crate_id)]
                if now != order:
                    raise safe_write.VerifyMismatch("The crate order does not match.")
                if _introduced_duplicate(before, now):
                    raise safe_write.VerifyMismatch("The crate lists a track twice.")

        session.check(check)  # type: ignore[attr-defined]
        session.set_target("streaming swap")  # type: ignore[attr-defined]
        snapshot_id = session.snapshot_id  # type: ignore[attr-defined]
        result: Plan = {
            "ok": True,
            "preview": False,
            "written": True,
            "undone": False,
            "space": space,
            "crates": crates_plan,
            "swap_count": sum(len(swaps) for _crate, swaps in pending),
            "snapshot_id": snapshot_id,
        }
        if warnings:
            result["warning"] = warnings[0]
        return result

    import safe_write

    result = safe_write.run("crate_relink", "streaming swap", write)
    snapshot_id = result.get("snapshot_id")
    if result.get("written") and isinstance(snapshot_id, str) and snapshot_id:
        try:
            _remember(snapshot_id, database)
        except (OSError, sqlite3.Error, LibraryError):
            result["snapshot_id"] = None
        fresh = plan(database, space, crates)
        fresh["preview"] = False
        fresh["written"] = True
        fresh["snapshot_id"] = result.get("snapshot_id")
        fresh["swap_count"] = result.get("swap_count")
        if result.get("warning"):
            fresh["warning"] = result["warning"]
        return fresh
    result["snapshot_id"] = None
    return result


def _store_path() -> Path:
    """Return ``crate-relink-undo.json`` beside settings."""
    import app_config

    return app_config.config_dir() / STORE_NAME


def _library_key(database: Path | None = None) -> str:
    """Key the undo record by the library file it belongs to."""
    path = Path(library.MASTER) if database is None else database
    return str(path.resolve())


def _read_store() -> dict[str, dict[str, object]]:
    """Read every remembered undo. A damaged file reads as empty."""
    try:
        data = json.loads(_store_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    found: dict[str, dict[str, object]] = {}
    for key, value in data.items():
        if isinstance(value, dict):
            found[str(key)] = value
    return found


def _write_store(data: Mapping[str, Mapping[str, object]]) -> None:
    """Replace the undo file beside settings, not in the library."""
    path = _store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _quote_ident(name: str) -> str:
    """Quote one SQLite identifier."""
    return '"' + name.replace('"', '""') + '"'


def _fingerprint_conn(conn: sqlite3.Connection) -> str:
    """Hash every user table so a later edit is visible."""
    digest = hashlib.sha256()
    tables = conn.execute(
        """
        SELECT name FROM sqlite_master
        WHERE type = 'table' AND name NOT LIKE 'sqlite_%'
        ORDER BY name
        """
    ).fetchall()
    for (name,) in tables:
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            continue
        quoted = _quote_ident(name)
        digest.update(name.encode())
        columns = conn.execute(f"PRAGMA table_info({quoted})").fetchall()
        for column in columns:
            digest.update(b"\0")
            digest.update(str(column[1]).encode())
        rows = conn.execute(f"SELECT * FROM {quoted} ORDER BY rowid").fetchall()
        for row in rows:
            for cell in row:
                digest.update(b"\x1f")
                if cell is None:
                    digest.update(b"\x00")
                elif isinstance(cell, bytes):
                    digest.update(cell)
                else:
                    digest.update(str(cell).encode())
            digest.update(b"\x1e")
    return digest.hexdigest()


def _fingerprint_file(path: Path) -> str | None:
    """Hash one database file without opening the live file for write."""
    try:
        if path.is_symlink() or not path.is_file():
            return None
    except (OSError, ValueError):
        return None
    conn = library.read_conn(path)
    try:
        return _fingerprint_conn(conn)
    finally:
        conn.close()


def _fingerprint(database: Path | None = None) -> dict[str, str | None]:
    """Hash the master database and ``root.sqlite`` when it is present."""
    master = (Path(library.MASTER) if database is None else database).resolve()
    return {
        "master": _fingerprint_file(master),
        "root": _fingerprint_file(master.parent / "root.sqlite"),
    }


def _remember(snapshot_id: str, database: Path | None = None) -> None:
    """Store the preimage id and the library fingerprint for this file."""
    data = _read_store()
    data[_library_key(database)] = {
        "snapshot_id": snapshot_id,
        "fingerprint": _fingerprint(database),
    }
    _write_store(data)


def _forget(database: Path | None = None) -> None:
    """Drop the undo record for the open library."""
    data = _read_store()
    data.pop(_library_key(database), None)
    _write_store(data)


def _record(database: Path | None = None) -> dict[str, object] | None:
    """Return the undo record for the open library, if one was stored."""
    found = _read_store().get(_library_key(database))
    if not isinstance(found, dict):
        return None
    snapshot_id = found.get("snapshot_id")
    fingerprint = found.get("fingerprint")
    if not isinstance(snapshot_id, str) or not snapshot_id:
        return None
    if not isinstance(fingerprint, dict):
        return None
    return {"snapshot_id": snapshot_id, "fingerprint": fingerprint}


def _preimage_ready(snapshot_id: str) -> bool:
    """Return whether that preimage directory is still a real folder."""
    import safe_write

    directory = safe_write._image_dir(snapshot_id)
    return directory is not None and not directory.is_symlink() and directory.is_dir()


def _undo_snapshot(database: Path | None = None) -> str | None:
    """Return the snapshot id undo can still apply, or None."""
    record = _record(database)
    if record is None:
        return None
    snapshot_id = str(record["snapshot_id"])
    if not _preimage_ready(snapshot_id):
        _forget(database)
        return None
    if _fingerprint(database) != record["fingerprint"]:
        return None
    return snapshot_id


def undo(snapshot_id: str, database: Path | None = None) -> Plan:
    """Put the streaming-swap preimage back when the library still matches.

    Args:
        snapshot_id: Id returned by apply.

    Returns:
        ``undone`` true.

    Raises:
        LibraryError: The id does not match, the library changed, or the
            preimage is missing.
        library.SeratoOpen: Serato still holds the library.
    """
    import safe_write

    if not isinstance(snapshot_id, str) or not snapshot_id:
        raise LibraryError(UNDO_MISSING, 409)
    record = _record(database)
    if record is None or record.get("snapshot_id") != snapshot_id:
        raise LibraryError(UNDO_MISSING, 409)
    if not _preimage_ready(snapshot_id):
        _forget(database)
        raise LibraryError(UNDO_MISSING, 409)
    if _fingerprint(database) != record["fingerprint"]:
        raise LibraryError(UNDO_STALE, 409)
    try:
        safe_write.undo_preimage(snapshot_id, operation="crate_relink_undo", target="streaming swap")
    except LibraryError as exc:
        if exc.message == _MISSING_SNAPSHOT:
            _forget(database)
        raise
    _forget(database)
    return {
        "ok": True,
        "preview": False,
        "written": True,
        "undone": True,
        "snapshot_id": snapshot_id,
    }


def list_plan(database: Path, space: str, crate: object, crates: object = None) -> Plan:
    """Build a dry-run plan from GET query values."""
    payload: dict[str, object] = {"crate": crate}
    if crates is not None:
        payload["crates"] = crates
    return plan(database, _require_space(space), _crate_ids(payload))


def action(payload: Mapping[str, object]) -> Plan:
    """Run one ``POST /api/crate-relink`` request.

    Args:
        payload: ``action`` is ``preview``, ``apply``, or ``undo``.
            ``apply`` writes only when ``confirm`` is true. ``undo``
            without ``confirm`` reports ``snapshot_id`` and does not write.

    Returns:
        That action's result. ``written`` is false when nothing was saved.

    Raises:
        LibraryError: The action or a field is not valid, or undo cannot
            restore.
        library.SeratoOpen: A real apply or undo runs while Serato holds
            the library.
    """
    kind = payload.get("action")
    space = payload.get("space") or library.LIBRARY_SPACE
    space_name = _require_space(space)
    database = Path(library.MASTER)
    confirm = payload.get("confirm") is True
    if kind == "preview" or (kind == "apply" and not confirm):
        crates = _crate_ids(payload)
        result = plan(database, space_name, crates)
        result["preview"] = True
        result["written"] = False
        return result
    if kind == "apply":
        return apply(database, space_name, _crate_ids(payload))
    if kind == "undo":
        if not confirm:
            return {
                "ok": True,
                "preview": True,
                "written": False,
                "undone": False,
                "snapshot_id": _undo_snapshot(database),
            }
        raw_id = payload.get("snapshot_id")
        if not isinstance(raw_id, str) or not raw_id:
            raise LibraryError(UNDO_MISSING, 409)
        return undo(raw_id, database)
    raise LibraryError(UNAVAILABLE)
