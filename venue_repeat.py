"""Venue repeat guard: tag History sessions, flag repeats, Fresh crate (#520).

Venue tags live in ``venue-sessions.json`` beside ``settings.json``. The
file is replaced through a temporary file. Serato History folders, session
files, play counts, and ``history_session`` / ``history_entry`` rows are
never written. A missing venue is untagged. The session name is not used
as a venue.

Flagging repeats in a gig crate is a read-only report. Building or
refreshing ``Fresh for <venue>`` writes one crate under
``_crateCraft generated`` through ``safe_write`` while Serato is quit, and
undo puts that preimage back when the library still matches.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
from collections.abc import Mapping, Sequence
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

import library
from library import LibraryError

logger = logging.getLogger("serato.library.venue_repeat")

STORE_NAME = "venue-sessions.json"
UNDO_NAME = "venue-repeat-undo.json"
BOOKINGS_NAME = "bookings.json"
GENERATED_FOLDER = "_crateCraft generated"
CRATE_PREFIX = "Fresh for "
DEFAULT_DAYS = 90
DAYS_MAX = 3650
VENUE_LIMIT = 80
INVALID = "That request is not valid."
SAVE_FAILED = "The venue tags could not be saved."
NEEDS_VENUE = "Choose a venue."
NEEDS_CRATE = "Choose a crate to check for venue repeats."
NOT_IN_SPACE = "That crate is not in this space."
SESSION_MISSING = "That history session is not in the library."
SPACE_UNAVAILABLE = "That space is not available here."
UNDO_MISSING = "There is no Fresh for venue snapshot to undo."
UNDO_STALE = "The library changed since the Fresh for venue crate was built."
_MISSING_SNAPSHOT = "The pre-write snapshot is missing."
_MEMBER_SQL = """
SELECT ca.asset_id FROM container_asset ca
JOIN location_container lc ON lc.id = ca.location_container_id
WHERE lc.container_id = ?
ORDER BY ca.list_order, ca.id
"""

_lock = threading.Lock()


def store_path() -> Path:
    """Return the venue-tag file beside settings.

    Returns:
        ``venue-sessions.json``. The file is not created.
    """
    import app_config

    return app_config.config_dir() / STORE_NAME


def _undo_path() -> Path:
    """Return the crate-undo file beside settings.

    Returns:
        ``venue-repeat-undo.json``. The file is not created.
    """
    import app_config

    return app_config.config_dir() / UNDO_NAME


def bookings_path() -> Path:
    """Return the optional #389 bookings file beside settings.

    Returns:
        ``bookings.json``. The file is not created.
    """
    import app_config

    return app_config.config_dir() / BOOKINGS_NAME


def _library_key() -> str:
    """Key tags by the open library file.

    Returns:
        The resolved path of ``library.MASTER``. The file is not opened.
    """
    return str(Path(library.MASTER).resolve())


def _clock() -> datetime:
    """Return the current local time.

    Returns:
        A timezone-aware datetime. Tests replace this function.
    """
    return datetime.now().astimezone()


def _moment(now: datetime | None) -> datetime:
    """Return the timezone-aware instant this request uses.

    Args:
        now: Caller clock, or None for :func:`_clock`.

    Returns:
        That instant, still in its own timezone.

    Raises:
        LibraryError: If ``now`` has no timezone.
    """
    if now is None:
        return _clock()
    if now.tzinfo is None:
        raise LibraryError(INVALID, 400)
    return now


def _clean_venue(raw: object) -> str:
    """Return a typed venue name.

    Args:
        raw: JSON venue text.

    Returns:
        The stripped name.

    Raises:
        LibraryError: Missing, blank, too long, or contains a line break
            or a null character.
    """
    if not isinstance(raw, str):
        raise LibraryError(NEEDS_VENUE, 400)
    text = raw.strip()
    if not text or "\x00" in text or "\n" in text or "\r" in text:
        raise LibraryError(NEEDS_VENUE, 400)
    if len(text) > VENUE_LIMIT:
        raise LibraryError(INVALID, 400)
    return text


def _venue_key(name: str) -> str:
    """Fold a venue name for matching.

    Args:
        name: Stored or typed venue.

    Returns:
        Case-folded stripped text.
    """
    return name.strip().casefold()


def _session_id(raw: object) -> int:
    """Return a history session id.

    Args:
        raw: JSON or query value.

    Returns:
        A positive integer.

    Raises:
        LibraryError: Not an int, a bool, or less than 1.
    """
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 1:
        raise LibraryError(INVALID, 400)
    return raw


def _crate_id(raw: object) -> int:
    """Return a crate id.

    Args:
        raw: JSON or query value. A digit string is accepted on GET.

    Returns:
        A positive integer.

    Raises:
        LibraryError: Missing, ``all``, or not a crate id.
    """
    if isinstance(raw, str) and raw.isdigit():
        raw = int(raw)
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 1:
        raise LibraryError(NEEDS_CRATE, 400)
    return raw


def _days(raw: object) -> int:
    """Return the lately window in days.

    Args:
        raw: JSON or query value, or None for the default.

    Returns:
        Days from 1 to ``DAYS_MAX``.

    Raises:
        LibraryError: Not an int, or out of range.
    """
    if raw is None or raw == "":
        return DEFAULT_DAYS
    if isinstance(raw, str) and raw.isdigit():
        raw = int(raw)
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise LibraryError(INVALID, 400)
    if not 1 <= raw <= DAYS_MAX:
        raise LibraryError(INVALID, 400)
    return raw


def _require_space(space: str) -> None:
    """Refuse a space this library does not offer.

    Args:
        space: Space name.

    Raises:
        LibraryError: The space is not available.
    """
    if space not in library.ALLOWED_SPACES:
        raise LibraryError(SPACE_UNAVAILABLE, 400)


def _read_store() -> dict[str, dict[str, str]]:
    """Read every library's venue tags.

    A missing or damaged file reads as empty and is not rewritten.

    Returns:
        Library key, then session id text, then venue name.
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
    store: dict[str, dict[str, str]] = {}
    for key, sessions in libraries.items():
        if not isinstance(key, str) or not isinstance(sessions, dict):
            continue
        kept: dict[str, str] = {}
        for session_key, venue in sessions.items():
            if not isinstance(session_key, str) or not session_key.isdigit():
                continue
            if not isinstance(venue, str):
                continue
            text = venue.strip()
            if not text or "\x00" in text or "\n" in text or len(text) > VENUE_LIMIT:
                continue
            kept[session_key] = text
        if kept:
            store[key] = kept
    return store


def _write_store(store: Mapping[str, Mapping[str, str]]) -> None:
    """Replace the venue-tag file beside settings.

    Args:
        store: Every library's tags. Empty libraries are dropped.

    Raises:
        LibraryError: If the file cannot be replaced.
    """
    libraries: dict[str, dict[str, str]] = {}
    for key, sessions in store.items():
        kept = {
            session_key: venue
            for session_key, venue in sessions.items()
            if venue.strip()
        }
        if kept:
            libraries[key] = dict(sorted(kept.items(), key=lambda item: int(item[0])))
    path = store_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps({"version": 1, "libraries": libraries}, indent=2, sort_keys=True) + "\n"
        temporary = path.with_suffix(".json.tmp")
        temporary.write_text(text, encoding="utf-8")
        os.replace(temporary, path)
    except OSError:
        logger.exception("Venue tag file failed")
        raise LibraryError(SAVE_FAILED, 500) from None


def _tags() -> dict[str, str]:
    """Return this library's session tags.

    Returns:
        Session id text to venue name.
    """
    return dict(_read_store().get(_library_key(), {}))


def _read_bookings() -> list[dict[str, object]]:
    """Read #389 bookings when that file is present.

    A missing or damaged file is an empty list. Venue names are not
    guessed from History.

    Returns:
        Bookings with ``venue`` and optional ``date``.
    """
    path = bookings_path()
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    rows: object
    if isinstance(data, dict):
        rows = data.get("bookings")
    else:
        rows = data
    if not isinstance(rows, list):
        return []
    found: list[dict[str, object]] = []
    seen: set[tuple[str, str]] = set()
    for raw in rows:
        if not isinstance(raw, Mapping):
            continue
        venue = raw.get("venue")
        if not isinstance(venue, str):
            continue
        text = venue.strip()
        if not text or len(text) > VENUE_LIMIT:
            continue
        date = raw.get("date")
        date_text = date.strip() if isinstance(date, str) else ""
        key = (_venue_key(text), date_text)
        if key in seen:
            continue
        seen.add(key)
        found.append({"venue": text, "date": date_text or None})
    return found


def _session_date(start_time: object, now: datetime) -> str | None:
    """Return the local calendar day of a history start time.

    Args:
        start_time: Unix seconds, or None.
        now: Clock whose timezone names the local day.

    Returns:
        ``YYYY-MM-DD``, or None when the time cannot be read.
    """
    if isinstance(start_time, bool) or not isinstance(start_time, (int, float)):
        return None
    try:
        stamp = datetime.fromtimestamp(int(start_time), tz=now.tzinfo)
    except (OverflowError, OSError, ValueError):
        return None
    return stamp.date().isoformat()


def _played_date(start_time: object, now: datetime) -> str | None:
    """Return the local date of one play.

    Args:
        start_time: Unix seconds from ``history_entry``.
        now: Clock whose timezone names the local day.

    Returns:
        ``YYYY-MM-DD``, or None.
    """
    return _session_date(start_time, now)


def _history_sessions(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Read history sessions. Does not write.

    Args:
        conn: Read-only library connection.

    Returns:
        Session rows, newest first.
    """
    return conn.execute(
        """
        SELECT id, name, start_time, end_time
        FROM history_session
        ORDER BY start_time DESC, id DESC
        """
    ).fetchall()


def _session_exists(conn: sqlite3.Connection, session_id: int) -> bool:
    """Return whether that history session is in the library.

    Args:
        conn: Read-only library connection.
        session_id: ``history_session.id``.

    Returns:
        True when the row exists.
    """
    row = conn.execute(
        "SELECT id FROM history_session WHERE id = ?",
        (session_id,),
    ).fetchone()
    return row is not None


def _suggested_venue(
    session_day: str | None,
    bookings: Sequence[Mapping[str, object]],
) -> str | None:
    """Return a booking venue for that session day, when one exists.

    A day with two different venues stays unsuggested. The session is
    still untagged until the DJ saves a venue.

    Args:
        session_day: Local ``YYYY-MM-DD``, or None.
        bookings: Rows from :func:`_read_bookings`.

    Returns:
        The venue, or None.
    """
    if not session_day:
        return None
    names: list[str] = []
    seen: set[str] = set()
    for booking in bookings:
        if booking.get("date") != session_day:
            continue
        venue = booking.get("venue")
        if not isinstance(venue, str):
            continue
        key = _venue_key(venue)
        if key in seen:
            continue
        seen.add(key)
        names.append(venue)
    if len(names) != 1:
        return None
    return names[0]


def report(space: str, *, now: datetime | None = None) -> dict[str, object]:
    """List History sessions with venue tags. Read-only for History.

    Args:
        space: Space name. History is not split by space; the name is
            checked so a bad space is refused.
        now: Clock for booking-day matching.

    Returns:
        Sessions with ``venue`` (or None), ``tagged``, ``suggested_venue``,
        known venues, and bookings when that file exists.
    """
    _require_space(space)
    moment = _moment(now)
    bookings = _read_bookings()
    with _lock:
        tags = _tags()
    with closing(library.read_conn()) as conn:
        rows = _history_sessions(conn)
    sessions: list[dict[str, object]] = []
    venues: list[str] = []
    seen: set[str] = set()
    for row in rows:
        session_id = int(row["id"])
        venue = tags.get(str(session_id))
        tagged = venue is not None
        day = _session_date(row["start_time"], moment)
        suggested = None if tagged else _suggested_venue(day, bookings)
        sessions.append(
            {
                "id": session_id,
                "name": str(row["name"] or "Session"),
                "start_time": row["start_time"],
                "day": day,
                "venue": venue,
                "tagged": tagged,
                "suggested_venue": suggested,
            }
        )
        if venue is not None:
            key = _venue_key(venue)
            if key not in seen:
                seen.add(key)
                venues.append(venue)
    for booking in bookings:
        venue = booking.get("venue")
        if not isinstance(venue, str):
            continue
        key = _venue_key(venue)
        if key not in seen:
            seen.add(key)
            venues.append(venue)
    return {
        "ok": True,
        "preview": True,
        "written": False,
        "space": space,
        "sessions": sessions,
        "venues": venues,
        "bookings": bookings,
        "days": DEFAULT_DAYS,
        "folder": GENERATED_FOLDER,
        "snapshot_id": _stored_snapshot(),
    }


def tag_session(session_id: object, venue: object) -> dict[str, object]:
    """Save a venue for one History session in crateCraft's store.

    History rows, History folders, and play counts stay as they were.
    Tagging works while Serato is open.

    Args:
        session_id: ``history_session.id``.
        venue: Venue or residency name typed by hand, or taken from a
            booking the DJ chose.

    Returns:
        The session report after the save.

    Raises:
        LibraryError: The session is missing, or the venue is not usable.
    """
    wanted_id = _session_id(session_id)
    name = _clean_venue(venue)
    with closing(library.read_conn()) as conn:
        if not _session_exists(conn, wanted_id):
            raise LibraryError(SESSION_MISSING, 404)
    with _lock:
        store = _read_store()
        key = _library_key()
        sessions = dict(store.get(key, {}))
        sessions[str(wanted_id)] = name
        store[key] = sessions
        _write_store(store)
    body = report(library.LIBRARY_SPACE)
    body["preview"] = False
    body["tagged_session"] = wanted_id
    body["venue"] = name
    body["store_written"] = True
    return body


def untag_session(session_id: object) -> dict[str, object]:
    """Remove the venue tag for one History session.

    History is not written. An already untagged session is not an error.

    Args:
        session_id: ``history_session.id``.

    Returns:
        The session report after the change.

    Raises:
        LibraryError: The session is missing.
    """
    wanted_id = _session_id(session_id)
    with closing(library.read_conn()) as conn:
        if not _session_exists(conn, wanted_id):
            raise LibraryError(SESSION_MISSING, 404)
    with _lock:
        store = _read_store()
        key = _library_key()
        sessions = dict(store.get(key, {}))
        sessions.pop(str(wanted_id), None)
        if sessions:
            store[key] = sessions
        else:
            store.pop(key, None)
        _write_store(store)
    body = report(library.LIBRARY_SPACE)
    body["preview"] = False
    body["tagged_session"] = wanted_id
    body["venue"] = None
    body["store_written"] = True
    return body


def _source_row(conn: sqlite3.Connection, crate_id: int, space: str) -> sqlite3.Row:
    """Load the gig crate. The space root is not a crate to check.

    Args:
        conn: Read-only connection.
        crate_id: Container id.
        space: Space name.

    Returns:
        The container row.

    Raises:
        LibraryError: Missing crate, or the space root.
    """
    try:
        row = library._container(conn, crate_id, space)
    except LibraryError as exc:
        if exc.message == NOT_IN_SPACE:
            raise LibraryError(NOT_IN_SPACE, 400) from None
        raise
    if int(row["type"]) == 0:
        raise LibraryError(NEEDS_CRATE, 400)
    return row


def _members(conn: sqlite3.Connection, crate_id: int) -> list[int]:
    """Return asset ids in crate order.

    Args:
        conn: Open connection.
        crate_id: Container id.

    Returns:
        Asset ids.
    """
    return [int(row[0]) for row in conn.execute(_MEMBER_SQL, (crate_id,))]


def _track_rows(
    conn: sqlite3.Connection,
    asset_ids: Sequence[int],
) -> dict[int, sqlite3.Row]:
    """Load title and artist for crate members.

    Args:
        conn: Read-only connection.
        asset_ids: Asset ids.

    Returns:
        Rows keyed by asset id.
    """
    if not asset_ids:
        return {}
    marks = ",".join("?" for _ in asset_ids)
    rows = conn.execute(
        f"SELECT id, name, artist FROM asset WHERE id IN ({marks})",
        tuple(asset_ids),
    ).fetchall()
    return {int(row["id"]): row for row in rows}


def _venue_plays(
    conn: sqlite3.Connection,
    venue: str,
    tags: Mapping[str, str],
) -> dict[int, int]:
    """Last play unix time per asset at sessions tagged with ``venue``.

    Untagged sessions are ignored. Plays with ``played`` other than 1
    are ignored. History is not written.

    Args:
        conn: Read-only connection.
        venue: Venue name.
        tags: Session id text to venue.

    Returns:
        Asset id to latest ``start_time``.
    """
    wanted = _venue_key(venue)
    session_ids = [
        int(session_key)
        for session_key, name in tags.items()
        if _venue_key(name) == wanted
    ]
    if not session_ids:
        return {}
    marks = ",".join("?" for _ in session_ids)
    rows = conn.execute(
        f"""
        SELECT asset_id, start_time
        FROM history_entry
        WHERE played = 1
          AND session_id IN ({marks})
          AND asset_id IS NOT NULL
        """,
        tuple(session_ids),
    ).fetchall()
    latest: dict[int, int] = {}
    for row in rows:
        asset_id = row["asset_id"]
        start = row["start_time"]
        if isinstance(asset_id, bool) or not isinstance(asset_id, int) or asset_id < 1:
            continue
        if isinstance(start, bool) or not isinstance(start, (int, float)):
            continue
        stamp = int(start)
        previous = latest.get(asset_id)
        if previous is None or stamp > previous:
            latest[asset_id] = stamp
    return latest


def flags(
    space: str,
    crate: object,
    venue: object,
    *,
    days: object = None,
    now: datetime | None = None,
) -> dict[str, object]:
    """Flag crate tracks already played at a venue. Read-only.

    Args:
        space: Space name.
        crate: Gig crate id.
        venue: Venue name. Required. Not guessed.
        days: Lately window for the Fresh crate plan. Default 90.
        now: Clock for dates and the lately window.

    Returns:
        Repeats with ``last_played`` dates, and the Fresh track ids.
        ``written`` is false.
    """
    _require_space(space)
    crate_id = _crate_id(crate)
    name = _clean_venue(venue)
    window = _days(days)
    moment = _moment(now)
    cutoff = int((moment - timedelta(days=window)).timestamp())
    with _lock:
        tags = _tags()
    with closing(library.read_conn()) as conn:
        library._space_id(conn, space)
        source = _source_row(conn, crate_id, space)
        members = _members(conn, crate_id)
        tracks = _track_rows(conn, members)
        plays = _venue_plays(conn, name, tags)
    repeats: list[dict[str, object]] = []
    fresh: list[dict[str, object]] = []
    for asset_id in members:
        row = tracks.get(asset_id)
        title = str(row["name"] or "") if row is not None else ""
        artist = str(row["artist"] or "") if row is not None else ""
        last = plays.get(asset_id)
        item = {
            "id": asset_id,
            "name": title,
            "artist": artist,
            "last_played": _played_date(last, moment) if last is not None else None,
            "last_played_unix": last,
        }
        if last is not None:
            repeats.append(item)
        if last is None or last < cutoff:
            fresh.append(
                {
                    "id": asset_id,
                    "name": title,
                    "artist": artist,
                    "last_played": item["last_played"],
                }
            )
    crate_name = CRATE_PREFIX + name
    return {
        "ok": True,
        "preview": True,
        "written": False,
        "space": space,
        "crate": crate_id,
        "crate_name": library.display_name(str(source["name"])),
        "venue": name,
        "days": window,
        "repeats": repeats,
        "repeat_count": len(repeats),
        "fresh": fresh,
        "fresh_count": len(fresh),
        "fresh_crate": crate_name,
        "folder": GENERATED_FOLDER,
        "snapshot_id": _stored_snapshot(),
        "existing": _fresh_exists(space, crate_name),
    }


def _fresh_exists(space: str, crate_name: str) -> bool:
    """Return whether the Fresh crate already sits under the generated folder.

    Args:
        space: Space name.
        crate_name: Visible crate name.

    Returns:
        True when that child exists.
    """
    with closing(library.read_conn()) as conn:
        try:
            root_id = library._space_root(conn, space)
        except LibraryError:
            return False
        generated = library._find_child(conn, root_id, GENERATED_FOLDER, 1)
        if generated is None:
            return False
        return library._find_child(conn, int(generated), crate_name, 1) is not None


def preview_fresh(
    space: str,
    crate: object,
    venue: object,
    *,
    days: object = None,
    now: datetime | None = None,
) -> dict[str, object]:
    """Plan a Fresh for venue crate. Does not write.

    Args:
        space: Space name.
        crate: Prep crate id.
        venue: Venue name.
        days: Lately window.
        now: Clock.

    Returns:
        The flags report, which already lists fresh tracks.
    """
    return flags(space, crate, venue, days=days, now=now)


def _expect_named(write: object, crate_id: int, wanted: str) -> None:
    """Register a check that a crate displays as ``wanted``.

    Args:
        write: The ``safe_write`` session.
        crate_id: Container id.
        wanted: Visible name.
    """
    import safe_write

    def check(copied: sqlite3.Connection, crate_id: int = crate_id, wanted: str = wanted) -> None:
        row = copied.execute("SELECT name FROM container WHERE id = ?", (crate_id,)).fetchone()
        if row is None or library.display_name(str(row[0])) != wanted:
            raise safe_write.VerifyMismatch("The crate name does not match.")

    write.check(check)  # type: ignore[attr-defined]


def create(
    space: str,
    crate: object,
    venue: object,
    *,
    days: object = None,
    now: datetime | None = None,
) -> dict[str, object]:
    """Write the Fresh for venue crate through ``safe_write``.

    Members are prep-crate tracks not played at that venue inside the
    lately window. Serato must be quit. An empty set does not write. A
    crate that already holds that set does not write. History is not
    written.

    Args:
        space: Space name.
        crate: Prep crate id.
        venue: Venue name.
        days: Lately window.
        now: Clock.

    Returns:
        ``written`` true with ``snapshot_id`` when a crate changed.

    Raises:
        LibraryError: The plan cannot be read, or the write is refused.
        library.SeratoOpen: Serato still holds the library.
    """
    import safe_write
    import smart_presets

    plan = flags(space, crate, venue, days=days, now=now)
    wanted = tuple(int(item["id"]) for item in plan["fresh"] if isinstance(item.get("id"), int))
    crate_name = str(plan["fresh_crate"])
    if not wanted:
        plan["written"] = False
        plan["preview"] = False
        return plan
    conn = library.read_conn()
    try:
        root_id = library._space_root(conn, space)
        generated = library._find_child(conn, root_id, GENERATED_FOLDER, 1)
        current = None if generated is None else library._find_child(conn, int(generated), crate_name, 1)
        same = current is not None and _members(conn, int(current)) == list(wanted)
    finally:
        conn.close()
    if same:
        plan["written"] = False
        plan["preview"] = False
        return plan

    def apply(write_conn: sqlite3.Connection, write: safe_write.Session) -> dict[str, object]:
        """Replace the generated Fresh crate in one session."""
        ids = wanted
        root = library._space_root(write_conn, space)
        generated_id = library._find_child(write_conn, root, GENERATED_FOLDER, 1)
        warning: object = None
        if generated_id is None:
            made = library._create_crate(write_conn, space, root, GENERATED_FOLDER, False, None)
            generated_id = made["id"]
            if not isinstance(generated_id, int):
                raise LibraryError("The crate could not be created.")
            _expect_named(write, generated_id, GENERATED_FOLDER)
            warning = made.get("warning")
        else:
            generated_id = int(generated_id)
        replaced: dict[str, object] | None = None
        old = library._find_child(write_conn, generated_id, crate_name, 1)
        if old is not None:
            replaced = {"id": int(old), "name": crate_name}
            library._delete_crate(write_conn, space, int(old))
        created = library._create_crate(write_conn, space, generated_id, crate_name, False, None)
        crate_id = created["id"]
        if not isinstance(crate_id, int):
            raise LibraryError("The crate could not be created.")
        write.set_target(crate_name)
        _expect_named(write, crate_id, crate_name)
        warning = created.get("warning") or warning
        for asset_id in ids:
            warning = library._membership(write_conn, crate_id, asset_id, space, True).get("warning") or warning
        smart_presets._expect_members(write, crate_id, ids)
        return {
            "id": crate_id,
            "name": created["name"],
            "replaced": replaced,
            "warning": warning,
            "snapshot_id": write.snapshot_id,
            "members": list(ids),
        }

    result = safe_write.run("venue_repeat", crate_name, apply)
    snapshot_id = result.get("snapshot_id")
    if isinstance(snapshot_id, str) and snapshot_id:
        try:
            _remember(snapshot_id)
        except (OSError, sqlite3.Error, LibraryError):
            result.pop("snapshot_id", None)
    else:
        result.pop("snapshot_id", None)
    body = flags(space, crate, venue, days=days, now=now)
    body.update(result)
    body["written"] = True
    body["preview"] = False
    return body


def _read_undo_store() -> dict[str, dict[str, object]]:
    """Read every remembered crate undo.

    Returns:
        Records keyed by library path. A missing or damaged file is empty.
    """
    try:
        data = json.loads(_undo_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(key): value for key, value in data.items() if isinstance(value, dict)}


def _write_undo_store(data: Mapping[str, Mapping[str, object]]) -> None:
    """Replace the undo file beside settings.

    Args:
        data: Records keyed by resolved library path.

    Raises:
        LibraryError: If the file cannot be written.
    """
    path = _undo_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(data, indent=2, sort_keys=True) + "\n"
        temporary = path.with_suffix(".json.tmp")
        temporary.write_text(text, encoding="utf-8")
        os.replace(temporary, path)
    except OSError:
        logger.exception("Venue repeat undo file failed")
        raise LibraryError(SAVE_FAILED, 500) from None


def _remember(snapshot_id: str) -> None:
    """Store the preimage id and the library fingerprint.

    Args:
        snapshot_id: Id from the crate ``safe_write`` session.
    """
    import tonight_crates

    data = _read_undo_store()
    data[_library_key()] = {
        "snapshot_id": snapshot_id,
        "fingerprint": tonight_crates._fingerprint(),
    }
    _write_undo_store(data)


def _forget() -> None:
    """Drop the undo record for the open library."""
    data = _read_undo_store()
    data.pop(_library_key(), None)
    _write_undo_store(data)


def _record() -> dict[str, object] | None:
    """Return the undo record for the open library, if one was stored.

    Returns:
        ``snapshot_id`` and ``fingerprint``, or None.
    """
    found = _read_undo_store().get(_library_key())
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
    """Return whether that preimage directory is still a real folder.

    Args:
        snapshot_id: Id stored beside settings.

    Returns:
        True when the directory is inside the write-check store.
    """
    import safe_write

    directory = safe_write._image_dir(snapshot_id)
    return directory is not None and not directory.is_symlink() and directory.is_dir()


def _stored_snapshot() -> str | None:
    """Return the undo id when its folder is still present.

    Returns:
        The snapshot id, or None.
    """
    record = _record()
    if record is None:
        return None
    snapshot_id = record["snapshot_id"]
    if not isinstance(snapshot_id, str) or not _preimage_ready(snapshot_id):
        return None
    return snapshot_id


def undo_status() -> dict[str, object]:
    """Report whether a Fresh crate undo is available. Does not write.

    Returns:
        ``snapshot_id`` when a preimage is still on disk.
    """
    return {
        "ok": True,
        "preview": True,
        "written": False,
        "undone": False,
        "snapshot_id": _stored_snapshot(),
        "folder": GENERATED_FOLDER,
    }


def undo(snapshot_id: str) -> dict[str, object]:
    """Put the crate preimage back when the library still matches.

    Args:
        snapshot_id: Id returned by :func:`create`.

    Returns:
        ``undone`` true. Venue tags are left as they were.

    Raises:
        LibraryError: The id does not match, the library changed, or the
            preimage is missing.
        library.SeratoOpen: Serato still holds the library.
    """
    import safe_write
    import tonight_crates

    if not isinstance(snapshot_id, str) or not snapshot_id:
        raise LibraryError(UNDO_MISSING, 409)
    record = _record()
    if record is None or record.get("snapshot_id") != snapshot_id:
        raise LibraryError(UNDO_MISSING, 409)
    if not _preimage_ready(snapshot_id):
        _forget()
        raise LibraryError(UNDO_MISSING, 409)
    if tonight_crates._fingerprint() != record["fingerprint"]:
        raise LibraryError(UNDO_STALE, 409)
    try:
        safe_write.undo_preimage(snapshot_id, operation="venue_repeat_undo", target=GENERATED_FOLDER)
    except LibraryError as exc:
        if exc.message == _MISSING_SNAPSHOT:
            _forget()
        raise
    _forget()
    return {
        "ok": True,
        "preview": False,
        "written": True,
        "undone": True,
        "snapshot_id": snapshot_id,
        "folder": GENERATED_FOLDER,
    }


def _space(payload: Mapping[str, object]) -> str:
    """Return a space name from the request.

    Args:
        payload: JSON object.

    Returns:
        The space, or the Serato Library space when it is omitted.

    Raises:
        LibraryError: If the value is not text or not an allowed space.
    """
    space = payload.get("space") or library.LIBRARY_SPACE
    if not isinstance(space, str) or space not in library.ALLOWED_SPACES:
        raise LibraryError(SPACE_UNAVAILABLE, 400)
    return space


def action(payload: Mapping[str, object], *, now: datetime | None = None) -> dict[str, object]:
    """Run one ``POST /api/venue-repeat`` request.

    ``tag`` and ``untag`` write crateCraft's store only. ``flags`` and
    ``preview`` are read-only. ``create`` and ``undo`` write the library
    only when ``confirm`` is true.

    Args:
        payload: ``action`` is ``preview``, ``tag``, ``untag``, ``flags``,
            ``create``, or ``undo``.
        now: Clock for tests. Not read from ``payload``.

    Returns:
        That action's result.

    Raises:
        LibraryError: If the action or its fields are invalid.
        library.SeratoOpen: If a crate write runs while Serato holds the library.
    """
    kind = payload.get("action")
    space = _space(payload)
    if kind == "preview":
        if payload.get("crate") is None and payload.get("venue") is None:
            return report(space, now=now)
        return preview_fresh(
            space,
            payload.get("crate"),
            payload.get("venue"),
            days=payload.get("days"),
            now=now,
        )
    if kind == "tag":
        body = tag_session(payload.get("session"), payload.get("venue"))
        body["space"] = space
        return body
    if kind == "untag":
        body = untag_session(payload.get("session"))
        body["space"] = space
        return body
    if kind == "flags":
        return flags(
            space,
            payload.get("crate"),
            payload.get("venue"),
            days=payload.get("days"),
            now=now,
        )
    if kind == "create":
        if payload.get("confirm") is not True:
            return preview_fresh(
                space,
                payload.get("crate"),
                payload.get("venue"),
                days=payload.get("days"),
                now=now,
            )
        return create(
            space,
            payload.get("crate"),
            payload.get("venue"),
            days=payload.get("days"),
            now=now,
        )
    if kind == "undo":
        if payload.get("confirm") is not True:
            return undo_status()
        snapshot_id = payload.get("snapshot_id")
        if not isinstance(snapshot_id, str):
            raise LibraryError(UNDO_MISSING, 409)
        return undo(snapshot_id)
    raise LibraryError("That action is not available.")


def get_report(
    space: str,
    *,
    crate: object = None,
    venue: object = None,
    days: object = None,
    now: datetime | None = None,
) -> dict[str, object]:
    """GET handler body. Read-only.

    Args:
        space: Space name.
        crate: Optional gig crate id.
        venue: Optional venue. Required when ``crate`` is set.
        days: Optional lately window.
        now: Clock.

    Returns:
        Session tags, or crate flags when crate and venue are both set.
    """
    if crate is None or crate == "":
        return report(space, now=now)
    if venue is None or venue == "":
        raise LibraryError(NEEDS_VENUE, 400)
    return flags(space, crate, venue, days=days, now=now)
