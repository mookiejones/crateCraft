#!/usr/bin/env python3
"""Read-only DJ Wrapped year-in-review from Serato history (#602).

``report`` reads played ``history_entry`` rows through
``gig_check.open_read_only``, the same played-row rule as
``history_stats``. It does not write the library, history files, play
counts, or audio. Played time uses a stored clock span or a stored
length only. A missing length is left out, not guessed.

The JSON names titles, artists, counts, keys, and tempo. It does not
include an absolute path, a file name, or a library id.
"""

from __future__ import annotations

import math
import re
import sqlite3
from datetime import datetime
from pathlib import Path

import gig_check
import library

YEAR_MIN = 1970
YEAR_MAX = 2100
TOP = 10
KEY_TOP = 5
FIRST_TOP = 8
MAX_SECONDS = 12 * 60 * 60
INVALID = "That request is not valid."

_ENTRY = (
    "session_id",
    "asset_id",
    "name",
    "artist",
    "start_time",
    "end_time",
    "bpm",
    "key",
    "length_ms",
)
_ASSET = (
    "name",
    "artist",
    "genre",
    "bpm",
    "key",
    "length_ms",
    "length_sec",
    "year",
    "time_added",
)
_AUDIO_EXT = re.compile(
    r"(?:^|[/\\])[^/\\\s]+\.(?:mp3|wav|aiff|aif|flac|m4a|mp4|ogg|aac|alac)\b",
    re.IGNORECASE,
)
_STORED_YEAR = re.compile(r"(\d{4})(?:[-/.].*)?")


def local_year(now: datetime | None = None) -> int:
    """Return the local calendar year.

    Args:
        now: A clock reading for tests. None uses the current local time.

    Returns:
        That year.
    """
    moment = now if now is not None else datetime.now().astimezone()
    return moment.year


def parse_year(raw: str | None, *, now: datetime | None = None) -> int:
    """Parse a ``year`` query value.

    Args:
        raw: The query value. None or empty uses the local calendar year.
        now: Clock reading when ``raw`` is missing.

    Returns:
        A year from 1970 through 2100.

    Raises:
        library.LibraryError: Not ASCII digits, or out of range (400).
    """
    if raw is None or raw == "":
        return local_year(now)
    if not raw.isascii() or not raw.isdigit() or len(raw) > 4:
        raise library.LibraryError(INVALID, 400)
    value = int(raw, 10)
    if value < YEAR_MIN or value > YEAR_MAX:
        raise library.LibraryError(INVALID, 400)
    return value


def year_bounds(year: int) -> tuple[int, int]:
    """Return local Unix seconds for ``[year, next year)``.

    Args:
        year: Calendar year.

    Returns:
        Start inclusive and end exclusive, in local time.
    """
    start = int(datetime(year, 1, 1).timestamp())
    end = int(datetime(year + 1, 1, 1).timestamp())
    if end <= start:
        end = start + 1
    return start, end


def _empty(year: int) -> dict[str, object]:
    """Return a year that has nothing to show."""
    return {
        "year": year,
        "plays": 0,
        "played_seconds": 0,
        "played_time_known": 0,
        "played_time_fields": [],
        "gigs": 0,
        "top_tracks": [],
        "top_artists": [],
        "top_genres": [],
        "usual_tempo": None,
        "usual_keys": [],
        "first_time_plays": 0,
        "first_plays": [],
        "oldest": None,
        "new_adds": 0,
        "new_adds_played": 0,
    }


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    """Return column names, or an empty set when the table is missing."""
    found = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        (table,),
    ).fetchone()
    if found is None:
        return set()
    return {str(row[1]) for row in conn.execute(f"PRAGMA table_info({table})")}


def _unsafe(text: str) -> bool:
    """Return whether a string is an absolute path or a path-shaped name."""
    if "\\" in text or text.startswith("/") or text.startswith("~"):
        return True
    if len(text) >= 2 and text[0].isalpha() and text[1] == ":":
        return True
    folded = text.casefold()
    if "/users/" in folded or "/volumes/" in folded or "/home/" in folded:
        return True
    return _AUDIO_EXT.search(text) is not None


def _public(value: object) -> str:
    """Return shareable text, or empty when the value is a path."""
    text = str(value or "").strip()
    if not text or _unsafe(text):
        return ""
    return text


def _fold(value: object) -> str:
    """Return a case-folded grouping key."""
    return _public(value).casefold()


def _whole(value: object) -> int | None:
    """Return a finite whole number, or None."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and math.isfinite(value) and value == int(value):
        return int(value)
    text = str(value).strip()
    if text.startswith("-"):
        body = text[1:]
        sign = -1
    else:
        body = text
        sign = 1
    if not body.isascii() or not body.isdigit() or len(body) > 18:
        return None
    return sign * int(body, 10)


def _bpm(value: object) -> float | None:
    """Return a finite BPM above 0 and under 1000, or None."""
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or number <= 0 or number >= 1000:
        return None
    return number


def _stored_year(value: object) -> int | None:
    """Return a 4-digit year stored on the track, or None.

    A path is not a year. Only the year number is kept.
    """
    raw = str(value or "").strip()
    if not raw or _unsafe(raw):
        return None
    match = _STORED_YEAR.fullmatch(raw)
    if match is None:
        return None
    year = int(match.group(1))
    if year < 1000 or year > 9999:
        return None
    return year


def _added_label(stamp: int) -> str:
    """Return a local ``YYYY-MM-DD`` for a stored added time, or empty."""
    try:
        return datetime.fromtimestamp(stamp).date().isoformat()
    except (OverflowError, OSError, ValueError):
        return ""


def _duration(row: dict[str, object]) -> tuple[int, str] | None:
    """Return one stored play length in seconds, and the field it came from.

    A clock span is used only when both ends are stored and the span is
    inside twelve hours. Otherwise a stored ``length_ms`` or ``length_sec``
    is used. Nothing is invented when those are missing.
    """
    start = _whole(row.get("start_time"))
    end = _whole(row.get("end_time"))
    if start is not None and end is not None and end > start:
        span = end - start
        if 0 < span <= MAX_SECONDS:
            return span, "history_entry.end_time"
    for key, field in (
        ("entry_length_ms", "history_entry.length_ms"),
        ("asset_length_ms", "asset.length_ms"),
    ):
        millis = _whole(row.get(key))
        if millis is None or millis <= 0 or millis > MAX_SECONDS * 1000:
            continue
        seconds = millis // 1000
        if seconds > 0:
            return seconds, field
    seconds = _whole(row.get("asset_length_sec"))
    if seconds is not None and 0 < seconds <= MAX_SECONDS:
        return seconds, "asset.length_sec"
    return None


def _load(conn: sqlite3.Connection) -> list[dict[str, object]]:
    """Read played history rows. Path columns are not selected."""
    entry = _columns(conn, "history_entry")
    if "start_time" not in entry:
        return []
    asset = _columns(conn, "asset")
    selects = [f"e.{name} AS {name}" for name in _ENTRY if name in entry]
    asset_map = {
        "name": "asset_name",
        "artist": "asset_artist",
        "genre": "genre",
        "bpm": "asset_bpm",
        "key": "asset_key",
        "length_ms": "asset_length_ms",
        "length_sec": "asset_length_sec",
        "year": "asset_year",
        "time_added": "time_added",
    }
    for name in _ASSET:
        if name in asset:
            selects.append(f"a.{name} AS {asset_map[name]}")
    if "length_ms" in entry:
        selects = [item if item != "e.length_ms AS length_ms" else "e.length_ms AS entry_length_ms" for item in selects]
    sql = f"SELECT {', '.join(selects)} FROM history_entry e"
    if asset and "asset_id" in entry:
        sql += " LEFT JOIN asset a ON a.id = e.asset_id"
    if "played" in entry:
        sql += " WHERE e.played"
    order = ["e.start_time"]
    if "id" in entry:
        order.append("e.id")
    sql += f" ORDER BY {', '.join(order)}"
    conn.row_factory = sqlite3.Row
    rows: list[dict[str, object]] = []
    for record in conn.execute(sql):
        rows.append({key: record[key] for key in record.keys()})
    return rows


def _in_year(value: object, start: int, end: int) -> bool:
    """Return whether a Unix time falls in ``[start, end)``."""
    stamp = _whole(value)
    return stamp is not None and start <= stamp < end


def _identity(row: dict[str, object]) -> tuple[object, ...]:
    """Group a play by asset id, or by title and artist when the id is gone."""
    asset = _whole(row.get("asset_id"))
    if asset is not None:
        return ("id", asset)
    return ("name", _fold(row.get("name")), _fold(row.get("artist")))


def _label(row: dict[str, object], field: str, asset_field: str) -> str:
    """Return the latest shareable entry label, else the asset label."""
    text = _public(row.get(field))
    if text:
        return text
    return _public(row.get(asset_field))


def _ranked(groups: dict[tuple[object, ...], dict[str, object]], top: int) -> list[dict[str, object]]:
    """Most plays first. A tie goes to the latest play, then the label."""
    ordered = sorted(
        groups.values(),
        key=lambda item: (
            -int(str(item["plays"])),
            -int(str(item.get("last") or 0)),
            str(item.get("sort") or ""),
        ),
    )
    cleaned: list[dict[str, object]] = []
    for item in ordered[:top]:
        row = {key: value for key, value in item.items() if key not in {"last", "sort"}}
        cleaned.append(row)
    return cleaned


def _has_label(row: object) -> bool:
    """Return whether a list row still has a shareable name."""
    if not isinstance(row, dict):
        return False
    return any(str(row.get(key) or "").strip() for key in ("title", "artist", "genre", "key"))


def _scrub(value: object) -> object:
    """Drop path strings anywhere in the payload."""
    if isinstance(value, str):
        return "" if _unsafe(value) else value
    if isinstance(value, list):
        return [_scrub(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _scrub(item) for key, item in value.items()}
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        if value == int(value):
            return int(value)
    return value


def _new_adds(
    conn: sqlite3.Connection,
    start: int,
    end: int,
    played_ids: set[int],
) -> tuple[int, int]:
    """Count tracks added in the year, and how many of those were played then."""
    asset = _columns(conn, "asset")
    if "id" not in asset or "time_added" not in asset:
        return 0, 0
    added = 0
    played = 0
    for row in conn.execute("SELECT id, time_added FROM asset WHERE time_added IS NOT NULL"):
        if not _in_year(row["time_added"], start, end):
            continue
        asset_id = _whole(row["id"])
        if asset_id is None:
            continue
        added += 1
        if asset_id in played_ids:
            played += 1
    return added, played


def report(database: Path, year: int) -> dict[str, object]:
    """Summarise one local calendar year of play history.

    Args:
        database: ``master.sqlite``.
        year: Calendar year, 1970 through 2100.

    Returns:
        Plays, played seconds, gigs, top tracks, artists, and genres,
        usual tempo, usual keys, first-time plays, the oldest played
        track, and new adds versus how many of those were played. A year
        with no played history still returns that shape. Counts are zero
        and lists are empty when nothing in that year qualifies.
        ``usual_tempo`` and ``oldest`` are null when the library did not
        store them. No absolute path is included.

    Raises:
        library.LibraryError: The year is out of range, or the database
            cannot be opened read-only.
    """
    if year < YEAR_MIN or year > YEAR_MAX:
        raise library.LibraryError(INVALID, 400)
    start, end = year_bounds(year)
    conn = gig_check.open_read_only(database)
    try:
        rows = _load(conn)
        year_rows = [row for row in rows if _in_year(row.get("start_time"), start, end)]
        played_ids = {
            asset_id
            for row in year_rows
            if (asset_id := _whole(row.get("asset_id"))) is not None
        }
        added, added_played = _new_adds(conn, start, end, played_ids)
    finally:
        conn.close()
    if not year_rows and added == 0:
        return _empty(year)

    earliest: dict[tuple[object, ...], int] = {}
    for row in rows:
        stamp = _whole(row.get("start_time"))
        if stamp is None:
            continue
        ident = _identity(row)
        if ident not in earliest or stamp < earliest[ident]:
            earliest[ident] = stamp
    first_ids = {ident for ident, stamp in earliest.items() if start <= stamp < end}

    tracks: dict[tuple[object, ...], dict[str, object]] = {}
    artists: dict[str, dict[str, object]] = {}
    artist_spellings: dict[str, dict[str, int]] = {}
    genres: dict[str, dict[str, object]] = {}
    genre_spellings: dict[str, dict[str, int]] = {}
    keys: dict[str, dict[str, object]] = {}
    tempos: list[float] = []
    played_seconds = 0
    played_known = 0
    fields: set[str] = set()
    sessions: set[object] = set()
    oldest_year: tuple[int, str, str, str] | None = None
    oldest_added: tuple[int, str, str, str, str] | None = None
    first_groups: dict[tuple[object, ...], dict[str, object]] = {}

    for row in year_rows:
        stamp = _whole(row.get("start_time")) or 0
        sessions.add(row.get("session_id"))
        title = _label(row, "name", "asset_name")
        artist = _label(row, "artist", "asset_artist")
        ident = _identity(row)
        entry = tracks.setdefault(ident, {"title": "", "artist": "", "plays": 0, "last": 0, "sort": ""})
        entry["plays"] = int(str(entry["plays"])) + 1
        entry["last"] = stamp
        if title:
            entry["title"] = title
        if artist:
            entry["artist"] = artist
        entry["sort"] = str(entry["title"] or entry["artist"]).casefold()

        artist_key = _fold(artist)
        if artist_key:
            spellings = artist_spellings.setdefault(artist_key, {})
            spellings[artist] = spellings.get(artist, 0) + 1
            artist_row = artists.setdefault(artist_key, {"artist": artist, "plays": 0, "last": 0, "sort": artist_key})
            artist_row["plays"] = int(str(artist_row["plays"])) + 1
            artist_row["last"] = stamp

        genre = _public(row.get("genre"))
        genre_key = genre.casefold()
        if genre_key:
            spellings = genre_spellings.setdefault(genre_key, {})
            spellings[genre] = spellings.get(genre, 0) + 1
            genre_row = genres.setdefault(genre_key, {"genre": genre, "plays": 0, "last": 0, "sort": genre_key})
            genre_row["plays"] = int(str(genre_row["plays"])) + 1
            genre_row["last"] = stamp

        musical_key = _public(row.get("key")) or _public(row.get("asset_key"))
        key_id = musical_key.casefold()
        if key_id:
            key_row = keys.setdefault(key_id, {"key": musical_key, "plays": 0, "last": 0, "sort": key_id})
            key_row["plays"] = int(str(key_row["plays"])) + 1
            key_row["last"] = stamp
            key_row["key"] = musical_key

        tempo = _bpm(row.get("bpm"))
        if tempo is None:
            tempo = _bpm(row.get("asset_bpm"))
        if tempo is not None:
            tempos.append(tempo)

        timed = _duration(row)
        if timed is not None:
            seconds, field = timed
            played_seconds += seconds
            played_known += 1
            fields.add(field)

        stored = _stored_year(row.get("asset_year"))
        if stored is not None:
            candidate = (stored, title.casefold(), title, artist)
            if oldest_year is None or candidate < oldest_year:
                oldest_year = candidate
        added_stamp = _whole(row.get("time_added"))
        if added_stamp is not None:
            label = _added_label(added_stamp)
            if label and not _unsafe(label):
                added_candidate = (added_stamp, title.casefold(), title, artist, label)
                if oldest_added is None or added_candidate < oldest_added:
                    oldest_added = added_candidate

        if ident in first_ids:
            first = first_groups.setdefault(ident, {"title": "", "artist": "", "plays": 0, "last": 0, "sort": ""})
            first["plays"] = int(str(first["plays"])) + 1
            first["last"] = stamp
            if title:
                first["title"] = title
            if artist:
                first["artist"] = artist
            first["sort"] = str(first["title"] or first["artist"]).casefold()

    for key, spellings in artist_spellings.items():
        artists[key]["artist"] = sorted(spellings.items(), key=lambda item: (-item[1], item[0].casefold()))[0][0]
    for key, spellings in genre_spellings.items():
        genres[key]["genre"] = sorted(spellings.items(), key=lambda item: (-item[1], item[0].casefold()))[0][0]

    if oldest_year is not None:
        oldest: dict[str, object] | None = {
            "title": oldest_year[2],
            "artist": oldest_year[3],
            "field": "year",
            "value": str(oldest_year[0]),
        }
    elif oldest_added is not None:
        oldest = {
            "title": oldest_added[2],
            "artist": oldest_added[3],
            "field": "time_added",
            "value": oldest_added[4],
        }
    else:
        oldest = None

    tempo_value: int | float | None
    if tempos:
        ordered = sorted(tempos)
        mid = len(ordered) // 2
        if len(ordered) % 2:
            tempo_value = ordered[mid]
        else:
            tempo_value = (ordered[mid - 1] + ordered[mid]) / 2
        if isinstance(tempo_value, float) and tempo_value == int(tempo_value):
            tempo_value = int(tempo_value)
    else:
        tempo_value = None

    payload: dict[str, object] = {
        "year": year,
        "plays": len(year_rows),
        "played_seconds": played_seconds,
        "played_time_known": played_known,
        "played_time_fields": sorted(fields),
        "gigs": len(sessions),
        "top_tracks": _ranked(tracks, TOP),
        "top_artists": _ranked(artists, TOP),
        "top_genres": _ranked(genres, TOP),
        "usual_tempo": tempo_value,
        "usual_keys": _ranked(keys, KEY_TOP),
        "first_time_plays": len(first_ids),
        "first_plays": [
            {"title": item.get("title", ""), "artist": item.get("artist", "")}
            for item in _ranked(first_groups, FIRST_TOP)
        ],
        "oldest": oldest,
        "new_adds": added,
        "new_adds_played": added_played,
    }
    scrubbed = _scrub(payload)
    if not isinstance(scrubbed, dict):
        return _empty(year)
    for key in ("top_tracks", "top_artists", "top_genres", "usual_keys", "first_plays"):
        rows_out = scrubbed.get(key)
        if not isinstance(rows_out, list):
            scrubbed[key] = []
            continue
        scrubbed[key] = [item for item in rows_out if _has_label(item)]
    oldest_out = scrubbed.get("oldest")
    if isinstance(oldest_out, dict):
        value = str(oldest_out.get("value") or "")
        field = str(oldest_out.get("field") or "")
        if field not in {"year", "time_added"} or not value or _unsafe(value):
            scrubbed["oldest"] = None
    return scrubbed
