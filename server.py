#!/usr/bin/env python3
"""Browser for the Serato DJ Pro music library.

Reads master.sqlite. Writes are allowed only while Serato DJ Pro is quit,
and the first write in a process is backed up first.
"""

from __future__ import annotations

import errno
import hmac
import json
import math
import os
import secrets
import sqlite3
import sys
import threading
from contextlib import closing
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import NotRequired, TypedDict, cast
from urllib.parse import parse_qs, urlparse

import acoustid
import album_art
import app_config
import cloud_files
import unplayable
import app_log
import audio_stream
import batch_run
import bitrate_check
import bpm_sanity
import flac_seek
import cloud_files
import crate_compare
import cull
import crate_relink
import crate_trees
import folder_sync
import djay_view
import drive_check
import drive_roles
import file_scan
import error_codes
import energy_level
import files
import folder_access
import genre_families
import gig_checklist
import serato_rollback
import crate_pins
import never_export
import gig_check
import help_report
import history_stats
import dj_wrapped
import jobs
import legacy_library
import audio_changed
import stored_gain
import carried_tags
import key_changes
import broken_smart
import live_update
import engine_crates
import streaming_swap
import lost_tags
import sheet_tags
import library
import library_guard
import library_readable
import library_health
import history_rescue
import crate_salvage
import lan_stage
import laptop_sync
import music_mirror
import quality_line
import music_roots
import path_forms
import player_compat
import portable_smart
import prepped
import rekordbox
import rekordbox_resync
import related
import mix_compat
import relink
import version_family
import session_flush
import setup_flow
import smart_presets
import smart_rules
import snapshots
import checkpoints
import cue_edit
import auto_cues
import stick_backup
import stick_clone
import stick_cues
import stick_import
import stick_cleanup
import stick_health
import stick_masters
import stick_rekordbox
import stale_stick
import usb_playlist_drift
import suspicious_cues
import tag_cleanup
import tempo_drift
import telemetry
import tonight_crates
import usb_presets
import stick_layout
import lost_and_found
import review_crates
import played_tonight
import venue_repeat
import local_mirrors
import reanalyze
import update_check
import version_info
import volumes
import key_timeline
import track_shapes
import waveform
import write_queue


_REKORDBOX_HELD: dict[str, str] = {}
_REKORDBOX_CHANGES: dict[str, bool] = {}
_REKORDBOX_HELD_MAX = 4


def _hold_rekordbox(xml_text: str) -> str:
    """Keep a previewed Rekordbox export until the DJ confirms the download.

    Args:
        xml_text: The previewed document.

    Returns:
        A token for ``POST /api/rekordbox-record``. Only the last few
        previews are kept, in memory.
    """
    token = secrets.token_hex(16)
    while len(_REKORDBOX_HELD) >= _REKORDBOX_HELD_MAX:
        stale = next(iter(_REKORDBOX_HELD))
        _REKORDBOX_HELD.pop(stale)
        _REKORDBOX_CHANGES.pop(stale, None)
    _REKORDBOX_HELD[token] = xml_text
    return token


def _hold_rekordbox_changes(xml_text: str, changes_only: bool) -> str:
    """Keep a preview and remember whether it was the changes-only file.

    Args:
        xml_text: The previewed document.
        changes_only: True when this preview is the changes-only export.

    Returns:
        A token for ``POST /api/rekordbox-record``.
    """
    token = _hold_rekordbox(xml_text)
    _REKORDBOX_CHANGES[token] = changes_only
    return token


def _record_rekordbox(payload: dict[str, object]) -> dict[str, object]:
    """Record a confirmed Rekordbox download for the next re-export (#529).

    Args:
        payload: ``{"token": ...}`` from the export preview.

    Returns:
        ``{"ok": true}``.

    Raises:
        LibraryError: If the token is unknown or already used.
    """
    token = payload.get("token")
    xml_text = _REKORDBOX_HELD.pop(token, None) if isinstance(token, str) else None
    changes_only = _REKORDBOX_CHANGES.pop(token, False) if isinstance(token, str) else False
    if xml_text is None:
        raise library.LibraryError("That export preview is no longer open. Export again.")
    rekordbox_resync.remember(xml_text, changes_only=changes_only)
    return {"ok": True}

class _WaveformFlight:
    """One analysis shared by every request that arrives while it runs."""

    def __init__(self) -> None:
        """Start an unfinished flight."""
        self.event = threading.Event()
        self.result: tuple[bytes, bool] | BaseException | None = None


def load_shared_waveform(path: Path) -> tuple[bytes, bool]:
    """Analyze ``path`` once when several requests ask at the same time.

    Args:
        path: Real audio file from the library access check.

    Returns:
        The ``SWF1`` body and whether it was already cached.

    Raises:
        waveform.WaveformUnavailable: The file cannot be decoded. Every
            waiter receives that same error.
    """
    try:
        info = path.lstat()
    except OSError as exc:
        raise waveform.WaveformUnavailable() from exc
    key = "\0".join(
        (
            os.path.normcase(os.path.normpath(os.fspath(path))),
            str(info.st_size),
            str(info.st_mtime_ns),
            str(waveform.ANALYZER_VERSION),
        )
    )
    with _waveform_flight_lock:
        flight = _waveform_flights.get(key)
        leader = flight is None
        if flight is None:
            flight = _WaveformFlight()
            _waveform_flights[key] = flight
    if leader:
        try:
            result: tuple[bytes, bool] | BaseException = waveform.load(path)
        except BaseException as exc:
            result = exc
        flight.result = result
        with _waveform_flight_lock:
            _waveform_flights.pop(key, None)
        flight.event.set()
    else:
        flight.event.wait()
    found = flight.result
    if isinstance(found, BaseException):
        raise found
    if found is None:
        raise waveform.WaveformUnavailable()
    return found


def app_root() -> Path:
    """Return the directory that holds static/.

    Returns:
        The PyInstaller extract directory when the app is frozen, otherwise the directory of this file.
    """
    # A PyInstaller build extracts static/ into sys._MEIPASS. A source
    # checkout serves the directory beside this file.
    meipass = getattr(sys, "_MEIPASS", None)
    if getattr(sys, "frozen", False) and meipass:
        return Path(meipass)
    return Path(__file__).resolve().parent


ROOT = app_root()
STATIC = ROOT / "static"
HOST = "127.0.0.1"
PORT = 8765
# Required on POST /api/shutdown and POST /api/focus. A page on another
# origin cannot set these headers without a preflight, and this server
# does not allow one. Neither token is placed in the page.
SHUTDOWN_HEADER = "X-Serato-Library-Shutdown"
FOCUS_HEADER = "X-Serato-Library-Focus"
LIBRARY_SPACE = library.LIBRARY_SPACE
NAME_SPLIT = library.NAME_SPLIT
BODY_LIMIT = 2_000_000
_waveform_flights: dict[str, "_WaveformFlight"] = {}
_waveform_flight_lock = threading.Lock()
LEGACY_ALLOWED_POSTS = frozenset({"/api/related", "/api/reveal"})
"""POST routes, after settings, setup, and logs, that still answer while only an
older ``database V2`` library is present. Every other POST is refused with 409,
so a write route added later is blocked by default. Related links live in
``related.sqlite`` beside ``settings.json``; reveal only opens a file manager."""


def db_path() -> Path:
    """Return the Serato master database path.

    Returns:
        The path stored on library.MASTER.
    """
    return Path(library.MASTER)


_MONTHS = (
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)

BOOL_COLUMNS = {
    "is_corrupt",
    "is_missing",
    "is_readonly",
    "is_beatgrid_locked",
    "is_stale",
    "is_whitelabel",
    "is_karaoke",
    "dj_recently_played",
    "explicit",
    "pending_tempo_map_analysis",
    "should_loop",
    "is_itunes",
    "has_read_tags",
    "is_whitelabel_acl",
    "is_unsupported",
}

THIRD_PARTY = {
    0: "Local file",
    1: "iTunes",
    6: "Apple Music",
}

# column, label, group
FIELDS = [
    ("name", "Title", "Song"),
    ("artist", "Artist", "Song"),
    ("album", "Album", "Song"),
    ("genre", "Genre", "Song"),
    ("year", "Year", "Song"),
    ("composer", "Composer", "Song"),
    ("remixer", "Remixer", "Song"),
    ("label", "Label", "Song"),
    ("grouping", "Grouping", "Song"),
    ("comments", "Comments", "Song"),
    ("comment_language", "Comment language", "Song"),
    ("comment_descriptor", "Comment descriptor", "Song"),
    ("key", "Key", "Song"),
    ("key_value", "Key value", "Song"),
    ("bpm", "BPM", "Song"),
    ("color", "Color", "Song"),
    ("rating", "Rating", "Song"),
    ("emoji", "Emoji", "Song"),
    ("explicit", "Explicit", "Song"),
    ("part_of_set", "Disc", "Song"),
    ("track_number", "Track number", "Song"),
    ("file_name", "File name", "File"),
    ("portable_id", "Stored path", "File"),
    ("resolved_path", "Resolved path", "File"),
    ("file_on_disk", "File on disk", "File"),
    ("file_size", "File size", "File"),
    ("file_bit_rate", "Bitrate", "File"),
    ("file_sample_rate", "Sample rate", "File"),
    ("length_ms", "Length", "File"),
    ("length_sec", "Length in seconds", "File"),
    ("format", "Format", "File"),
    ("type", "Type", "File"),
    ("video_portable_id", "Video path", "File"),
    ("time_added", "Date added", "Status"),
    ("time_modified", "Date modified", "Status"),
    ("dj_play_count", "Play count", "Status"),
    ("dj_recently_played", "Recently played", "Status"),
    ("is_missing", "Missing", "Status"),
    ("is_corrupt", "Corrupt", "Status"),
    ("corrupt_description", "Corrupt description", "Status"),
    ("is_readonly", "Read only", "Status"),
    ("is_beatgrid_locked", "Beatgrid locked", "Status"),
    ("is_whitelabel", "Whitelabel", "Status"),
    ("is_karaoke", "Karaoke", "Status"),
    ("is_stale", "Stale", "Status"),
    ("analysis_flags", "Analysis flags", "Status"),
    ("stems_analyze_state", "Stems analysis", "Status"),
    ("architectures", "Architectures", "Status"),
    ("pending_tempo_map_analysis", "Tempo map pending", "Status"),
    ("third_party_type", "Source", "Status"),
    ("is_itunes", "iTunes", "Status"),
    ("itunes_id", "iTunes id", "Status"),
    ("has_read_tags", "Tags read", "Status"),
    ("is_unsupported", "Unsupported", "Status"),
    ("is_whitelabel_acl", "Whitelabel ACL", "Status"),
    ("should_loop", "Loop", "Status"),
    ("batch_analysis_version", "Batch analysis version", "Status"),
    ("video_effects", "Video effects", "Status"),
    ("id", "Asset id", "Identity"),
    ("external_id", "External id", "Identity"),
    ("dj_external_id", "DJ external id", "Identity"),
    ("location_id", "Location id", "Identity"),
    ("location_path", "Location path", "Identity"),
    ("import_id", "Import id", "Identity"),
    ("type_specific_data", "Type-specific data", "Identity"),
    ("crates", "Crates", "Identity"),
    ("file_name_norm", "File name", "Search copies"),
    ("name_norm", "Title", "Search copies"),
    ("artist_norm", "Artist", "Search copies"),
    ("album_norm", "Album", "Search copies"),
    ("genre_norm", "Genre", "Search copies"),
    ("comments_norm", "Comments", "Search copies"),
    ("label_norm", "Label", "Search copies"),
    ("remixer_norm", "Remixer", "Search copies"),
    ("grouping_norm", "Grouping", "Search copies"),
    ("composer_norm", "Composer", "Search copies"),
    ("year_norm", "Year", "Search copies"),
    ("key_norm", "Key", "Search copies"),
]
class _Cache(TypedDict):
    """In-process library payload cache."""

    stamp: tuple[int, ...] | None
    libraries: dict[str, dict[str, object]]


class _Crate(TypedDict):
    """One crate row sent to the page."""

    id: object
    parent: object
    name: str
    smart: bool
    order: object
    color: object
    expanded: int
    added: object
    tracks: list[object]
    rules: NotRequired[object]
    drive_status: NotRequired[str]
    drive_name: NotRequired[str]


_cache: _Cache = {"stamp": None, "libraries": {}}
_lock = threading.Lock()


def cell(row: sqlite3.Row, column: str) -> object:
    """Return one SQLite value as a concrete object.

    Args:
        row: Result row.
        column: Column name.

    Returns:
        The stored value. SQLite's own annotation is Any, which strict checking treats as unknown.
    """
    value: object = row[column]
    return value


def row_dict(row: sqlite3.Row) -> dict[str, object]:
    """Copy a SQLite row into a string-keyed dict.

    Args:
        row: Result row.

    Returns:
        Column names and values.
    """
    copied: dict[str, object] = {}
    for key in row.keys():
        copied[key] = cell(row, key)
    return copied


def _library_call(name: str, /, *args: object) -> object:
    """Call a library function whose return annotation is still a bare dict.

    Args:
        name: Function name on the library module.
        *args: Arguments for that function.

    Returns:
        The function result.

    Raises:
        TypeError: If name is not callable.
    """
    function: object = getattr(library, name)
    if not callable(function):
        raise TypeError(name)
    return function(*args)


def _help_text(value: object) -> str:
    """Return a report field when it is text.

    Args:
        value: JSON value.

    Returns:
        The same string.

    Raises:
        ValueError: The value is not a string. ``build_issue`` turns that
            into HTTP 400.
    """
    if not isinstance(value, str):
        raise ValueError("That report field must be text.")
    return value


def _help_body(include_names: bool) -> dict[str, object]:
    """Return diagnostics and the redacted local log.

    Args:
        include_names: When False, track and crate names in the log are
            replaced. The home directory is always replaced.

    Returns:
        ``diagnostics``, ``log``, and ``log_truncated``. No library path
        is added to the diagnostics.
    """
    fields = help_report.collect_diagnostics(snapshots.read_install())
    log, truncated = app_log.read_logs()
    return {
        "diagnostics": help_report.format_diagnostics(fields),
        "log": help_report.redact(log, include_names=include_names),
        "log_truncated": truncated,
    }


def as_dict(value: object) -> dict[str, object]:
    """Return value when it is a dict with string keys.

    Args:
        value: A library or JSON value.

    Returns:
        A string-keyed copy.

    Raises:
        TypeError: If value is not a dict or a key is not a string.
    """
    if not isinstance(value, dict):
        raise TypeError(value)
    raw = cast("dict[object, object]", value)
    copied: dict[str, object] = {}
    for key, item in raw.items():
        if not isinstance(key, str):
            raise TypeError(key)
        copied[key] = item
    return copied


def as_dicts(value: object) -> list[dict[str, object]]:
    """Return value when it is a list of string-keyed dicts.

    Args:
        value: A library result.

    Returns:
        One dict per list item.

    Raises:
        TypeError: If value is not a list or an item is not a dict.
    """
    if not isinstance(value, list):
        raise TypeError(value)
    items = cast("list[object]", value)
    return [as_dict(item) for item in items]


def text_or_empty(value: object) -> str:
    """Return text, or an empty string for a missing or blank value.

    Args:
        value: A column or JSON value.

    Returns:
        The string, or an empty string when value is missing or blank.

    Raises:
        ValueError: If a present value is not text.
    """
    if not value:
        return ""
    if isinstance(value, str):
        return value
    raise ValueError(value)


def text_cell(row: sqlite3.Row, column: str) -> str:
    """Return a text column, using an empty string when it is null.

    Args:
        row: Result row.
        column: Column name.

    Returns:
        The stored text, or an empty string.
    """
    return text_or_empty(cell(row, column))


def required_int(value: object) -> int:
    """Return value as an int.

    Args:
        value: A number or a decimal string.

    Returns:
        The integer value.

    Raises:
        ValueError: If value cannot be read as an int.
    """
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str):
        return int(value)
    raise ValueError(value)


def _connection_uris(conn: sqlite3.Connection) -> dict[int, str]:
    """Map location id to ``connection.database_uri``.

    Args:
        conn: Open library connection.

    Returns:
        ``location_id`` to URI. Empty when the table is missing or unreadable.
    """
    tables = {str(row[0]) for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if "connection" not in tables:
        return {}
    uris: dict[int, str] = {}
    try:
        for row in conn.execute("SELECT location_id, database_uri FROM connection"):
            location = cell(row, "location_id")
            uri = cell(row, "database_uri")
            if isinstance(location, int) and isinstance(uri, str) and uri:
                uris[location] = uri
    except sqlite3.OperationalError:
        return uris
    return uris


def _offline_drive(portable_id: str, location_uri: str, mounts: volumes.Mounts | None = None) -> str | None:
    """Return the unplugged drive name for a stored path, if any.

    Args:
        portable_id: Path Serato stored.
        location_uri: ``connection.database_uri``, or empty.
        mounts: Shared mount cache. A new cache is used when omitted.

    Returns:
        Drive name when the path is on an unplugged drive, otherwise None.
    """
    gone = volumes.absent_volume(portable_id, location_uri, mounts)
    return gone.name if gone is not None else None


def int_flag(value: object) -> int:
    """Return an integer flag, treating a missing value as 0.

    Args:
        value: A SQLite integer, or None.

    Returns:
        The integer, or 0 when value is missing.
    """
    if not value:
        return 0
    return required_int(value)


def optional_text(value: object) -> str | None:
    """Return a string or None.

    Args:
        value: A JSON value.

    Returns:
        None when value is missing, otherwise the text.

    Raises:
        ValueError: If value is present and is not text.
    """
    if value is None:
        return None
    if isinstance(value, str):
        return value
    raise ValueError(value)


def optional_int(value: object) -> int | None:
    """Return an int or None.

    Args:
        value: A JSON value.

    Returns:
        None when value is missing, otherwise the integer.

    Raises:
        ValueError: If value is present and is not an integer.
    """
    if value is None:
        return None
    return required_int(value)


def _related_end(
    payload: dict[str, object],
    space: str,
    asset_key: str,
    path_key: str,
    title_key: str,
    artist_key: str,
    length_key: str,
) -> tuple[str, str, str, int | None]:
    """Resolve one end of a related-track link from a POST body.

    Args:
        payload: JSON object.
        space: Space used when the body names an asset id.
        asset_key: Key holding an asset id. When present, the library
            supplies the path and the fallback fields.
        path_key: Key holding a path when there is no asset id.
        title_key: Key holding a title for a path that is not in the library.
        artist_key: Key holding an artist for that path.
        length_key: Key holding a length in milliseconds for that path.

    Returns:
        Path, title, artist, and length. Title and artist are empty when
        the body omits them.

    Raises:
        LibraryError: If both the asset and the path are missing, or a
            text field is not text.
        ValueError: If the asset id is not an integer.
    """
    if payload.get(asset_key) is not None:
        return related.identity_for_asset(required_int(payload[asset_key]), space)
    raw_path = payload.get(path_key)
    if not isinstance(raw_path, str) or not raw_path.strip():
        raise library.LibraryError("A track path is required.")
    raw_title = payload.get(title_key, "")
    raw_artist = payload.get(artist_key, "")
    if raw_title is None:
        raw_title = ""
    if raw_artist is None:
        raw_artist = ""
    if not isinstance(raw_title, str) or not isinstance(raw_artist, str):
        raise library.LibraryError("That request is not valid.")
    length = related.clean_length(payload[length_key]) if length_key in payload else None
    return raw_path, raw_title, raw_artist, length


def crate_query(raw: str) -> int | None:
    """Parse a crate query value.

    Args:
        raw: The crate parameter. ``all`` and an empty string mean the whole space.

    Returns:
        The crate id, or None for the whole space.

    Raises:
        library.LibraryError: If the value is not a crate id. The status is 400.
            A number that does not fit in a SQLite integer is rejected here so
            the database does not answer with an overflow.
    """
    if raw in {"", "all"}:
        return None
    if not raw.isascii() or not raw.isdigit():
        raise library.LibraryError("That request is not valid.", 400)
    try:
        crate_id = int(raw, 10)
    except (TypeError, ValueError, OverflowError):
        raise library.LibraryError("That request is not valid.", 400) from None
    if crate_id < 0 or crate_id > 2**63 - 1:
        raise library.LibraryError("That request is not valid.", 400)
    return crate_id


def export_option(value: str, *, default: bool, name: str) -> bool:
    """Read one Rekordbox export switch from a query value.

    Args:
        value: The query text. The caller passes the default word when the
            parameter is absent.
        default: Value used when the text is not a known on or off word.
        name: Parameter name included in the warning.

    Returns:
        True for ``1``, ``true``, and ``yes``. False for ``0``, ``false``,
        and ``no``. Any other text logs a warning and returns ``default``.
    """
    token = value.lower()
    if token in {"1", "true", "yes"}:
        return True
    if token in {"0", "false", "no"}:
        return False
    app_log.logger.warning(
        "Rekordbox option %s=%r is not recognized. Using %s.",
        name,
        value,
        "on" if default else "off",
    )
    return default


def _safe_folder_error(message: str) -> str:
    """Return a folder error that does not include a path.

    Args:
        message: Text from a library error.

    Returns:
        The message when it is one of the short folder sentences.
        A generic sentence when the text contains a path.
    """
    if message in {
        "That folder could not be read.",
        "Shortcuts are left alone.",
        "That request is not valid.",
        "That folder is outside the music folders.",
    }:
        return message
    return "That folder could not be read."


def query_text(
    query: dict[str, list[str]], key: str, default: str | None = None
) -> str | None:
    """Return the first query-string value for key.

    Args:
        query: Parsed query string.
        key: Parameter name.
        default: Value used when the parameter is absent. Defaults to None.

    Returns:
        The first value, or default.
    """
    values = query.get(key)
    if not values:
        return default
    return values[0]


def _flag(query: dict[str, list[str]], key: str) -> bool:
    """Return whether a query flag is ``1``, ``true``, or ``yes``.

    Args:
        query: Parsed query string.
        key: Parameter name.

    Returns:
        True when the first value is one of those words, ignoring case.
    """
    raw = query_text(query, key, "") or ""
    return raw.lower() in {"1", "true", "yes"}


def connect() -> sqlite3.Connection:
    """Open the master database for a read-only query.

    Returns:
        A connection with row access and query_only enabled on a copy.
        Close it to remove the temporary copy.

    Raises:
        FileNotFoundError: If the master database file does not exist.
    """
    path = db_path()
    if not path.exists():
        raise FileNotFoundError(f"Serato library not found at {path}")
    return library.read_conn(path)


def db_stamp() -> tuple[int, ...]:
    """Return the cache key for the master database and its WAL file.

    Returns:
        Modification times in nanoseconds. A missing file contributes 0.
    """
    path = db_path()
    stamps: list[int] = []
    for candidate in (path, Path(str(path) + "-wal")):
        stamps.append(candidate.stat().st_mtime_ns if candidate.exists() else 0)
    return tuple(stamps)


def invalidate() -> None:
    """Drop the cached library payloads and the Files music-root cache.

    The audio index is dropped too, so the next play rereads asset paths.
    """
    _cache["stamp"] = None
    _cache["libraries"] = {}
    files.invalidate_browse_cache()
    audio_stream.invalidate_index()


def display_name(name: str) -> str:
    """Return the visible crate name.

    Args:
        name: Stored crate name. Text after the Serato name separator is hidden.

    Returns:
        The name shown in the page.
    """
    return name.split(NAME_SPLIT, 1)[0]


def blank(value: object) -> bool:
    """Return whether a field should display as empty.

    Args:
        value: A database value.

    Returns:
        True when value is None or an empty string.

    Example:
        >>> blank(None)
        True
        >>> blank(0)
        False
    """
    return value is None or value == ""


def format_when(value: object) -> str:
    """Format a Unix timestamp for the track detail pane.

    Args:
        value: Seconds since the epoch, or an empty value.

    Returns:
        A local date and time with an English month name, or a dash when the value is empty or not positive.
    """
    if blank(value) or isinstance(value, bool):
        return "—"
    try:
        if isinstance(value, int):
            stamp = int(value)
        elif isinstance(value, (float, str, bytes, bytearray)):
            stamp = int(float(value))
        else:
            return str(value)
    except (TypeError, ValueError):
        return str(value)
    if stamp <= 0:
        return "—"
    when = datetime.fromtimestamp(stamp)
    hour = when.hour % 12
    if hour == 0:
        hour = 12
    period = "AM" if when.hour < 12 else "PM"
    return f"{_MONTHS[when.month - 1]} {when.day}, {when.year} {hour}:{when.minute:02d} {period}"


def format_bool(value: object) -> str:
    """Format a SQLite boolean for display.

    Args:
        value: A numeric flag, or None.

    Returns:
        Yes, No, or a dash.

    Example:
        >>> format_bool(1)
        'Yes'
    """
    if value is None:
        return "—"
    return "Yes" if int(str(value)) else "No"


def format_size(value: object) -> str:
    """Format a file size in bytes.

    Args:
        value: Size in bytes, or an empty value.

    Returns:
        A unit label plus the exact byte count, or a dash.
    """
    if blank(value):
        return "—"
    size = int(str(value))
    units = ["bytes", "KB", "MB", "GB"]
    amount = float(size)
    unit = 0
    while amount >= 1024 and unit < len(units) - 1:
        amount /= 1024
        unit += 1
    if unit == 0:
        return f"{size} bytes"
    return f"{amount:.1f} {units[unit]} ({size:,} bytes)"


def format_bitrate(value: object) -> str:
    """Format a bit rate stored in bits per second.

    Args:
        value: Bits per second, or an empty value.

    Returns:
        A kilobit label, or a dash.
    """
    if blank(value):
        return "—"
    kbps = float(str(value)) / 1000
    if abs(kbps - round(kbps)) < 0.05:
        return f"{round(kbps)} kbps"
    return f"{kbps:.1f} kbps"


def format_rate(value: object) -> str:
    """Format a sample rate stored in hertz.

    Args:
        value: Hertz, or an empty value.

    Returns:
        A kilohertz or hertz label, or a dash.
    """
    if blank(value):
        return "—"
    hz = float(str(value))
    if hz >= 1000:
        khz = hz / 1000
        text = f"{khz:.1f}".rstrip("0").rstrip(".")
        return f"{text} kHz"
    return f"{hz:g} Hz"


def format_length(ms: object, sec: object) -> str:
    """Format a track length.

    Args:
        ms: Length in milliseconds.
        sec: Length in whole seconds, used when ms is empty.

    Returns:
        A minutes and seconds label, or a dash when both inputs are empty.
    """
    if not blank(ms):
        total = int(str(ms)) / 1000
    elif not blank(sec):
        total = int(str(sec))
    else:
        return "—"
    minutes = int(total // 60)
    seconds = total - minutes * 60
    return (
        f"{minutes}:{seconds:06.3f}"
        if not blank(ms)
        else f"{minutes}:{int(seconds):02d}"
    )


def format_color(value: object) -> str:
    """Format a Serato color integer.

    Args:
        value: A 24-bit color, or None. White (0xFFFFFF) means no color.

    Returns:
        None, a #RRGGBB string, or a dash.

    Example:
        >>> format_color(0xFFFFFF)
        'None'
    """
    if value is None:
        return "—"
    color = int(str(value))
    if color == 0xFFFFFF:
        return "None"
    return f"#{color:06X}"


def format_rating(value: object) -> str:
    """Format a rating stored from 0 to 1.

    Args:
        value: A fraction of five stars, or None.

    Returns:
        A five-star label, or the text Not rated.
    """
    if value is None:
        return "Not rated"
    score = float(str(value))
    filled = max(0, min(5, round(score * 5)))
    return f"{'★' * filled}{'☆' * (5 - filled)} ({score:g})"


def format_bits(value: object) -> str:
    """Format an integer bit field.

    Args:
        value: A bit mask, or None.

    Returns:
        The number and the indexes of set bits, or a dash.
    """
    if value is None:
        return "—"
    number = int(str(value))
    if number == 0:
        return "0"
    bits = [str(index) for index in range(32) if number & (1 << index)]
    return f"{number} (bits {', '.join(bits)})"


def format_beat_position(value: object) -> str:
    """Format a beatgrid position for the track panel.

    Serato stores the position as a binary float. Printed in full it looks
    like ``1.2300000190734863``. The panel shows milliseconds. The Rekordbox
    export does not use this string. It divides by the stored float.

    Args:
        value: Position in seconds.

    Returns:
        Three decimal places, or an empty string when the value is not a
        finite number.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return ""
    number = float(value)
    if not math.isfinite(number):
        return ""
    return f"{number:.3f}"


def display_bpm(value: object) -> float | None:
    """Return a beatgrid BPM the track panel can show.

    Args:
        value: BPM from a beatgrid marker, or a missing value.

    Returns:
        The number when it is finite. ``None`` when it is missing, ``NaN``,
        or infinite. The panel JSON then contains ``null`` instead of ``NaN``.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if not math.isfinite(number):
        return None
    return number


def display_beatgrid(markers: object) -> list[dict[str, object]]:
    """Copy beatgrid markers for the track panel.

    Args:
        markers: Beatgrid list from ``markers_for``.

    Returns:
        Marker dicts whose ``position`` is a three-decimal seconds string.
        ``position_seconds`` is the stored float, so beat times can be
        computed from that value, ``beats``, and the last marker's ``bpm``.
        A non-finite ``bpm`` is ``None``. The export reads the audio file
        itself and does not use this copy.
    """
    shown: list[dict[str, object]] = []
    for marker in as_dicts(markers):
        copy = dict(marker)
        raw_position = marker.get("position")
        copy["position"] = format_beat_position(raw_position)
        if isinstance(raw_position, (int, float)) and not isinstance(raw_position, bool):
            number = float(raw_position)
            if math.isfinite(number):
                copy["position_seconds"] = number
        if "bpm" in copy:
            copy["bpm"] = display_bpm(marker.get("bpm"))
        shown.append(copy)
    return shown


def json_ready(value: object) -> object:
    """Replace non-finite floats so the value can be encoded as JSON.

    Args:
        value: A response payload, or a value nested inside one.

    Returns:
        The same structure with ``NaN`` and infinities replaced by ``None``.
        Other values are left as they are.
    """
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        return value
    if isinstance(value, dict):
        ready: dict[str, object] = {}
        items = cast("dict[object, object]", value)
        for key, item in items.items():
            ready[str(key)] = json_ready(item)
        return ready
    if isinstance(value, (list, tuple)):
        return [json_ready(item) for item in value]
    return value


def encode_json(payload: object) -> bytes:
    """Encode one API payload as UTF-8 JSON.

    Args:
        payload: Object to send. Non-finite floats become ``null``.

    Returns:
        UTF-8 JSON. ``allow_nan`` is false, so a non-finite number cannot
        be written as the tokens ``NaN`` or ``Infinity``.

    Raises:
        TypeError: If a value cannot be encoded as JSON.
        ValueError: If a non-finite float remains after cleaning.
    """
    return json.dumps(json_ready(payload), ensure_ascii=False, allow_nan=False).encode("utf-8")


def format_bpm(value: object) -> str:
    """Format a BPM value.

    Args:
        value: Beats per minute, or an empty value.

    Returns:
        A whole number or a trimmed decimal, or a dash.

    Example:
        >>> format_bpm(120)
        '120'
    """
    if blank(value):
        return "—"
    number = float(str(value))
    if abs(number - round(number)) < 0.001:
        return f"{round(number)}"
    return f"{number:.2f}".rstrip("0").rstrip(".")


def format_source(value: object) -> str:
    """Format the third_party_type column.

    Args:
        value: 0 for a local file, 1 for iTunes, 6 for Apple Music, or another integer.

    Returns:
        A source label, the raw number, or a dash.
    """
    if value is None:
        return "—"
    number = int(str(value))
    label = THIRD_PARTY.get(number)
    if label:
        return label
    return str(number)


def hex_blob(value: object) -> str:
    """Format a binary column as hex text.

    Args:
        value: Bytes, another value, or None.

    Returns:
        Hex text, the string form, or a dash when the value is empty.
    """
    if value is None:
        return "—"
    if isinstance(value, bytes):
        if not value:
            return "—"
        return value.hex()
    return str(value)


def resolve_path(portable_id: str | None) -> tuple[str | None, bool | None]:
    """Resolve a Serato portable_id to a local path.

    Args:
        portable_id: An absolute path, a path under the home directory, or None.

    Returns:
        The candidate path and whether that path exists. Both items are None when the id is empty.
    """
    if portable_id is None or portable_id == "":
        return None, None
    raw = Path(portable_id)
    # Relative portable ids are tried under the home directory, then at
    # the filesystem root. An absolute id is used as Serato stored it.
    candidates = (
        [raw]
        if raw.is_absolute()
        else [Path.home() / portable_id, Path("/") / portable_id]
    )
    for candidate in candidates:
        try:
            if candidate.exists():
                return str(candidate), True
        except OSError:
            continue
    return str(candidates[0]), False


def format_field(column: str, row: dict[str, object]) -> str:
    """Format one track column for the detail pane.

    Args:
        column: Asset column name.
        row: Track row, including derived fields such as crates and resolved_path.

    Returns:
        Display text for that column.
    """
    value = row.get(column)
    if column in BOOL_COLUMNS or column == "file_on_disk":
        if column == "file_on_disk" and value is None:
            return "—"
        return format_bool(value)
    if column in {"time_added", "time_modified"}:
        return format_when(value)
    if column == "file_size":
        return format_size(value)
    if column == "file_bit_rate":
        return format_bitrate(value)
    if column == "file_sample_rate":
        return format_rate(value)
    if column == "length_ms":
        return format_length(value, row.get("length_sec"))
    if column == "length_sec":
        if blank(value):
            return "—"
        return str(required_int(value))
    if column == "color":
        return format_color(value)
    if column == "rating":
        return format_rating(value)
    if column in {"analysis_flags", "stems_analyze_state", "architectures"}:
        return format_bits(value)
    if column == "bpm":
        return format_bpm(value)
    if column == "third_party_type":
        return format_source(value)
    if column == "import_id":
        return hex_blob(value)
    if column == "video_effects":
        if not isinstance(value, bytes) or not value:
            return "—"
        return f"Binary, {len(value):,} bytes"
    if column == "crates":
        if not isinstance(value, str) or value == "":
            return "—"
        return value
    if column == "type_specific_data":
        if blank(value):
            return "—"
        text = str(value)
        try:
            parsed: object = json.loads(text)
        except json.JSONDecodeError:
            return text
        return json.dumps(parsed, indent=2, ensure_ascii=False)
    if column == "key_value" and value == -1:
        return "—"
    if blank(value):
        return "—"
    return str(value)


def require_space(space: str | None) -> str:
    """Return an allowed Serato space name.

    Args:
        space: Requested space. None selects Serato Library.

    Returns:
        The space name to query.

    Raises:
        LibraryError: If the space is not one of the four spaces this page edits.
    """
    chosen = space or LIBRARY_SPACE
    if chosen not in library.ALLOWED_SPACES:
        raise library.LibraryError("That space is not available here.")
    return chosen


def _party_type(value: object) -> int | None:
    """Return a third_party_type integer, or None.

    Args:
        value: Column value. A bool is not a marker.

    Returns:
        The integer, or None when the column is empty or not an integer.
    """
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _live_unplayable(tracks: list[object]) -> list[object]:
    """Copy track rows and name the live unplayable reason on the copies.

    The cached rows keep the stored path, location URI, and streaming
    marker. They do not keep the reason. A later load computes it again.

    Args:
        tracks: Cached track dicts for one space.

    Returns:
        New dicts. ``unplayable_reason`` is set only when the check names
        one of the five reasons. Private input keys are omitted.
    """
    roots = cloud_files.discover_roots()
    mounts = volumes.Mounts()
    copied: list[object] = []
    for item in tracks:
        if not isinstance(item, dict):
            copied.append(item)
            continue
        row = dict(item)
        portable = row.pop("_portable_id", "")
        uri = row.pop("_location_uri", "")
        party = row.pop("_third_party_type", None)
        if not isinstance(portable, str):
            portable = ""
        if not isinstance(uri, str):
            uri = ""
        outcome = unplayable.unplayable_reason(
            portable,
            uri,
            _party_type(party),
            mounts=mounts,
            roots=roots,
        )
        if outcome.reason in unplayable.REASONS:
            row["unplayable_reason"] = outcome.reason
        copied.append(row)
    return copied


def load_library(space: str | None = None) -> dict[str, object]:
    """Load the track list and crate tree for one space.

    Args:
        space: Space name. None selects Serato Library.

    Returns:
        Tracks, crates, counts, lock status, and whether edits are allowed.

    Raises:
        LibraryError: If the space name is not allowed.
    """
    chosen = require_space(space)
    with _lock:
        payload = dict(_load_library(chosen))
    tracks = payload.get("tracks")
    payload["tracks"] = _live_unplayable(tracks if isinstance(tracks, list) else [])
    info = as_dict(_library_call("status"))
    payload["serato"] = info
    payload["writable"] = info["writable"]
    crates = payload.get("crates")
    payload["presets"] = smart_presets.for_crates(chosen, crates if isinstance(crates, list) else [])
    import verified_copies

    payload["copies"] = verified_copies.library_copies(snapshots.current_store())
    snapshots.remember_load()
    return payload


def _load_library(space: str) -> dict[str, object]:
    """Query and cache one space.

    Args:
        space: An allowed space name.

    Returns:
        The cached payload for that space. Each track includes comments,
        grouping, and composer so the page can search those fields, plus
        the read-only prepped fields. The cache drops when the database
        stamp changes. Local audio headers are opened after the database
        connection closes. An unplugged drive and a cloud placeholder are
        not opened. Nothing is written.

    Raises:
        FileNotFoundError: If the master database is missing.
    """
    stamp = db_stamp()
    if _cache["stamp"] != stamp:
        _cache["stamp"] = stamp
        _cache["libraries"] = {}
    cached = _cache["libraries"].get(space)
    if cached is not None:
        return cached

    mounts = volumes.Mounts()
    prepped_rows: list[tuple[dict[str, object], str, str, object]] = []
    with closing(connect()) as conn:
        tracks: list[dict[str, object]] = []
        uris = _connection_uris(conn)
        for row in conn.execute(
            """
            SELECT a.id, a.name, a.artist, a.album, a.genre, a.bpm, a.key,
                   a.length_ms, a.color, a.is_missing, a.format, a.file_name,
                   a.file_size, a.time_added, a.rating, a.emoji,
                   a.comments, a.grouping, a.composer,
                   a.is_beatgrid_locked, a.dj_play_count, a.stems_analyze_state,
                   a.file_bit_rate, a.analysis_flags, a.portable_id, a.location_id, a.third_party_type,
                   (SELECT MAX(e.start_time) FROM history_entry e
                    WHERE e.asset_id = a.id AND e.played) AS last_played
            FROM asset a
            JOIN space_asset sa ON sa.asset_id = a.id
            JOIN space s ON s.id = sa.space_id
            WHERE s.name = ?
            ORDER BY a.name COLLATE NOCASE, a.artist COLLATE NOCASE, a.id
            """,
            (space,),
        ):
            marked_missing = int_flag(cell(row, "is_missing"))
            portable = text_cell(row, "portable_id")
            location = cell(row, "location_id")
            uri = uris.get(location, "") if isinstance(location, int) else ""
            drive = _offline_drive(portable, uri, mounts) if marked_missing else None
            track: dict[str, object] = {
                "id": cell(row, "id"),
                "name": text_cell(row, "name"),
                "artist": text_cell(row, "artist"),
                "album": text_cell(row, "album"),
                "genre": text_cell(row, "genre"),
                "bpm": cell(row, "bpm"),
                "key": text_cell(row, "key"),
                "length_ms": cell(row, "length_ms"),
                "color": cell(row, "color"),
                "missing": 0 if drive is not None else marked_missing,
                "format": text_cell(row, "format"),
                "file": text_cell(row, "file_name"),
                "file_size": cell(row, "file_size"),
                "time_added": cell(row, "time_added"),
                "last_played": cell(row, "last_played"),
                "rating": cell(row, "rating"),
                "emoji": text_cell(row, "emoji"),
                "comments": text_cell(row, "comments"),
                "grouping": text_cell(row, "grouping"),
                "composer": text_cell(row, "composer"),
                "beatgrid_locked": int_flag(cell(row, "is_beatgrid_locked")),
                "play_count": cell(row, "dj_play_count"),
                "stems": int_flag(cell(row, "stems_analyze_state")),
                "bitrate": cell(row, "file_bit_rate"),
                "_portable_id": portable,
                "_location_uri": uri,
                "_third_party_type": _party_type(cell(row, "third_party_type")),
            }
            if drive is not None:
                track["offline"] = 1
                track["offline_drive"] = drive
            tracks.append(track)
            prepped_rows.append((track, portable, uri, cell(row, "analysis_flags")))

        crates: list[_Crate] = []
        root_id: object | None = None
        for row in conn.execute(
            """
            SELECT c.id, c.parent_id, c.name, c.type, c.list_order,
                   c.color, c.expanded, c.time_added
            FROM container c
            JOIN space s ON s.id = c.space_id
            WHERE s.name = ?
            ORDER BY c.list_order, c.id
            """,
            (space,),
        ):
            if cell(row, "type") == 0:
                root_id = cell(row, "id")
            stored_name = cell(row, "name")
            if not isinstance(stored_name, str):
                raise TypeError("crate name is not text")
            crates.append(
                {
                    "id": cell(row, "id"),
                    "parent": cell(row, "parent_id"),
                    "name": display_name(stored_name),
                    "smart": cell(row, "type") == 2,
                    "order": cell(row, "list_order"),
                    "color": cell(row, "color"),
                    "expanded": int_flag(cell(row, "expanded")),
                    "added": cell(row, "time_added"),
                    "tracks": [],
                }
            )

        by_id = {crate["id"]: crate for crate in crates}
        for row in conn.execute(
            """
            SELECT lc.container_id AS crate_id, ca.asset_id
            FROM container_asset ca
            JOIN location_container lc ON lc.id = ca.location_container_id
            JOIN container c ON c.id = lc.container_id
            JOIN space s ON s.id = c.space_id
            WHERE s.name = ?
            ORDER BY lc.container_id, ca.list_order, ca.id
            """,
            (space,),
        ):
            crate = by_id.get(cell(row, "crate_id"))
            if crate is not None:
                crate["tracks"].append(cell(row, "asset_id"))

        rules: dict[object, object] = {}
        for row in conn.execute(
            """
            SELECT r.container_id, r.rules
            FROM smart_crate_rules r
            JOIN container c ON c.id = r.container_id
            JOIN space s ON s.id = c.space_id
            WHERE s.name = ?
            """,
            (space,),
        ):
            blob = cell(row, "rules")
            if not isinstance(blob, (str, bytes, bytearray)):
                raise TypeError("smart crate rules are not text")
            try:
                parsed: object = json.loads(blob)
            except json.JSONDecodeError:
                parsed = blob
            rules[cell(row, "container_id")] = parsed
        for crate in crates:
            if crate["id"] in rules:
                crate["rules"] = rules[crate["id"]]
                parsed = smart_rules.parse_rules(crate["rules"])
                if crate["smart"] and not crate["tracks"] and parsed is not None:
                    crate["tracks"].extend(smart_rules.asset_ids(conn, space, parsed))

        offline_ids = {track["id"] for track in tracks if track.get("offline")}
        offline_names = {
            track["id"]: track["offline_drive"]
            for track in tracks
            if track.get("offline") and isinstance(track.get("offline_drive"), str)
        }
        absent_crates: dict[object, str] = {}
        try:
            for row in conn.execute("SELECT container_id, location_id FROM location_container"):
                location = cell(row, "location_id")
                if not isinstance(location, int):
                    continue
                name = _offline_drive("", uris.get(location, ""), mounts)
                if name:
                    absent_crates[cell(row, "container_id")] = name
        except sqlite3.OperationalError:
            absent_crates = {}
        for crate in crates:
            members = crate["tracks"]
            online = [item for item in members if item not in offline_ids]
            if online:
                continue
            if members:
                crate["drive_status"] = "not_connected"
                named = offline_names.get(members[0])
                if isinstance(named, str) and named:
                    crate["drive_name"] = named
            elif crate["id"] in absent_crates:
                crate["drive_status"] = "not_connected"
                crate["drive_name"] = absent_crates[crate["id"]]

    roots = cloud_files.discover_roots()
    for track, portable, uri, flags in prepped_rows:
        track.update(prepped.assess(portable, uri, flags, mounts, roots))

    payload: dict[str, object] = {
        "source": str(db_path()),
        "space": space,
        "spaces": list(library.ALLOWED_SPACES),
        "track_count": len(tracks),
        "root_id": root_id,
        "tracks": tracks,
        "crates": [crate for crate in crates if crate["id"] != root_id],
    }
    _cache["libraries"][space] = payload
    telemetry.capture(
        telemetry.EVENT_LIBRARY_SCANNED,
        {"track_count": len(tracks)},
    )
    return payload


def load_track(asset_id: int, space: str | None = None) -> dict[str, object] | None:
    """Load one track, its editable fields, and its marker data.

    Args:
        asset_id: Asset id in master.sqlite.
        space: Space that must contain the track. None selects Serato Library.

    Returns:
        The detail payload, or None when the track is not in the space.
        Beatgrid positions in that payload are three-decimal strings for
        the panel. ``position_seconds`` keeps the stored float so beat
        times can be computed. The export does not read them.

    Raises:
        LibraryError: If the space name is not allowed.
    """
    chosen = require_space(space)
    with closing(connect()) as conn:
        row = conn.execute(
            """
            SELECT a.*,
                   d.video_effects,
                   d.batch_analysis_version,
                   d.should_loop,
                   d.is_itunes,
                   d.itunes_id,
                   d.has_read_tags,
                   d.is_whitelabel_acl,
                   d.is_unsupported,
                   d.external_id AS dj_external_id,
                   l.path AS location_path
            FROM asset a
            JOIN space_asset sa ON sa.asset_id = a.id
            JOIN space s ON s.id = sa.space_id AND s.name = ?
            LEFT JOIN dj_asset_metadata d ON d.asset_id = a.id
            LEFT JOIN location l ON l.id = a.location_id
            WHERE a.id = ?
            """,
            (chosen, asset_id),
        ).fetchone()
        if row is None:
            return None
        data = row_dict(row)
        crate_names: list[str] = []
        crate_ids: list[object] = []
        for crate_row in conn.execute(
            """
            SELECT c.id, c.name
            FROM container_asset ca
            JOIN location_container lc ON lc.id = ca.location_container_id
            JOIN container c ON c.id = lc.container_id
            JOIN space s ON s.id = c.space_id
            WHERE ca.asset_id = ? AND s.name = ?
            ORDER BY c.name COLLATE NOCASE
            """,
            (asset_id, chosen),
        ):
            stored_name = cell(crate_row, "name")
            if not isinstance(stored_name, str):
                raise TypeError("crate name is not text")
            crate_names.append(display_name(stored_name))
            crate_ids.append(cell(crate_row, "id"))
        in_prepare = (
            conn.execute(
                """
            SELECT 1 FROM space_asset sa
            JOIN space s ON s.id = sa.space_id
            WHERE sa.asset_id = ? AND s.name = 'Prepare'
            """,
                (asset_id,),
            ).fetchone()
            is not None
        )
        location = data.get("location_id")
        location_uri = ""
        if isinstance(location, int):
            location_uri = _connection_uris(conn).get(location, "")
        copies: list[dict[str, object]] = []
        track_name = data.get("name")
        track_artist = data.get("artist")
        length_ms = data.get("length_ms")
        if (
            isinstance(track_name, str)
            and track_name.strip()
            and isinstance(track_artist, str)
            and track_artist.strip()
            and isinstance(length_ms, int)
            and not isinstance(length_ms, bool)
            and length_ms >= 0
            and isinstance(asset_id, int)
            and not isinstance(asset_id, bool)
        ):
            partner_rows = conn.execute(
                """
                SELECT a.id, a.length_ms
                FROM asset a
                JOIN space_asset sa ON sa.asset_id = a.id
                JOIN space s ON s.id = sa.space_id
                WHERE s.name = ? AND a.name = ? AND a.artist = ?
                  AND a.length_ms IS NOT NULL AND a.length_ms >= 0
                ORDER BY a.id
                """,
                (chosen, track_name, track_artist),
            ).fetchall()
            packed: list[tuple[object, object, int, int]] = []
            for row in partner_rows:
                raw_id = cell(row, "id")
                raw_length = cell(row, "length_ms")
                if isinstance(raw_id, bool) or not isinstance(raw_id, int):
                    continue
                if isinstance(raw_length, bool) or not isinstance(raw_length, int):
                    continue
                packed.append((track_name, track_artist, raw_id, raw_length))
            partner_ids = library.recording_partner_ids(
                packed, asset_id, length_ms, limit=12
            )
            others: list[sqlite3.Row] = []
            if partner_ids:
                marks = ",".join("?" * len(partner_ids))
                for other in conn.execute(
                    f"""
                    SELECT a.id, a.file_bit_rate, a.dj_play_count, a.is_missing, a.file_name
                    FROM asset a
                    WHERE a.id IN ({marks})
                    ORDER BY a.id
                    """,
                    partner_ids,
                ):
                    others.append(other)
            if others:
                other_ids = [cell(other, "id") for other in others]
                marks = ",".join("?" * len(other_ids))
                membership: dict[object, list[str]] = {}
                member_params: list[object] = [chosen, *other_ids]
                for member in conn.execute(
                    f"""
                    SELECT ca.asset_id, c.name
                    FROM container_asset ca
                    JOIN location_container lc ON lc.id = ca.location_container_id
                    JOIN container c ON c.id = lc.container_id
                    JOIN space s ON s.id = c.space_id
                    WHERE s.name = ? AND ca.asset_id IN ({marks})
                    ORDER BY c.name COLLATE NOCASE
                    """,
                    member_params,
                ):
                    member_name = cell(member, "name")
                    if not isinstance(member_name, str):
                        raise TypeError("crate name is not text")
                    membership.setdefault(cell(member, "asset_id"), []).append(
                        display_name(member_name)
                    )
                for other in others:
                    other_id = cell(other, "id")
                    copies.append(
                        {
                            "id": other_id,
                            "file": text_cell(other, "file_name"),
                            "bitrate": format_bitrate(cell(other, "file_bit_rate")),
                            "play_count": cell(other, "dj_play_count"),
                            "missing": int_flag(cell(other, "is_missing")),
                            "crates": ", ".join(membership.get(other_id, [])),
                        }
                    )

    portable = data.get("portable_id")
    if portable is not None and not isinstance(portable, str):
        raise TypeError("portable_id is not text")
    resolved, exists = resolve_path(portable)
    data["resolved_path"] = resolved
    data["file_on_disk"] = None if exists is None else int(exists)
    marked_missing = bool(data.get("is_missing"))
    drive = _offline_drive(portable or "", location_uri) if marked_missing else None
    data["crates"] = ", ".join(crate_names)
    on_disk = exists is True
    markers = as_dict(_library_call("markers_for", resolved, on_disk))
    color_value = data.get("color")
    edit: dict[str, object] = {
        "name": text_or_empty(data.get("name")),
        "artist": text_or_empty(data.get("artist")),
        "album": text_or_empty(data.get("album")),
        "genre": text_or_empty(data.get("genre")),
        "year": text_or_empty(data.get("year")),
        "composer": text_or_empty(data.get("composer")),
        "remixer": text_or_empty(data.get("remixer")),
        "label": text_or_empty(data.get("label")),
        "grouping": text_or_empty(data.get("grouping")),
        "comments": text_or_empty(data.get("comments")),
        "key": text_or_empty(data.get("key")),
        "emoji": text_or_empty(data.get("emoji")),
        "bpm": data.get("bpm"),
        "color": 0xFFFFFF if color_value is None else color_value,
        "rating": data.get("rating"),
        "is_beatgrid_locked": int_flag(data.get("is_beatgrid_locked")),
        "portable_id": text_or_empty(data.get("portable_id")),
    }

    groups: dict[str, list[dict[str, str]]] = {}
    for column, label, group in FIELDS:
        groups.setdefault(group, []).append(
            {
                "column": column,
                "label": label,
                "display": format_field(column, data),
            }
        )

    color_hex: str | None = None
    if color_value is not None and required_int(color_value) != 0xFFFFFF:
        color_hex = f"#{required_int(color_value):06X}"

    payload: dict[str, object] = {
        "id": data["id"],
        "title": text_or_empty(data.get("name")) or "Untitled",
        "artist": text_or_empty(data.get("artist")),
        "album": text_or_empty(data.get("album")),
        "bpm": format_bpm(data.get("bpm")),
        "key": text_or_empty(data.get("key")),
        "length": format_length(data.get("length_ms"), data.get("length_sec")),
        "color": color_hex,
        "missing": marked_missing and drive is None,
        "groups": [{"name": name, "fields": fields} for name, fields in groups.items()],
        "edit": edit,
        "crate_ids": crate_ids,
        "copies": copies,
        "in_prepare": in_prepare,
        "resolved_path": resolved,
        "file_on_disk": on_disk,
        "cues": markers["cues"],
        "loops": markers["loops"],
        "flips": markers["flips"],
        "beatgrid": display_beatgrid(markers["beatgrid"]),
        "beatgrid_warning": markers.get("beatgrid_warning"),
        "beatgrid_warning_code": markers.get("beatgrid_warning_code"),
        "markers_found": markers["found"],
        "markers_unavailable": markers["unavailable"],
        "serato": as_dict(_library_call("status")),
    }
    if drive is not None:
        payload["offline"] = True
        payload["offline_drive"] = drive
    payload.update(
        prepped.assess(
            portable or "",
            location_uri,
            data.get("analysis_flags"),
            volumes.Mounts(),
            cloud_files.discover_roots(),
        )
    )
    party = data.get("third_party_type")
    outcome = unplayable.unplayable_reason(portable or "", location_uri, _party_type(party))
    if outcome.reason in unplayable.REASONS:
        payload["unplayable_reason"] = outcome.reason
    return payload


_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def host_name(value: str) -> str:
    """Return the host from a Host header or an Origin netloc.

    Args:
        value: ``localhost:8765``, ``127.0.0.1``, or ``[::1]:8765``.

    Returns:
        The host, lowercased, without a port. Empty when the value is not a host.
    """
    text = value.strip().lower()
    if not text:
        return ""
    if text.startswith("["):
        end = text.find("]")
        if end < 0:
            return ""
        return text[1:end]
    if text.count(":") == 1:
        return text.split(":", 1)[0]
    return text


def request_hosts_allowed(host: str | None, origin: str | None) -> bool:
    """Return whether this request is from this computer.

    Args:
        host: The ``Host`` header. Required. A DNS rebinding page sends another name.
        origin: The ``Origin`` header, or None when the client did not send one.

    Returns:
        True when Host is ``localhost``, ``127.0.0.1``, or ``[::1]``, with or
        without a port, and Origin is absent or names one of those hosts.
    """
    if host is None or host_name(host) not in _LOCAL_HOSTS:
        return False
    if origin is None or origin == "":
        return True
    named = urlparse(origin).hostname
    if named is None:
        return False
    return named.lower() in _LOCAL_HOSTS


def static_content_security_policy() -> str:
    """Return the Content-Security-Policy for a file from ``static/``.

    ``connect-src 'self'`` is the desktop equivalent of ``connect-src
    'none'`` for off-machine network. The page may call this computer.
    ``connect-src 'none'`` would block same-origin ``/api`` fetches.
    ``connect-src`` does not name another machine.

    ``default-src 'self'`` keeps scripts on this computer. ``style-src``
    also allows MUI's injected style tags and the Google font stylesheet
    already linked from ``index.html``. ``font-src`` allows those font
    files. ``img-src`` allows a cover thumbnail that is a ``data:`` URL.
    ``object-src 'none'`` and ``base-uri 'none'`` block plugins and a
    replaced document base.

    Returns:
        The header value.
    """
    return (
        "default-src 'self'; "
        "connect-src 'self'; "
        "object-src 'none'; "
        "base-uri 'none'; "
        "img-src 'self' data:; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src 'self' https://fonts.gstatic.com"
    )


class Handler(BaseHTTPRequestHandler):
    """Serve the JSON API and the files in static/."""

    server_version = "SeratoLibrary/1.0"

    def log_message(self, format: str, *args: object) -> None:
        """Print one access-log line.

        Args:
            format: Log format string from BaseHTTPRequestHandler.
            *args: Values for that format string.
        """
        line = f"[{self.log_date_time_string()}] {self.address_string()} {format % args}"
        print(line)
        app_log.logger.info("%s", format % args)

    def _report_failure(self, exc: BaseException) -> None:
        """Log an unexpected error and answer with a generic message.

        Args:
            exc: Exception that escaped a request method.

        The response does not include the exception text, which can contain
        a file path. The local log keeps the traceback. Sentry receives the
        exception only after the person has opted in, and the before-send
        hook still removes paths.
        """
        telemetry.capture_exception(exc)
        app_log.logger.exception("Request failed")
        try:
            self.send_json(
                {"error": "Something went wrong. The details are in the local log."},
                status=500,
            )
        except Exception:
            app_log.logger.exception("Could not write the error response")

    def do_GET(self) -> None:
        """Answer a GET request.

        Health, version, and the portable-drive check are answered before the library is opened.
        Settings and logs are answered before the library routes. Library,
        status, track, history, duplicate, file, related-track, gig-check,
        cloud-files, tempo-drift, bpm-sanity, player-compat, djay-view, M3U, and rekordbox XML paths return data. Every other path is a file
        under static/. A Host or Origin that is not this computer is refused first.
        """
        try:
            if self._refuse_foreign_host():
                return
            self._do_GET()
        except Exception as exc:
            self._report_failure(exc)

    def _do_GET(self) -> None:
        """Answer a GET request.

        Health, version, and the portable-drive check do not open the library.
        Library, status, track, history, duplicate, file, related-track, gig-check, cloud-files, tempo-drift, bpm-sanity, player-compat, djay-view, M3U, and rekordbox
        XML paths return data. Every other path is a file under static/.
        """
        parsed = urlparse(self.path)
        query = parse_qs(parsed.query)
        if parsed.path == "/api/health":
            self.send_json({"ok": True})
            return
        if parsed.path == "/api/version":
            self.send_json(version_info.payload())
            return
        if parsed.path == "/api/update":
            self.send_json(update_check.status())
            return
        if parsed.path == "/api/help":
            self._get_help(query)
            return
        try:
            if parsed.path == "/api/drive-check":
                self._get_drive_check(query)
                return
            if parsed.path == "/api/stick-health":
                self._get_stick_health(query)
                return
            if parsed.path == "/api/stick-import":
                drive = query_text(query, "drive", "") or ""
                self.send_json(stick_import.listing(drive))
                return
            if parsed.path == "/api/stick-rekordbox":
                drive = query_text(query, "drive", "") or ""
                self.send_json(stick_rekordbox.status(drive))
                return
            if parsed.path == "/api/usb-playlist-drift":
                drive = query_text(query, "drive", "") or ""
                self.send_json(usb_playlist_drift.check(drive))
                return
            if parsed.path == "/api/stick-cleanup":
                drive = query_text(query, "drive", "") or ""
                self.send_json(stick_cleanup.listing(drive))
                return
            if parsed.path == "/api/gig-checklist":
                self.send_json(
                    gig_checklist.report(
                        query_text(query, "stick", "") or "",
                        query_text(query, "second", "") or "",
                    )
                )
                return
            if parsed.path == "/api/serato-rollback":
                space = require_space(query_text(query, "space"))
                self.send_json(serato_rollback.preview(space))
                return
            if parsed.path == "/api/lost-and-found":
                self.send_json(lost_and_found.listing())
                return
            if parsed.path == "/api/stick-layout":
                self.send_json(stick_layout.listing())
                return
            if parsed.path == "/api/crate-pins":
                self.send_json(crate_pins.report(require_space(query_text(query, "space"))))
                return
            if parsed.path == "/api/never-export":
                self.send_json(never_export.report(require_space(query_text(query, "space"))))
                return
            if parsed.path == "/api/settings":
                self.send_json(telemetry.public_settings())
                return
            if parsed.path == "/api/drive-roles":
                self.send_json(drive_roles.listing())
                return
            if parsed.path == "/api/write-queue":
                self.send_json(write_queue.listing())
                return
            if parsed.path == "/api/sample-run":
                import sample_run

                self.send_json(sample_run.status())
                return
            if parsed.path == "/api/batch":
                self.send_json(batch_run.listing())
                return
            if parsed.path == "/api/jobs":
                job_id = query_text(query, "id")
                if job_id:
                    found = jobs.get(job_id)
                    if found is None:
                        self.send_json({"error": jobs.UNKNOWN_JOB}, status=404)
                        return
                    self.send_json(found)
                    return
                self.send_json(jobs.listing())
                return
            if parsed.path == "/api/setup":
                self._get_setup(query)
                return
            if parsed.path == "/api/legacy-library":
                self._get_legacy_library()
                return
            if parsed.path == "/api/logs":
                text, truncated = app_log.read_logs()
                self.send_json({"text": text, "truncated": truncated})
                return
            if parsed.path == "/api/related":
                self._get_related(query)
                return
            if parsed.path == "/api/mix-compat":
                path = query_text(query, "path", "") or ""
                if not path:
                    raise library.LibraryError(mix_compat.INVALID)
                self.send_json(
                    mix_compat.report(
                        path,
                        space=require_space(query_text(query, "space")),
                        crate=crate_query(query_text(query, "crate", "all") or "all"),
                    )
                )
                return
            if parsed.path == "/api/library":
                self.send_json(load_library(query_text(query, "space")))
                return
            if parsed.path == "/api/status":
                self.send_json(as_dict(_library_call("status")))
                return
            if parsed.path == "/api/audio":
                self._serve_audio(parsed.query, query, head=False)
                return
            if parsed.path == "/api/key-timeline":
                raw_id = query_text(query, "id", "") or ""
                if not raw_id.isdigit():
                    raise library.LibraryError(key_timeline.INVALID)
                self.send_json(key_timeline.report(int(raw_id), query_text(query, "space")))
                return
            if parsed.path in {"/api/waveform", "/api/waveform/overview", "/api/waveform/thumb"}:
                self._serve_waveform(parsed.path, parsed.query, query)
                return
            if parsed.path == "/api/track":
                raw = query_text(query, "id", "") or ""
                try:
                    asset_id = int(raw)
                except ValueError:
                    self.send_json({"error": "Track id is required."}, status=400)
                    return
                track = load_track(asset_id, query_text(query, "space"))
                if track is None:
                    self.send_json({"error": "Track is not in this space."}, status=404)
                    return
                self.send_json(track)
                return
            if parsed.path == "/api/history":
                raw = query_text(query, "session", "") or ""
                if raw:
                    self.send_json(as_dict(_library_call("history_entries", int(raw))))
                else:
                    self.send_json(
                        {"sessions": as_dicts(_library_call("history_sessions"))}
                    )
                return
            if parsed.path == "/api/duplicates":
                space = require_space(query_text(query, "space"))
                groups = as_dicts(_library_call("duplicate_groups", space))
                self.send_json({"space": space, "groups": groups, "count": len(groups)})
                return
            if parsed.path == "/api/library-roots":
                self.send_json(music_roots.library_roots(refresh=_flag(query, "refresh")))
                return
            if parsed.path == "/api/files":
                if _flag(query, "unfinished"):
                    self.send_json({"unfinished": files.list_unfinished()})
                    return
                elsewhere = _flag(query, "elsewhere")
                refresh = _flag(query, "refresh")
                self.send_json(
                    files.list_directory(
                        query_text(query, "path", "") or "",
                        elsewhere=elsewhere,
                        refresh=refresh,
                        query=query_text(query, "q", "") or "",
                    )
                )
                return
            if parsed.path == "/api/operations":
                import safe_write

                self.send_json({"operations": safe_write.read_log()})
                return
            if parsed.path == "/api/snapshots":
                self._get_snapshots(query)
                return
            if parsed.path == "/api/laptop-sync":
                drive = query_text(query, "drive", "") or ""
                direction = "to-mac" if query_text(query, "direction", "") == "to-mac" else "to-drive"
                space = require_space(query_text(query, "space"))
                self.send_json(laptop_sync.run(drive, direction, space=space))
                return
            if parsed.path == "/api/music-mirror":
                space = require_space(query_text(query, "space"))
                dest = query_text(query, "dest", "") or ""
                if not dest.strip():
                    raise library.LibraryError(folder_sync.CHOOSE_FOLDER)
                self.send_json(music_mirror.preview(dest, space))
                return
            if parsed.path == "/api/lan-stage":
                self.send_json(lan_stage.status())
                return
            if parsed.path == "/api/stick-backup":
                source = query_text(query, "source", "") or ""
                dest = query_text(query, "dest", "") or ""
                if not source.strip():
                    raise library.LibraryError(stick_backup.SOURCE_MISSING)
                if not dest.strip():
                    self.send_json(stick_backup.status(source))
                    return
                self.send_json(stick_backup.preview(source, dest))
                return
            if parsed.path == "/api/stick-clone":
                source = query_text(query, "source", "") or ""
                dest = query_text(query, "dest", "") or ""
                mode = query_text(query, "mode", "clone") or "clone"
                if not source.strip():
                    raise library.LibraryError(stick_clone.SOURCE_MISSING)
                if not dest.strip():
                    self.send_json(stick_clone.listing(source))
                    return
                self.send_json(stick_clone.preview(source, dest, mode=mode))
                return
            if parsed.path == "/api/stick-masters":
                stick = query_text(query, "stick", "") or ""
                fmt = query_text(query, "format", "wav") or "wav"
                space = require_space(query_text(query, "space"))
                crate_id = crate_query(query_text(query, "crate", "all") or "all")
                masters = stick_masters.library_masters(space, crate_id)
                self.send_json(stick_masters.preview(Path(stick), masters, fmt))
                return
            if parsed.path == "/api/history-rescue":
                source = query_text(query, "source", "") or ""
                if source.strip():
                    self.send_json(history_rescue.compare(source.strip()))
                else:
                    self.send_json(history_rescue.catalog())
                return
            if parsed.path == "/api/crate-salvage":
                path = query_text(query, "path", "") or ""
                self.send_json(crate_salvage.analyze_path(path))
                return
            if parsed.path == "/api/export.m3u":
                space = require_space(query_text(query, "space"))
                raw_crate = query_text(query, "crate", "all") or "all"
                crate_id = crate_query(raw_crate)
                flush = session_flush.read_now()
                apply_list = never_export.enabled_from(
                    query_text(query, "never_export", "1") or "1", default=True
                )
                body = library.export_m3u(space, crate_id, never_export=apply_list).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "audio/x-mpegurl; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header(
                    "Content-Disposition", "attachment; filename=crate.m3u"
                )
                self.send_header("Cache-Control", "no-store")
                if flush.get("crates_pending_flush"):
                    self.send_header(session_flush.PENDING_HEADER, "1")
                self.end_headers()
                self.wfile.write(body)
                return
            if parsed.path == "/api/relink":
                space = require_space(query_text(query, "space"))
                roots = [
                    Path(str(item["path"]))
                    for item in music_roots.music_roots()
                    if not item.get("missing") and isinstance(item.get("path"), str)
                ]
                extra = query_text(query, "root", "") or ""
                if extra.strip():
                    found = relink.search_root(extra)
                    if found not in roots:
                        roots.append(found)
                self.send_json(relink.plan(Path(library.MASTER), space, roots))
                return
            if parsed.path == "/api/crate-compare":
                space = require_space(query_text(query, "space"))
                crate_a = crate_query(query_text(query, "a", "") or "")
                crate_b = crate_query(query_text(query, "b", "") or "")
                if crate_a is None or crate_b is None:
                    raise library.LibraryError("That request is not valid.", 400)
                self.send_json(
                    crate_compare.compare(Path(library.MASTER), space, crate_a, crate_b, subcrates=_flag(query, "subcrates"))
                )
                return
            if parsed.path in {"/api/history-stats", "/api/history-stats.csv"}:
                space = require_space(query_text(query, "space"))
                number = history_stats.number
                report = history_stats.stats(
                    Path(library.MASTER),
                    space,
                    start=number(query_text(query, "from"), None, 0, history_stats.TIME_MAX),
                    end=number(query_text(query, "to"), None, 0, history_stats.TIME_MAX),
                    top=number(query_text(query, "top"), history_stats.TOP, 1, history_stats.TOP_MAX) or history_stats.TOP,
                    idle_days=number(query_text(query, "idle_days"), history_stats.IDLE_DAYS, 1, history_stats.IDLE_DAYS_MAX)
                    or history_stats.IDLE_DAYS,
                )
                if parsed.path == "/api/history-stats.csv":
                    body = history_stats.csv_text(report).encode("utf-8-sig")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/csv; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header(
                        "Content-Disposition", "attachment; filename=play-stats.csv"
                    )
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_json(report)
                return
            if parsed.path == "/api/wrapped":
                self.send_json(dj_wrapped.report(
                    Path(library.MASTER),
                    dj_wrapped.parse_year(query_text(query, "year")),
                ))
                return
            if parsed.path == "/api/bitrate-check":
                space = require_space(query_text(query, "space"))
                crate_id = crate_query(query_text(query, "crate", "all") or "all")
                bitrate_check.require_crate(crate_id)
                self.send_json(bitrate_check.scan(Path(library.MASTER), space, crate_id))
                return
            if parsed.path == "/api/tempo-drift":
                space = require_space(query_text(query, "space"))
                crate_id = crate_query(query_text(query, "crate", "all") or "all")
                tempo_drift.require_crate(crate_id)
                self.send_json(tempo_drift.scan(Path(library.MASTER), space, crate_id))
                return
            if parsed.path == "/api/bpm-sanity":
                space = require_space(query_text(query, "space"))
                crate_id = crate_query(query_text(query, "crate", "all") or "all")
                bpm_sanity.require_crate(crate_id)
                self.send_json(bpm_sanity.scan(Path(library.MASTER), space, crate_id))
                return
            if parsed.path == "/api/flac-seek":
                drive = query_text(query, "drive", "") or None
                if drive:
                    self.send_json(flac_seek.scan(Path(library.MASTER), library.LIBRARY_SPACE, None, drive))
                    return
                space = require_space(query_text(query, "space"))
                crate_id = crate_query(query_text(query, "crate", "all") or "all")
                self.send_json(flac_seek.scan(Path(library.MASTER), space, crate_id))
                return
            if parsed.path == "/api/player-compat":
                space = require_space(query_text(query, "space"))
                crate_id = crate_query(query_text(query, "crate", "all") or "all")
                player = query_text(query, "player", "club") or "club"
                scope = query_text(query, "scope", "") or None
                self.send_json(player_compat.scan(
                    Path(library.MASTER), space, crate_id, player, scope,
                ))
                return
            if parsed.path == "/api/djay-view":
                crate_id = crate_query(query_text(query, "crate", "all") or "all")
                self.send_json(djay_view.report(Path(library.MASTER), crate_id))
                return
            if parsed.path == "/api/file-scan":
                space = require_space(query_text(query, "space"))
                crate_id = crate_query(query_text(query, "crate", "all") or "all")
                depth = query_text(query, "depth", file_scan.QUICK) or file_scan.QUICK
                file_scan.require_crate_for_full(depth, crate_id)
                self.send_json(file_scan.scan(Path(library.MASTER), space, crate_id, depth))
                return
            if parsed.path == "/api/library-health":
                space = require_space(query_text(query, "space"))
                crate_id = crate_query(query_text(query, "crate", "all") or "all")
                self.send_json(library_health.report(Path(library.MASTER), space, crate_id))
                return
            if parsed.path == "/api/review-crates":
                space = require_space(query_text(query, "space"))
                self.send_json(review_crates.scan(Path(library.MASTER), space))
                return
            if parsed.path == "/api/cull":
                space = require_space(query_text(query, "space"))
                self.send_json(cull.list_crate(Path(library.MASTER), space, query_text(query, "crate")))
                return
            if parsed.path == "/api/crate-relink":
                space = require_space(query_text(query, "space"))
                self.send_json(
                    crate_relink.list_plan(
                        Path(library.MASTER),
                        space,
                        query_text(query, "crate"),
                    )
                )
                return
            if parsed.path == "/api/album-art":
                space = require_space(query_text(query, "space"))
                crate_id = crate_query(query_text(query, "crate", "all") or "all")
                self.send_json(album_art.missing(Path(library.MASTER), space, crate_id))
                return
            if parsed.path == "/api/tag-clusters":
                space = require_space(query_text(query, "space"))
                field = query_text(query, "field", "genre") or "genre"
                self.send_json(tag_cleanup.clusters(Path(library.MASTER), space, field))
                return
            if parsed.path == "/api/genre-families":
                space = require_space(query_text(query, "space"))
                self.send_json(genre_families.report(Path(library.MASTER), space))
                return
            if parsed.path == "/api/lost-tags":
                space = require_space(query_text(query, "space"))
                self.send_json(lost_tags.plan(Path(library.MASTER), space))
                return
            if parsed.path in {"/api/sheet-tags.csv", "/api/sheet-tags.xlsx"}:
                space = require_space(query_text(query, "space"))
                crate_id = crate_query(query_text(query, "crate", "all") or "all")
                if parsed.path == "/api/sheet-tags.csv":
                    body = sheet_tags.csv_bytes(space, crate_id)
                    self.send_response(200)
                    self.send_header("Content-Type", "text/csv; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header(
                        "Content-Disposition", "attachment; filename=tag-export.csv"
                    )
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(body)
                    return
                body = sheet_tags.xlsx_bytes(space, crate_id)
                self.send_response(200)
                self.send_header(
                    "Content-Type",
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
                self.send_header("Content-Length", str(len(body)))
                self.send_header(
                    "Content-Disposition", "attachment; filename=tag-export.xlsx"
                )
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
                return
            if parsed.path == "/api/broken-smart":
                space = require_space(query_text(query, "space"))
                self.send_json(broken_smart.scan(Path(library.MASTER), space))
                return
            if parsed.path == "/api/live-update":
                space = require_space(query_text(query, "space"))
                self.send_json(live_update.scan(Path(library.MASTER), space))
                return
            if parsed.path == "/api/engine-crates":
                space = require_space(query_text(query, "space"))
                self.send_json(engine_crates.scan(Path(library.MASTER), space))
                return
            if parsed.path == "/api/energy":
                space = require_space(query_text(query, "space"))
                crate_id = crate_query(query_text(query, "crate", "all") or "all")
                energy_level.require_crate(crate_id)
                self.send_json(energy_level.plan(Path(library.MASTER), space, crate_id))
                return
            if parsed.path == "/api/audio-changed":
                space = require_space(query_text(query, "space"))
                self.send_json(audio_changed.scan(Path(library.MASTER), space))
                return
            if parsed.path == "/api/gain-changed":
                space = require_space(query_text(query, "space"))
                self.send_json(stored_gain.scan(Path(library.MASTER), space))
                return
            if parsed.path == "/api/key-changes":
                space = require_space(query_text(query, "space"))
                self.send_json(key_changes.scan(
                    Path(library.MASTER),
                    space,
                    disagree_only=_flag(query, "disagree_only"),
                ))
                return
            if parsed.path == "/api/carried-tags":
                space = require_space(query_text(query, "space"))
                collection = query_text(query, "collection")
                self.send_json(carried_tags.scan(space, collection or None))
                return
            if parsed.path == "/api/library-guard":
                self.send_json(library_guard.report())
                return
            if parsed.path == "/api/library-readable":
                space = require_space(query_text(query, "space"))
                self.send_json(library_readable.check(space=space))
                return
            if parsed.path == "/api/streaming-swap":
                space = require_space(query_text(query, "space"))
                roots = streaming_swap._parse_roots(query.get("root"))
                self.send_json(streaming_swap.plan(Path(library.MASTER), space, roots))
                return
            if parsed.path == "/api/gig-check":
                space = require_space(query_text(query, "space"))
                raw_crate = query_text(query, "crate", "all") or "all"
                raw_target = query_text(query, "target", gig_check.UNKNOWN_TARGET) or gig_check.UNKNOWN_TARGET
                flush = session_flush.read_now()
                report = gig_check.run_gig_check(
                    space=space,
                    crate_id=crate_query(raw_crate),
                    target=raw_target,
                    measure_loudness=query_text(query, "loudness") == "measure",
                )
                body = gig_check.report_to_dict(report)
                body["session_flush"] = flush
                self.send_json(body)
                return
            if parsed.path == "/api/cloud-files":
                space = require_space(query_text(query, "space"))
                raw_crate = query_text(query, "crate", "all") or "all"
                self.send_json(gig_check.cloud_report(space=space, crate_id=crate_query(raw_crate)))
                return
            if parsed.path == "/api/reanalyze":
                space = require_space(query_text(query, "space"))
                crate_id = crate_query(query_text(query, "crate", "all") or "all")
                reanalyze.require_crate(crate_id)
                clear_frames = (query_text(query, "clear_frames", "1") or "1") != "0"
                include_locked = (query_text(query, "include_locked", "0") or "0") == "1"
                self.send_json(
                    reanalyze.preview(
                        space,
                        crate_id,
                        clear_frames=clear_frames,
                        include_locked=include_locked,
                    )
                )
                return
            if parsed.path == "/api/played-tonight":
                space = require_space(query_text(query, "space"))
                self.send_json(played_tonight.report(space))
                return
            if parsed.path == "/api/venue-repeat":
                space = require_space(query_text(query, "space"))
                self.send_json(
                    venue_repeat.get_report(
                        space,
                        crate=query_text(query, "crate"),
                        venue=query_text(query, "venue"),
                        days=query_text(query, "days"),
                    )
                )
                return
            if parsed.path == "/api/usb-presets":
                space = query_text(query, "space", "") or ""
                if space:
                    space = require_space(space)
                self.send_json(usb_presets.listing(space))
                return
            if parsed.path == "/api/tonight":
                space = require_space(query_text(query, "space"))
                number = history_stats.number
                self.send_json(
                    tonight_crates.preview(
                        Path(library.MASTER),
                        space,
                        newest=number(
                            query_text(query, "newest"),
                            tonight_crates.NEWEST_LIMIT,
                            1,
                            tonight_crates.LIMIT_MAX,
                        )
                        or tonight_crates.NEWEST_LIMIT,
                        played=number(
                            query_text(query, "played"),
                            tonight_crates.PLAYED_LIMIT,
                            1,
                            tonight_crates.LIMIT_MAX,
                        )
                        or tonight_crates.PLAYED_LIMIT,
                    )
                )
                return
            if parsed.path == "/api/local-mirror":
                space = require_space(query_text(query, "space"))
                crate_id = crate_query(query_text(query, "crate", "") or "")
                if crate_id is None:
                    raise library.LibraryError("That request is not valid.")
                self.send_json(local_mirrors.preview(Path(library.MASTER), space, crate_id))
                return
            if parsed.path == "/api/stale-stick":
                space = require_space(query_text(query, "space"))
                drive = query_text(query, "drive", "") or ""
                self.send_json(stale_stick.check(drive, space))
                return
            if parsed.path == "/api/export.rekordbox.xml":
                space = require_space(query_text(query, "space"))
                raw_crate = query_text(query, "crate", "all") or "all"
                crate_id = crate_query(raw_crate)
                memory = export_option(query_text(query, "memory", "1") or "1", default=True, name="memory")
                hot_loops = export_option(
                    query_text(query, "hot_loops", "0") or "0", default=False, name="hot_loops"
                )
                omit_third_party = export_option(
                    query_text(query, "omit_third_party", "0") or "0",
                    default=False,
                    name="omit_third_party",
                )
                key_notation = query_text(query, "key", "asis") or "asis"
                changes_only = export_option(
                    query_text(query, "changes", "0") or "0", default=False, name="changes"
                )
                apply_never_export = export_option(
                    query_text(query, "never_export", "1") or "1",
                    default=True,
                    name="never_export",
                )
                # Default parse_qs drops frozen=. Keep the blank so an empty value is 400.
                frozen = rekordbox.parse_frozen(
                    query_text(parse_qs(parsed.query, keep_blank_values=True), "frozen")
                )
                smart_crates: list[dict[str, object]] = []
                flush = session_flush.read_now()
                loss: list[str] = []
                identity: dict[str, object] = {}
                xml_text, report = rekordbox.export_rekordbox(
                    space,
                    crate_id,
                    memory_cues=memory,
                    hot_loops=hot_loops,
                    omit_third_party_cues=omit_third_party,
                    key_notation=key_notation,
                    frozen=frozen,
                    summary=smart_crates,
                    codes_out=loss,
                    previous=query_text(query, "previous", "") or None,
                    changes_only=changes_only,
                    never_export=apply_never_export,
                    identity_out=identity,
                )
                filename = "rekordbox-changes.xml" if changes_only else "rekordbox.xml"
                if (query_text(query, "report", "") or "") == "1":
                    self.send_json(
                        {
                            "report": report,
                            "record_token": _hold_rekordbox_changes(xml_text, changes_only),
                            "xml": xml_text,
                            "filename": filename,
                            "smart_crates": smart_crates,
                            "session_flush": flush,
                            "loss_codes": loss,
                            "playlists_updated": identity.get("updated_count", 0),
                            "playlists_added": identity.get("added_count", 0),
                            "playlists_suffixed": identity.get("suffixed", []),
                            "carry_over": rekordbox.carry_over_table(
                                memory_cues=memory,
                                hot_loops=hot_loops,
                            ),
                            "onelibrary": rekordbox.onelibrary_warning(),
                        }
                    )
                    return
                # The confirmed download is what the next re-export compares
                # against (#529). The report preview above records nothing.
                rekordbox_resync.remember(xml_text, changes_only=changes_only)
                body = xml_text.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/xml; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header(
                    "Content-Disposition", f"attachment; filename={filename}"
                )
                self.send_header("Cache-Control", "no-store")
                if flush.get("crates_pending_flush"):
                    self.send_header(session_flush.PENDING_HEADER, "1")
                self.end_headers()
                self.wfile.write(body)
                return
        except snapshots.SnapshotError as exc:
            self.send_json({"error": exc.message}, status=exc.status)
            return
        except library.LibraryError as exc:
            self.send_json({"error": exc.message}, status=exc.status)
            return
        except FileNotFoundError as exc:
            if "Serato library not found" not in str(exc):
                raise
            self.send_json(
                {"error": "No Serato library was found on this computer."},
                status=404,
            )
            return
        except (TypeError, ValueError, OverflowError):
            self.send_json({"error": "That request is not valid."}, status=400)
            return
        self.send_file(parsed.path)

    def do_HEAD(self) -> None:
        """Answer a HEAD request for one library audio file.

        ``/api/audio`` sends the same headers as GET, including
        ``Accept-Ranges`` and ``Content-Length``, and does not send a body.
        Any other path is not served. A Host or Origin that is not this
        computer is refused first.
        """
        try:
            if self._refuse_foreign_host():
                return
            parsed = urlparse(self.path)
            if parsed.path != "/api/audio":
                self.send_error(501, "Unsupported method")
                return
            self._serve_audio(parsed.query, parse_qs(parsed.query), head=True)
        except Exception as exc:
            self._report_failure(exc)

    def do_POST(self) -> None:
        """Answer a JSON POST that edits the library, reveals a file, or saves settings.

        A body larger than BODY_LIMIT returns 413. Serato holding the database returns 409.
        Settings and the logs folder do not take the library write lock.
        A Host or Origin that is not this computer is refused first.
        """
        try:
            if self._refuse_foreign_host():
                return
            self._do_POST()
        except Exception as exc:
            self._report_failure(exc)

    def _do_POST(self) -> None:
        """Answer a JSON POST.

        Settings and opening the logs folder return before the library lock.
        Track, crate, import, reveal, duplicate merge, and file changes
        take that lock. A merge preview does not drop the library cache.
        A file preview does.
        """
        parsed = urlparse(self.path)
        length = int(self.headers.get("Content-Length") or 0)
        if length > BODY_LIMIT:
            self.send_json({"error": "That upload is too large."}, status=413)
            return
        if parsed.path == "/api/shutdown":
            if length:
                self.rfile.read(length)
            self._post_shutdown()
            return
        if parsed.path == "/api/focus":
            if length:
                self.rfile.read(length)
            self._post_focus()
            return
        try:
            parsed_body: object = json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError:
            self.send_json({"error": "The request body is not JSON."}, status=400)
            return
        try:
            payload = as_dict(parsed_body)
        except TypeError:
            self.send_json({"error": "The request body is not an object."}, status=400)
            return
        if parsed.path == "/api/settings":
            self._post_settings(payload)
            return
        if parsed.path == "/api/drive-roles":
            try:
                self.send_json(drive_roles.action(payload))
            except library.LibraryError as exc:
                self.send_json(exc.to_json(), status=exc.status)
            return
        if parsed.path == "/api/mix-compat":
            try:
                self.send_json(mix_compat.action(payload))
            except library.LibraryError as exc:
                self.send_json(exc.to_json(), status=exc.status)
            return
        if parsed.path == "/api/key-timeline":
            try:
                self.send_json(key_timeline.action(payload))
            except library.LibraryError as exc:
                self.send_json(exc.to_json(), status=exc.status)
            return
        if parsed.path == "/api/acoustid":
            try:
                self.send_json(acoustid.action(payload))
            except library.LibraryError as exc:
                self.send_json(exc.to_json(), status=exc.status)
            return
        if parsed.path == "/api/track-shapes":
            try:
                self.send_json(track_shapes.action(payload))
            except library.LibraryError as exc:
                self.send_json(exc.to_json(), status=exc.status)
            return
        if parsed.path == "/api/crate-pins":
            try:
                space = require_space(optional_text(payload.get("space")))
                self.send_json(crate_pins.update(payload, space))
            except library.LibraryError as exc:
                self.send_json(exc.to_json(), status=exc.status)
            return
        if parsed.path == "/api/never-export":
            try:
                space = require_space(optional_text(payload.get("space")))
                self.send_json(never_export.update(payload, space))
            except library.LibraryError as exc:
                self.send_json(exc.to_json(), status=exc.status)
            return
        if parsed.path == "/api/gig-checklist":
            try:
                self.send_json(gig_checklist.update(payload))
            except library.LibraryError as exc:
                self.send_json(exc.to_json(), status=exc.status)
            return
        if parsed.path == "/api/serato-rollback":
            try:
                if payload.get("action") == "snapshot" and payload.get("confirm") is True:
                    with _lock:
                        with snapshots.own_writes(), snapshots.allow_force(payload.get("force") is True):
                            self.send_json(serato_rollback.action(payload))
                else:
                    self.send_json(serato_rollback.action(payload))
            except snapshots.SnapshotError as exc:
                self.send_json({"error": exc.message}, status=exc.status)
            except library.LibraryError as exc:
                self.send_json(exc.to_json(), status=exc.status)
            return
        if parsed.path == "/api/lost-and-found":
            try:
                self.send_json(lost_and_found.action(payload))
            except library.LibraryError as exc:
                self.send_json(exc.to_json(), status=exc.status)
            return
        if parsed.path == "/api/stick-cleanup":
            try:
                self.send_json(stick_cleanup.action(payload))
            except library.LibraryError as exc:
                self.send_json(exc.to_json(), status=exc.status)
            return
        if parsed.path == "/api/library-health":
            try:
                self.send_json(quality_line.action(payload))
            except library.LibraryError as exc:
                self.send_json({"error": exc.message}, status=exc.status)
            except OSError:
                self.send_json({"error": "That quality dismiss could not be saved."}, status=500)
            return
        if parsed.path == "/api/setup":
            self._post_setup(payload)
            return
        if parsed.path == "/api/logs/open":
            self._post_open_logs()
            return
        if parsed.path == "/api/folder-access":
            self._post_folder_access(payload)
            return
        if parsed.path == "/api/update":
            self._post_update(payload)
            return
        if parsed.path == "/api/help":
            try:
                self._post_help(payload)
            except library.LibraryError as exc:
                self.send_json({"error": exc.message}, status=exc.status)
            return
        if parsed.path == "/api/library-guard":
            try:
                if (
                    isinstance(payload, dict)
                    and payload.get("action") in {"restore", "recreate-parents"}
                    and payload.get("confirm") is True
                ):
                    with _lock:
                        with snapshots.own_writes(), snapshots.allow_force(payload.get("force") is True):
                            self.send_json(library_guard.action(payload))
                else:
                    self.send_json(library_guard.action(payload))
            except library.LibraryError as exc:
                self.send_json(exc.to_json(), status=exc.status)
            return
        if parsed.path == "/api/library-readable":
            try:
                if (
                    isinstance(payload, dict)
                    and payload.get("action") == "restore"
                    and payload.get("confirm") is True
                ):
                    with _lock:
                        with snapshots.own_writes(), snapshots.allow_force(payload.get("force") is True):
                            self.send_json(library_readable.action(payload))
                else:
                    self.send_json(library_readable.action(payload if isinstance(payload, dict) else {}))
            except library.LibraryError as exc:
                self.send_json(exc.to_json(), status=exc.status)
            return
        if parsed.path == "/api/cloud-files":
            try:
                self.send_json(cloud_files.action(payload))
            except library.LibraryError as exc:
                self.send_json(exc.to_json(), status=exc.status)
            return
        if parsed.path not in LEGACY_ALLOWED_POSTS and setup_flow.legacy_folder() is not None:
            self.send_json({"error": legacy_library.WRITE_BLOCKED, "read_only": True}, status=409)
            return
        try:
            if parsed.path == "/api/related":
                self._post_related(payload)
                return
            if parsed.path == "/api/rekordbox-record":
                self.send_json(_record_rekordbox(payload))
                return
            if parsed.path == "/api/reveal":
                self.send_json(
                    as_dict(_library_call("reveal", required_int(payload["id"])))
                )
                return
            if parsed.path == "/api/jobs":
                self._post_jobs(payload)
                return
            if parsed.path == "/api/snapshots":
                with _lock:
                    with snapshots.own_writes(), snapshots.allow_force(payload.get("force") is True):
                        self._post_snapshots(payload)
                return
            if parsed.path == "/api/write-queue":
                with _lock:
                    with snapshots.own_writes(), snapshots.allow_force(payload.get("force") is True):
                        self.send_json(write_queue.action(payload))
                return
            if parsed.path == "/api/sample-run":
                import sample_run

                if payload.get("action") == "restore":
                    with _lock:
                        with snapshots.own_writes(), snapshots.allow_force(payload.get("force") is True):
                            self.send_json(sample_run.restore(payload))
                    return
                self.send_json(sample_run.update(payload))
                return
            if parsed.path == "/api/batch":
                act = payload.get("action")
                with _lock:
                    if act in ("apply", "undo"):
                        with snapshots.own_writes(), snapshots.allow_force(payload.get("force") is True):
                            self.send_json(batch_run.action(payload))
                    else:
                        self.send_json(batch_run.action(payload))
                return
            with _lock:
                with snapshots.own_writes(), snapshots.allow_force(payload.get("force") is True):
                    merging = parsed.path == "/api/duplicates/merge"
                    replacing = parsed.path == "/api/replace-in-crates"
                    preset = parsed.path == "/api/smart-preset"
                    tree = parsed.path == "/api/crate-tree"
                    foldering = parsed.path == "/api/folder-sync"
                    clustering = parsed.path == "/api/tag-clusters"
                    families = parsed.path == "/api/genre-families"
                    losting = parsed.path == "/api/lost-tags"
                    sheeting = parsed.path == "/api/sheet-tags"
                    breaking = parsed.path == "/api/broken-smart"
                    living = parsed.path == "/api/live-update"
                    engineing = parsed.path == "/api/engine-crates"
                    energizing = parsed.path == "/api/energy"
                    swapping = parsed.path == "/api/audio-changed"
                    gaining = parsed.path == "/api/gain-changed"
                    keying = parsed.path == "/api/key-changes"
                    carrying = parsed.path == "/api/carried-tags"
                    streaming = parsed.path == "/api/streaming-swap"
                    covering = parsed.path == "/api/album-art"
                    bitrate_crate = parsed.path == "/api/bitrate-check"
                    bpm_check = parsed.path == "/api/bpm-sanity"
                    flac_seeking = parsed.path == "/api/flac-seek"
                    cueing = parsed.path == "/api/suspicious-cues"
                    cue_editing = parsed.path == "/api/cue-edit"
                    auto_cueing = parsed.path == "/api/auto-cues"
                    forming = parsed.path == "/api/path-forms"
                    porting = parsed.path == "/api/portable-smart"
                    sticking = parsed.path == "/api/stick-cues"
                    importing = parsed.path == "/api/stick-import"
                    history = parsed.path == "/api/history-stats"
                    tonight = parsed.path == "/api/tonight"
                    usb_preset = parsed.path == "/api/usb-presets"
                    rebuilding = parsed.path == "/api/stick-layout"
                    reviewing = parsed.path == "/api/review-crates"
                    culling = parsed.path == "/api/cull"
                    relinking = parsed.path == "/api/crate-relink"
                    local_mirror = parsed.path == "/api/local-mirror"
                    reanalyzing = parsed.path == "/api/reanalyze"
                    comparing = parsed.path == "/api/crate-compare"
                    mirroring = parsed.path == "/api/music-mirror"
                    staging = parsed.path == "/api/lan-stage"
                    sticking_backup = parsed.path == "/api/stick-backup"
                    cloning = parsed.path == "/api/stick-clone"
                    rekording = parsed.path == "/api/stick-rekordbox"
                    mastering = parsed.path == "/api/stick-masters"
                    syncing = parsed.path == "/api/laptop-sync"
                    rescuing = parsed.path == "/api/history-rescue"
                    salvaging = parsed.path == "/api/crate-salvage"
                    versioning = parsed.path == "/api/version-family"
                    played_mark = parsed.path == "/api/played-tonight"
                    venue_guard = parsed.path == "/api/venue-repeat"
                    preview = (
                        (merging and payload.get("preview") is True)
                        or (replacing and payload.get("preview") is True)
                        or (preset and payload.get("action") in ("preview", "list"))
                        or (tree and payload.get("action") == "preview")
                        or (foldering and payload.get("action") == "preview")
                        or (history and payload.get("action") == "preview")
                        or (
                            tonight
                            and (
                                payload.get("action") == "preview"
                                or (
                                    payload.get("action") in ("create", "undo")
                                    and payload.get("confirm") is not True
                                )
                            )
                        )
                        or (
                            usb_preset
                            and (
                                payload.get("action") in ("preview", "save", "delete")
                                or (
                                    payload.get("action") in ("apply", "undo")
                                    and payload.get("confirm") is not True
                                )
                            )
                        )
                        or (
                            rebuilding
                            and (
                                payload.get("action") == "preview"
                                or (
                                    payload.get("action") in ("apply", "undo")
                                    and payload.get("confirm") is not True
                                )
                            )
                        )
                        or (
                            reviewing
                            and (
                                payload.get("action") in ("preview", "reveal")
                                or (
                                    payload.get("action") in ("apply", "undo")
                                    and payload.get("confirm") is not True
                                )
                            )
                        )
                        or (
                            culling
                            and (
                                payload.get("action") == "preview"
                                or (
                                    payload.get("action") in ("apply", "undo")
                                    and payload.get("confirm") is not True
                                )
                            )
                        )
                        or (
                            relinking
                            and (
                                payload.get("action") == "preview"
                                or (
                                    payload.get("action") in ("apply", "undo")
                                    and payload.get("confirm") is not True
                                )
                            )
                        )
                        or (
                            local_mirror
                            and (
                                payload.get("action") == "preview"
                                or (
                                    payload.get("action") == "create"
                                    and payload.get("confirm") is not True
                                )
                            )
                        )
                        or (
                            reanalyzing
                            and (
                                payload.get("action") == "preview"
                                or (
                                    payload.get("action") == "apply"
                                    and payload.get("confirm") is not True
                                )
                            )
                        )
                        or (
                            clustering
                            and payload.get("action")
                            in ("preview", "clean-preview", "refresh-preview", "edit-preview")
                        )
                        or (
                            families
                            and payload.get("action") in ("save", "reparent", "write-preview")
                        )
                        or (
                            families
                            and payload.get("action") == "write-apply"
                            and payload.get("confirm") is not True
                        )
                        or (losting and payload.get("action") == "preview")
                        or (sheeting and payload.get("action") == "preview")
                        or (
                            breaking
                            and (
                                payload.get("action") == "preview"
                                or payload.get("confirm") is not True
                            )
                        )
                        or (
                            living
                            and (
                                payload.get("action") == "preview"
                                or payload.get("confirm") is not True
                            )
                        )
                        or (
                            engineing
                            and (
                                payload.get("action") == "preview"
                                or payload.get("confirm") is not True
                            )
                        )
                        or (energizing and payload.get("action") == "preview")
                        or (
                            swapping
                            and (
                                payload.get("action") in ("preview", "reanalyze")
                                or (
                                    payload.get("action") == "create"
                                    and payload.get("confirm") is not True
                                )
                            )
                        )
                        or (
                            gaining
                            and (
                                payload.get("action") == "preview"
                                or (
                                    payload.get("action") in ("create", "reset", "undo")
                                    and payload.get("confirm") is not True
                                )
                            )
                        )
                        or (
                            keying
                            and (
                                payload.get("action") == "preview"
                                or (
                                    payload.get("action") in ("restore", "undo")
                                    and payload.get("confirm") is not True
                                )
                            )
                        )
                        or (
                            carrying
                            and (
                                payload.get("action") == "preview"
                                or (
                                    payload.get("action") in ("apply", "restore", "undo")
                                    and payload.get("confirm") is not True
                                )
                            )
                        )
                        or (streaming and payload.get("action") == "preview")
                        or (
                            streaming
                            and payload.get("action") == "apply"
                            and payload.get("confirm") is not True
                        )
                        or (comparing and payload.get("action") == "preview")
                        or (covering and payload.get("action") == "preview")
                        or (covering and payload.get("action") == "embed" and payload.get("confirm") is not True)
                        or (bitrate_crate and payload.get("action") == "preview")
                        or (bpm_check and payload.get("confirm") is not True)
                        or (
                            flac_seeking
                            and (
                                payload.get("action") == "preview"
                                or payload.get("confirm") is not True
                            )
                        )
                        or (cueing and payload.get("action") == "preview")
                        or (cueing and payload.get("action") == "apply" and payload.get("confirm") is not True)
                        or (cue_editing and payload.get("action") == "preview")
                        or (auto_cueing and payload.get("action") == "preview")
                        or (
                            auto_cueing
                            and payload.get("action") in ("apply", "undo")
                            and payload.get("confirm") is not True
                        )
                        or (
                            cue_editing
                            and payload.get("action") in ("apply", "undo")
                            and payload.get("confirm") is not True
                        )
                        or (forming and payload.get("action") == "preview")
                        or (forming and payload.get("action") == "apply" and payload.get("confirm") is not True)
                        or (porting and payload.get("action") == "preview")
                        or (sticking and payload.get("action") == "preview")
                        or (sticking and payload.get("action") == "apply" and payload.get("confirm") is not True)
                        or (
                            versioning
                            and (
                                payload.get("action") == "preview"
                                or payload.get("confirm") is not True
                            )
                        )
                        or (
                            played_mark
                            and (
                                payload.get("action") not in ("create", "undo")
                                or payload.get("confirm") is not True
                            )
                        )
                        or (
                            venue_guard
                            and (
                                payload.get("action") not in ("create", "undo")
                                or payload.get("confirm") is not True
                            )
                        )
                        or (
                            mirroring
                            and (
                                payload.get("action") in ("preview", "copy")
                                or payload.get("confirm") is not True
                            )
                        )
                        or (
                            staging
                            and (
                                payload.get("action") not in ("accept", "undo")
                                or payload.get("confirm") is not True
                            )
                        )
                        or (
                            sticking_backup
                            and (
                                payload.get("action") in ("preview", "copy")
                                or payload.get("confirm") is not True
                            )
                        )
                        or (
                            cloning
                            and (
                                payload.get("action") in ("preview", "clone", "copy", "undo")
                                or payload.get("confirm") is not True
                            )
                        )
                        or mastering
                        or rekording
                        or (
                            syncing
                            and (
                                payload.get("action") in ("preview", "to-drive")
                                or payload.get("confirm") is not True
                            )
                        )
                        or (
                            rescuing
                            and (
                                payload.get("action") in ("scan", "preview")
                                or payload.get("confirm") is not True
                            )
                        )
                        or (
                            salvaging
                            and (
                                payload.get("action") == "preview"
                                or payload.get("confirm") is not True
                            )
                        )
                        or (
                            importing
                            and (
                                payload.get("action") == "preview"
                                or (
                                    payload.get("action") in ("apply", "undo")
                                    and payload.get("confirm") is not True
                                )
                            )
                        )
                    )
                    if write_queue.should_queue(parsed.path, payload, is_preview=preview):
                        self.send_json(write_queue.enqueue(parsed.path, payload))
                        return
                    if not preview:
                        invalidate()
                    if parsed.path == "/api/track":
                        result = as_dict(
                            _library_call(
                                "save_track",
                                required_int(payload["id"]),
                                payload.get("fields") or {},
                                require_space(optional_text(payload.get("space"))),
                                payload.get("overwrite"),
                            )
                        )
                    elif parsed.path == "/api/crate":
                        result = as_dict(_library_call("crate_action", payload))
                        if payload.get("action") == "create":
                            telemetry.capture(telemetry.EVENT_CRATE_CREATED)
                        elif payload.get("action") == "delete":
                            # A new crate can be given the deleted id. Forget its preset now.
                            smart_presets.prune()
                    elif parsed.path == "/api/import.m3u":
                        result = as_dict(
                            _library_call(
                                "import_m3u",
                                require_space(optional_text(payload.get("space"))),
                                optional_int(payload.get("parent")),
                                text_or_empty(payload.get("name")),
                                text_or_empty(payload.get("text")),
                            )
                        )
                        telemetry.capture(telemetry.EVENT_CRATE_CREATED)
                    elif preset:
                        request = dict(payload)
                        request["space"] = require_space(optional_text(payload.get("space")))
                        result = smart_presets.action(request)
                        if request.get("action") == "create":
                            telemetry.capture(telemetry.EVENT_CRATE_CREATED)
                    elif tree:
                        request = dict(payload)
                        request["space"] = require_space(optional_text(payload.get("space")))
                        result = crate_trees.action(request)
                        if request.get("action") == "create":
                            telemetry.capture(telemetry.EVENT_CRATE_CREATED)
                    elif foldering:
                        request = dict(payload)
                        request["space"] = require_space(optional_text(payload.get("space")))
                        result = folder_sync.action(request)
                    elif history:
                        request = dict(payload)
                        request["space"] = require_space(optional_text(payload.get("space")))
                        result = history_stats.action(request)
                        if request.get("action") == "create" and result.get("written"):
                            telemetry.capture(telemetry.EVENT_CRATE_CREATED)
                    elif reanalyzing:
                        request = dict(payload)
                        request["space"] = require_space(optional_text(payload.get("space")))
                        result = reanalyze.action(request)
                    elif usb_preset:
                        result = usb_presets.action(dict(payload))
                    elif rebuilding:
                        result = stick_layout.action(dict(payload))
                    elif tonight:
                        request = dict(payload)
                        request["space"] = require_space(optional_text(payload.get("space")))
                        result = tonight_crates.action(request)
                        if (
                            request.get("action") == "create"
                            and request.get("confirm") is True
                            and result.get("written")
                        ):
                            telemetry.capture(telemetry.EVENT_CRATE_CREATED)
                    elif reviewing:
                        request = dict(payload)
                        request["space"] = require_space(optional_text(payload.get("space")))
                        result = review_crates.action(request)
                        if (
                            request.get("action") == "apply"
                            and request.get("confirm") is True
                            and result.get("written")
                        ):
                            telemetry.capture(telemetry.EVENT_CRATE_CREATED)
                    elif culling:
                        request = dict(payload)
                        request["space"] = require_space(optional_text(payload.get("space")))
                        result = cull.action(request)
                        if (
                            request.get("action") == "apply"
                            and request.get("confirm") is True
                            and result.get("written")
                        ):
                            telemetry.capture(telemetry.EVENT_CRATE_CREATED)
                    elif relinking:
                        request = dict(payload)
                        request["space"] = require_space(optional_text(payload.get("space")))
                        result = crate_relink.action(request)
                    elif local_mirror:
                        request = dict(payload)
                        request["space"] = require_space(optional_text(payload.get("space")))
                        result = local_mirrors.action(request)
                        if (
                            request.get("action") == "create"
                            and request.get("confirm") is True
                            and result.get("written")
                        ):
                            telemetry.capture(telemetry.EVENT_CRATE_CREATED)
                    elif clustering:
                        request = dict(payload)
                        request["space"] = require_space(optional_text(payload.get("space")))
                        result = tag_cleanup.action(request)
                    elif families:
                        request = dict(payload)
                        request["space"] = require_space(optional_text(payload.get("space")))
                        result = genre_families.action(request)
                    elif losting:
                        request = dict(payload)
                        request["space"] = require_space(optional_text(payload.get("space")))
                        result = lost_tags.action(request)
                    elif sheeting:
                        request = dict(payload)
                        request["space"] = require_space(optional_text(payload.get("space")))
                        result = sheet_tags.action(request)
                    elif breaking:
                        request = dict(payload)
                        request["space"] = require_space(optional_text(payload.get("space")))
                        result = broken_smart.action(request)
                    elif living:
                        request = dict(payload)
                        request["space"] = require_space(optional_text(payload.get("space")))
                        result = live_update.action(request)
                    elif engineing:
                        request = dict(payload)
                        request["space"] = require_space(optional_text(payload.get("space")))
                        result = engine_crates.action(request)
                    elif energizing:
                        request = dict(payload)
                        request["space"] = require_space(optional_text(payload.get("space")))
                        result = energy_level.action(request)
                    elif swapping:
                        request = dict(payload)
                        request["space"] = require_space(optional_text(payload.get("space")))
                        result = audio_changed.action(request)
                        if (
                            request.get("action") == "create"
                            and request.get("confirm") is True
                            and result.get("written")
                        ):
                            telemetry.capture(telemetry.EVENT_CRATE_CREATED)
                    elif gaining:
                        request = dict(payload)
                        request["space"] = require_space(optional_text(payload.get("space")))
                        result = stored_gain.action(request)
                        if (
                            request.get("action") == "create"
                            and request.get("confirm") is True
                            and result.get("written")
                        ):
                            telemetry.capture(telemetry.EVENT_CRATE_CREATED)
                    elif keying:
                        request = dict(payload)
                        request["space"] = require_space(optional_text(payload.get("space")))
                        result = key_changes.action(request)
                    elif carrying:
                        request = dict(payload)
                        request["space"] = require_space(optional_text(payload.get("space")))
                        result = carried_tags.action(request)
                    elif streaming:
                        request = dict(payload)
                        request["space"] = require_space(optional_text(payload.get("space")))
                        result = streaming_swap.action(request)
                    elif comparing:
                        request = dict(payload)
                        request["space"] = require_space(optional_text(payload.get("space")))
                        result = crate_compare.action(request)
                        if request.get("action") == "create" and result.get("written"):
                            telemetry.capture(telemetry.EVENT_CRATE_CREATED)
                    elif covering:
                        request = dict(payload)
                        request["space"] = require_space(optional_text(payload.get("space")))
                        result = album_art.action(request)
                    elif bitrate_crate:
                        request = dict(payload)
                        request["space"] = require_space(optional_text(payload.get("space")))
                        result = bitrate_check.action(request)
                        if request.get("action") == "create" and result.get("written"):
                            telemetry.capture(telemetry.EVENT_CRATE_CREATED)
                    elif bpm_check:
                        request = dict(payload)
                        request["space"] = require_space(optional_text(payload.get("space")))
                        result = bpm_sanity.action(request)
                    elif flac_seeking:
                        request = dict(payload)
                        if request.get("space") is not None:
                            request["space"] = require_space(optional_text(payload.get("space")))
                        result = flac_seek.action(request)
                    elif venue_guard:
                        request = dict(payload)
                        request["space"] = require_space(optional_text(payload.get("space")))
                        result = venue_repeat.action(request)
                        if (
                            request.get("action") == "create"
                            and request.get("confirm") is True
                            and result.get("written")
                        ):
                            telemetry.capture(telemetry.EVENT_CRATE_CREATED)
                    elif played_mark:
                        request = dict(payload)
                        request["space"] = require_space(optional_text(payload.get("space")))
                        result = played_tonight.action(request)
                        if (
                            request.get("action") == "create"
                            and request.get("confirm") is True
                            and result.get("written")
                        ):
                            telemetry.capture(telemetry.EVENT_CRATE_CREATED)
                    elif versioning:
                        request = dict(payload)
                        request["space"] = require_space(optional_text(payload.get("space")))
                        result = version_family.action(request)
                        if (
                            request.get("action") == "apply"
                            and request.get("confirm") is True
                            and result.get("written")
                            and result.get("crates")
                        ):
                            telemetry.capture(telemetry.EVENT_CRATE_CREATED)
                    elif cueing:
                        request = dict(payload)
                        request["space"] = require_space(optional_text(payload.get("space")))
                        result = suspicious_cues.action(request)
                    elif cue_editing:
                        request = dict(payload)
                        if request.get("action") != "undo":
                            request["space"] = require_space(optional_text(payload.get("space")))
                        result = cue_edit.action(request)
                    elif auto_cueing:
                        request = dict(payload)
                        if request.get("action") != "undo":
                            request["space"] = require_space(optional_text(payload.get("space")))
                        result = auto_cues.action(request)
                    elif forming:
                        request = dict(payload)
                        request["space"] = require_space(optional_text(payload.get("space")))
                        result = path_forms.action(request)
                    elif porting:
                        result = portable_smart.action(payload)
                    elif sticking:
                        result = stick_cues.action(dict(payload))
                    elif importing:
                        request = dict(payload)
                        if request.get("action") != "undo":
                            request["space"] = require_space(optional_text(payload.get("space")))
                        result = stick_import.action(request)
                    elif mirroring:
                        request = dict(payload)
                        request["space"] = require_space(optional_text(payload.get("space")))
                        result = music_mirror.action(request)
                        if (
                            request.get("action") == "crate"
                            and request.get("confirm") is True
                            and result.get("written")
                        ):
                            telemetry.capture(telemetry.EVENT_CRATE_CREATED)
                    elif staging:
                        request = dict(payload)
                        if request.get("action") in ("preview", "send", "accept"):
                            request["space"] = require_space(optional_text(payload.get("space")))
                        result = lan_stage.action(request)
                        if (
                            request.get("action") == "accept"
                            and request.get("confirm") is True
                            and result.get("written")
                        ):
                            telemetry.capture(telemetry.EVENT_CRATE_CREATED)
                    elif sticking_backup:
                        result = stick_backup.action(dict(payload))
                    elif cloning:
                        result = stick_clone.action(dict(payload))
                    elif rekording:
                        result = stick_rekordbox.action(dict(payload))
                    elif mastering:
                        result = stick_masters.action(dict(payload))
                    elif syncing:
                        request = dict(payload)
                        request["space"] = require_space(optional_text(payload.get("space")))
                        result = laptop_sync.action(request)
                    elif rescuing:
                        request = dict(payload)
                        if "space" in request or request.get("action") == "crates":
                            request["space"] = require_space(optional_text(payload.get("space")))
                        result = history_rescue.action(request)
                        if (
                            request.get("action") == "crates"
                            and request.get("confirm") is True
                            and result.get("written")
                        ):
                            telemetry.capture(telemetry.EVENT_CRATE_CREATED)
                    elif salvaging:
                        result = crate_salvage.action(dict(payload))
                    elif merging:
                        result = as_dict(_library_call("merge_duplicates", payload))
                        if not preview and result.get("wrote") is not False:
                            telemetry.capture(telemetry.EVENT_DUPLICATES_MERGED)
                    elif replacing:
                        result = as_dict(_library_call("replace_in_crates", payload))
                    elif parsed.path == "/api/files":
                        action = payload.get("action")
                        if action == "retry":
                            result = files.retry_unfinished(payload)
                        elif action == "restore":
                            result = files.restore_unfinished(payload)
                        elif payload.get("confirm") is True:
                            result = files.execute(payload)
                        else:
                            result = files.plan(payload)
                    else:
                        self.send_json(
                            {"error": "That action is not available."}, status=404
                        )
                        return
            self.send_json(result)
        except snapshots.SnapshotBlocked as exc:
            self.send_json({"error": exc.message}, status=exc.status)
        except snapshots.SnapshotError as exc:
            self.send_json({"error": exc.message}, status=exc.status)
        except library.SeratoOpen as exc:
            detail: object = getattr(exc, "info")
            self.send_json({"error": exc.message, "serato": detail}, status=409)
        except library.LibraryError as exc:
            self.send_json(exc.to_json(), status=exc.status)
        except sqlite3.OperationalError as exc:
            try:
                info = as_dict(_library_call("status"))
            except (library.LibraryError, sqlite3.DatabaseError):
                # A damaged file can fail the re-check too; fall back to the
                # write's own error instead of the generic 500.
                info = {}
            if "locked" in str(exc).lower() or info.get("open"):
                if not info:
                    info = library.open_error_status(exc)
                self.send_json({"error": info["message"], "serato": info}, status=409)
                return
            self.send_json({"error": "The library could not be saved."}, status=500)
        except (TypeError, ValueError, KeyError):
            self.send_json({"error": "That request is not valid."}, status=400)

    def _post_shutdown(self) -> None:
        """Stop the server when the caller presents the desktop token.

        The token is set only by the desktop app and the release smoke
        check. ``server.py`` leaves it unset, and this route then answers
        404. A wrong token answers 403. The comparison does not branch on
        the character that differed.

        The listening thread is shut down from another thread so this
        response can finish first.
        """
        expected = getattr(self.server, "shutdown_token", None)
        if not isinstance(expected, str) or not expected:
            self.send_json({"error": "That action is not available."}, status=404)
            return
        provided = self.headers.get(SHUTDOWN_HEADER, "")
        if not isinstance(provided, str) or not hmac.compare_digest(provided, expected):
            self.send_json({"error": "That action is not available."}, status=403)
            return
        self.send_json({"ok": True})
        threading.Thread(target=self.server.shutdown, daemon=True).start()

    def _post_focus(self) -> None:
        """Bring the desktop window forward when the caller presents its token.

        The token is set only by the desktop app. ``server.py`` leaves it
        unset, and this route then answers 404. A wrong token answers 403.
        The comparison does not branch on the character that differed.
        The callback runs on this thread. pywebview moves that call onto
        the GUI thread.
        """
        expected = getattr(self.server, "focus_token", None)
        if not isinstance(expected, str) or not expected:
            self.send_json({"error": "That action is not available."}, status=404)
            return
        provided = self.headers.get(FOCUS_HEADER, "")
        if not isinstance(provided, str) or not hmac.compare_digest(provided, expected):
            self.send_json({"error": "That action is not available."}, status=403)
            return
        callback = getattr(self.server, "focus_window", None)
        if callable(callback):
            try:
                callback()
            except Exception:
                app_log.logger.exception("The window could not be focused")
                self.send_json({"error": "The window could not be focused."}, status=500)
                return
        self.send_json({"ok": True})

    def _post_settings(self, payload: dict[str, object]) -> None:
        """Save the sharing choice, the export bar, the layout, or whether setup finished.

        Args:
            payload: JSON object. ``{"wizard_complete": bool}`` is accepted
                alone, and setup can be marked finished only after the
                sharing choice is already a boolean.
                ``{"layout": {"track_list_width": int | None}}`` and
                ``{"layout": {"drawer_open": bool}}`` are accepted alone
                or together. A null width resets the default split.
                ``{"layout": {"detail_sections": {id: bool}}}`` is accepted
                alone or with those fields. An empty object clears closed
                cards. Unknown ids and non-booleans, including integers,
                are a 400, and nothing in that request is saved.
                Unknown layout keys are a 400. Otherwise
                ``telemetry_consent`` must be a boolean when it is present,
                and ``rekordbox`` must be an object whose fields are
                ``hot_loops``, ``memory_cues``, ``key_notation``, and
                ``omit_third_party_cues``.
                Booleans reject integers. ``key_notation`` must be
                ``asis``, ``camelot``, or ``classical``. Any other shape is
                a 400, and the file is left unchanged.
                ``{"shortcuts": {id: [{key, mod?, shift?, alt?}]}}`` is
                accepted alone. An empty map resets to Serato defaults.
                Unknown ids, empty chord lists, and wrong types are a 400.
                ``{"colorway": str}`` and ``{"icon_follows_theme": bool}``
                may be sent together or alone. ``colorway`` must be a known
                theme. The icon flag must be a boolean. The running icon
                is updated after the file is saved. A platform that cannot
                change it still saves the choice.
        """
        if "protected_fields" in payload:
            import protected_fields

            try:
                protected_fields.save(payload["protected_fields"])
            except ValueError:
                self.send_json({"error": "That request is not valid."}, status=400)
                return
            payload = {
                key: value for key, value in payload.items() if key != "protected_fields"
            }
            if not payload:
                self.send_json(telemetry.public_settings())
                return
        keys = set(payload)
        if keys == {"wizard_complete"} and isinstance(payload.get("wizard_complete"), bool):
            done = payload["wizard_complete"]
            if not isinstance(done, bool):
                self.send_json({"error": "That request is not valid."}, status=400)
                return
            try:
                app_config.set_wizard_complete(done)
            except ValueError:
                self.send_json(
                    {"error": "Choose whether to share stats before finishing setup."},
                    status=400,
                )
                return
            except OSError:
                self.send_json({"error": "Setup could not be saved."}, status=500)
                return
            self.send_json(telemetry.public_settings())
            return
        if keys == {"layout"} and isinstance(payload.get("layout"), dict):
            layout = payload["layout"]
            assert isinstance(layout, dict)
            given = set(layout)
            allowed = set(app_config.LAYOUT_FIELDS)
            if not given or given - allowed:
                self.send_json({"error": "That request is not valid."}, status=400)
                return
            width_present = "track_list_width" in layout
            open_present = "drawer_open" in layout
            sections_present = "detail_sections" in layout
            width = layout.get("track_list_width")
            drawer_open = layout.get("drawer_open")
            width_ok = width is None or (isinstance(width, int) and not isinstance(width, bool))
            if width_present and not width_ok:
                self.send_json({"error": "That request is not valid."}, status=400)
                return
            if open_present and not isinstance(drawer_open, bool):
                self.send_json({"error": "That request is not valid."}, status=400)
                return
            sections: dict[str, bool] = {}
            if sections_present:
                try:
                    sections = app_config.checked_detail_sections(layout.get("detail_sections"))
                except ValueError:
                    self.send_json({"error": "That request is not valid."}, status=400)
                    return
            try:
                if width_present:
                    app_config.set_track_list_width(width if isinstance(width, int) else None)
                if open_present:
                    assert isinstance(drawer_open, bool)
                    app_config.set_drawer_open(drawer_open)
                if sections_present:
                    app_config.set_detail_sections(sections)
            except ValueError:
                self.send_json({"error": "That request is not valid."}, status=400)
                return
            except OSError:
                self.send_json({"error": "The layout could not be saved."}, status=500)
                return
            self.send_json(telemetry.public_settings())
            return
        if keys == {"shortcuts"}:
            raw = payload.get("shortcuts")
            if not isinstance(raw, dict):
                self.send_json({"error": "That request is not valid."}, status=400)
                return
            try:
                app_config.set_shortcuts(raw)
            except ValueError:
                self.send_json({"error": "That request is not valid."}, status=400)
                return
            except OSError:
                self.send_json({"error": "The shortcuts could not be saved."}, status=500)
                return
            self.send_json(telemetry.public_settings())
            return
        if keys == {"language"}:
            language = payload.get("language")
            if language is not None and not isinstance(language, str):
                self.send_json({"error": "That request is not valid."}, status=400)
                return
            try:
                app_config.set_language(language)
            except ValueError:
                self.send_json({"error": "That request is not valid."}, status=400)
                return
            except OSError:
                self.send_json({"error": "The language could not be saved."}, status=500)
                return
            self.send_json(telemetry.public_settings())
            return
        if keys == {"gig_lock"}:
            value = payload.get("gig_lock")
            if not isinstance(value, bool):
                self.send_json({"error": "That request is not valid."}, status=400)
                return
            try:
                app_config.set_gig_lock(value)
            except OSError:
                self.send_json({"error": write_queue.GIG_LOCK_NOT_SAVED}, status=500)
                return
            self.send_json(telemetry.public_settings())
            return
        if keys == {"acoustid_user_key"}:
            try:
                app_config.set_acoustid_user_key(payload.get("acoustid_user_key"))
            except ValueError:
                self.send_json({"error": "That request is not valid."}, status=400)
                return
            except OSError:
                self.send_json({"error": acoustid.KEY_NOT_SAVED}, status=500)
                return
            self.send_json(telemetry.public_settings())
            return
        if keys and keys <= {"min_copies", "untrusted_volumes"}:
            copies = payload.get("min_copies")
            volumes = payload.get("untrusted_volumes")
            try:
                if "min_copies" in payload:
                    if isinstance(copies, bool) or not isinstance(copies, int):
                        raise ValueError("min_copies must be an integer from 1 to 9.")
                    app_config.set_min_copies(copies)
                if "untrusted_volumes" in payload:
                    app_config.set_untrusted_volumes(volumes)
            except ValueError:
                self.send_json({"error": "That request is not valid."}, status=400)
                return
            except OSError:
                self.send_json({"error": "The copies setting could not be saved."}, status=500)
                return
            self.send_json(telemetry.public_settings())
            return
        if keys and keys <= {"colorway", "icon_follows_theme"}:
            self._post_appearance(payload)
            return
        allowed = {"telemetry_consent", "rekordbox"}
        if not keys or not keys <= allowed:
            self.send_json({"error": "That request is not valid."}, status=400)
            return
        consent: bool | None = None
        if "telemetry_consent" in payload:
            raw_consent = payload.get("telemetry_consent")
            if not isinstance(raw_consent, bool):
                self.send_json({"error": "That request is not valid."}, status=400)
                return
            consent = raw_consent
        changes: dict[str, bool | str] | None = None
        if "rekordbox" in payload:
            try:
                changes = app_config.rekordbox_changes(payload.get("rekordbox"))
            except ValueError:
                self.send_json({"error": "That request is not valid."}, status=400)
                return
        if consent is None and changes is None:
            self.send_json({"error": "That request is not valid."}, status=400)
            return
        try:
            if changes is not None:
                hot_loops = changes["hot_loops"] if "hot_loops" in changes else None
                memory_cues = changes["memory_cues"] if "memory_cues" in changes else None
                key_notation = changes["key_notation"] if "key_notation" in changes else None
                omit_third_party_cues = (
                    changes["omit_third_party_cues"]
                    if "omit_third_party_cues" in changes
                    else None
                )
                app_config.update_rekordbox(
                    hot_loops=hot_loops if isinstance(hot_loops, bool) else None,
                    memory_cues=memory_cues if isinstance(memory_cues, bool) else None,
                    key_notation=key_notation if isinstance(key_notation, str) else None,
                    omit_third_party_cues=(
                        omit_third_party_cues
                        if isinstance(omit_third_party_cues, bool)
                        else None
                    ),
                )
            if isinstance(consent, bool):
                self.send_json(telemetry.set_consent(consent))
                return
            self.send_json(telemetry.public_settings())
        except OSError:
            self.send_json(
                {"error": "The sharing choice could not be saved."},
                status=500,
            )
        except ValueError:
            self.send_json({"error": "That request is not valid."}, status=400)

    def _post_appearance(self, payload: dict[str, object]) -> None:
        """Save the theme and whether the running icon follows it.

        Args:
            payload: ``colorway``, ``icon_follows_theme``, or both.
                ``colorway`` is ``serato-like``, ``dark-club``, ``light``,
                or ``classic``. Saved ``motown``, ``deep-house``, or
                ``daisy-age`` store as Classic.
                The icon flag is a boolean. ``False`` is kept.

        The file is written before the icon changes. A Dock or taskbar
        change that this computer cannot do still returns 200. The body
        includes ``icon`` with ``applied`` false and a reason.
        """
        import app_icons

        colorway = payload.get("colorway") if "colorway" in payload else None
        follow = payload.get("icon_follows_theme") if "icon_follows_theme" in payload else None
        if colorway is not None and not isinstance(colorway, str):
            self.send_json({"error": "That request is not valid."}, status=400)
            return
        if follow is not None and not isinstance(follow, bool):
            self.send_json({"error": "That request is not valid."}, status=400)
            return
        try:
            app_config.set_appearance(
                colorway=colorway if isinstance(colorway, str) else None,
                icon_follows_theme=follow if isinstance(follow, bool) else None,
            )
        except ValueError:
            self.send_json({"error": "That request is not valid."}, status=400)
            return
        except OSError:
            self.send_json({"error": "The theme could not be saved."}, status=500)
            return
        body = telemetry.public_settings()
        try:
            body["icon"] = app_icons.apply_saved().as_json()
        except Exception:
            app_log.logger.exception("The app icon could not be changed")
            body["icon"] = {
                "applied": False,
                "platform": "unknown",
                "target": "unsupported",
                "reason": "error",
                "colorway": body.get("colorway"),
                "follows_theme": body.get("icon_follows_theme"),
                "href": body.get("icon_href"),
            }
        self.send_json(body)

    def _get_setup(self, query: dict[str, list[str]]) -> None:
        """Return the library summary, or one folder listing.

        Args:
            query: Parsed query. ``browse`` lists folders. Without it,
                the response describes the library in plain words.

        A missing library is a normal response, not an error. The page
        stays up so the wizard can say what to do next.
        """
        if "browse" in query:
            raw = query_text(query, "browse", "") or ""
            try:
                self.send_json(setup_flow.browse_folders(raw))
            except library.LibraryError as exc:
                self.send_json({"error": _safe_folder_error(exc.message)}, status=exc.status)
            return
        self.send_json(setup_flow.describe_library())

    def _get_legacy_library(self) -> None:
        """Return an older ``database V2`` library, read-only.

        The answer has tracks, crates, missing and offline tracks, and
        duplicate groups. A 404 means there is no older library, or a
        newer library file is open.
        """
        folder = setup_flow.legacy_folder()
        if folder is None:
            self.send_json({"error": "No older Serato library was found."}, status=404)
            return
        try:
            self.send_json(legacy_library.read_library(folder))
        except legacy_library.LegacyLibraryError as exc:
            self.send_json({"error": exc.message}, status=exc.status)

    def _post_setup(self, payload: dict[str, object]) -> None:
        """Check a folder the person picked in the wizard.

        Args:
            payload: JSON object whose only field is ``folder``.
        """
        folder = payload.get("folder")
        if set(payload) != {"folder"} or not isinstance(folder, str):
            self.send_json({"error": "That request is not valid."}, status=400)
            return
        before = Path(library.MASTER)
        try:
            chosen = setup_flow.accept_folder(folder)
        except library.LibraryError as exc:
            self.send_json({"error": _safe_folder_error(exc.message)}, status=exc.status)
            return
        if Path(library.MASTER) != before:
            invalidate()
        self.send_json(chosen)

    def _get_related(self, query: dict[str, list[str]]) -> None:
        """Return saved links and suggestions for one track path.

        Args:
            query: Parsed query string. ``path`` is required. ``space``,
                ``title``, ``artist``, ``length_ms``, and ``crate`` are
                optional. ``crate`` of ``all`` or empty is the whole space.

        The sidecar file is read. A unique title, artist, and length
        match can update a stored path. ``master.sqlite`` is not written.
        """
        raw_length = query_text(query, "length_ms")
        length_ms = None if raw_length in (None, "") else related.clean_length(raw_length)
        crate = crate_query(query_text(query, "crate", "all") or "all")
        self.send_json(
            related.overview(
                query_text(query, "path", "") or "",
                space=require_space(query_text(query, "space")),
                title=query_text(query, "title"),
                artist=query_text(query, "artist"),
                length_ms=length_ms,
                crate=crate,
            )
        )

    def _post_related(self, payload: dict[str, object]) -> None:
        """Save, remove, or copy related tracks into a Serato crate.

        Args:
            payload: JSON object with ``action`` of ``add``, ``remove``,
                or ``crate``.

        ``add`` and ``remove`` write only the sidecar file, so they work
        while Serato is open. ``crate`` writes ``master.sqlite`` and uses
        the same backup rules as other library writes. Titles and paths
        are not passed to telemetry.
        """
        action = payload.get("action")
        space = require_space(optional_text(payload.get("space")))
        if action == "add":
            source = _related_end(payload, space, "asset", "path", "title", "artist", "length_ms")
            target = _related_end(
                payload,
                space,
                "target",
                "target_path",
                "target_title",
                "target_artist",
                "target_length_ms",
            )
            mutual = payload.get("mutual")
            if not isinstance(mutual, bool):
                raise library.LibraryError("Choose a one-way or two-way link.")
            result = related.add_link(
                source[0],
                target[0],
                mutual=mutual,
                note=payload.get("note", ""),
                rating=payload.get("rating", None),
                source_title=source[1],
                source_artist=source[2],
                source_length_ms=source[3],
                target_title=target[1],
                target_artist=target[2],
                target_length_ms=target[3],
                space=space,
            )
            direction = "two_way" if result["mutual"] else "one_way"
            telemetry.capture(
                telemetry.EVENT_RELATED_LINK_SAVED,
                {telemetry.LINK_DIRECTION: direction},
            )
            self.send_json(result)
            return
        if action == "remove":
            result = related.remove_link(required_int(payload["id"]))
            telemetry.capture(telemetry.EVENT_RELATED_LINK_REMOVED)
            self.send_json(result)
            return
        if action == "crate":
            if payload.get("asset") is not None:
                path, title, artist, length_ms = related.identity_for_asset(
                    required_int(payload["asset"]), space
                )
            else:
                raw_path = payload.get("path")
                if not isinstance(raw_path, str):
                    raise library.LibraryError("A track path is required.")
                path = raw_path
                raw_title = payload.get("title")
                raw_artist = payload.get("artist")
                title = raw_title if isinstance(raw_title, str) else None
                artist = raw_artist if isinstance(raw_artist, str) else None
                length_ms = (
                    related.clean_length(payload.get("length_ms"))
                    if "length_ms" in payload
                    else None
                )
            with _lock:
                result = related.refresh_crate(
                    path,
                    space=space,
                    title=title,
                    artist=artist,
                    length_ms=length_ms,
                )
                invalidate()
            telemetry.capture(telemetry.EVENT_RELATED_CRATE_WRITTEN)
            self.send_json(result)
            return
        raise library.LibraryError("That related-tracks action is not available.")

    def _post_update(self, payload: dict[str, object]) -> None:
        """Save an update-check choice, or open the offered release page.

        Exactly one of ``enabled`` (bool), ``include_prereleases`` (bool),
        ``skip`` (a release tag), or ``open`` (true) is accepted. Saving a
        choice answers with the new status. Turning the check on does not
        wait for GitHub: the page asks ``GET /api/update`` next. The
        library is not opened.

        Args:
            payload: Parsed JSON body.
        """
        keys = [key for key in ("enabled", "include_prereleases", "skip", "open") if key in payload]
        if len(keys) != 1:
            self.send_json({"error": "Send one update choice."}, status=400)
            return
        key = keys[0]
        value = payload[key]
        if key == "open":
            if value is not True:
                self.send_json({"error": "open must be true."}, status=400)
                return
            self.send_json({"opened": update_check.open_release()})
            return
        try:
            if key == "skip":
                if not isinstance(value, str):
                    raise ValueError("skip must be a release version.")
                update_check.set_choice(skipped=value)
            elif not isinstance(value, bool):
                raise ValueError(f"{key} must be true or false.")
            elif key == "enabled":
                update_check.set_choice(enabled=value)
            else:
                update_check.set_choice(include_prereleases=value)
        except ValueError as exc:
            self.send_json({"error": str(exc)}, status=400)
            return
        values = update_check.state()
        self.send_json({"enabled": values["enabled"], "include_prereleases": values["include_prereleases"], "skipped": values["skipped"]})

    def _post_open_logs(self) -> None:
        """Open the local logs folder.

        The path is the app log directory. The request body cannot choose
        a different folder. The response does not include that path.
        """
        try:
            app_log.open_logs_folder()
        except (OSError, RuntimeError):
            self.send_json(
                {"error": "The logs folder could not be opened."},
                status=500,
            )
            return
        self.send_json({"ok": True})

    def _post_folder_access(self, payload: dict[str, object]) -> None:
        """Open Windows Security so crateCraft can be allowed.

        The body cannot choose a path. The only action is ``open``. This
        does not change the Windows setting and does not write the library.

        Args:
            payload: JSON object. ``action`` must be ``open``.
        """
        if payload.get("action") != "open":
            self.send_json({"error": "That request is not valid."}, status=400)
            return
        try:
            opened = folder_access.open_allow_page()
        except OSError:
            self.send_json(
                {"error": "The Windows Security page could not be opened."},
                status=500,
            )
            return
        if opened:
            self.send_json({"opened": True})
            return
        self.send_json({
            "opened": False,
            "controlled_folder_access": folder_access.controlled_folder_access(),
        })

    def _get_snapshots(self, query: dict[str, list[str]]) -> None:
        """Return the snapshot list, or one restore plan.

        Args:
            query: Parsed query. ``id`` asks for a dry-run plan of that snapshot.
        """
        store = snapshots.current_store()
        snapshot_id = query_text(query, "id", "") or ""
        if snapshot_id:
            include = query_text(query, "include_analysis", "") in {"1", "true", "True"}
            self.send_json(store.plan(snapshot_id, include_analysis=include))
            return
        pending = store.pending_undo()
        notice = snapshots.shown_write_block()
        body: dict[str, object] = {
            "snapshots": store.list_snapshots(),
            "pending_undo": pending,
            "write_block": None if notice is None else notice.text,
            "serato_running": store.serato_running(),
            "drive_backup": library.drive_backup_report(),
        }
        if notice is not None and notice.code:
            body["write_block_code"] = notice.code
            body["write_block_params"] = dict(notice.params or {})
        import app_trash

        body["trash"] = app_trash.AppTrash().list_public()
        body["home"] = store.home()
        self.send_json(body)

    def _post_jobs(self, payload: dict[str, object]) -> None:
        """Start, cancel, or undo a background write job.

        Start and cancel do not take the library write lock. Undo restores
        the snapshot taken before that job and does take it.

        Args:
            payload: ``kind`` to start, or ``action`` ``cancel`` / ``undo``
                with ``id``.
        """
        action = payload.get("action")
        if action == "cancel":
            job_id = payload.get("id")
            if not isinstance(job_id, str) or not job_id:
                raise library.LibraryError(jobs.UNKNOWN_JOB, 400)
            self.send_json(jobs.cancel(job_id))
            return
        if action == "undo":
            job_id = payload.get("id")
            if not isinstance(job_id, str) or not job_id:
                raise library.LibraryError(jobs.UNKNOWN_JOB, 400)
            with _lock:
                with snapshots.own_writes():
                    self.send_json(as_dict(jobs.undo(job_id)))
            return
        if action is not None:
            raise library.LibraryError(jobs.UNKNOWN_ACTION, 404)
        self.send_json(jobs.start(payload))

    def _post_snapshots(self, payload: dict[str, object]) -> None:
        """Create a snapshot, plan a restore, restore, prune, undo, or trash.

        Args:
            payload: JSON body with ``action`` of ``create``, ``plan``,
                ``restore``, ``restore-crate``, ``restore-receipt``,
                ``restore-feedback``, ``prune``, ``undo``,
                ``backup-drives``, ``trash-restore``, ``trash-cancel``, or
                ``trash-purge``. ``restore`` also needs ``id`` and
                ``confirm`` true. ``confirm`` not true writes nothing even
                when ``parts`` is present. ``confirm_different_library``
                true is required only when the snapshot shares no tracks
                with this library. Any other value is refused before the
                pre-restore snapshot. ``restore-crate`` needs ``snapshot_id``
                and ``path``. ``confirm`` not true returns a preview and
                writes nothing.
                ``prune`` needs ``id``; ``confirm`` true holds that
                snapshot directory in the crateCraft trash after the copy
                check. ``label`` stores ``label`` (80 characters, no new
                line; empty clears it). ``hold`` needs ``id`` and boolean
                ``held``; ``confirm`` true writes the flag. ``compare``
                needs ``id`` and ``other`` and writes nothing. ``plan``
                changes nothing.
                ``trash-restore`` and ``trash-purge`` preview unless
                ``confirm`` is true. ``trash-cancel`` stops a timed purge.
                ``backup-drives`` copies each present drive's ``_Serato_``
                folder into ``Library/Backups`` and does not change the library.
        """
        store = snapshots.current_store()
        action = payload.get("action")
        if action == "backup-drives":
            self.send_json(library.backup_connected_drives())
            return
        if action == "create":
            flush = session_flush.read_now()
            info = store.take(
                "manual",
                "Snapshot taken in the app.",
                include_secrets=payload.get("include_secrets") is True,
            )
            self.send_json({"ok": True, "snapshot": info, "session_flush": flush})
            return
        if action == "plan":
            flag = payload.get("include_analysis")
            self.send_json(store.plan(
                str(payload.get("id") or ""),
                include_analysis=flag is True or flag == 1,
            ))
            return
        if action == "undo":
            if payload.get("confirm") is not True:
                pending = store.pending_undo()
                self.send_json({
                    "ok": False,
                    "preview": True,
                    "pending_undo": pending,
                    "error": "Confirm undo before it is saved." if pending else "There is no outside change to undo.",
                })
                return
            self.send_json(store.undo_outside())
            return
        if action == "restore":
            snapshot_id = str(payload.get("id") or "")
            if payload.get("confirm") is not True:
                self.send_json(store.plan(snapshot_id))
                return
            parts = None
            if "parts" in payload:
                parts = payload.get("parts")
                if not isinstance(parts, list):
                    raise snapshots.SnapshotError("That restore part is not valid.")
            mode = payload.get("restore_mode", "keep")
            if mode not in ("keep", "exact"):
                raise snapshots.SnapshotError("That request is not valid.")
            exact = mode == "exact"
            if exact and payload.get("exact_confirm") is not True:
                raise snapshots.SnapshotError(snapshots.EXACT_REWIND_CONFIRM)
            allow_different = payload.get("confirm_different_library") is True
            if parts is not None:
                self.send_json(store.restore(
                    snapshot_id,
                    parts=parts,
                    exact=exact,
                    exact_confirm=exact,
                    confirm_different_library=allow_different,
                ))
                return
            self.send_json(store.restore(
                snapshot_id,
                exact=exact,
                exact_confirm=exact,
                confirm_different_library=allow_different,
            ))
            return
        if action == "restore-receipt":
            receipt_id = payload.get("id")
            if not isinstance(receipt_id, str) or not receipt_id:
                raise snapshots.SnapshotError("That restore receipt could not be read.", 404)
            self.send_json(store.read_receipt(receipt_id))
            return
        if action == "restore-feedback":
            if payload.get("dismiss") is True:
                self.send_json({"ok": True, "wrote": False})
                return
            receipt_id = payload.get("id")
            if not isinstance(receipt_id, str) or not receipt_id:
                raise snapshots.SnapshotError("That restore receipt could not be read.", 404)
            self.send_json(store.record_feedback(
                receipt_id,
                payload.get("missing"),
                payload.get("note"),
            ))
            return
        if action == "prune":
            snapshot_id = str(payload.get("id") or "")
            self.send_json(store.prune(snapshot_id, confirm=payload.get("confirm") is True))
            return
        if action == "label":
            snapshot_id = str(payload.get("id") or "")
            info = store.set_label(snapshot_id, payload.get("label"))
            self.send_json({"ok": True, "snapshot": info})
            return
        if action == "hold":
            snapshot_id = str(payload.get("id") or "")
            self.send_json(store.set_held(
                snapshot_id,
                payload.get("held") is True,
                confirm=payload.get("confirm") is True,
            ))
            return
        if action == "compare":
            self.send_json(store.compare(
                str(payload.get("id") or ""),
                str(payload.get("other") or ""),
            ))
            return
        if action in {"trash-restore", "trash-cancel", "trash-purge"}:
            self._post_trash(store, action, payload)
            return
        if action == "restore-crate":
            self.send_json(store.restore_crate(
                str(payload.get("snapshot_id") or ""),
                str(payload.get("path") or ""),
                confirm=payload.get("confirm") is True,
            ))
            return
        if action in {"checkpoint", "checkpoint-changes", "checkpoint-put"}:
            self.send_json(checkpoints.handle_post(store, payload))
            return
        self.send_json({"error": "That action is not available."}, status=404)

    def _post_trash(
        self,
        store: snapshots.SnapshotStore,
        action: str,
        payload: dict[str, object],
    ) -> None:
        """Restore, cancel, or purge one crateCraft trash item.

        Preview does not move or delete bytes and does not check Serato.
        Confirm refuses while Serato is running. An audio restore journals
        a no-op library write before the file moves. Responses omit the
        original filesystem path.

        Args:
            store: Snapshot store for this library. Its Serato check and
                library folder are reused.
            action: ``trash-restore``, ``trash-cancel``, or ``trash-purge``.
            payload: JSON body with ``id`` and, for restore and purge,
                ``confirm``.

        Raises:
            library.LibraryError: If the item cannot be read or the action
                is refused.
            snapshots.SnapshotBlocked: If a confirm runs while Serato is open.
        """
        import app_trash

        trash = app_trash.AppTrash()
        raw_id = payload.get("id")
        item_id = raw_id if isinstance(raw_id, str) else ""
        library_dir = store.master.resolve().parent
        if action == "trash-cancel":
            self.send_json(trash.cancel(item_id))
            return
        confirm = payload.get("confirm") is True
        if action == "trash-restore":
            item = trash.public_item(item_id)
            if not confirm:
                self.send_json({"ok": True, "preview": True, "item": item})
                return
            if store.serato_running():
                raise snapshots.SnapshotBlocked(snapshots.SERATO_RUNNING_MESSAGE)
            if item["kind"] == "audio":
                library.gate_trash_restore(str(item["name"]))
            self.send_json(trash.restore(item_id, confirm=True, library_dir=library_dir))
            return
        if not confirm:
            self.send_json(trash.purge(item_id, confirm=False, library_dir=library_dir))
            return
        if store.serato_running():
            raise snapshots.SnapshotBlocked(snapshots.SERATO_RUNNING_MESSAGE)
        self.send_json(trash.purge(item_id, confirm=True, library_dir=library_dir))

    def _refuse_foreign_host(self) -> bool:
        """Refuse a request whose Host or Origin is not this computer.

        Returns:
            True when a 403 response has been sent.
        """
        if request_hosts_allowed(self.headers.get("Host"), self.headers.get("Origin")):
            return False
        self.send_json({"error": "This page only answers on this computer."}, status=403)
        return True

    def _get_help(self, query: dict[str, list[str]]) -> None:
        """Return diagnostics and a redacted log. Nothing is opened or written.

        Args:
            query: Parsed query. ``include_names=1`` keeps track and crate
                names in the log. The home directory is still replaced.
        """
        include_names = query.get("include_names", ["0"])[0] == "1"
        self.send_json(_help_body(include_names))

    def _post_help(self, payload: dict[str, object]) -> None:
        """Build a GitHub issue link from the report. The library is not written.

        Args:
            payload: ``kind`` is ``bug`` or ``feature``. ``open`` true asks
                the system browser to open a short enough link. ``page``
                (``repo`` or ``releases``) instead opens that GitHub page
                in the system browser, so the desktop window is not replaced.

        Raises:
            library.LibraryError: The kind or a field is not usable.
        """
        if "page" in payload:
            try:
                opened = help_report.open_page(_help_text(payload.get("page")))
            except ValueError as exc:
                raise library.LibraryError(str(exc), 400) from exc
            self.send_json({"opened": opened})
            return
        include = payload.get("include_names", False)
        if include is not False and include is not True:
            raise library.LibraryError("include_names must be true or false.", 400)
        open_browser = payload.get("open", False)
        if open_browser is not False and open_browser is not True:
            raise library.LibraryError("open must be true or false.", 400)
        body = _help_body(include)
        try:
            link = help_report.build_issue(
                _help_text(payload.get("kind")),
                happened=_help_text(payload.get("happened", "")),
                expected=_help_text(payload.get("expected", "")),
                change=_help_text(payload.get("change", "")),
                diagnostics=str(body["diagnostics"]),
                include_names=include,
                open_browser=open_browser,
            )
        except ValueError as exc:
            raise library.LibraryError(str(exc), 400) from exc
        self.send_json(link.to_dict())

    def _get_drive_check(self, query: dict[str, list[str]]) -> None:
        """Report whether a portable drive's crates can leave the laptop.

        Args:
            query: Parsed query. ``drive`` is the drive root. ``crate`` may
                be repeated. A filesystem name in the query is ignored.

        Raises:
            library.LibraryError: The drive was not chosen, the folder has
                no ``_Serato_`` directory, or a requested crate is not there.
        """
        raw = query_text(query, "drive", "") or ""
        if not raw.strip():
            raise library.LibraryError("Choose a drive.", 400)
        crates = [item.strip() for item in query.get("crate", []) if item.strip()]
        report = drive_check.check_drive(raw, crates or None)
        self.send_json(report.to_dict())

    def _get_stick_health(self, query: dict[str, list[str]]) -> None:
        """Time a sample on a gig drive, or list drives when none was chosen.

        Args:
            query: Parsed query. ``drive`` is the drive folder. When the
                parameter is absent, the response lists candidate drives
                and does not read audio.

        Raises:
            library.LibraryError: ``drive`` is blank or names a file.
        """
        if "drive" not in query:
            self.send_json({"drives": stick_health.list_drives(), "format_offered": False})
            return
        raw = query_text(query, "drive", "") or ""
        if not raw.strip():
            raise library.LibraryError("Choose a drive.", 400)
        if stick_health.drive_kind(raw) == "file":
            raise library.LibraryError(stick_health.CHOOSE_FOLDER, 400)
        report = stick_health.check_stick(raw)
        self.send_json(report.to_dict())

    def _serve_audio(self, raw_query: str, query: dict[str, list[str]], *, head: bool) -> None:
        """Stream one library track, or send the headers for HEAD.

        Args:
            raw_query: Query text still percent-encoded. The track id is
                taken from this string and must be decimal digits. A
                ``path`` parameter is refused, including beside an id.
            query: Parsed query. ``space`` limits the id to that space.
            head: When true, send headers and no body. The file is not opened.

        The bytes are read in chunks from the resolved library file. A
        refusal is JSON and does not include a filesystem path.
        """
        space_text = query_text(query, "space")
        space: str | None = None
        if space_text:
            try:
                space = require_space(space_text)
            except library.LibraryError as exc:
                self.send_json({"error": exc.message}, status=exc.status)
                return
        try:
            asset_id = audio_stream.parse_track_id(raw_query)
            target = audio_stream.resolve_audio(asset_id=asset_id, space=space)
        except audio_stream.AudioRefusal as exc:
            self.send_json({"error": exc.message}, status=exc.status)
            return
        except library.LibraryError as exc:
            if "Serato library not found" in exc.message:
                self.send_json(
                    {"error": "No Serato library was found on this computer."},
                    status=404,
                )
                return
            self.send_json({"error": exc.message}, status=exc.status)
            return
        span = audio_stream.parse_range(self.headers.get("Range"), target.size)
        if span.status == 416:
            self._send_audio_headers(target, span, head=True)
            return
        length = 0 if span.end < span.start else span.end - span.start + 1
        chunks: Iterator[bytes] | None = None
        first = b""
        if not head and length:
            chunks = audio_stream.iter_bytes(target.path, span.start, span.end)
            try:
                first = next(chunks)
            except StopIteration:
                chunks = None
                first = b""
            except OSError:
                if chunks is not None:
                    chunks.close()
                self.send_json({"error": "That track is not in the library."}, status=404)
                return
        self._send_audio_headers(target, span, head=head)
        if head or chunks is None:
            if first:
                try:
                    self.wfile.write(first)
                except ConnectionError:
                    return
            return
        try:
            self.wfile.write(first)
            for block in chunks:
                self.wfile.write(block)
        except ConnectionError:
            return
        finally:
            chunks.close()

    def _send_audio_headers(
        self,
        target: audio_stream.AudioTarget,
        span: audio_stream.ByteRange,
        *,
        head: bool,
    ) -> None:
        """Send status and headers for an audio response.

        Args:
            target: Indexed file. Its path is not written into a header.
            span: Parsed range. 416 sends ``Content-Range: bytes */size``.
            head: Accepted so the caller can share this with HEAD. The body
                is not written here.
        """
        del head
        if span.status == 416:
            self.send_response(416)
            self.send_header("Content-Type", target.media_type)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Range", f"bytes */{target.size}")
            self.send_header("Content-Length", "0")
            self.send_header("Cache-Control", "private")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            return
        length = 0 if span.end < span.start else span.end - span.start + 1
        self.send_response(span.status)
        self.send_header("Content-Type", target.media_type)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        if span.status == 206:
            self.send_header("Content-Range", f"bytes {span.start}-{span.end}/{target.size}")
        self.send_header("Cache-Control", "private")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()

    def _serve_waveform(self, url_path: str, raw_query: str, query: dict[str, list[str]]) -> None:
        """Return a waveform, or the file's Serato Overview, for one library id.

        Args:
            url_path: ``/api/waveform`` or ``/api/waveform/overview``.
            raw_query: Query text still percent-encoded. The track id is
                taken from this string and must be decimal digits. A
                ``path`` parameter is refused, including beside an id.
            query: Parsed query. ``space`` limits the id. ``meta=1`` on
                the waveform route returns JSON counts instead of the body.

        The id check is ``audio_stream.parse_track_id`` and
        ``audio_stream.resolve_audio``. A file that cannot be decoded
        returns ``{"available": false, "error": "waveform unavailable"}``.
        The overview route does not decode audio. Neither route writes
        the audio file or the Serato folder.
        """
        space_text = query_text(query, "space")
        space: str | None = None
        if space_text:
            try:
                space = require_space(space_text)
            except library.LibraryError as exc:
                self.send_json({"error": exc.message}, status=exc.status)
                return
        try:
            asset_id = audio_stream.parse_track_id(raw_query)
            target = audio_stream.resolve_audio(asset_id=asset_id, space=space)
        except audio_stream.AudioRefusal as exc:
            self.send_json({"error": exc.message}, status=exc.status)
            return
        except library.LibraryError as exc:
            if "Serato library not found" in exc.message:
                self.send_json(
                    {"error": "No Serato library was found on this computer."},
                    status=404,
                )
                return
            self.send_json({"error": exc.message}, status=exc.status)
            return
        if url_path == "/api/waveform/overview":
            self.send_json(waveform.overview_document(target.path))
            return
        if url_path == "/api/waveform/thumb":
            self.send_json(track_shapes.thumb_for(target.path))
            return
        try:
            body, cached = load_shared_waveform(target.path)
        except waveform.WaveformUnavailable as exc:
            self.send_json({"available": False, "error": exc.message})
            return
        if _flag(query, "meta"):
            self.send_json(waveform.describe(body, cached=cached))
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "private")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Waveform-Format", "SWF1")
        self.end_headers()
        try:
            self.wfile.write(body)
        except ConnectionError:
            return

    def send_json(self, payload: object, status: int = 200) -> None:
        """Write a JSON response.

        Args:
            payload: Object encoded as UTF-8 JSON. A non-finite float becomes null.
                A known ``error`` sentence also gets its ``code`` from
                ``error_codes`` so the page can show it in another language.
            status: HTTP status code. Defaults to 200.
        """
        body = encode_json(error_codes.with_code(payload))
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def send_file(self, url_path: str) -> None:
        """Write one file from static/.

        Args:
            url_path: Request path. An empty path or / serves index.html.

        The request is joined to ``static/`` and passed through
        ``os.path.realpath``. The result must sit inside that directory.
        A path that climbs out, including one that only shares a prefix
        with the directory name, returns 404. A file that is served
        includes ``Content-Security-Policy`` from
        :func:`static_content_security_policy`.
        """
        rel = "index.html" if url_path in {"", "/"} else url_path.lstrip("/")
        root = os.path.realpath(STATIC)
        candidate = os.path.realpath(os.path.join(root, rel))
        # realpath collapses ".." before the prefix check. The separator
        # stops a sibling such as "static-evil" from matching "static".
        if candidate.startswith(root + os.sep):
            path = Path(candidate)
            if path.is_file():
                kind = {
                    ".html": "text/html; charset=utf-8",
                    ".css": "text/css; charset=utf-8",
                    ".js": "text/javascript; charset=utf-8",
                    ".svg": "image/svg+xml",
                }.get(path.suffix, "application/octet-stream")
                body = path.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Security-Policy", static_content_security_policy())
                self.end_headers()
                self.wfile.write(body)
                return
        self.send_error(404)


def _check_app_upgrade() -> None:
    """Record this crateCraft version and write format, and snapshot first.

    A missing ``master.sqlite`` only records both. A failed snapshot,
    including one skipped because Serato DJ is still open, is logged.
    Writes in this process stay off. The server still starts. The
    write-format check runs after the version check and is skipped when
    that version snapshot failed. Quit Serato and open crateCraft again
    to retry.

    Returns:
        None.
    """
    try:
        store = snapshots.current_store()
        store.check_app_upgrade(app_config.APP_VERSION)
        store.check_write_format(snapshots.WRITE_FORMAT)
    except Exception:
        app_log.logger.exception(
            "A snapshot before this crateCraft update could not be saved."
        )


def serve(port: int | None = None, *, require_library: bool = True) -> ThreadingHTTPServer:
    """Bind the library server on 127.0.0.1.

    Args:
        port: TCP port. None uses 8765. ``0`` asks the operating system
            for a free port. The desktop app uses ``0``.
        require_library: When true, a library chosen on an earlier launch
            is used when that file is still a Serato library, then
            telemetry and the snapshot watch start after the bind if the
            master database exists. Before that watch, and before an
            interrupted file change is finished, a new crateCraft version
            snapshots the library only while Serato DJ is not running.
            The write-format number is checked immediately after that,
            and a change snapshots before the new number is recorded. A
            missing database records the version and the write format
            and still serves the page, so the first-run wizard can explain
            what to do. The release smoke check passes false so a runner
            without Serato does not start telemetry, record a version, or
            open a remembered library either.

    Returns:
        A server that is listening and not yet serving. ``shutdown_token``
        and ``focus_token`` are None until the desktop app sets them.

    Raises:
        SystemExit: If the port is already taken. A missing library does
            not exit.
    """
    if require_library:
        setup_flow.apply_remembered_library()
    library_present = db_path().exists()
    app_log.configure()
    if require_library and library_present:
        app_log.logger.info("Library file: %s", db_path())
        _check_app_upgrade()
        try:
            files.recover_interrupted()
        except Exception:
            app_log.logger.exception("An interrupted file change could not be finished.")
    elif require_library:
        app_log.logger.info("No Serato library file yet. The setup wizard will explain the next step.")
        _check_app_upgrade()
    bind_port = PORT if port is None else port
    try:
        httpd = ThreadingHTTPServer((HOST, bind_port), Handler)
    except OSError as exc:
        if exc.errno != errno.EADDRINUSE:
            raise
        shown = PORT if port is None else bind_port
        raise SystemExit(
            f"http://{HOST}:{shown} is already in use. "
            "Quit the other Serato library server (server.py or the desktop app) and try again."
        ) from exc
    httpd.shutdown_token = None
    httpd.focus_token = None
    httpd.focus_window = None
    app_log.logger.info("Server listening on %s:%s", HOST, httpd.server_address[1])
    if require_library and library_present:
        telemetry.activate()
        telemetry.note_app_opened()
        try:
            snapshots.current_store().check_version()
        except snapshots.SnapshotError:
            app_log.logger.exception("A version snapshot could not be saved.")
        snapshots.start_watch()
    return httpd


def main() -> None:
    """Start the library server on 127.0.0.1 port 8765.

    Raises:
        SystemExit: If the port is taken. A missing library still serves
            the page.
    """
    app_config.migrate_legacy_config()
    httpd = serve()
    print(f"crateCraft      http://{HOST}:{PORT}")
    print(f"Library         {db_path()}")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        snapshots.stop_watch()
        telemetry.shutdown()
        httpd.server_close()


if __name__ == "__main__":
    main()
