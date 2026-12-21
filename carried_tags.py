#!/usr/bin/env python3
"""Record where a filled BPM, key, or cue came from, and undo just those values (#532).

When a Serato track is missing BPM, key, or cues, crateCraft can fill
those blanks from a rekordbox collection XML. Matching tries the full
path, then the path tail, then artist + title + length. Each filled
value is stored in ``carried-tags.json`` beside settings, with the
source and the match method. Recording that provenance is not a Serato
write.

A path or path-tail match can be applied after preview and confirm.
An artist + title + length match is weak: the report labels it, and
apply leaves it alone unless ``include_weak`` is true and that track
is in the accepted ids. Existing Serato values are never overwritten.

Apply and selective restore are previewed writes. Serato and rekordbox
must be quit. The write goes through ``safe_write``, then the library
and the cue frames are read back. Restore puts back only the filled
fields that still hold the value crateCraft wrote. A value the DJ
changed afterwards stays.
"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from contextlib import closing
from pathlib import Path
from urllib.parse import unquote, urlparse

import cue_edit
import library
import other_dj
import rekordbox_resync
import snapshot_frames
import tags

STORE_NAME = "carried-tags.json"
VERSION = 1
SOURCE_REKORDBOX = "rekordbox"
METHOD_PATH = "path"
METHOD_TAIL = "path_tail"
METHOD_WEAK = "artist_title_length"
METHODS = (METHOD_PATH, METHOD_TAIL, METHOD_WEAK)
FIELDS = ("bpm", "key", "cues")

NEEDS_CONFIRM = "Confirm before carried values are written."
NEEDS_RESTORE = "Confirm before carried values are put back."
NEEDS_COLLECTION = "Choose a rekordbox collection .xml file in your user folder."
EMPTY = "No carried values were selected."
DID_NOT_STICK = "A carried value did not read back, so the library was put back."
REKORDBOX_OPEN = "Quit rekordbox before carried values are written."
WEAK_NOTE = "artist + title + length, weak match"
NOTE = (
    "Fill a blank BPM, key, or cue list from a rekordbox collection. "
    "A weak artist + title + length match is labelled and is not applied unless you include it. "
    "Quit Serato and rekordbox first."
)

RunningFn = Callable[[], bool]


def store_path() -> Path:
    """Return ``carried-tags.json`` beside ``settings.json``.

    Returns:
        The path. The file may not exist yet.
    """
    import app_config

    return app_config.config_dir() / STORE_NAME


def path_from_location(location: str) -> str:
    """Turn a rekordbox Location URI into a filesystem path.

    Args:
        location: ``file://localhost/...`` URI, or a plain path.

    Returns:
        A path with ``/`` separators. A Windows drive URI loses the
        slash in front of the drive letter. An empty location stays empty.
    """
    text = location.strip()
    if not text:
        return ""
    if text.casefold().startswith("file:"):
        parsed = urlparse(text)
        path = unquote(parsed.path or "")
        if len(path) >= 3 and path[0] == "/" and path[2] == ":":
            path = path[1:]
        return path.replace("\\", "/")
    return text.replace("\\", "/")


def norm_path(path: str) -> str:
    """Normalize a path so two spellings of one file can match.

    Args:
        path: Stored path, resolved path, or decoded Location.

    Returns:
        NFC text with ``/`` separators. Case folds on macOS and Windows.
        A blank path or a path with a null character stays empty.
    """
    if not path or "\x00" in path:
        return ""
    text = unicodedata.normalize("NFC", path.replace("\\", "/"))
    if sys.platform in ("darwin", "win32"):
        text = text.casefold()
    return text


def path_tail(path: str) -> str:
    """Return the last two path components, or the file name.

    Args:
        path: Any path spelling.

    Returns:
        ``folder/file`` when a parent exists, otherwise the file name.
        Empty when the path is blank.
    """
    parts = [part for part in norm_path(path).split("/") if part]
    if len(parts) >= 2:
        return "/".join(parts[-2:])
    return parts[-1] if parts else ""


def method_label(method: str) -> str:
    """Return the words the loss report uses for one match method.

    Args:
        method: ``path``, ``path_tail``, or ``artist_title_length``.

    Returns:
        A short English label. A weak match names that it is weak.
    """
    if method == METHOD_PATH:
        return "path"
    if method == METHOD_TAIL:
        return "path tail"
    if method == METHOD_WEAK:
        return WEAK_NOTE
    return method


def filled_line(source: str, method: str, title: str, field: str, value: str) -> str:
    """Build one ``filled from X`` report line.

    Args:
        source: Collection file name or other source label.
        method: Match method key.
        title: Track title shown in the report.
        field: ``bpm``, ``key``, or ``cues``.
        value: The filled value as text.

    Returns:
        One sentence for the carry report and the Rekordbox loss report.
    """
    name = title.strip() or "track"
    return f"filled from {source} ({method_label(method)}): {name} {field} {value}"


def _blank_bpm(value: object) -> bool:
    """Return True when the library BPM is missing."""
    if value is None or value == "":
        return True
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return True
    return float(value) <= 0


def _blank_key(value: object) -> bool:
    """Return True when the library key is missing."""
    return not isinstance(value, str) or not value.strip()


def _bpm_text(value: object) -> str | None:
    """Return a positive BPM as text, or None."""
    if isinstance(value, bool) or value is None or value == "":
        return None
    try:
        number = float(str(value).strip())
    except ValueError:
        return None
    if number <= 0 or number > 999:
        return None
    if number == int(number):
        return str(int(number))
    return f"{number:.2f}".rstrip("0").rstrip(".")


def _length_seconds(value: object) -> int | None:
    """Return a whole-second length, or None."""
    if isinstance(value, bool) or value is None or value == "":
        return None
    try:
        number = float(str(value).strip())
    except ValueError:
        return None
    if number < 0:
        return None
    return int(number)


def _read_store() -> dict[str, object]:
    """Read the provenance store. A missing or damaged file is empty."""
    try:
        data = json.loads(store_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"version": VERSION, "libraries": {}}
    if not isinstance(data, dict) or not isinstance(data.get("libraries"), dict):
        return {"version": VERSION, "libraries": {}}
    return data


def _write_store(data: Mapping[str, object]) -> None:
    """Replace the provenance store in one step.

    Args:
        data: The whole store.
    """
    path = store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp = tempfile.mkstemp(prefix=".carried-tags-", suffix=".json", dir=path.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            json.dump(data, out, indent=2, sort_keys=True, ensure_ascii=False)
        os.replace(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


def _library_key() -> str:
    """Key records by the library file they belong to."""
    return str(Path(library.MASTER).resolve())


def _records() -> dict[str, object]:
    """Return this library's provenance map, keyed by asset id."""
    store = _read_store()
    libraries = store.get("libraries")
    if not isinstance(libraries, dict):
        return {}
    held = libraries.get(_library_key())
    if not isinstance(held, dict):
        return {}
    tracks = held.get("tracks")
    return dict(tracks) if isinstance(tracks, dict) else {}


def _save_records(tracks: Mapping[str, object]) -> None:
    """Write this library's provenance map. Other libraries stay."""
    store = _read_store()
    libraries = store.get("libraries")
    if not isinstance(libraries, dict):
        libraries = {}
    libraries[_library_key()] = {"tracks": dict(tracks)}
    store["version"] = VERSION
    store["libraries"] = libraries
    _write_store(store)


def _hot_cues(marks: Sequence[Mapping[str, object]]) -> list[dict[str, object]]:
    """Return rekordbox hot cues on pads 0–7.

    Args:
        marks: ``POSITION_MARK`` attribute maps.

    Returns:
        Cue dicts with ``index``, ``start_ms``, ``name``, and ``color``.
        Loops and memory-only marks are left out. Two cues on one pad
        keep the first.
    """
    found: dict[int, dict[str, object]] = {}
    for mark in marks:
        kind = str(mark.get("Type") or "0")
        if kind != "0":
            continue
        try:
            index = int(str(mark.get("Num") or ""))
        except ValueError:
            continue
        if index < 0 or index > 7 or index in found:
            continue
        try:
            start = float(str(mark.get("Start") or ""))
        except ValueError:
            continue
        if start < 0:
            continue
        red = _channel(mark.get("Red"))
        green = _channel(mark.get("Green"))
        blue = _channel(mark.get("Blue"))
        found[index] = {
            "index": index,
            "start_ms": int(round(start * 1000)),
            "name": str(mark.get("Name") or ""),
            "color": f"#{red:02X}{green:02X}{blue:02X}",
        }
    return [found[index] for index in sorted(found)]


def _channel(value: object) -> int:
    """Return a colour channel from 0 to 255."""
    try:
        number = int(str(value))
    except (TypeError, ValueError):
        return 255
    return max(0, min(255, number))


def _pads_from_cues(cues: Sequence[Mapping[str, object]]) -> list[dict[str, object] | None]:
    """Turn carried cues into the eight pad slots ``cue_edit`` writes."""
    pads: list[dict[str, object] | None] = [None] * cue_edit.SLOT_COUNT
    for cue in cues:
        index = cue.get("index")
        if not isinstance(index, int) or index < 0 or index >= cue_edit.SLOT_COUNT:
            continue
        pads[index] = {
            "start_ms": int(cue["start_ms"]),
            "name": str(cue.get("name") or ""),
            "color": str(cue.get("color") or cue_edit.PALETTE[index]),
        }
    return pads


def _file_cues(path: Path | None) -> list[dict[str, object]] | None:
    """Read Serato cues when the file opens. None means unread."""
    if path is None:
        return None
    try:
        if not path.is_file() or path.is_symlink():
            return None
    except OSError:
        return None
    try:
        parsed = tags.read_serato_tags(str(path))
    except (OSError, ValueError):
        return None
    cues = parsed.get("cues")
    if not isinstance(cues, list):
        return []
    return [dict(cue) for cue in cues if isinstance(cue, dict)]


def _wav_or_riff(path: Path | None) -> bool:
    """Return True when cue carry would rewrite a WAV or RIFF file.

    ``cue_edit`` treats an unknown container as ID3, which would prepend
    ``ID3`` in front of ``RIFF``. Carry refuses those files instead.

    Args:
        path: Resolved audio path, or None.

    Returns:
        True for a ``.wav`` / ``.wave`` name or a file that starts with
        ``RIFF``. A missing file is False.
    """
    if path is None:
        return False
    if path.suffix.lower() in {".wav", ".wave"}:
        return True
    try:
        if not path.is_file() or path.is_symlink():
            return False
        with path.open("rb") as handle:
            head = handle.read(12)
    except OSError:
        return False
    return head.startswith(b"RIFF")


def _resolved(portable: str) -> Path | None:
    """Resolve a stored path. A blank or null path is None."""
    if not portable or "\x00" in portable:
        return None
    resolved = library.resolved_path(portable) or portable
    return Path(resolved)


class _SourceTrack:
    """One rekordbox collection row used for matching."""

    def __init__(self, raw: Mapping[str, object]) -> None:
        location = str(raw.get("location") or "")
        self.path = path_from_location(location)
        self.norm = norm_path(self.path)
        self.tail = path_tail(self.path)
        self.title = str(raw.get("name") or "").strip()
        self.artist = str(raw.get("artist") or "").strip()
        self.bpm = _bpm_text(raw.get("bpm"))
        key = str(raw.get("key") or "").strip()
        self.key = key or None
        self.length = _length_seconds(raw.get("length"))
        marks = raw.get("marks")
        self.cues = _hot_cues(marks) if isinstance(marks, list) else []
        self.title_key = self.title.casefold()
        self.artist_key = self.artist.casefold()


def _index_source(tracks: Sequence[_SourceTrack]) -> dict[str, dict[object, list[_SourceTrack]]]:
    """Index source tracks by path, path tail, and artist + title + length."""
    by_path: dict[object, list[_SourceTrack]] = {}
    by_tail: dict[object, list[_SourceTrack]] = {}
    by_weak: dict[object, list[_SourceTrack]] = {}
    for track in tracks:
        if track.norm:
            by_path.setdefault(track.norm, []).append(track)
        if track.tail:
            by_tail.setdefault(track.tail, []).append(track)
        if track.title_key and track.artist_key and track.length is not None:
            by_weak.setdefault((track.artist_key, track.title_key, track.length), []).append(track)
    return {"path": by_path, "tail": by_tail, "weak": by_weak}


def _unique(bucket: Mapping[object, list[_SourceTrack]], key: object) -> _SourceTrack | None:
    """Return the only source track for ``key``, or None when missing or ambiguous."""
    found = bucket.get(key) or []
    if len(found) == 1:
        return found[0]
    return None


def match_source(
    path: str,
    title: str,
    artist: str,
    length_ms: int | None,
    index: Mapping[str, Mapping[object, list[_SourceTrack]]],
) -> tuple[_SourceTrack, str] | None:
    """Match one Serato track to a rekordbox row.

    Path wins, then path tail, then artist + title + length. An ambiguous
    key at one step falls through to the next. A missing key does not match.

    Args:
        path: Resolved or stored Serato path.
        title: Library title.
        artist: Library artist.
        length_ms: Library length, or None.
        index: Maps from :func:`_index_source`.

    Returns:
        ``(source track, method)``, or None.
    """
    norm = norm_path(path)
    if norm:
        hit = _unique(index["path"], norm)
        if hit is not None:
            return hit, METHOD_PATH
    tail = path_tail(path)
    if tail:
        hit = _unique(index["tail"], tail)
        if hit is not None:
            return hit, METHOD_TAIL
    title_key = title.strip().casefold()
    artist_key = artist.strip().casefold()
    seconds = None if length_ms is None else int(length_ms) // 1000
    if title_key and artist_key and seconds is not None:
        hit = _unique(index["weak"], (artist_key, title_key, seconds))
        if hit is not None:
            return hit, METHOD_WEAK
    return None


def _load_collection(collection: str, home: str | None = None) -> tuple[str, list[_SourceTrack]]:
    """Read a rekordbox collection. Nothing is written.

    Args:
        collection: Absolute path to the XML file.
        home: Folder the file must sit in. None uses the user's home.

    Returns:
        The file name and the parsed source tracks.

    Raises:
        library.LibraryError: The path is refused or the file is not rekordbox XML.
    """
    if not collection or not isinstance(collection, str):
        raise library.LibraryError(NEEDS_COLLECTION, 400)
    try:
        root = rekordbox_resync.read_collection(collection, home=home)
    except ValueError as exc:
        raise library.LibraryError(str(exc), 400) from exc
    parsed = rekordbox_resync_tracks(root)
    return Path(collection).name, parsed


def rekordbox_resync_tracks(root: object) -> list[_SourceTrack]:
    """Parse COLLECTION tracks from a DJ_PLAYLISTS element.

    Args:
        root: The document element from :func:`rekordbox_resync.read_collection`.

    Returns:
        Source tracks. A document with no collection is empty.
    """
    tracks: list[_SourceTrack] = []
    collection = root.find("COLLECTION") if hasattr(root, "find") else None
    if collection is None:
        return tracks
    for track in collection.findall("TRACK"):
        tracks.append(
            _SourceTrack(
                {
                    "name": track.get("Name") or "",
                    "artist": track.get("Artist") or "",
                    "bpm": track.get("AverageBpm") or "",
                    "key": track.get("Tonality") or "",
                    "length": track.get("TotalTime") or "",
                    "location": track.get("Location") or "",
                    "marks": [dict(item.attrib) for item in track.findall("POSITION_MARK")],
                }
            )
        )
    return tracks


def _space_rows(space: str) -> list[sqlite3.Row]:
    """Read asset rows for one space. The library is opened read-only."""
    if space not in library.ALLOWED_SPACES:
        raise library.LibraryError("That space is not available here.")
    with closing(library.read_conn()) as conn:
        return list(
            conn.execute(
                """
                SELECT a.id, a.name, a.artist, a.bpm, a.key, a.length_ms, a.portable_id
                FROM asset a
                JOIN space_asset sa ON sa.asset_id = a.id
                JOIN space s ON s.id = sa.space_id
                WHERE s.name = ?
                ORDER BY a.id
                """,
                (space,),
            ).fetchall()
        )


def _fill_plan(row: sqlite3.Row, source: _SourceTrack, method: str, source_name: str) -> dict[str, object] | None:
    """Propose fills for blank fields. Existing values stay.

    Args:
        row: Library asset row.
        source: Matched rekordbox track.
        method: Match method key.
        source_name: Collection file name.

    Returns:
        A public track dict, or None when nothing blank can be filled.
    """
    fills: list[dict[str, object]] = []
    if _blank_bpm(row["bpm"]) and source.bpm is not None:
        fills.append({
            "field": "bpm",
            "value": source.bpm,
            "previous": None if row["bpm"] is None else row["bpm"],
        })
    if _blank_key(row["key"]) and source.key:
        fills.append({
            "field": "key",
            "value": source.key,
            "previous": "" if row["key"] is None else str(row["key"]),
        })
    portable = row["portable_id"] if isinstance(row["portable_id"], str) else ""
    path = _resolved(portable) if portable else None
    cues = _file_cues(path)
    if cues is not None and not cues and source.cues and not _wav_or_riff(path):
        fills.append({
            "field": "cues",
            "value": source.cues,
            "previous": [],
        })
    if not fills:
        return None
    title = str(row["name"] or "")
    artist = str(row["artist"] or "")
    weak = method == METHOD_WEAK
    lines = []
    for item in fills:
        value = item["value"]
        shown = f"{len(value)} cues" if item["field"] == "cues" and isinstance(value, list) else str(value)
        lines.append(filled_line(source_name, method, title, str(item["field"]), shown))
    return {
        "id": int(row["id"]),
        "title": title,
        "artist": artist,
        "path": portable,
        "source": source_name,
        "method": method,
        "weak": weak,
        "fills": fills,
        "lines": lines,
        "apply_by_default": not weak,
    }


def scan(
    space: str,
    collection: str | None = None,
    *,
    home: str | None = None,
) -> dict[str, object]:
    """List blank BPM, key, and cues that a rekordbox collection can fill.

    Args:
        space: Space name.
        collection: Absolute path to a rekordbox XML file, or None to
            report stored provenance only.
        home: Folder the collection must sit in. None uses the user's home.

    Returns:
        ``checked``, ``tracks``, ``lines``, ``skipped``, ``stored``,
        ``note``, and ``written`` false. Each track names ``source``,
        ``method``, and ``weak``. A WAV or RIFF file is listed in
        ``skipped`` when the collection has cues and the file has none.
        Nothing is written.

    Raises:
        library.LibraryError: The space or the collection path is refused.
    """
    stored = stored_report(space)
    if not collection:
        stored["preview"] = True
        return stored
    source_name, source_tracks = _load_collection(collection, home=home)
    index = _index_source(source_tracks)
    rows = _space_rows(space)
    tracks: list[dict[str, object]] = []
    lines: list[str] = []
    skipped: list[dict[str, object]] = []
    for row in rows:
        portable = row["portable_id"] if isinstance(row["portable_id"], str) else ""
        resolved = library.resolved_path(portable) if portable else None
        path = resolved or portable
        matched = match_source(
            path,
            str(row["name"] or ""),
            str(row["artist"] or ""),
            int(row["length_ms"]) if isinstance(row["length_ms"], int) else None,
            index,
        )
        if matched is None:
            continue
        source, method = matched
        planned = _fill_plan(row, source, method, source_name)
        audio = _resolved(portable) if portable else None
        cues = _file_cues(audio)
        if (
            source.cues
            and cues is not None
            and not cues
            and _wav_or_riff(audio)
        ):
            title = str(row["name"] or "") or "track"
            skipped.append({
                "id": int(row["id"]),
                "title": title,
                "path": portable,
                "reason": "wav",
            })
            lines.append(f"skipped cues on {title}: WAV files are not filled")
        if planned is None:
            continue
        tracks.append(planned)
        lines.extend(str(line) for line in planned["lines"])
    return {
        "checked": len(rows),
        "tracks": tracks,
        "lines": lines,
        "skipped": skipped,
        "stored": stored["tracks"],
        "source": source_name,
        "collection": collection,
        "note": NOTE,
        "written": False,
        "preview": True,
        "weak": sum(1 for item in tracks if item["weak"]),
    }


def stored_report(space: str) -> dict[str, object]:
    """List provenance already recorded for this library.

    Args:
        space: Space name. Used only to refuse an unknown space.

    Returns:
        Stored fills whose live values still match what crateCraft wrote.
        A field the DJ changed afterwards is named and is not restorable.
    """
    if space not in library.ALLOWED_SPACES:
        raise library.LibraryError("That space is not available here.")
    records = _records()
    live = {int(row["id"]): row for row in _space_rows(space)}
    tracks: list[dict[str, object]] = []
    lines: list[str] = []
    for key, raw in records.items():
        if not isinstance(raw, dict):
            continue
        try:
            asset_id = int(key)
        except ValueError:
            continue
        row = live.get(asset_id)
        if row is None:
            continue
        fields = raw.get("fields")
        if not isinstance(fields, dict):
            continue
        kept: list[dict[str, object]] = []
        changed: list[str] = []
        for field in FIELDS:
            item = fields.get(field)
            if not isinstance(item, dict):
                continue
            if _still_filled(row, field, item):
                kept.append({
                    "field": field,
                    "value": item.get("value"),
                    "previous": item.get("previous"),
                    "source": item.get("source"),
                    "method": item.get("method"),
                })
            else:
                changed.append(field)
        if not kept and not changed:
            continue
        source = str(raw.get("source") or SOURCE_REKORDBOX)
        method = str(raw.get("method") or METHOD_PATH)
        title = str(row["name"] or "")
        track_lines = []
        for item in kept:
            value = item["value"]
            shown = f"{len(value)} cues" if item["field"] == "cues" and isinstance(value, list) else str(value)
            track_lines.append(filled_line(source, method, title, str(item["field"]), shown))
        tracks.append({
            "id": asset_id,
            "title": title,
            "artist": str(row["artist"] or ""),
            "path": row["portable_id"] if isinstance(row["portable_id"], str) else "",
            "source": source,
            "method": method,
            "weak": method == METHOD_WEAK,
            "fills": kept,
            "changed": changed,
            "lines": track_lines,
            "apply_by_default": False,
            "restorable": bool(kept),
        })
        lines.extend(track_lines)
    return {
        "checked": len(live),
        "tracks": tracks,
        "lines": lines,
        "skipped": [],
        "stored": tracks,
        "note": NOTE,
        "written": False,
        "preview": True,
    }


def _still_filled(row: sqlite3.Row, field: str, item: Mapping[str, object]) -> bool:
    """Return True when the live value is still the one crateCraft filled."""
    if field == "bpm":
        live = _bpm_text(row["bpm"])
        return live is not None and live == str(item.get("value"))
    if field == "key":
        live = "" if row["key"] is None else str(row["key"]).strip()
        return live == str(item.get("value") or "")
    if field == "cues":
        portable = row["portable_id"] if isinstance(row["portable_id"], str) else ""
        path = _resolved(portable) if portable else None
        cues = _file_cues(path)
        wanted = item.get("value")
        if cues is None or not isinstance(wanted, list):
            return False
        return _cue_fingerprint(cues) == _cue_fingerprint(wanted)
    return False


def _cue_fingerprint(cues: Sequence[object]) -> tuple[tuple[object, object, object], ...]:
    """Return a comparable cue list: index, start, name."""
    rows: list[tuple[object, object, object]] = []
    for cue in cues:
        if not isinstance(cue, Mapping):
            continue
        rows.append((cue.get("index"), cue.get("start_ms"), cue.get("name") or ""))
    return tuple(rows)


def export_lines(space: str | None = None) -> list[str]:
    """Return ``filled from X`` lines for the Rekordbox loss report.

    Args:
        space: Space name. None uses the Serato Library space.

    Returns:
        One line per filled field that still holds the carried value.
        An empty list means nothing was filled, or the library cannot
        be read. The export itself still finishes.
    """
    try:
        report = stored_report(space or library.LIBRARY_SPACE)
    except (library.LibraryError, OSError, sqlite3.Error):
        return []
    lines = report.get("lines")
    return [str(line) for line in lines] if isinstance(lines, list) else []


def _ids(raw: object) -> list[int]:
    """Return unique positive ids. A missing list means every default row."""
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise library.LibraryError("That request is not valid.", 400)
    found: list[int] = []
    for item in raw:
        if isinstance(item, bool) or not isinstance(item, int) or item < 1:
            raise library.LibraryError("That request is not valid.", 400)
        if item not in found:
            found.append(item)
    return found


def _require_apps(
    serato_running: RunningFn | None,
    rekordbox_open: RunningFn | None,
) -> None:
    """Refuse a write while Serato or rekordbox is open.

    Args:
        serato_running: None asks ``library`` through ``safe_write``.
        rekordbox_open: None asks :func:`other_dj.apps_open`.

    Raises:
        library.LibraryError: rekordbox is open.
        library.SeratoOpen: Serato holds the library.
    """
    if rekordbox_open is None:
        opened = "rekordbox" in other_dj.apps_open()
    else:
        opened = rekordbox_open()
    if opened:
        raise library.LibraryError(REKORDBOX_OPEN, 409)
    if serato_running is not None and serato_running():
        raise library.SeratoOpen(library.status())


def apply(
    space: str,
    collection: str,
    ids: Sequence[int] | None = None,
    *,
    include_weak: bool = False,
    home: str | None = None,
    serato_running: RunningFn | None = None,
    rekordbox_open: RunningFn | None = None,
) -> dict[str, object]:
    """Write accepted blank fields from the collection through ``safe_write``.

    The plan is computed again. A field that gained a value since preview
    is skipped. A weak match is skipped unless ``include_weak`` is true
    and that id is in ``ids``. An empty plan does not write.

    Args:
        space: Space name.
        collection: Rekordbox collection XML.
        ids: Asset ids to fill. None or empty writes nothing.
        include_weak: When false, artist + title + length matches stay out.
        home: Folder the collection must sit in.
        serato_running: Test hook. None uses the live process check.
        rekordbox_open: Test hook. None uses :func:`other_dj.apps_open`.

    Returns:
        The fresh scan, ``written``, and ``snapshot_id`` when a value stuck.

    Raises:
        library.LibraryError: Confirm path refused the write, a value did
            not read back, or rekordbox is open.
        library.SeratoOpen: Serato still holds the library.
    """
    _require_apps(serato_running, rekordbox_open)
    plan = scan(space, collection, home=home)
    wanted = set(ids or [])
    chosen = [
        row
        for row in plan["tracks"]
        if isinstance(row, dict)
        and isinstance(row.get("id"), int)
        and row["id"] in wanted
        and (include_weak or not row.get("weak"))
    ]
    if not chosen:
        result = dict(plan)
        result["written"] = False
        result["filled"] = 0
        result["preview"] = False
        return result

    extra: list[Path] = [store_path()]
    cue_plans: dict[int, dict[str, object]] = {}
    for row in chosen:
        fills = row.get("fills")
        if not isinstance(fills, list):
            continue
        if any(isinstance(item, dict) and item.get("field") == "cues" for item in fills):
            state = cue_edit._inspect(int(row["id"]), space)
            audio = Path(str(state["path"])) if state.get("path") else None
            if _wav_or_riff(audio):
                continue
            cues = next(
                item["value"]
                for item in fills
                if isinstance(item, dict) and item.get("field") == "cues"
            )
            pads = _pads_from_cues(cues if isinstance(cues, list) else [])
            prepared = cue_edit._plan_write(state, pads, None)
            ready = prepared.get("prepared")
            if prepared.get("editable") and isinstance(ready, dict):
                cue_plans[int(row["id"])] = ready
                extra.append(Path(str(state["path"])))

    def body(conn: sqlite3.Connection, write: object) -> dict[str, object]:
        """Write BPM, key, and empty cue lists, then read them back."""
        import safe_write

        written_fields = 0
        remembered = _records()
        done_cues: list[tuple[Path, dict[str, bytes]]] = []
        try:
            for row in chosen:
                asset_id = int(row["id"])
                fills = row.get("fills")
                if not isinstance(fills, list):
                    continue
                live = conn.execute(
                    "SELECT bpm, key, portable_id, name FROM asset WHERE id = ?",
                    (asset_id,),
                ).fetchone()
                if live is None:
                    continue
                updates: dict[str, object] = {}
                stored_fields: dict[str, object] = {}
                for item in fills:
                    if not isinstance(item, dict):
                        continue
                    field = item.get("field")
                    if field == "bpm" and _blank_bpm(live["bpm"]) and item.get("value"):
                        updates["bpm"] = float(str(item["value"]))
                        stored_fields["bpm"] = {
                            "value": str(item["value"]),
                            "previous": item.get("previous"),
                            "source": row.get("source"),
                            "method": row.get("method"),
                        }
                    elif field == "key" and _blank_key(live["key"]) and item.get("value"):
                        key = str(item["value"])
                        updates["key"] = key
                        updates["key_value"] = library.serato_key_type(key)
                        stored_fields["key"] = {
                            "value": key,
                            "previous": item.get("previous"),
                            "source": row.get("source"),
                            "method": row.get("method"),
                        }
                    elif field == "cues" and asset_id in cue_plans:
                        path = Path(str(cue_edit._inspect(asset_id, space)["path"]))
                        if _wav_or_riff(path):
                            continue
                        before = cue_plans[asset_id]["before_frames"]
                        snapshot_frames.restore_stored_frames(
                            path, cue_plans[asset_id]["after_frames"]
                        )
                        done_cues.append((path, before))  # type: ignore[arg-type]
                        if cue_edit._cue_map(path) != cue_plans[asset_id]["expected"]:
                            raise safe_write.VerifyMismatch(DID_NOT_STICK)
                        stored_fields["cues"] = {
                            "value": item.get("value"),
                            "previous": item.get("previous"),
                            "source": row.get("source"),
                            "method": row.get("method"),
                        }
                if updates:
                    library._assign(conn, "asset", updates, "id = ?", asset_id)
                    written_fields += len([name for name in updates if name != "key_value"])
                if "cues" in stored_fields:
                    written_fields += 1
                if stored_fields:
                    held = remembered.get(str(asset_id))
                    fields: dict[str, object] = {}
                    if isinstance(held, dict) and isinstance(held.get("fields"), dict):
                        fields = dict(held["fields"])
                    fields.update(stored_fields)
                    remembered[str(asset_id)] = {
                        "source": row.get("source"),
                        "method": row.get("method"),
                        "fields": fields,
                    }
            for row in chosen:
                asset_id = int(row["id"])
                held = remembered.get(str(asset_id))
                if not isinstance(held, dict):
                    continue
                fields = held.get("fields")
                if not isinstance(fields, dict):
                    continue
                live = conn.execute(
                    "SELECT bpm, key FROM asset WHERE id = ?",
                    (asset_id,),
                ).fetchone()
                if live is None:
                    raise library.LibraryError(DID_NOT_STICK, 409)
                if "bpm" in fields and _bpm_text(live["bpm"]) != str(fields["bpm"]["value"]):
                    raise library.LibraryError(DID_NOT_STICK, 409)
                if "key" in fields and str(live["key"] or "") != str(fields["key"]["value"]):
                    raise library.LibraryError(DID_NOT_STICK, 409)
        except (safe_write.VerifyMismatch, snapshot_frames.FrameRewriteError, OSError) as exc:
            for path, before in reversed(done_cues):
                try:
                    snapshot_frames.restore_stored_frames(path, before)
                except (OSError, snapshot_frames.FrameRewriteError):
                    pass
            if isinstance(exc, snapshot_frames.FrameRewriteError):
                raise library.LibraryError(exc.message, 400) from exc
            if isinstance(exc, OSError):
                raise library.LibraryError(DID_NOT_STICK, 500) from exc
            raise

        def check(copied: sqlite3.Connection) -> None:
            """Fail when the copy does not hold a filled BPM or key."""
            for asset_id_text, held in remembered.items():
                if not isinstance(held, dict):
                    continue
                fields = held.get("fields")
                if not isinstance(fields, dict):
                    continue
                live = copied.execute(
                    "SELECT bpm, key FROM asset WHERE id = ?",
                    (int(asset_id_text),),
                ).fetchone()
                if live is None:
                    continue
                if "bpm" in fields and _bpm_text(live["bpm"]) != str(fields["bpm"]["value"]):
                    raise safe_write.VerifyMismatch(DID_NOT_STICK)
                if "key" in fields and str(live["key"] or "") != str(fields["key"]["value"]):
                    raise safe_write.VerifyMismatch(DID_NOT_STICK)

        write.check(check)  # type: ignore[attr-defined]
        if written_fields > 0:
            _save_records(remembered)
        made = scan(space, collection, home=home)
        made["written"] = written_fields > 0
        made["filled"] = written_fields
        made["preview"] = False
        snapshot_id = getattr(write, "snapshot_id", None)
        if isinstance(snapshot_id, str):
            made["snapshot_id"] = snapshot_id
        return made

    import safe_write

    result = safe_write.run("carried_tags", "carried tags", body, extra_files=extra)
    if result.get("written"):
        fresh = scan(space, collection, home=home)
        fresh["written"] = True
        fresh["filled"] = result.get("filled")
        fresh["preview"] = False
        if "snapshot_id" in result:
            fresh["snapshot_id"] = result["snapshot_id"]
        fresh["stored"] = stored_report(space)["tracks"]
        return fresh
    return result


def restore(
    space: str,
    ids: Sequence[int] | None = None,
    *,
    serato_running: RunningFn | None = None,
    rekordbox_open: RunningFn | None = None,
) -> dict[str, object]:
    """Put back only the filled values that still match what crateCraft wrote.

    A field the DJ changed afterwards stays. Original Serato values that
    were never filled stay. An empty plan does not write.

    Args:
        space: Space name.
        ids: Asset ids to restore. None restores every restorable row.
        serato_running: Test hook.
        rekordbox_open: Test hook.

    Returns:
        The stored report, ``written``, and ``snapshot_id``.

    Raises:
        library.LibraryError: A value did not read back, or rekordbox is open.
        library.SeratoOpen: Serato still holds the library.
    """
    _require_apps(serato_running, rekordbox_open)
    report = stored_report(space)
    wanted = set(ids) if ids else None
    chosen = [
        row
        for row in report["tracks"]
        if isinstance(row, dict)
        and row.get("restorable")
        and (wanted is None or row.get("id") in wanted)
    ]
    if not chosen:
        result = dict(report)
        result["written"] = False
        result["restored"] = 0
        result["preview"] = False
        return result

    extra: list[Path] = [store_path()]
    cue_plans: dict[int, dict[str, object]] = {}
    for row in chosen:
        fills = row.get("fills")
        if not isinstance(fills, list):
            continue
        if any(isinstance(item, dict) and item.get("field") == "cues" for item in fills):
            state = cue_edit._inspect(int(row["id"]), space)
            audio = Path(str(state["path"])) if state.get("path") else None
            if _wav_or_riff(audio):
                continue
            pads: list[dict[str, object] | None] = [None] * cue_edit.SLOT_COUNT
            prepared = cue_edit._plan_write(state, pads, None)
            ready = prepared.get("prepared")
            if prepared.get("editable") and isinstance(ready, dict):
                cue_plans[int(row["id"])] = ready
                extra.append(Path(str(state["path"])))

    def body(conn: sqlite3.Connection, write: object) -> dict[str, object]:
        """Clear filled fields that still hold the carried value."""
        import safe_write

        remembered = _records()
        restored = 0
        done_cues: list[tuple[Path, dict[str, bytes]]] = []
        try:
            for row in chosen:
                asset_id = int(row["id"])
                fills = row.get("fills")
                if not isinstance(fills, list):
                    continue
                live = conn.execute(
                    "SELECT bpm, key, portable_id FROM asset WHERE id = ?",
                    (asset_id,),
                ).fetchone()
                if live is None:
                    continue
                updates: dict[str, object] = {}
                held = remembered.get(str(asset_id))
                fields = held.get("fields") if isinstance(held, dict) else None
                if not isinstance(fields, dict):
                    fields = {}
                for item in fills:
                    if not isinstance(item, dict):
                        continue
                    field = item.get("field")
                    if field == "bpm" and _bpm_text(live["bpm"]) == str(item.get("value")):
                        previous = item.get("previous")
                        updates["bpm"] = previous if previous not in ("",) else None
                        fields.pop("bpm", None)
                        restored += 1
                    elif field == "key" and str(live["key"] or "") == str(item.get("value") or ""):
                        previous = item.get("previous")
                        key = "" if previous is None else str(previous)
                        updates["key"] = key
                        updates["key_value"] = library.serato_key_type(key or None)
                        fields.pop("key", None)
                        restored += 1
                    elif field == "cues" and asset_id in cue_plans:
                        path = Path(str(cue_edit._inspect(asset_id, space)["path"]))
                        if _wav_or_riff(path):
                            continue
                        before = cue_plans[asset_id]["before_frames"]
                        snapshot_frames.restore_stored_frames(
                            path, cue_plans[asset_id]["after_frames"]
                        )
                        done_cues.append((path, before))  # type: ignore[arg-type]
                        fields.pop("cues", None)
                        restored += 1
                if updates:
                    library._assign(conn, "asset", updates, "id = ?", asset_id)
                if fields:
                    remembered[str(asset_id)] = {
                        "source": row.get("source"),
                        "method": row.get("method"),
                        "fields": fields,
                    }
                else:
                    remembered.pop(str(asset_id), None)
        except (safe_write.VerifyMismatch, snapshot_frames.FrameRewriteError, OSError) as exc:
            for path, before in reversed(done_cues):
                try:
                    snapshot_frames.restore_stored_frames(path, before)
                except (OSError, snapshot_frames.FrameRewriteError):
                    pass
            if isinstance(exc, snapshot_frames.FrameRewriteError):
                raise library.LibraryError(exc.message, 400) from exc
            raise library.LibraryError(DID_NOT_STICK, 409) from exc
        if restored > 0:
            _save_records(remembered)
        made = stored_report(space)
        made["written"] = restored > 0
        made["restored"] = restored
        made["preview"] = False
        snapshot_id = getattr(write, "snapshot_id", None)
        if isinstance(snapshot_id, str):
            made["snapshot_id"] = snapshot_id
        return made

    import safe_write

    result = safe_write.run("carried_tags_restore", "carried tags", body, extra_files=extra)
    if result.get("written"):
        fresh = stored_report(space)
        fresh["written"] = True
        fresh["restored"] = result.get("restored")
        fresh["preview"] = False
        if "snapshot_id" in result:
            fresh["snapshot_id"] = result["snapshot_id"]
        return fresh
    return result


def undo(snapshot_id: str) -> dict[str, object]:
    """Put one carried-tags snapshot back.

    Args:
        snapshot_id: ``snapshot_id`` from :func:`apply` or :func:`restore`.

    Returns:
        ``ok`` true and ``undone`` true.

    Raises:
        library.LibraryError: The id is missing.
        library.SeratoOpen: Serato still holds the library.
    """
    if not isinstance(snapshot_id, str) or not snapshot_id:
        raise library.LibraryError("The pre-write snapshot is missing.", 409)
    import safe_write

    safe_write.undo_preimage(snapshot_id, operation="carried_tags_undo", target="carried tags")
    return {"ok": True, "written": True, "undone": True, "snapshot_id": snapshot_id}


def action(payload: Mapping[str, object]) -> dict[str, object]:
    """Run one ``POST /api/carried-tags`` request.

    Args:
        payload: ``action`` is ``preview``, ``apply``, ``restore``, or
            ``undo``. ``apply`` and ``restore`` write only when
            ``confirm`` is true.

    Returns:
        That action's result. A write without ``confirm`` is a preview.

    Raises:
        library.LibraryError: The action, the space, or confirm is invalid.
        library.SeratoOpen: A write runs while Serato holds the library.
    """
    kind = payload.get("action")
    space = payload.get("space") or library.LIBRARY_SPACE
    if not isinstance(space, str) or space not in library.ALLOWED_SPACES:
        raise library.LibraryError("That space is not available here.")
    confirm = payload.get("confirm") is True
    collection = payload.get("collection")
    collection_text = collection if isinstance(collection, str) else None
    include_weak = payload.get("include_weak") is True
    if kind == "preview" or (kind in {"apply", "restore"} and not confirm):
        if kind == "restore" or not collection_text:
            report = stored_report(space)
        else:
            report = scan(space, collection_text)
        report["written"] = False
        report["preview"] = True
        return report
    if kind == "apply":
        if not collection_text:
            raise library.LibraryError(NEEDS_COLLECTION, 400)
        ids = _ids(payload.get("ids"))
        if not ids:
            report = scan(space, collection_text)
            report["written"] = False
            report["filled"] = 0
            return report
        return apply(space, collection_text, ids, include_weak=include_weak)
    if kind == "restore":
        ids = _ids(payload.get("ids"))
        return restore(space, ids or None)
    if kind == "undo":
        if not confirm:
            raise library.LibraryError(NEEDS_RESTORE, 400)
        snapshot_id = payload.get("snapshot_id")
        if not isinstance(snapshot_id, str):
            raise library.LibraryError("The pre-write snapshot is missing.", 409)
        return undo(snapshot_id)
    raise library.LibraryError("That action is not available.")


def main(argv: Sequence[str] | None = None) -> int:
    """Print a carry report. Nothing is written.

    Args:
        argv: ``COLLECTION`` path, optional ``--space``.

    Returns:
        0 when the report prints, 2 when the collection is missing.
    """
    import argparse

    parser = argparse.ArgumentParser(description="Preview carried BPM, key, and cues.")
    parser.add_argument("collection", help="rekordbox collection XML in the user folder")
    parser.add_argument("--space", default=library.LIBRARY_SPACE)
    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        report = scan(args.space, args.collection)
    except library.LibraryError as exc:
        print(exc.message)
        return 2
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
