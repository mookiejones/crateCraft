"""Export a Serato library to rekordbox.xml.

The file is the DJ_PLAYLISTS document Rekordbox imports from Preferences,
Advanced, rekordbox xml. Crates become playlist folders. Subcrates stay
nested. Hot cues, loops, and the beatgrid are read from the audio file
with the Markers2 and BeatGrid parsers in tags.py. The database and the
audio files are not modified. Cues at the same millisecond are kept
once. A beatgrid marker with under half a beat of room is written one
beat earlier when that still lands in the track, and is named when it
does not. Emoji and non-Latin crate names are kept and named.

Device Library Plus and OneLibrary USB drives are not written. A
synthetic export.pdb page is parsed by export_pdb.py, not by this module.

Smart-crate rules are classified by smart_rule_map. The file still
writes an ordinary playlist. Rules are not copied, and a rule is not
rewritten as a different field.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sqlite3
import sys
import tempfile
import unicodedata
from collections.abc import Mapping, MutableMapping, Sequence
from contextlib import closing
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import cast
from urllib.parse import quote
from xml.etree import ElementTree

import app_config
import app_log
import last_written
import library
import loss_codes
import other_dj
import smart_rule_map
import smart_rules
import rekordbox_resync
import snapshots
import stems
import stick_health
import tags


# XML 1.0 allows tab, newline, and carriage return. The other C0 controls,
# unpaired surrogates, and the two noncharacters at the end of the BMP
# cannot appear in a document.
_ILLEGAL_XML = re.compile(r"[\x00-\x08\x0B\x0C\x0E-\x1F\uD800-\uDFFF\uFFFE\uFFFF]")
# Cases B and C of the LAME/Xing header (pestrela). Serato's stored time
# sits this far later than the time Rekordbox uses for the same MP3.
# Cases A and D, and every file that is not an MP3, stay put.
_MP3_SHIFT_MS = 26
# Rekordbox hot cues are pads A–H. Memory cues past this cap are named
# and left out. The export still finishes.
HOT_CUE_CAP = 8
MEMORY_CUE_CAP = 32
# Serato stores cue times as whole milliseconds. Two cues at that same
# millisecond are one position. Pads one millisecond apart stay, so a
# hot cue at 1.000 s and another at 1.005 s are both written.
CUE_DEDUPE_MS = 0
# Unverified until probed against real Mixed In Key files (#567).
# Name only. Color is not used. A cue whose name does not match stays.
_THIRD_PARTY_CUE = re.compile(
    r"^(?:energy(?: level)?(?: (?:[1-9]|10|x))?|mixed in key|mik)$"
)
_KEY_NOTATIONS = ("asis", "camelot", "classical")
_CAMELOT_CLASSICAL = {
    "1A": "Abm",
    "2A": "Ebm",
    "3A": "Bbm",
    "4A": "Fm",
    "5A": "Cm",
    "6A": "Gm",
    "7A": "Dm",
    "8A": "Am",
    "9A": "Em",
    "10A": "Bm",
    "11A": "F#m",
    "12A": "C#m",
    "1B": "B",
    "2B": "F#",
    "3B": "Db",
    "4B": "Ab",
    "5B": "Eb",
    "6B": "Bb",
    "7B": "F",
    "8B": "C",
    "9B": "G",
    "10B": "D",
    "11B": "A",
    "12B": "E",
}
_CLASSICAL_CAMELOT = {
    "Abm": "1A",
    "G#m": "1A",
    "Ebm": "2A",
    "D#m": "2A",
    "Bbm": "3A",
    "A#m": "3A",
    "Fm": "4A",
    "Cm": "5A",
    "Gm": "6A",
    "Dm": "7A",
    "Am": "8A",
    "Em": "9A",
    "Bm": "10A",
    "F#m": "11A",
    "Gbm": "11A",
    "C#m": "12A",
    "Dbm": "12A",
    "B": "1B",
    "F#": "2B",
    "Gb": "2B",
    "Db": "3B",
    "C#": "3B",
    "Ab": "4B",
    "G#": "4B",
    "Eb": "5B",
    "D#": "5B",
    "Bb": "6B",
    "A#": "6B",
    "F": "7B",
    "C": "8B",
    "G": "9B",
    "D": "10B",
    "A": "11B",
    "E": "12B",
}
_WAV_SUFFIXES = frozenset({".wav", ".wave"})
_KINDS = {
    ".mp3": "MP3 File",
    ".wav": "WAV File",
    ".wave": "WAV File",
    ".aif": "AIFF File",
    ".aiff": "AIFF File",
    ".flac": "FLAC File",
    ".m4a": "M4A File",
    ".mp4": "M4A File",
    ".aac": "AAC File",
    ".ogg": "OGG File",
}


def location_uri(path: str) -> str:
    """Build a rekordbox Location URI for one filesystem path.

    A macOS path keeps its leading slash, so ``/Users/dj/a.mp3`` becomes
    ``file://localhost/Users/dj/a.mp3``. A Windows path gains that slash in
    front of the drive letter, so ``C:\\Users\\dj\\a.mp3`` becomes
    ``file://localhost/C:/Users/dj/a.mp3``. A UNC path keeps two slashes
    after the host (``file://localhost//server/share/a.mp3``). Spaces and
    other reserved characters, including a colon that is not the drive
    separator, are percent-encoded as UTF-8.

    Args:
        path: Filesystem path. Backslashes are separators. An empty path is refused.

    Returns:
        A ``file://localhost`` URI.

    Raises:
        library.LibraryError: If path is empty.
        UnicodeError: If path cannot be encoded as UTF-8.
    """
    if not path or not path.strip():
        raise library.LibraryError("That track has no path.")
    normalized = path.replace("\\", "/")
    drive = ""
    rest = normalized
    # The drive letter is the only colon rekordbox leaves unescaped.
    # A colon later in the name is part of the file name.
    if len(normalized) >= 2 and normalized[0].isalpha() and normalized[1] == ":":
        drive = normalized[:2]
        rest = normalized[2:]
    if not rest.startswith("/"):
        rest = "/" + rest
    encoded = quote(rest, safe="/")
    prefix = f"/{drive}" if drive else ""
    return "file://localhost" + prefix + encoded


def identified_third_party_cue(name: str) -> bool:
    """Return whether a cue name matches the unverified third-party pattern.

    Mixed In Key cue names and colors have not been probed against real
    files. This check uses the cue name only. Color is ignored. A blank
    name, a hand-prepped name, and any other spelling return False so the
    cue stays in the export.

    Args:
        name: Cue name from Markers2.

    Returns:
        True only for a conservative name match. False leaves the cue.
    """
    text = " ".join(name.split()).casefold()
    return bool(text) and _THIRD_PARTY_CUE.fullmatch(text) is not None


def without_third_party_cues(
    parsed: tags.SeratoTags,
    omitted_names: list[str] | None = None,
) -> tags.SeratoTags:
    """Return a copy of the markers with identified third-party cues removed.

    Loops, flips, and the beatgrid stay. An unidentified cue stays. The
    source dict is not mutated. Nothing is written to disk.

    Args:
        parsed: Result of tags.read_serato_tags.
        omitted_names: Names of cues left out. None discards those names.

    Returns:
        The same markers with only the identified cues removed.
    """
    kept: list[tags.Cue] = []
    for cue in parsed["cues"]:
        if identified_third_party_cue(cue["name"]):
            _remember(omitted_names, _cue_label(cue["name"]))
            continue
        kept.append(cue)
    filtered = dict(parsed)
    filtered["cues"] = kept
    return filtered  # type: ignore[return-value]


def position_marks(
    parsed: tags.SeratoTags,
    shift_ms: int = 0,
    *,
    memory_cues: bool = True,
    hot_loops: bool = False,
    stats: MutableMapping[str, int] | None = None,
    deduped_names: list[str] | None = None,
    trimmed_names: list[str] | None = None,
) -> list[dict[str, str]]:
    """Turn Serato cues and loops into rekordbox POSITION_MARK attributes.

    Cues whose start times, after ``shift_ms``, are the same millisecond
    (``CUE_DEDUPE_MS`` is 0) are kept once. A hot cue is preferred over a
    memory cue, and a lower pad index is preferred when both are hot. The
    dropped cue's name is appended to ``deduped_names`` when that list is
    set. Cues on different pads a few milliseconds apart are different
    positions and are both written. At most
    ``HOT_CUE_CAP`` hot cues are written, on pads 0 through 7 (Rekordbox
    A–H). A repeated pad index is a memory cue. Each hot cue is also written
    again as a memory cue (Num -1) when ``memory_cues`` is true, which is
    what CDJs show in memory-cue mode. An index outside 0 through 7 is only
    a memory cue. Memory cues, including those copies, stop at
    ``MEMORY_CUE_CAP``. Further memory cues are left out, named in
    ``trimmed_names``, and do not fail the export.

    A saved loop is Type 4 and carries End. Its Num is -1 so it does not
    take the hot cue pad of the same number. ``hot_loops`` true uses the
    loop index when that pad is free. Start and End are seconds with three
    decimal places. ``shift_ms`` is subtracted first (the MP3 correction).
    A time that would fall before 0 is written at 0. Red, Green, and Blue
    are the marker color. A marker with no color is white. Flips are omitted.

    Args:
        parsed: Result of tags.read_serato_tags.
        shift_ms: Milliseconds to subtract. 0 leaves the stored time.
        memory_cues: True also writes each hot cue as a memory cue.
        hot_loops: True puts a loop on a free hot cue pad.
        stats: Counts named clamped, flips, memory_cues, memory_only,
            loops_memory, loops_hot, loops_blocked, cues_deduped, and
            memory_cues_trimmed. None ignores them.
        deduped_names: Names of cues dropped because another cue is at the
            same millisecond. None does not record them.
        trimmed_names: Names of memory cues left out by the cap. None does
            not record them.

    Returns:
        Attribute dicts. Cues stay in the order they were kept. A hot cue
        is followed by its memory copy when that copy fits. Loops follow.
    """
    marks: list[dict[str, str]] = []
    _note(stats, "flips", len(parsed["flips"]))
    kept: list[tuple[int, tags.Cue]] = []
    for cue in parsed["cues"]:
        start, _clamped = _shift_time(cue["start_ms"], shift_ms)
        match = next(
            (index for index, (prev, _prev_cue) in enumerate(kept) if abs(start - prev) <= CUE_DEDUPE_MS),
            None,
        )
        if match is not None:
            _note(stats, "cues_deduped")
            _prev_start, previous = kept[match]
            if _prefer_cue(cue, previous):
                _remember(deduped_names, _cue_label(previous["name"]))
                kept[match] = (start, cue)
            else:
                _remember(deduped_names, _cue_label(cue["name"]))
            continue
        kept.append((start, cue))
    used_pads: set[int] = set()
    hot_ids: set[int] = set()
    for _start, cue in kept:
        index = cue["index"]
        if 0 <= index <= 7 and index not in used_pads and len(hot_ids) < HOT_CUE_CAP:
            used_pads.add(index)
            hot_ids.add(id(cue))
    memory_written = 0
    for start, cue in kept:
        if len(cue["name"]) > 20:
            _note(stats, "long_cue_names")
        _stored, clamped = _shift_time(cue["start_ms"], shift_ms)
        _note(stats, "clamped", 1 if clamped else 0)
        if id(cue) in hot_ids:
            marks.append(_mark(cue["name"], "0", start, None, cue["index"], cue["color"]))
            if memory_cues:
                if memory_written < MEMORY_CUE_CAP:
                    marks.append(_mark(cue["name"], "0", start, None, -1, cue["color"]))
                    memory_written += 1
                    _note(stats, "memory_cues")
                else:
                    _note(stats, "memory_cues_trimmed")
                    _remember(trimmed_names, _cue_label(cue["name"]))
        elif memory_written < MEMORY_CUE_CAP:
            marks.append(_mark(cue["name"], "0", start, None, -1, cue["color"]))
            memory_written += 1
            _note(stats, "memory_only")
        else:
            _note(stats, "memory_cues_trimmed")
            _remember(trimmed_names, _cue_label(cue["name"]))
    hot_slots = set(used_pads)
    for loop in parsed["loops"]:
        if len(loop["name"]) > 20:
            _note(stats, "long_cue_names")
        start, start_clamped = _shift_time(loop["start_ms"], shift_ms)
        end, end_clamped = _shift_time(loop["end_ms"], shift_ms)
        _note(stats, "clamped", int(start_clamped) + int(end_clamped))
        number = -1
        if hot_loops and 0 <= loop["index"] <= 7 and loop["index"] not in hot_slots:
            number = loop["index"]
            hot_slots.add(loop["index"])
            _note(stats, "loops_hot")
        elif hot_loops and 0 <= loop["index"] <= 7:
            _note(stats, "loops_blocked")
        else:
            _note(stats, "loops_memory")
        marks.append(_mark(loop["name"], "4", start, end, number, loop["color"]))
    return marks


def tempo_entries(
    beatgrid: Sequence[tags.BeatMarker],
    shift_ms: int = 0,
    stats: MutableMapping[str, int] | None = None,
    *,
    duration_s: float | None = None,
    grid_notes: list[str] | None = None,
) -> list[dict[str, str]]:
    """Turn a Serato beatgrid into rekordbox TEMPO attributes.

    Each marker becomes one TEMPO, including a Serato 5.0 grid with a
    marker at every tempo change, except a marker that cannot be given a
    full beat of room. Inizio is the marker position in seconds. An
    earlier marker stores a beat count; its BPM is that count times 60,
    divided by the seconds until the next marker. The last marker stores
    BPM directly. Metro is 4/4. Battito is the beat in the bar, counting
    from the first marker as a downbeat, so a marker every beat walks
    1, 2, 3, 4. ``shift_ms`` is subtracted from Inizio only. The BPM still
    uses the stored positions. Those positions are not rounded for display
    before the division. A time before 0 is written at 0. A BPM that is
    not positive is left out. A marker whose position is not a finite
    number is left out, and the markers around it are still written. A
    last marker whose BPM is ``NaN`` or infinite is left out and counted
    with those markers.

    A marker whose written BPM leaves less than half a beat before the
    next written marker, or before ``duration_s`` when that length is
    known, is not dropped on its own. It is written one beat earlier when
    that time is still at or after 0 and still before the next event.
    Otherwise it is left out and, when ``grid_notes`` is set, named there
    with its time and BPM. Markers that already have half a beat of room
    stay where they are. BPM values are the ones computed from the stored
    positions, so a marker written earlier still carries its own BPM.

    Args:
        beatgrid: Markers from tags.read_serato_tags. An empty list writes nothing.
        shift_ms: Milliseconds to subtract from each Inizio.
        stats: When set, ``clamped`` counts times written at 0,
            ``grid_markers`` counts TEMPO entries, ``grid_nonfinite``
            counts markers left out for a bad time or BPM, ``grid_shifted``
            counts markers written earlier, and ``grid_unplaced`` counts
            markers left out because one beat would fall outside the track.
        duration_s: Track length in seconds. None does not check the end
            of the track. Zero or a negative length is treated as unknown.
        grid_notes: Sentences for markers that were moved or left out.
            None does not record them.

    Returns:
        Attribute dicts with Inizio, Bpm, Metro, and Battito.
    """
    if not beatgrid:
        return []
    kept: list[tags.BeatMarker] = []
    skipped = 0
    for marker in beatgrid:
        if _finite_position(marker) is None:
            skipped += 1
            continue
        kept.append(marker)
    _note(stats, "grid_nonfinite", skipped)
    if not kept:
        return []
    terminal = _terminal_bpm(kept)
    bpms: list[float | None] = []
    last = len(kept) - 1
    for index, marker in enumerate(kept):
        if index == last and "bpm" in marker:
            bpm = _stored_bpm(marker.get("bpm"))
            if bpm is not None and not math.isfinite(bpm):
                _note(stats, "grid_nonfinite")
                bpm = None
        elif index < last:
            bpm = _segment_bpm(marker, kept[index + 1], terminal)
        else:
            bpm = terminal
        if bpm is not None and math.isfinite(bpm) and bpm > 0:
            bpms.append(bpm)
        else:
            bpms.append(None)
    write_at = _place_tempo_markers(kept, bpms, duration_s, stats, grid_notes)
    entries: list[dict[str, str]] = []
    beats_before = 0
    for index, marker in enumerate(kept):
        placed = write_at[index]
        bpm = bpms[index]
        if placed is not None and bpm is not None:
            inizio_ms, clamped = _shift_time(placed, shift_ms)
            _note(stats, "clamped", 1 if clamped else 0)
            shown = f"{bpm:.2f}"
            if abs(bpm - float(shown)) > 0.0001:
                _note(stats, "bpm_rounded")
            entries.append(
                {
                    "Inizio": _seconds(inizio_ms),
                    "Bpm": shown,
                    "Metro": "4/4",
                    "Battito": str((beats_before % 4) + 1),
                }
            )
        if index < last:
            beats = marker.get("beats")
            if isinstance(beats, int) and not isinstance(beats, bool) and beats > 0:
                beats_before += beats
    _note(stats, "grid_markers", len(entries))
    return entries


def _place_tempo_markers(
    kept: Sequence[tags.BeatMarker],
    bpms: Sequence[float | None],
    duration_s: float | None,
    stats: MutableMapping[str, int] | None,
    grid_notes: list[str] | None,
) -> list[int | None]:
    """Choose a millisecond position for each marker that has a BPM.

    Walks from the end. A marker with less than half a beat before the
    next kept event is moved one beat earlier when that time still lands
    inside the track. Otherwise the marker is omitted and named.

    Args:
        kept: Markers with a finite position, in order.
        bpms: Written BPM for each marker, or None when that marker is omitted.
        duration_s: Track length in seconds, or None when the end is unknown.
        stats: Receives ``grid_shifted`` and ``grid_unplaced``.
        grid_notes: Receives one sentence per moved or omitted marker.

    Returns:
        Milliseconds for each marker, or None when that marker is not written.
        The list is the same length as ``kept``.
    """
    write_at: list[int | None] = [None] * len(kept)
    limit_ms: int | None = None
    if isinstance(duration_s, (int, float)) and not isinstance(duration_s, bool) and duration_s > 0:
        limit_ms = int(round(float(duration_s) * 1000))
    playable = [index for index, bpm in enumerate(bpms) if bpm is not None]
    for index in reversed(playable):
        bpm = bpms[index]
        assert bpm is not None
        pos_ms = int(round(float(kept[index]["position"]) * 1000))
        beat_ms = max(1, int(round(60000.0 / bpm)))
        if limit_ms is None:
            write_at[index] = pos_ms
            limit_ms = pos_ms
            continue
        gap_ms = limit_ms - pos_ms
        if gap_ms * 2 >= beat_ms:
            write_at[index] = pos_ms
            limit_ms = pos_ms
            continue
        candidate_ms = limit_ms - beat_ms
        inside = candidate_ms >= 0 and candidate_ms < limit_ms
        if inside:
            write_at[index] = candidate_ms
            limit_ms = candidate_ms
            _note(stats, "grid_shifted")
            _remember(
                grid_notes,
                (
                    f"Beatgrid marker at {pos_ms / 1000:.3f} s ({bpm:.2f} BPM) was under half a beat "
                    f"from the next marker or the end and was written at {candidate_ms / 1000:.3f} s "
                    "so one beat remains."
                ),
            )
            continue
        _note(stats, "grid_unplaced")
        _remember(
            grid_notes,
            (
                f"Beatgrid marker at {pos_ms / 1000:.3f} s ({bpm:.2f} BPM) was under half a beat "
                "from the next marker or the end, and one beat of separation would fall outside "
                "the track, so it was left out."
            ),
        )
    return write_at


def parse_frozen(raw: str | None) -> frozenset[int] | None:
    """Read which smart crates should be frozen as static playlists.

    Args:
        raw: Query or CLI text. None freezes every smart crate in the
            export. ``none`` freezes none. A comma-separated list freezes
            those crate ids.

    Returns:
        None when every smart crate is frozen. An empty set when none are.
        Otherwise the requested ids.

    Raises:
        library.LibraryError: If the text is not ``none`` or crate ids.
            The status is 400.
    """
    if raw is None:
        return None
    text = raw.strip()
    if text.lower() == "none":
        return frozenset()
    if not text:
        raise library.LibraryError("That request is not valid.")
    ids: list[int] = []
    for part in text.split(","):
        piece = part.strip()
        if not piece.isascii() or not piece.isdigit():
            raise library.LibraryError("That request is not valid.")
        number = int(piece, 10)
        if number > 2**63 - 1:
            raise library.LibraryError("That request is not valid.")
        ids.append(number)
    return frozenset(ids)


def export_rekordbox(
    space: str,
    crate_id: int | None,
    *,
    memory_cues: bool = True,
    hot_loops: bool = False,
    omit_third_party_cues: bool = False,
    key_notation: str = "asis",
    frozen: frozenset[int] | None = None,
    summary: list[dict[str, object]] | None = None,
    codes_out: list[str] | None = None,
    previous: str | None = None,
    changes_only: bool = False,
    never_export: bool = True,
    identity_out: dict[str, object] | None = None,
) -> tuple[str, list[str]]:
    """Build a rekordbox.xml document for one Serato space.

    The collection lists each track that has a path. Crates become a
    playlist tree under ROOT. A crate with subcrates is a folder, and its
    own tracks are a playlist of the same name inside that folder. A crate
    with no subcrates is a playlist. ``crate_id`` None exports the whole
    space. A crate id exports that crate and its subcrates only. The space
    root is not a playlist.

    A smart crate stays an ordinary playlist. ``frozen`` None puts the
    tracks Serato had stored into that playlist. Any other set freezes
    only those ids. A smart crate that is not frozen is an empty playlist.
    Its rules are classified and are not rewritten as another field.

    Args:
        space: Space name. Must be one of library.ALLOWED_SPACES.
        crate_id: Crate to export, including subcrates. None exports the space.
        memory_cues: Whether hot cues were duplicated as memory cues.
        hot_loops: Whether loops were allowed onto free hot cue pads.
        omit_third_party_cues: True leaves identified third-party cues
            out of the XML. False keeps every cue. Default is False.
            The name match is unverified. Unidentified cues stay.
        key_notation: ``asis``, ``camelot``, or ``classical``.
        frozen: Smart-crate ids to freeze. None freezes every smart crate
            in this export.
        summary: When not None, filled with one dict per exported smart crate.
        codes_out: When not None, filled with shared loss codes for the
            situations this report already turns into sentences.
        previous: Absolute path to a collection XML exported from
            rekordbox. When set, and an earlier export is recorded, entries,
            cues, and fields removed or changed in rekordbox since then are
            kept as rekordbox has them (#529). The file is only read.
        changes_only: True keeps only tracks whose exported fields, cues,
            or beatgrid differ from the last recorded export. False is the
            full export. With no previous record, a changes-only document
            lists no tracks.
        never_export: True leaves out tracks on the Never export list.
            False includes them for this one export. The library is not
            changed.
        identity_out: When not None, filled with updated vs added playlist
            counts. Names and folder paths stay stable (#547).

    Returns:
        The XML text, including the declaration and a trailing newline, and
        the loss-report lines. The report names what Rekordbox will not keep.

    Raises:
        library.LibraryError: If the space is not allowed, the crate is not in that space, or the key notation is unknown.
    """
    if key_notation not in _KEY_NOTATIONS:
        raise library.LibraryError("Key notation needs to be as stored, Camelot, or classical.")
    if space not in library.ALLOWED_SPACES:
        raise library.LibraryError("That space is not available here.")
    theirs = None
    if previous:
        try:
            theirs = rekordbox_resync.read_collection(previous)
        except ValueError as exc:
            raise library.LibraryError(str(exc)) from exc
    with closing(library.read_conn()) as conn:
        if crate_id is not None:
            chosen = library.container_in_space(conn, crate_id, space)
            if int(chosen["type"]) == 0:
                crate_id = None
        crates = _load_crates(conn, space)
        root_id = _root_id(conn, space)
        tracks = _load_tracks(conn, space)
        membership = _membership(conn, space)
        import path_forms

        tracks, membership = path_forms.collapse_export(tracks, membership)
        if crate_id is None:
            selected = {crate["id"] for crate in crates}
            roots = [crate for crate in crates if _is_top(crate, root_id, selected)]
        else:
            selected = set(library.descendant_ids(conn, crate_id))
            roots = [crate for crate in crates if crate["id"] == crate_id]
            wanted: set[int] = set()
            for crate in selected:
                wanted.update(membership.get(crate, ()))
            tracks = [row for row in tracks if int(row["id"]) in wanted]
        import local_mirrors
        import never_export as never_export_list

        tracks, membership, streaming_names = local_mirrors.omit_streaming(tracks, membership)
        tracks, membership, never_report = never_export_list.omit_tracks(
            conn, space, tracks, membership, enabled=never_export
        )
        never_lines = never_export_list.report_lines(never_report)
        rule_blobs = _load_rule_blobs(
            conn,
            [
                int(cast(int, crate["id"]))
                for crate in crates
                if int(cast(int, crate["type"])) == 2 and int(cast(int, crate["id"])) in selected
            ],
        )
    present: set[int] = set()
    track_elements: list[ElementTree.Element] = []
    stats: dict[str, int] = {}
    unicode_names: list[str] = []
    unreadable_names: list[str] = []
    invalid_names: list[str] = []
    display_names: list[str] = []
    grid_notes: list[str] = []
    deduped_names: list[str] = []
    trimmed_names: list[str] = []
    omitted_third_party: list[str] = []
    cloud_names: list[str] = []
    folder_cache: dict[str, dict[str, str]] = {}
    stems_cache: dict[Path, list[str]] = {}
    for row in tracks:
        element = _track_element(
            row,
            memory_cues=memory_cues,
            hot_loops=hot_loops,
            omit_third_party_cues=omit_third_party_cues,
            key_notation=key_notation,
            stats=stats,
            unicode_names=unicode_names,
            unreadable_names=unreadable_names,
            invalid_names=invalid_names,
            folder_cache=folder_cache,
            grid_notes=grid_notes,
            deduped_names=deduped_names,
            trimmed_names=trimmed_names,
            omitted_third_party=omitted_third_party,
            stems_cache=stems_cache,
            cloud_names=cloud_names,
        )
        if element is None:
            continue
        track_elements.append(element)
        present.add(int(row["id"]))
    frozen_ids = _frozen_ids(crates, selected, frozen)
    smart_lines, smart_summary = _smart_section(
        crates, selected, membership, present, frozen_ids, rule_blobs
    )
    if summary is not None:
        summary.extend(smart_summary)
    collection = ElementTree.Element("COLLECTION", Entries=str(len(track_elements)))
    collection.extend(track_elements)
    root_node = ElementTree.Element("NODE", Type="0", Name="ROOT")
    for crate in roots:
        if crate["id"] not in selected:
            continue
        root_node.append(
            _crate_node(crate, crates, selected, membership, present, display_names, frozen_ids)
        )
    root_node.set("Count", str(len(list(root_node))))
    playlists = ElementTree.Element("PLAYLISTS")
    playlists.append(root_node)
    document = ElementTree.Element("DJ_PLAYLISTS", Version="1.0.0")
    document.append(
        ElementTree.Element(
            "PRODUCT",
            Name="crateCraft",
            Version=app_config.APP_VERSION,
            Company="crateCraft",
        )
    )
    document.append(collection)
    document.append(playlists)
    resync = rekordbox_resync.apply(
        document, last_written.rekordbox_record() if theirs is not None else None, theirs
    )
    change_lines: list[str] = []
    if changes_only:
        change_lines = _keep_changed_tracks(document)
    body = ElementTree.tostring(document, encoding="unicode")
    xml_text = '<?xml version="1.0" encoding="UTF-8"?>\n' + body + "\n"
    report = _loss_report(
        stats,
        memory_cues,
        hot_loops,
        key_notation,
        unicode_names,
        unreadable_names,
        invalid_names,
        display_names,
        grid_notes,
        deduped_names,
        trimmed_names,
        smart_lines,
        streaming_names,
        cloud_names,
        omit_third_party_cues,
        omitted_third_party,
        filled_lines=_carried_fill_lines(),
    )
    report.extend(never_lines)
    report.extend(rekordbox_resync.report_lines(resync, theirs is not None))
    identity = rekordbox_resync.playlist_identity(
        document, theirs, last_written.rekordbox_record()
    )
    if identity_out is not None:
        identity_out.update(identity)
        # The page shows the translated count. The CLI has no page, so the
        # printed loss report still carries the English sentence.
    else:
        report.extend(rekordbox_resync.identity_lines(identity))
    report.extend(change_lines)
    if codes_out is not None:
        codes_out.extend(
            loss_codes.export_codes(
                missing_file=stats.get("missing_file", 0),
                unicode_names=unicode_names,
                unreadable_names=unreadable_names,
                invalid_names=invalid_names,
            )
        )
    return xml_text, report


def parse_rekordbox(xml_text: str) -> dict[str, object]:
    """Read a DJ_PLAYLISTS document back into tracks and playlist nodes.

    Args:
        xml_text: rekordbox.xml text, with or without an XML declaration.

    Returns:
        A dict with version, tracks, and playlists. Each track has
        track_id, name, artist, album, genre, bpm, key, length, bitrate,
        comments, location, tempos, and marks. playlists is the ROOT node,
        or None when the document has no playlist tree. A node has type,
        name, count, entries, tracks, and children.

    Raises:
        ValueError: If the text is not a DJ_PLAYLISTS document.
    """
    try:
        root = ElementTree.fromstring(xml_text.encode("utf-8"))
    except ElementTree.ParseError as exc:
        raise ValueError("That file is not rekordbox XML.") from exc
    if root.tag != "DJ_PLAYLISTS":
        raise ValueError("That file is not rekordbox XML.")
    tracks: list[dict[str, object]] = []
    collection = root.find("COLLECTION")
    if collection is not None:
        for track in collection.findall("TRACK"):
            tracks.append(
                {
                    "track_id": track.get("TrackID") or "",
                    "name": track.get("Name") or "",
                    "artist": track.get("Artist") or "",
                    "album": track.get("Album") or "",
                    "genre": track.get("Genre") or "",
                    "bpm": track.get("AverageBpm") or "",
                    "key": track.get("Tonality") or "",
                    "length": track.get("TotalTime") or "",
                    "bitrate": track.get("BitRate") or "",
                    "comments": track.get("Comments") or "",
                    "location": track.get("Location") or "",
                    "tempos": [dict(item.attrib) for item in track.findall("TEMPO")],
                    "marks": [dict(item.attrib) for item in track.findall("POSITION_MARK")],
                }
            )
    playlists = None
    playlist_tree = root.find("PLAYLISTS")
    if playlist_tree is not None:
        node = playlist_tree.find("NODE")
        if node is not None:
            playlists = _parse_node(node)
    return {"version": root.get("Version") or "", "tracks": tracks, "playlists": playlists}


IMPORT_FIXTURE_YES = (
    "Our test file shows that when rekordbox asks Import to Collection = Yes, "
    "the key and the comment update and cues, grids, and playlists stay."
)
IMPORT_FIXTURE_NO = (
    "Our test file shows that Import to Collection = No changes nothing. "
    "That result is from a test file, not a live rekordbox run."
)
CHANGES_ONLY_NO_BASELINE = (
    "Changes only: no previous export is recorded. Download the full export first. "
    "This file lists no tracks."
)
CHANGES_ONLY_SCOPE = (
    "Changes only compares track fields, cues, and the beatgrid. "
    "Adding or removing a track in a crate, or renaming a crate, is not a track-field change. "
    "A deleted track is left out of the file."
)


def _keep_changed_tracks(document: ElementTree.Element) -> list[str]:
    """Drop tracks whose fingerprint matches the last recorded export.

    Args:
        document: The full export. Changed in place.

    Returns:
        Report lines for this changes-only file. The full export is not
        modified by this function when it is not called.
    """
    lines = [IMPORT_FIXTURE_YES, IMPORT_FIXTURE_NO, CHANGES_ONLY_SCOPE]
    base = last_written.rekordbox_baseline()
    collection = document.find("COLLECTION")
    if collection is None:
        lines.append(CHANGES_ONLY_NO_BASELINE)
        return lines
    if base is None:
        for track in list(collection.findall("TRACK")):
            collection.remove(track)
        collection.set("Entries", "0")
        _prune_playlists(document.find("PLAYLISTS"), set())
        lines.append(CHANGES_ONLY_NO_BASELINE)
        return lines
    kept_ids: set[str] = set()
    omitted = 0
    for track in list(collection.findall("TRACK")):
        location = track.get("Location") or ""
        key = last_written.path_key(location)
        current = rekordbox_resync.track_fingerprint(track)
        previous = base.prints.get(key)
        if previous is not None and previous == current:
            collection.remove(track)
            omitted += 1
            continue
        track_id = track.get("TrackID")
        if track_id:
            kept_ids.add(track_id)
    collection.set("Entries", str(len(collection.findall("TRACK"))))
    _prune_playlists(document.find("PLAYLISTS"), kept_ids)
    lines.append(
        f"Changes only: {len(kept_ids)} tracks changed since the last export. "
        f"{omitted} unchanged tracks were left out."
    )
    lines.append("The full rekordbox.xml export stays available beside this file.")
    return lines


def _prune_playlists(playlists: ElementTree.Element | None, kept_ids: set[str]) -> None:
    """Drop playlist entries whose track is not in the changes-only collection.

    Args:
        playlists: The ``PLAYLISTS`` element, or None.
        kept_ids: TrackIDs that remain in the collection.
    """
    if playlists is None:
        return
    root = playlists.find("NODE")
    if root is None:
        return
    _prune_node(root, kept_ids)


def _prune_node(node: ElementTree.Element, kept_ids: set[str]) -> None:
    """Keep playlist entries for tracks that stayed in the collection.

    Args:
        node: A playlist or folder ``NODE``.
        kept_ids: TrackIDs that remain.
    """
    for child in list(node):
        if child.tag == "TRACK":
            if (child.get("Key") or "") not in kept_ids:
                node.remove(child)
        elif child.tag == "NODE":
            _prune_node(child, kept_ids)
    if node.get("Type") == "1":
        node.set("Entries", str(len(node.findall("TRACK"))))
    else:
        node.set("Count", str(len(list(node))))


def import_to_collection(
    collection: Mapping[str, object],
    incoming: Mapping[str, object],
    answer: str,
) -> dict[str, object]:
    """Apply the fixture's Import To Collection answer to one modeled collection.

    This records the fixture. It does not run rekordbox.

    Args:
        collection: Modeled collection with ``tracks`` keyed by location.
        incoming: Imported XML fields for those locations.
        answer: ``yes`` or ``no``.

    Returns:
        A new collection. ``no`` returns the same tracks, cues, grids, and
        playlists. ``yes`` updates ``Tonality`` and ``Comments`` and keeps
        cues, grids, and playlists.
    """
    before = json.loads(json.dumps(collection))
    if not isinstance(before, dict):
        raise library.LibraryError("That request is not valid.")
    if answer != "yes":
        return before
    tracks = before.get("tracks")
    incoming_tracks = incoming.get("tracks")
    if not isinstance(tracks, dict) or not isinstance(incoming_tracks, dict):
        return before
    for location, raw in incoming_tracks.items():
        held = tracks.get(location)
        if not isinstance(held, dict) or not isinstance(raw, dict):
            continue
        if "Tonality" in raw:
            held["Tonality"] = raw["Tonality"]
        if "Comments" in raw:
            held["Comments"] = raw["Comments"]
    return before


def _require_export_apps() -> None:
    """Refuse an XML file write while Serato DJ or rekordbox is open.

    Raises:
        library.LibraryError: Status 409. Nothing has been written yet.
    """
    if snapshots.serato_dj_running():
        raise library.LibraryError("Quit Serato DJ first. Nothing was changed.", 409)
    if other_dj.apps_open(["rekordbox"]):
        raise library.LibraryError("Quit rekordbox first. Nothing was changed.", 409)


def _undo_dir(destination: Path) -> Path:
    """Folder that holds the previous bytes of one export path.

    Args:
        destination: Resolved export path.

    Returns:
        A directory beside settings. It is not inside the Serato folder.
    """
    digest = hashlib.sha256(str(destination.resolve()).encode("utf-8")).hexdigest()
    return app_config.config_dir() / "rekordbox-xml-undo" / digest


def _copy_bytes_preserving(source: Path, destination: Path) -> None:
    """Copy one file's bytes without treating the copy as an audio write.

    Latin-1 round-trips every byte, so CRLF and a non-UTF-8 file stay as
    they were. The write is text, which this module is allowed to do.

    Args:
        source: File to read.
        destination: File to replace.
    """
    destination.write_text(
        source.read_bytes().decode("latin-1"),
        encoding="latin-1",
        newline="",
    )


def undo_export(path: Path) -> None:
    """Put back the XML file a previous write replaced, or remove a new file.

    Args:
        path: The export path that was written.

    Raises:
        library.LibraryError: If Serato or rekordbox is open, or no snapshot exists.
    """
    _require_export_apps()
    destination = path.expanduser()
    folder = _undo_dir(destination)
    meta_path = folder / "meta.json"
    if not meta_path.is_file():
        raise library.LibraryError("There is no rekordbox export to undo.")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    previous = folder / "previous.xml"
    if meta.get("existed") is True:
        if not previous.is_file():
            raise library.LibraryError("There is no rekordbox export to undo.")
        _copy_bytes_preserving(previous, destination)
        if destination.read_bytes() != previous.read_bytes():
            raise library.LibraryError("The rekordbox export undo did not read back.")
        return
    if destination.is_file():
        destination.unlink()
    if destination.exists():
        raise library.LibraryError("The rekordbox export undo did not read back.")


def write_export(path: Path, xml_text: str) -> None:
    """Write rekordbox XML to a file, replacing it only after the write finishes.

    Args:
        path: Destination. ``~`` is expanded. A directory is refused.
            ``master.sqlite`` and ``root.sqlite`` are refused.
        xml_text: Document from export_rekordbox.

    Returns:
        None.

    Raises:
        library.LibraryError: If Serato or rekordbox is open, the destination
            is a library database, a directory, a missing folder, or the
            read-back does not match.
        OSError: If the file cannot be written.

    Serato DJ and rekordbox must be quit. An existing file is snapshotted
    beside settings before it is replaced. The bytes are written to a
    temporary file in the destination folder, then moved into place. The
    written file is read back. A mismatch puts the snapshot back. A failed
    write removes the temporary file. Audio files are not opened for writing.
    """
    _require_export_apps()
    destination = path.expanduser()
    if destination.exists() and destination.is_dir():
        raise library.LibraryError("Choose a file for the rekordbox export.")
    _refuse_library_database(destination)
    parent = destination.parent
    if not parent.is_dir():
        raise library.LibraryError("The export folder does not exist.")
    folder = _undo_dir(destination)
    folder.mkdir(parents=True, exist_ok=True)
    existed = destination.is_file()
    previous = folder / "previous.xml"
    if existed:
        _copy_bytes_preserving(destination, previous)
    else:
        previous.unlink(missing_ok=True)
    (folder / "meta.json").write_text(
        json.dumps({"existed": existed, "path": str(destination.resolve())}),
        encoding="utf-8",
    )
    handle = tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        newline="\n",
        dir=parent,
        prefix=".rekordbox-",
        suffix=".xml",
        delete=False,
    )
    temporary = Path(handle.name)
    try:
        handle.write(xml_text)
        handle.close()
        os.replace(temporary, destination)
        if destination.read_bytes() != xml_text.encode("utf-8"):
            undo_export(destination)
            raise library.LibraryError("The rekordbox export did not read back.")
    except Exception:
        handle.close()
        temporary.unlink(missing_ok=True)
        raise
    finally:
        if not handle.closed:
            handle.close()


def main(argv: Sequence[str] | None = None) -> int:
    """Export the Serato library to rekordbox.xml.

    Args:
        argv: Arguments, without the program name. None reads sys.argv.

    Returns:
        0 when the file is written. 1 when the library or the path is refused.
        2 when ``--crate`` is not a number or ``all``.

    The default file is ``rekordbox.xml`` in the current directory. The
    default space is Serato Library and the default crate is the whole space.
    """
    parser = argparse.ArgumentParser(
        prog="rekordbox.py",
        description="Export the Serato library to a rekordbox.xml file (DJ_PLAYLISTS).",
    )
    parser.add_argument(
        "-o",
        "--output",
        default="rekordbox.xml",
        help="XML file to write (default: rekordbox.xml).",
    )
    parser.add_argument(
        "--space",
        default=library.LIBRARY_SPACE,
        help="Serato space name (default: Serato Library).",
    )
    parser.add_argument(
        "--crate",
        default="all",
        help="Crate id to export, including its subcrates, or all (default: all).",
    )
    parser.add_argument(
        "--memory-cues",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Also write each hot cue as a memory cue (default: on).",
    )
    parser.add_argument(
        "--hot-loops",
        action="store_true",
        help="Put a saved loop on a free hot cue pad. Otherwise loops are memory loops.",
    )
    parser.add_argument(
        "--omit-third-party-cues",
        action="store_true",
        help="Leave identified third-party cues out of the XML. Off by default. "
        "The name match is unverified. Unidentified cues stay. "
        "The library and the audio files are not changed.",
    )
    parser.add_argument(
        "--key",
        default="asis",
        choices=_KEY_NOTATIONS,
        help="Key text to write: asis, camelot, or classical (default: asis).",
    )
    parser.add_argument(
        "--frozen",
        default=None,
        help="Smart crate ids to freeze as static playlists, comma-separated, or none. "
        "Default freezes every smart crate.",
    )
    parser.add_argument(
        "--previous",
        default=None,
        help="Collection XML exported from rekordbox. Entries, cues, and fields removed or "
        "changed there since the last export stay as rekordbox has them.",
    )
    parser.add_argument(
        "--changes-only",
        action="store_true",
        help="Write only tracks whose fields changed since the last export. "
        "The default file is rekordbox-changes.xml. The full export stays available.",
    )
    parser.add_argument(
        "--no-never-export",
        action="store_true",
        help="Include tracks on the Never export list for this one export.",
    )
    parser.add_argument(
        "--undo",
        action="store_true",
        help="Put back the XML file the last write of --output replaced.",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)
    output = str(args.output)
    if args.changes_only and output == "rekordbox.xml":
        output = "rekordbox-changes.xml"
    if args.undo:
        try:
            undo_export(Path(output))
        except library.LibraryError as exc:
            print(exc.message, file=sys.stderr)
            return 1
        print(output)
        return 0
    crate_text = str(args.crate)
    if crate_text in {"", "all"}:
        crate_id = None
    else:
        try:
            crate_id = int(crate_text)
        except ValueError:
            print("Crate id needs a number, or all.", file=sys.stderr)
            return 2
    try:
        frozen = parse_frozen(None if args.frozen is None else str(args.frozen))
    except library.LibraryError as exc:
        print(exc.message, file=sys.stderr)
        return 2
    try:
        import session_flush

        session_flush.warn()
        xml_text, report = export_rekordbox(
            str(args.space),
            crate_id,
            memory_cues=bool(args.memory_cues),
            hot_loops=bool(args.hot_loops),
            omit_third_party_cues=bool(args.omit_third_party_cues),
            key_notation=str(args.key),
            frozen=frozen,
            previous=None if args.previous is None else str(args.previous),
            changes_only=bool(args.changes_only),
            never_export=not bool(args.no_never_export),
        )
        write_export(Path(output), xml_text)
        rekordbox_resync.remember(xml_text, changes_only=bool(args.changes_only))
    except library.LibraryError as exc:
        print(exc.message, file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"Could not write the export: {exc.strerror or exc}", file=sys.stderr)
        return 1
    print(output)
    for line in report:
        print(line)
    return 0


def position_ms(text: str) -> int:
    """Read a Rekordbox seconds attribute as whole milliseconds.

    Rekordbox keeps three decimal places. The value is read as a decimal,
    so 1.005 stays 1005 milliseconds.

    Args:
        text: A Start, End, or Inizio attribute.

    Returns:
        The nearest millisecond, half up.
    """
    return int((Decimal(text) * 1000).to_integral_value(rounding=ROUND_HALF_UP))


def filesystem_path(path: str, cache: dict[str, dict[str, str]] | None = None) -> str:
    """Return the path spelling the filesystem uses for one file.

    Rekordbox matches Location by the exact string. macOS stores names in
    NFD, so a Serato path in NFC is rewritten to the directory entry when
    that file is on disk. A missing file keeps the stored spelling.
    ``cache`` stores one directory listing per folder so a crate of many
    files in the same folder is not listed once per track.

    Args:
        path: Absolute or relative filesystem path.
        cache: Optional map from a parent path to names found in that folder.
            None lists the folder on every call.

    Returns:
        The directory entry's path when one name matches under NFC, otherwise ``path``.
    """
    candidate = Path(path)
    parent = candidate.parent
    key = str(parent)
    listing = None if cache is None else cache.get(key)
    if listing is None:
        listing = _folder_index(parent)
        if cache is not None:
            cache[key] = listing
    exact = listing.get("\n" + candidate.name)
    if exact is not None:
        return exact
    folded = listing.get(unicodedata.normalize("NFC", candidate.name))
    if folded is not None:
        return folded
    return path


def mp3_timing(path: str) -> tuple[str, int]:
    """Classify one MP3 and return the cue shift Rekordbox needs.

    The shift is subtracted from Serato's stored milliseconds. It depends
    on the LAME/Xing header of that file, not on a single correction for
    every MP3. Case A has no Xing header and case D has a LAME tag whose
    CRC matches, so both stay at 0. Case B is Xing or Info without a LAME
    tag (Lavc is the usual one) and case C is a LAME tag with a CRC of 0
    or any other CRC that does not match. Those two move 26 ms earlier.
    A file that is not an MP3, or an MP3 with no readable frame, stays at 0.

    Args:
        path: Filesystem path of one audio file.

    Returns:
        A case label (``A``, ``B``, ``C``, ``D``, ``unread``, or ``skip``)
        and the milliseconds to subtract.
    """
    if Path(path).suffix.lower() != ".mp3":
        return "skip", 0
    try:
        with Path(path).open("rb") as handle:
            return _mp3_timing_handle(handle)
    except OSError:
        return "unread", 0


def _folder_index(parent: Path) -> dict[str, str]:
    """Index one folder by exact name and by NFC name.

    Args:
        parent: Directory to list. A missing directory yields an empty index.

    Returns:
        Map keys are ``\\n`` plus the exact name, or the NFC name. Values are paths.
    """
    found: dict[str, str] = {}
    if not parent.is_dir():
        return found
    try:
        entries = list(parent.iterdir())
    except OSError:
        return found
    for entry in entries:
        found.setdefault("\n" + entry.name, str(entry))
        found.setdefault(unicodedata.normalize("NFC", entry.name), str(entry))
    return found


def _mp3_timing_handle(handle: object) -> tuple[str, int]:
    """Classify an open MP3 from the frame that follows its ID3 tag.

    Args:
        handle: A binary file positioned anywhere. It is seeked to the start.

    Returns:
        The same pair ``mp3_timing`` returns.
    """
    window = _mp3_header_window(handle)
    frame_at = _mpeg_frame_at(window)
    if frame_at is None:
        return "unread", 0
    header = _mpeg_header(window[frame_at:frame_at + 4])
    if header is None:
        return "unread", 0
    xing_at = frame_at + header
    if xing_at + 8 > len(window) or window[xing_at:xing_at + 4] not in {b"Xing", b"Info"}:
        return "A", 0
    return _xing_case(window, frame_at, xing_at)


def _mp3_header_window(handle: object) -> bytes:
    """Read the first MPEG frame after an ID3 tag.

    The tag size is the synchsafe length in the ID3 header. A footer flag
    adds ten more bytes. About 4 KB after that point holds the Xing or
    Info header, even when the tag itself is a megabyte of artwork.

    Args:
        handle: A binary file. It must support seek and read.

    Returns:
        The bytes at the start of the audio, or an empty string when the
        header cannot be read.
    """
    reader = cast("object", handle)
    seek = getattr(reader, "seek")
    read = getattr(reader, "read")
    seek(0)
    header = read(10)
    start = 0
    if isinstance(header, bytes) and len(header) >= 10 and header[:3] == b"ID3":
        size = 0
        for byte in header[6:10]:
            size = (size << 7) | (byte & 0x7F)
        footer = 10 if header[5] & 0x10 else 0
        start = 10 + size + footer
    seek(start)
    chunk = read(4096)
    return chunk if isinstance(chunk, bytes) else b""


def _inspect_audio(path: str, on_disk: bool) -> tuple[tags.SeratoTags, tuple[str, int]]:
    """Read Serato tags and the MP3 timing case in one open.

    Args:
        path: Filesystem path.
        on_disk: False skips the open and returns an empty tag result.

    Returns:
        Parsed tags, and the MP3 timing pair. A file that is not an MP3
        is ``skip`` with a shift of 0. A file that cannot be opened,
        including a path ``Path.stat`` rejects with ``ValueError``, is
        ``unreadable`` with a shift of 0.
    """
    if not on_disk:
        return tags.serato_tags_from_regions(b""), ("skip", 0)
    try:
        file = Path(path)
        size = file.stat().st_size
        with file.open("rb") as handle:
            head = handle.read(min(size, 2_000_000))
            tail = b""
            if size > 2_000_000:
                handle.seek(max(0, size - 512_000))
                tail = handle.read(512_000)
            timing = ("skip", 0)
            if file.suffix.lower() == ".mp3":
                timing = _mp3_timing_handle(handle)
    except (OSError, ValueError):
        return tags.serato_tags_from_regions(b""), ("unreadable", 0)
    return tags.serato_tags_from_regions(head, tail), timing


def _file_label(portable: str) -> str:
    """Return a file name that can be printed when the path will not encode.

    Args:
        portable: Stored path, which may contain a lone surrogate or a NUL.

    Returns:
        The last path segment. A NUL is replaced so the rest of the name
        stays visible. Characters that cannot be encoded are replaced too.
    """
    text = portable.replace("\x00", "\ufffd").replace("\\", "/")
    name = text.rsplit("/", 1)[-1]
    safe = name.encode("utf-8", "replace").decode("utf-8")
    return safe or "a track"


def _track_colour(value: object) -> str | None:
    """Format a Serato track color for the Rekordbox Colour attribute.

    Args:
        value: Integer color from the asset row, or None. White is Serato's
            empty color and is not written.

    Returns:
        ``0xRRGGBB``, the form in Rekordbox's XML list, or None when there is no color.
    """
    if value is None or value == "":
        return None
    try:
        color = int(cast(int, value))
    except (TypeError, ValueError):
        return None
    if color < 0 or color > 0xFFFFFF or color == 0xFFFFFF:
        return None
    return f"0x{color:06X}"


def notation_key(stored: str, notation: str) -> tuple[str, str]:
    """Rewrite a musical key into the notation Rekordbox should show.

    Args:
        stored: The key text from Serato. Empty stays empty.
        notation: ``asis``, ``camelot``, or ``classical``.

    Returns:
        The text to write, and a status of ``asis``, ``converted``, or
        ``unrecognized``. An empty key is ``asis``.

    Raises:
        library.LibraryError: If notation is not one of the three names.
    """
    if notation not in _KEY_NOTATIONS:
        raise library.LibraryError("Key notation needs to be as stored, Camelot, or classical.")
    text = stored.strip()
    if not text or notation == "asis":
        return stored, "asis"
    camelot = _as_camelot(text)
    if camelot is None:
        return stored, "unrecognized"
    if notation == "camelot":
        return camelot, "converted" if camelot != text else "asis"
    classical = _CAMELOT_CLASSICAL[camelot]
    return classical, "converted" if classical != text else "asis"


def _as_camelot(text: str) -> str | None:
    """Map one key name onto a Camelot code.

    Args:
        text: A Camelot code or a classical name such as ``Am`` or ``A minor``.

    Returns:
        A code such as ``8A``, or None when the name is not recognized.
    """
    compact = text.strip().replace(" ", "")
    camelot = compact.upper()
    if camelot in _CAMELOT_CLASSICAL:
        return camelot
    minor = compact.lower().endswith("minor") or compact.lower().endswith("min")
    base = compact
    for suffix in ("minor", "min", "m"):
        if base.lower().endswith(suffix) and len(base) > len(suffix):
            base = base[: -len(suffix)]
            minor = True
            break
    base = base[:1].upper() + base[1:]
    if minor:
        return _CLASSICAL_CAMELOT.get(f"{base}m")
    return _CLASSICAL_CAMELOT.get(base)


def name_may_not_display(text: str) -> bool:
    """Return whether a crate name uses a character a player may not show.

    Latin letters, including accented Latin, are treated as displayable.
    An emoji, a symbol in the emoji blocks, or a letter outside the Latin
    blocks is not. The name itself is not changed.

    Args:
        text: Crate name after XML-illegal characters have been removed.

    Returns:
        True when the export should name this crate in the loss report.
    """
    for char in text:
        code = ord(char)
        category = unicodedata.category(char)
        if category.startswith("L") and not _latin_letter(code):
            return True
        if code > 0xFFFF and category == "So":
            return True
        if category == "So" and (
            0x2300 <= code <= 0x23FF or 0x2600 <= code <= 0x27BF or 0x2B00 <= code <= 0x2BFF
        ):
            return True
        if code in {0x200D, 0x20E3, 0xFE0F}:
            return True
    return False


def _latin_letter(code: int) -> bool:
    """Return whether a code point is a Latin letter.

    Args:
        code: Unicode code point.

    Returns:
        True for Basic Latin, Latin-1, and the Latin Extended blocks.
    """
    return (
        0x0041 <= code <= 0x005A
        or 0x0061 <= code <= 0x007A
        or 0x00C0 <= code <= 0x00D6
        or 0x00D8 <= code <= 0x00F6
        or 0x00F8 <= code <= 0x024F
        or 0x1E00 <= code <= 0x1EFF
        or 0x2C60 <= code <= 0x2C7F
        or 0xA720 <= code <= 0xA7FF
        or 0xAB30 <= code <= 0xAB6F
    )


def _cue_label(name: str) -> str:
    """Return the cue name to print in the loss report.

    Args:
        name: Cue name from Markers2.

    Returns:
        The name without XML-illegal characters, or ``unnamed cue``.
    """
    text = _xml_text(name).strip()
    return text or "unnamed cue"


def _prefer_cue(candidate: tags.Cue, current: tags.Cue) -> bool:
    """Return whether a duplicate cue should replace the one already kept.

    Args:
        candidate: Cue at the same position that was seen later.
        current: Cue already kept at that position.

    Returns:
        True when the candidate is a hot cue and the current cue is not,
        or when both are hot cues and the candidate's pad index is lower.
    """
    candidate_hot = 0 <= candidate["index"] <= 7
    current_hot = 0 <= current["index"] <= 7
    if candidate_hot != current_hot:
        return candidate_hot
    return candidate["index"] < current["index"]


def _remember(bucket: list[str] | None, text: str) -> None:
    """Append one loss-report name when the caller asked for the list.

    Args:
        bucket: Destination list. None discards the name.
        text: Name or sentence to keep.

    Returns:
        None.
    """
    if bucket is not None:
        bucket.append(text)


def _name_list(names: Sequence[str]) -> tuple[str, str]:
    """Format up to 20 names for one loss-report sentence.

    Args:
        names: Names already collected for this export.

    Returns:
        The joined names, and a suffix when more than 20 were collected.
    """
    shown = ", ".join(names[:20])
    extra = f" and {len(names) - 20} more" if len(names) > 20 else ""
    return shown, extra


def _note(stats: MutableMapping[str, int] | None, key: str, amount: int = 1) -> None:
    """Add a count to a loss-report map.

    Args:
        stats: Counter map. None does nothing.
        key: Counter name.
        amount: How much to add. 0 leaves the map unchanged.
    """
    if stats is None or amount == 0:
        return
    stats[key] = stats.get(key, 0) + amount


def _shift_time(stored_ms: int, shift_ms: int) -> tuple[int, bool]:
    """Subtract a timing correction and clamp at zero.

    Args:
        stored_ms: Position from the Serato tag, in milliseconds.
        shift_ms: Milliseconds to subtract.

    Returns:
        The written millisecond and True when a positive time was clamped.
    """
    adjusted = int(stored_ms) - int(shift_ms)
    if adjusted < 0:
        return 0, int(stored_ms) > 0
    return adjusted, False


def _seconds(milliseconds: int) -> str:
    """Format whole milliseconds as Rekordbox seconds.

    Args:
        milliseconds: A time that is already on the millisecond grid.

    Returns:
        Three decimal places, such as ``1.005``.
    """
    whole, frac = divmod(max(0, int(milliseconds)), 1000)
    return f"{whole}.{frac:03d}"


def _crc16_lame(data: bytes) -> int:
    """Compute the CRC-16 LAME stores in an Info tag.

    Args:
        data: Bytes from the start of the MPEG frame up to the CRC field.

    Returns:
        The 16-bit CRC. The polynomial is the reflected form of 0x8005.
    """
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if crc & 1:
                crc = (crc >> 1) ^ 0xA001
            else:
                crc >>= 1
        crc &= 0xFFFF
    return crc


def _mpeg_frame_at(blob: bytes) -> int | None:
    """Find the first MPEG audio frame after an optional ID3 tag.

    Args:
        blob: The start of an audio file.

    Returns:
        The index of the frame header, or None when none is found.
    """
    pos = 0
    if blob.startswith(b"ID3") and len(blob) >= 10:
        size = 0
        for byte in blob[6:10]:
            size = (size << 7) | (byte & 0x7F)
        pos = 10 + size
    limit = min(len(blob) - 4, pos + 262144)
    while pos < limit:
        if blob[pos] == 0xFF and _mpeg_header(blob[pos:pos + 4]) is not None:
            return pos
        pos += 1
    return None


def _mpeg_header(word: bytes) -> int | None:
    """Return the byte offset of a Xing tag inside one MPEG frame.

    Args:
        word: Four header bytes.

    Returns:
        How many bytes from the header to the Xing or Info tag, or None
        when the word is not an MPEG Layer III header.
    """
    if len(word) < 4 or word[0] != 0xFF or word[1] & 0xE0 != 0xE0:
        return None
    version_id = (word[1] >> 3) & 0x03
    layer = (word[1] >> 1) & 0x03
    bitrate_idx = (word[2] >> 4) & 0x0F
    sample_idx = (word[2] >> 2) & 0x03
    if version_id == 1 or layer != 1 or bitrate_idx in {0, 0x0F} or sample_idx == 3:
        return None
    channel = (word[3] >> 6) & 0x03
    if version_id == 3:
        side = 17 if channel == 3 else 32
    else:
        side = 9 if channel == 3 else 17
    return 4 + side


def _xing_case(blob: bytes, frame_at: int, xing_at: int) -> tuple[str, int]:
    """Classify a Xing or Info tag as LAME case B, C, or D.

    Args:
        blob: File bytes that contain the frame.
        frame_at: Index of the MPEG header.
        xing_at: Index of the Xing or Info magic.

    Returns:
        The case label and the milliseconds to subtract.
    """
    if xing_at + 8 > len(blob):
        return "unread", 0
    flags = int.from_bytes(blob[xing_at + 4:xing_at + 8], "big")
    pos = xing_at + 8
    if flags & 0x01:
        pos += 4
    if flags & 0x02:
        pos += 4
    if flags & 0x04:
        pos += 100
    if flags & 0x08:
        pos += 4
    if pos + 9 > len(blob):
        return "unread", 0
    encoder = blob[pos:pos + 9].lower()
    if not encoder.startswith(b"lame"):
        return "B", _MP3_SHIFT_MS
    crc_at = pos + 34
    if crc_at + 2 > len(blob):
        return "C", _MP3_SHIFT_MS
    stored = int.from_bytes(blob[crc_at:crc_at + 2], "big")
    if stored == 0 or stored != _crc16_lame(blob[frame_at:crc_at]):
        return "C", _MP3_SHIFT_MS
    return "D", 0


def _carried_fill_lines() -> list[str]:
    """Return provenance lines for values crateCraft filled before this export.

    Returns:
        ``filled from X`` sentences. A missing store or an unreadable
        library returns an empty list so the export still finishes.
    """
    try:
        import carried_tags

        return carried_tags.export_lines()
    except Exception:
        return []


def _loss_report(
    stats: Mapping[str, int],
    memory_cues: bool,
    hot_loops: bool,
    key_notation: str,
    unicode_names: Sequence[str] = (),
    unreadable_names: Sequence[str] = (),
    invalid_names: Sequence[str] = (),
    display_names: Sequence[str] = (),
    grid_notes: Sequence[str] = (),
    deduped_names: Sequence[str] = (),
    trimmed_names: Sequence[str] = (),
    smart_lines: Sequence[str] = (),
    streaming_names: Sequence[str] = (),
    cloud_names: Sequence[str] = (),
    omit_third_party_cues: bool = False,
    omitted_third_party: Sequence[str] = (),
    filled_lines: Sequence[str] = (),
) -> list[str]:
    """Build the lines that say what this export cannot carry into Rekordbox.

    Args:
        stats: Counters from the track loop.
        memory_cues: Whether hot cues were duplicated as memory cues.
        hot_loops: Whether loops were allowed onto free hot cue pads.
        key_notation: The key notation that was requested.
        unicode_names: File names whose paths could not be encoded.
        unreadable_names: File names that were on disk but could not be opened.
        invalid_names: File names whose paths contain a null character.
        display_names: Crate names kept as written that a player may not display.
        grid_notes: Tempo markers that were moved or left out.
        deduped_names: Cues kept once because another cue was at the same
            millisecond.
        trimmed_names: Memory cues left out by the memory-cue cap.
        smart_lines: Per-crate smart-rule lines. They follow the sentence
            that says smart-crate rules are not copied.
        streaming_names: Streaming tracks left out of this export.
        cloud_names: Cloud-only tracks left out of this export.
        omit_third_party_cues: True when identified third-party cues were
            left out of the XML. False leaves the report as it was.
        omitted_third_party: Names of cues left out by that option.
        filled_lines: ``filled from X`` lines for BPM, key, or cues
            crateCraft carried onto a track. Empty leaves the report as it was.

    Returns:
        One sentence per line. The import warning is always first.
    """
    lines = [
        "Rekordbox 5.6.1 and later leaves tracks that are already in the collection unchanged.",
        "Overwrite them from the rekordbox xml list: select all, right-click, Import to Collection, and answer Yes to load information from imported library.",
        "That replaces cues, the beatgrid, and tags. A cue that exists only in Rekordbox is removed.",
    ]
    omitted = stats.get("omitted", 0)
    if omitted:
        lines.append(f"{omitted} tracks had no path and were left out.")
    if streaming_names:
        shown, extra = _name_list(streaming_names)
        lines.append(f"{len(streaming_names)} streaming tracks were left out: {shown}{extra}.")
    if cloud_names:
        shown, extra = _name_list(cloud_names)
        lines.append(f"{len(cloud_names)} cloud-only tracks were left out: {shown}{extra}.")
    if omit_third_party_cues:
        lines.append(
            "Leave third-party cues out is on. Identification by cue name is unverified. "
            "A cue whose name does not match stays in the file. "
            "The library and the audio files were not changed."
        )
        if omitted_third_party:
            shown, extra = _name_list(omitted_third_party)
            lines.append(
                f"{len(omitted_third_party)} third-party cues were left out of this export: "
                f"{shown}{extra}."
            )
    missing = stats.get("missing_file", 0)
    if missing:
        lines.append(f"{missing} tracks were not on disk, so the path spelling was left as Serato stored it.")
    flips = stats.get("flips", 0)
    if flips:
        lines.append(f"{flips} flips were left out. Rekordbox has no flip markers.")
    with_stems = stats.get("stems", 0)
    if with_stems:
        lines.append(
            f"{with_stems} tracks have Serato stems. Stems are not carried to Rekordbox; "
            "only the full track is exported."
        )
    if stats.get("marks_written"):
        lines.append("Cue colors are written as red, green, and blue. Rekordbox may snap them to its palette.")
    long_names = stats.get("long_cue_names", 0)
    if long_names:
        lines.append(
            f"{long_names} cue names are longer than 20 characters. A CDJ shows only the start of the name."
        )
    else:
        lines.append("A CDJ shows only about the first 20 characters of a cue name.")
    if deduped_names:
        shown, extra = _name_list(deduped_names)
        lines.append(
            f"{len(deduped_names)} cues at the same time as another cue were kept once: {shown}{extra}."
        )
    if trimmed_names:
        shown, extra = _name_list(trimmed_names)
        lines.append(
            f"{len(trimmed_names)} memory cues were left out. "
            f"Rekordbox keeps {MEMORY_CUE_CAP} memory cues: {shown}{extra}."
        )
    if memory_cues and stats.get("memory_cues"):
        lines.append(f"{stats['memory_cues']} hot cues were also written as memory cues.")
    elif not memory_cues:
        lines.append("Hot cues were not copied to memory cues. Some CDJ screens only list memory cues.")
    memory_only = stats.get("memory_only", 0)
    if memory_only:
        lines.append(f"{memory_only} cues outside slots 0-7 were written only as memory cues.")
    if stats.get("loops_memory") and not hot_loops:
        lines.append(
            f"{stats['loops_memory']} saved loops were written as memory loops so they do not take a hot cue slot."
        )
    if stats.get("loops_hot"):
        lines.append(f"{stats['loops_hot']} saved loops were written on a free hot cue slot.")
    if stats.get("loops_blocked"):
        lines.append(
            f"{stats['loops_blocked']} saved loops stayed memory loops because that slot already has a hot cue."
        )
    if stats.get("mp3_shift"):
        lines.append(
            f"{stats['mp3_shift']} MP3s were moved 26 ms earlier to match Rekordbox (LAME/Xing case B or C)."
        )
    if stats.get("mp3_kept"):
        lines.append(f"{stats['mp3_kept']} MP3s kept their cue times (LAME/Xing case A or a valid LAME CRC).")
    if stats.get("mp3_unread"):
        lines.append(f"{stats['mp3_unread']} MP3s had no readable MPEG frame, so no timing correction was applied.")
    if stats.get("clamped"):
        lines.append(
            f"{stats['clamped']} cue or grid times fell before 0 after the MP3 correction and were written at the start."
        )
    if stats.get("grid_unsupported"):
        lines.append(f"{stats['grid_unsupported']} beatgrids could not be read and were left out.")
    if stats.get("grid_nonfinite"):
        lines.append(
            f"{stats['grid_nonfinite']} beatgrid markers had a time or a BPM that is not a real number and were left out."
        )
    if stats.get("grid_dynamic"):
        lines.append(
            f"{stats['grid_dynamic']} tracks have a beatgrid with more than one marker. "
            "Each marker is a TEMPO entry. The first marker is treated as a downbeat. "
            "If it is not a downbeat, the bars in Rekordbox are shifted."
        )
    if grid_notes:
        lines.extend(grid_notes[:20])
        if len(grid_notes) > 20:
            lines.append(
                f"{len(grid_notes) - 20} more beatgrid markers were under half a beat "
                "from the next marker or the end."
            )
    if stats.get("bpm_rounded") or stats.get("grid_dynamic"):
        lines.append("TEMPO BPM values are written to two decimal places, so a grid can drift.")
    if unicode_names:
        shown = ", ".join(unicode_names[:20])
        extra = f" and {len(unicode_names) - 20} more" if len(unicode_names) > 20 else ""
        lines.append(
            f"{len(unicode_names)} tracks had a path that could not be encoded and were left out: {shown}{extra}."
        )
    if unreadable_names:
        shown = ", ".join(unreadable_names[:20])
        extra = f" and {len(unreadable_names) - 20} more" if len(unreadable_names) > 20 else ""
        lines.append(
            f"{len(unreadable_names)} tracks could not be read and were exported without their cue points: {shown}{extra}."
        )
    if invalid_names:
        shown = ", ".join(invalid_names[:20])
        extra = f" and {len(invalid_names) - 20} more" if len(invalid_names) > 20 else ""
        lines.append(
            f"{len(invalid_names)} tracks had a path containing a null character "
            f"and were exported as missing files, without cue points: {shown}{extra}."
        )
    if display_names:
        shown, extra = _name_list(display_names)
        lines.append(
            f"{len(display_names)} crate names were kept, and use an emoji, a symbol, "
            f"or a non-Latin script a player may not display: {shown}{extra}."
        )
    lines.append(
        "Track color is written as Colour in the form 0xRRGGBB. "
        "Rekordbox's palette is eight colors, so another value may be ignored."
    )
    lines.append("Beatgrid lock, replay gain, overview waveforms, stems, and play history are not copied.")
    lines.append("Smart crates are ordinary playlists in this file. Their rules are not copied.")
    lines.extend(smart_lines)
    if key_notation == "asis":
        lines.append("Musical key is the text Serato stores. It was not translated between Camelot and classical.")
    elif key_notation == "camelot":
        lines.append("Musical key was written as Camelot.")
    else:
        lines.append("Musical key was written as classical names.")
    unrecognized = stats.get("key_unrecognized", 0)
    if unrecognized and key_notation != "asis":
        lines.append(f"{unrecognized} keys were left unchanged because they were not Camelot or a classical name.")
    if filled_lines:
        lines.extend(filled_lines)
    wav_keys = stats.get("wav_key_xml", 0)
    if wav_keys:
        lines.append(f"{wav_keys} WAV tracks: key comes from the XML, not the file tag.")
        lines.append(
            "WAV files are not rewritten to fix a key tag. "
            "A documented rekordbox 7.2.19 test did not read key tags from WAV files. "
            "This export did not run rekordbox 7.3, so that warning stays. "
            "Import the XML, or write optional AIFF copies on the stick. "
            "The WAV masters stay as they are."
        )
    return lines


# Carry-over rows for the export dialog. Each id is a fact the XML writer
# already implements. The page translates the id. ``carries`` is ``yes``,
# ``partial``, or ``no``.
_CARRY_ROWS: tuple[tuple[str, str], ...] = (
    ("crates", "yes"),
    ("hot_cues", "yes"),
    ("memory_cues", "partial"),
    ("loops", "yes"),
    ("beatgrid", "partial"),
    ("key", "yes"),
    ("color", "partial"),
    ("cue_colors", "partial"),
    ("cue_names", "partial"),
    ("wav_key", "partial"),
    ("flips", "no"),
    ("stems", "no"),
    ("analysis", "no"),
    ("smart_rules", "no"),
    ("streaming", "no"),
    ("cloud", "no"),
    ("usb", "no"),
)


def carry_over_table(*, memory_cues: bool = True, hot_loops: bool = False) -> list[dict[str, str]]:
    """Return what this XML export carries into rekordbox.

    The rows follow the writer in this module. Memory cues stay partial
    when the option is off, and loops stay partial when hot loops are off.
    USB Device Library and OneLibrary are not written.

    Args:
        memory_cues: Whether hot cues are also written as memory cues.
        hot_loops: Whether loops may take a free hot-cue pad.

    Returns:
        One dict per row: ``id``, ``carries`` (``yes``, ``partial``, or
        ``no``).
    """
    rows: list[dict[str, str]] = []
    for item_id, carries in _CARRY_ROWS:
        status = carries
        if item_id == "memory_cues" and not memory_cues:
            status = "no"
        if item_id == "loops" and not hot_loops:
            status = "partial"
        rows.append({"id": item_id, "carries": status})
    return rows


def onelibrary_warning() -> dict[str, object]:
    """Name the OneLibrary players and the rekordbox convert step.

    The player list is ``stick_health.ONELIBRARY_PLAYERS``, taken from
    ``docs/onelibrary.md``. crateCraft does not write OneLibrary. The
    convert step is import ``rekordbox.xml`` in rekordbox, then export
    the USB from rekordbox.

    Returns:
        ``players``, ``verified`` false, and ``convert`` true.
    """
    return {
        "players": list(stick_health.ONELIBRARY_PLAYERS),
        "verified": False,
        "convert": True,
        "writes_onelibrary": False,
    }


def _xml_text(value: str) -> str:
    """Remove characters XML 1.0 cannot store in a document.

    Args:
        value: Text that may contain control characters or unpaired surrogates.

    Returns:
        The same text without C0 controls other than tab, newline, and
        carriage return, and without unpaired surrogates.
    """
    return _ILLEGAL_XML.sub("", value)


def _mark(
    name: str,
    kind: str,
    start_ms: int,
    end_ms: int | None,
    index: int,
    color: str | None,
) -> dict[str, str]:
    """Build one POSITION_MARK attribute dict.

    Args:
        name: Cue or loop name.
        kind: ``0`` for a cue, ``1`` for a loop.
        start_ms: Start time in milliseconds.
        end_ms: End time in milliseconds. None omits End.
        index: Serato hot-cue or loop index.
        color: ``#RRGGBB``, or None for white.

    Returns:
        Attributes Name, Type, Start, Num, Red, Green, and Blue. Loops also have End.
    """
    red, green, blue = _rgb(color)
    attrs = {
        "Name": _xml_text(name),
        "Type": kind,
        "Start": _seconds(start_ms),
        "Num": _num(index),
        "Red": red,
        "Green": green,
        "Blue": blue,
    }
    if end_ms is not None:
        attrs["End"] = _seconds(end_ms)
    return attrs


def _num(index: int) -> str:
    """Map a Serato marker index onto a rekordbox Num.

    Args:
        index: Marker index from Markers2.

    Returns:
        The index as text when it is 0 through 7. Otherwise ``-1``.
    """
    if 0 <= index <= 7:
        return str(index)
    return "-1"


def _rgb(color: str | None) -> tuple[str, str, str]:
    """Split a ``#RRGGBB`` color into rekordbox channel values.

    Args:
        color: CSS hex color from the tag parser, or None.

    Returns:
        Red, green, and blue as decimal strings from 0 to 255. A missing
        or unreadable color is white.
    """
    if not color or len(color) != 7 or not color.startswith("#"):
        return "255", "255", "255"
    try:
        return (
            str(int(color[1:3], 16)),
            str(int(color[3:5], 16)),
            str(int(color[5:7], 16)),
        )
    except ValueError:
        return "255", "255", "255"


def _finite_position(marker: tags.BeatMarker) -> float | None:
    """Return a beatgrid position that can be written as a time.

    Args:
        marker: One marker from the BeatGrid parser.

    Returns:
        The position in seconds, or None when it is missing or not finite.
        ``NaN`` and infinities are None. The export skips those markers.
    """
    raw = marker.get("position")
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    value = float(raw)
    if not math.isfinite(value):
        return None
    return value


def _stored_bpm(value: object) -> float | None:
    """Read a BPM stored on one beatgrid marker.

    Args:
        value: The marker's ``bpm`` field.

    Returns:
        The number, including ``NaN`` and infinities, or None when the
        field is not a number. The caller counts a non-finite value.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _terminal_bpm(beatgrid: Sequence[tags.BeatMarker]) -> float | None:
    """Return the BPM stored on the last beatgrid marker.

    Args:
        beatgrid: Markers from the BeatGrid parser.

    Returns:
        A positive finite BPM, or None when the last marker has none.
        ``NaN`` and infinities are skipped so they are not copied onto
        an earlier marker.
    """
    for marker in reversed(beatgrid):
        bpm = _stored_bpm(marker.get("bpm"))
        if bpm is not None and math.isfinite(bpm) and bpm > 0:
            return bpm
    return None


def _segment_bpm(
    marker: tags.BeatMarker,
    nxt: tags.BeatMarker,
    fallback: float | None,
) -> float | None:
    """Compute the BPM of one beatgrid span.

    Args:
        marker: Earlier marker. It stores a beat count.
        nxt: The next marker. Its position ends the span.
        fallback: BPM to use when the span cannot be divided.

    Returns:
        Beats times 60 divided by the span in seconds, or the fallback.
    """
    beats = marker.get("beats")
    if not isinstance(beats, int) or isinstance(beats, bool) or beats <= 0:
        return fallback
    span = float(nxt["position"]) - float(marker["position"])
    if span <= 0:
        return fallback
    bpm = beats * 60.0 / span
    if not math.isfinite(bpm) or bpm <= 0 or bpm > 999:
        return fallback
    return bpm


def _cell(row: Mapping[str, object], name: str) -> object:
    """Read one column from a track row.

    Args:
        row: Asset columns copied out of the database.
        name: Column name.

    Returns:
        The stored value, or None when the column is absent.
    """
    return row.get(name)


def _text(row: Mapping[str, object], name: str) -> str:
    """Read one text column and strip characters XML cannot store.

    Args:
        row: Asset columns.
        name: Column name.

    Returns:
        The text, or an empty string when the column is empty.
    """
    value = _cell(row, name)
    if value is None:
        return ""
    return _xml_text(str(value))


def _bitrate(value: object) -> str:
    """Convert a Serato bit rate in bits per second to kilobits per second.

    Args:
        value: ``file_bit_rate``, or None.

    Returns:
        The nearest whole kilobit rate, or ``0`` when the value is missing.
    """
    if value is None or value == "":
        return "0"
    try:
        bps = float(cast(float, value))
    except (TypeError, ValueError):
        return "0"
    if not math.isfinite(bps) or bps <= 0:
        return "0"
    return str(int(round(bps / 1000)))


def _total_time(value: object) -> str:
    """Convert length in milliseconds to whole seconds.

    Args:
        value: ``length_ms``, or None.

    Returns:
        Whole seconds, or ``0`` when the length is missing.
    """
    if value is None or value == "":
        return "0"
    try:
        milliseconds = int(cast(int, value))
    except (TypeError, ValueError):
        return "0"
    if milliseconds < 0:
        return "0"
    return str(milliseconds // 1000)


def _average_bpm(row: Mapping[str, object], beatgrid: Sequence[tags.BeatMarker]) -> str:
    """Choose the AverageBpm value for one track.

    Args:
        row: Asset columns. ``bpm`` is the library tempo.
        beatgrid: Markers from the audio file.

    Returns:
        A tempo with two decimal places. The library BPM wins when it is
        positive. Otherwise the last beatgrid BPM is used. Otherwise ``0.00``.
    """
    raw = _cell(row, "bpm")
    if isinstance(raw, (int, float)) and not isinstance(raw, bool) and raw > 0:
        return f"{float(raw):.2f}"
    fallback = _terminal_bpm(beatgrid)
    if fallback is None:
        return "0.00"
    return f"{fallback:.2f}"


def wav_path(path: str) -> bool:
    """Return whether this path is a WAV file.

    Windows separators are treated as slashes. ``.wav`` and ``.wave``
    count. The check does not open the file.

    Args:
        path: Filesystem path or stored portable id.

    Returns:
        True when the suffix is a WAV suffix.
    """
    try:
        suffix = Path(path.replace("\\", "/")).suffix.lower()
    except ValueError:
        return False
    return suffix in _WAV_SUFFIXES


def _kind(path: str, row: Mapping[str, object]) -> str:
    """Choose the rekordbox Kind label for one file.

    Args:
        path: Filesystem path used for the extension.
        row: Asset columns. ``format`` is used when the extension is unknown.

    Returns:
        A label such as ``MP3 File``. A raw ``.aac`` file is ``AAC File``.
        An ``.m4a`` file is ``M4A File``. The stored format is used when
        the extension is unknown, or ``Unknown`` when that is empty too.
    """
    try:
        suffix = Path(path.replace("\\", "/")).suffix.lower()
    except ValueError:
        suffix = ""
    if suffix in _KINDS:
        return _KINDS[suffix]
    stored = _text(row, "format") or _text(row, "type")
    return stored or "Unknown"


def _date_added(value: object) -> str:
    """Format a Serato added time as a calendar date.

    Args:
        value: Unix timestamp, or None.

    Returns:
        ``YYYY-MM-DD`` in UTC, or an empty string when the time is missing.
    """
    if value is None or value == "":
        return ""
    try:
        stamp = int(cast(int, value))
    except (TypeError, ValueError):
        return ""
    if stamp <= 0:
        return ""
    return datetime.fromtimestamp(stamp, timezone.utc).strftime("%Y-%m-%d")


def _rating(value: object) -> str:
    """Map Serato's 0-to-1 rating onto a Rekordbox star step.

    Rekordbox stores stars as 0, 51, 102, 153, 204, or 255. The Serato
    value is split into those six steps.

    Args:
        value: Stored rating, or None.

    Returns:
        One of 0, 51, 102, 153, 204, or 255.
    """
    steps = (0, 51, 102, 153, 204, 255)
    if value is None or value == "":
        return "0"
    try:
        number = float(cast(float, value))
    except (TypeError, ValueError):
        return "0"
    if not math.isfinite(number) or number <= 0:
        return "0"
    if number >= 1:
        return "255"
    index = min(5, int(number * 5 + 0.5))
    return str(steps[index])


def _whole(value: object) -> str:
    """Return a non-negative integer stored as text.

    Args:
        value: Disc or track number text, or None.

    Returns:
        The integer text, or ``0`` when the value is not a whole number.
    """
    if value is None:
        return "0"
    text = str(value).strip()
    if text.isdigit():
        return str(int(text))
    return "0"


def _frozen_ids(
    crates: Sequence[Mapping[str, object]],
    selected: set[int],
    frozen: frozenset[int] | None,
) -> set[int]:
    """Resolve which smart crates keep their stored tracks.

    Args:
        crates: Crates in the space.
        selected: Crate ids included in this export.
        frozen: Requested ids. None means every selected smart crate.

    Returns:
        Smart-crate ids whose playlists list stored members. A normal crate
        id in ``frozen`` is ignored.
    """
    smart = {
        int(cast(int, crate["id"]))
        for crate in crates
        if int(cast(int, crate["type"])) == 2 and int(cast(int, crate["id"])) in selected
    }
    if frozen is None:
        return smart
    return {crate_id for crate_id in frozen if crate_id in smart}


def _load_rule_blobs(conn: sqlite3.Connection, ids: Sequence[int]) -> dict[int, object]:
    """Read stored smart-crate JSON for the given crates.

    Args:
        conn: Open read connection.
        ids: Smart-crate ids in this export.

    Returns:
        Crate id to the ``rules`` column. A crate with no row is absent.
        A missing table returns an empty dict.
    """
    if not ids:
        return {}
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'smart_crate_rules'"
    ).fetchone()
    if exists is None:
        return {}
    marks = ",".join("?" * len(ids))
    found: dict[int, object] = {}
    for row in conn.execute(
        f"SELECT container_id, rules FROM smart_crate_rules WHERE container_id IN ({marks})",
        tuple(ids),
    ):
        found[int(row["container_id"])] = row["rules"]
    return found


def _stored_members(crate_id: int, membership: Mapping[int, Sequence[int]]) -> list[int]:
    """List the distinct tracks Serato had stored for one crate.

    Args:
        crate_id: Container id.
        membership: Crate id to asset ids, in playlist order.

    Returns:
        Asset ids, in first-seen order. A track that was not written is
        still included.
    """
    found: list[int] = []
    seen: set[int] = set()
    for asset_id in membership.get(crate_id, ()):
        if asset_id in seen:
            continue
        seen.add(asset_id)
        found.append(asset_id)
    return found


def _smart_section(
    crates: Sequence[Mapping[str, object]],
    selected: set[int],
    membership: Mapping[int, Sequence[int]],
    present: set[int],
    frozen_ids: set[int],
    rule_blobs: Mapping[int, object],
) -> tuple[list[str], list[dict[str, object]]]:
    """Classify each exported smart crate and compare stored and written counts.

    Args:
        crates: Crates in list order.
        selected: Crate ids included in this export.
        membership: Crate id to stored asset ids.
        present: Asset ids written to the collection.
        frozen_ids: Smart crates that keep their stored tracks.
        rule_blobs: Crate id to the stored rules column.

    Returns:
        Loss-report lines and one JSON-ready dict per smart crate. The count
        is Serato's stored members against tracks in that playlist. It is not
        a count Rekordbox computed.
    """
    lines: list[str] = []
    rows: list[dict[str, object]] = []
    for crate in crates:
        crate_id = int(cast(int, crate["id"]))
        if crate_id not in selected or int(cast(int, crate["type"])) != 2:
            continue
        raw_name = library.display_name(str(crate["name"] or ""))
        name = _xml_text(raw_name).strip() or "Crate"
        stored = _stored_members(crate_id, membership)
        frozen_on = crate_id in frozen_ids
        written = [asset_id for asset_id in stored if asset_id in present] if frozen_on else []
        if crate_id not in rule_blobs:
            status, leaves = "unreadable", []
        else:
            parsed = smart_rules.parse_rules(rule_blobs[crate_id])
            if parsed is None:
                status, leaves = "unreadable", []
            else:
                status, leaves = smart_rule_map.classify_blob(parsed)
        shown = smart_rule_map.visible_rules(status, leaves)
        lines.extend(
            smart_rule_map.report_lines(
                name,
                status,
                leaves,
                frozen=frozen_on,
                stored=len(stored),
                written=len(written),
            )
        )
        rows.append(
            {
                "id": crate_id,
                "name": name,
                "frozen": frozen_on,
                "stored_count": len(stored),
                "written_count": len(written),
                "mismatch": len(stored) != len(written),
                "status": status,
                "rules": [
                    {"label": rule.label, "classification": rule.classification} for rule in shown
                ],
            }
        )
    return lines, rows


def _load_crates(conn: sqlite3.Connection, space: str) -> list[dict[str, object]]:
    """Load the crates in one space, in Serato's list order.

    Args:
        conn: Open read connection.
        space: Space name.

    Returns:
        Crates other than the space root. Each dict has id, parent_id, name, and type.
    """
    rows = conn.execute(
        """
        SELECT c.id, c.parent_id, c.name, c.type
        FROM container c
        JOIN space s ON s.id = c.space_id
        WHERE s.name = ? AND c.type != 0
        ORDER BY c.list_order, c.id
        """,
        (space,),
    ).fetchall()
    crates: list[dict[str, object]] = []
    for row in rows:
        parent = row["parent_id"]
        crates.append(
            {
                "id": int(row["id"]),
                "parent_id": None if parent is None else int(parent),
                "name": "" if row["name"] is None else str(row["name"]),
                "type": int(row["type"] or 0),
            }
        )
    return crates


def _root_id(conn: sqlite3.Connection, space: str) -> int | None:
    """Return the space root container id.

    Args:
        conn: Open read connection.
        space: Space name.

    Returns:
        The type 0 container id, or None when this space has no root row.
    """
    row = conn.execute(
        """
        SELECT c.id FROM container c
        JOIN space s ON s.id = c.space_id
        WHERE s.name = ? AND c.type = 0
        """,
        (space,),
    ).fetchone()
    if row is None:
        return None
    return int(row[0])


def _is_top(crate: Mapping[str, object], root_id: int | None, known: set[int]) -> bool:
    """Decide whether a crate sits directly under the space root.

    Args:
        crate: One crate dict from _load_crates.
        root_id: Space root id, or None.
        known: Ids of crates in this export.

    Returns:
        True when the parent is missing, is the space root, or is not part of this export.
    """
    parent = crate["parent_id"]
    if parent is None:
        return True
    parent_id = int(cast(int, parent))
    if root_id is not None and parent_id == root_id:
        return True
    return parent_id not in known


def _load_tracks(conn: sqlite3.Connection, space: str) -> list[dict[str, object]]:
    """Load the asset rows in one space.

    Args:
        conn: Open read connection.
        space: Space name.

    Returns:
        One dict per asset id, in id order. Columns are whatever the asset table stores.
    """
    rows = conn.execute(
        """
        SELECT a.*
        FROM asset a
        JOIN space_asset sa ON sa.asset_id = a.id
        JOIN space s ON s.id = sa.space_id
        WHERE s.name = ?
        ORDER BY a.id
        """,
        (space,),
    ).fetchall()
    seen: set[int] = set()
    tracks: list[dict[str, object]] = []
    for row in rows:
        copied = dict(row)
        asset_id = int(cast(int, copied["id"]))
        if asset_id in seen:
            continue
        seen.add(asset_id)
        tracks.append(copied)
    return tracks


def _membership(conn: sqlite3.Connection, space: str) -> dict[int, list[int]]:
    """Map each crate to its track ids, in playlist order.

    Args:
        conn: Open read connection.
        space: Space name.

    Returns:
        Crate id to asset ids. Order follows container_asset.list_order.
    """
    rows = conn.execute(
        """
        SELECT lc.container_id AS container_id, ca.asset_id AS asset_id
        FROM container_asset ca
        JOIN location_container lc ON lc.id = ca.location_container_id
        JOIN container c ON c.id = lc.container_id
        JOIN space s ON s.id = c.space_id
        WHERE s.name = ?
        ORDER BY ca.list_order, ca.id
        """,
        (space,),
    ).fetchall()
    grouped: dict[int, list[int]] = {}
    for row in rows:
        grouped.setdefault(int(row["container_id"]), []).append(int(row["asset_id"]))
    return grouped


def _track_element(
    row: Mapping[str, object],
    *,
    memory_cues: bool,
    hot_loops: bool,
    key_notation: str,
    stats: MutableMapping[str, int],
    unicode_names: list[str],
    unreadable_names: list[str],
    invalid_names: list[str],
    folder_cache: dict[str, dict[str, str]],
    stems_cache: dict[Path, list[str]] | None = None,
    grid_notes: list[str] | None = None,
    deduped_names: list[str] | None = None,
    trimmed_names: list[str] | None = None,
    cloud_names: list[str] | None = None,
    omit_third_party_cues: bool = False,
    omitted_third_party: list[str] | None = None,
) -> ElementTree.Element | None:
    """Build one TRACK element, including tempo and position marks.

    Args:
        row: Asset columns.
        memory_cues: True also writes each hot cue as a memory cue.
        hot_loops: True puts a saved loop on a free hot cue pad.
        omit_third_party_cues: True leaves identified third-party cues
            out of this track. False keeps every cue.
        omitted_third_party: Names of cues left out. None discards them.
        key_notation: ``asis``, ``camelot``, or ``classical``.
        stats: Loss-report counters for this export.
        unicode_names: File names whose paths could not be encoded.
        unreadable_names: File names that were on disk but could not be opened.
        invalid_names: File names whose paths contain a null character.
        folder_cache: Directory listings shared by every track in this export.
        stems_cache: Folder listings for the stems check. None lists each
            folder again.
        grid_notes: Tempo markers moved or left out on this export. None
            discards those notes.
        deduped_names: Cues kept once because another cue was at the same
            millisecond. None discards those names.
        trimmed_names: Memory cues left out by the memory-cue cap. None
            discards those names.
        cloud_names: Cloud-only files left out before any audio read. None
            still omits the track and discards the name.

    Returns:
        The element, or None when the track has no path or the path cannot be encoded.
        A file that cannot be opened is still exported, without cue points.
        A path containing a null character is exported as a missing file.
    """
    if grid_notes is None:
        grid_notes = []
    if deduped_names is None:
        deduped_names = []
    if trimmed_names is None:
        trimmed_names = []
    if cloud_names is None:
        cloud_names = []
    portable = _cell(row, "portable_id")
    if not isinstance(portable, str) or not portable.strip():
        _note(stats, "omitted")
        return None
    try:
        resolved = library.resolved_path(portable)
    except UnicodeError:
        unicode_names.append(_file_label(portable))
        return None
    except ValueError:
        # Path.is_file inside resolved_path rejects an embedded NUL on
        # some Python versions. Keep the stored spelling and continue.
        resolved = portable
    if not resolved:
        _note(stats, "omitted")
        return None
    # An embedded NUL makes Path.is_file raise ValueError on some
    # interpreters and return False on others. Either way the file
    # cannot be opened. Treat it as missing and name it. Do not let
    # one crate row abort the export.
    null_path = "\x00" in resolved
    try:
        on_disk = False if null_path else Path(resolved).is_file()
    except UnicodeError:
        unicode_names.append(_file_label(portable))
        return None
    except ValueError:
        on_disk = False
        null_path = True
    try:
        spelled = resolved if null_path or not on_disk else filesystem_path(resolved, folder_cache)
        location = location_uri(spelled)
    except UnicodeError:
        unicode_names.append(_file_label(portable))
        return None
    except ValueError:
        on_disk = False
        null_path = True
        spelled = resolved.replace("\x00", "") or "missing"
        try:
            location = location_uri(spelled)
        except (UnicodeError, library.LibraryError):
            unicode_names.append(_file_label(portable))
            return None
    if null_path:
        label = _file_label(portable)
        invalid_names.append(label)
        app_log.logger.warning(
            "Rekordbox export is treating %s as a missing file because the path contains a null character.",
            label,
        )
    elif not on_disk:
        _note(stats, "missing_file")
    if on_disk and not null_path:
        import cloud_files

        if cloud_files.is_placeholder(spelled):
            cloud_names.append(_file_label(portable))
            return None
    # Serato stems are not part of a rekordbox export; the loss report says
    # so. A stored stems flag or a .serato-stems file beside the track counts.
    stored_stems = row.get("stems")
    has_stored = isinstance(stored_stems, (int, bool)) and bool(stored_stems)
    if has_stored or (on_disk and stems.has_stems(Path(spelled), stems_cache)):
        _note(stats, "stems")
    parsed, timing = _inspect_audio(spelled if on_disk else resolved, on_disk)
    if timing[0] == "unreadable":
        unreadable_names.append(_file_label(spelled))
    shift = 0
    if on_disk and timing[0] != "unreadable" and Path(spelled).suffix.lower() == ".mp3":
        case, shift = timing
        if case in {"B", "C"}:
            _note(stats, "mp3_shift")
        elif case in {"A", "D"}:
            _note(stats, "mp3_kept")
        else:
            _note(stats, "mp3_unread")
    warning = parsed.get("beatgrid_warning")
    if warning:
        _note(stats, "grid_unsupported")
    elif len(parsed["beatgrid"]) > 1:
        _note(stats, "grid_dynamic")
    tonality, key_status = notation_key(_text(row, "key"), key_notation)
    _note(stats, f"key_{key_status}")
    # WAV masters are not rewritten. The key travels in Tonality. A WAV
    # with no key is not counted: there is nothing for the XML to carry.
    if tonality and (wav_path(resolved) or wav_path(portable) or wav_path(spelled)):
        _note(stats, "wav_key_xml")
    asset_id = int(cast(int, row["id"]))
    name = _text(row, "name") or "Untitled"
    element = ElementTree.Element(
        "TRACK",
        TrackID=str(asset_id),
        Name=name,
        Artist=_text(row, "artist"),
        Composer=_text(row, "composer"),
        Album=_text(row, "album"),
        Grouping=_text(row, "grouping"),
        Genre=_text(row, "genre"),
        Kind=_kind(resolved, row),
        Size=_whole(_cell(row, "file_size")),
        TotalTime=_total_time(_cell(row, "length_ms")),
        DiscNumber=_whole(_cell(row, "part_of_set")),
        TrackNumber=_whole(_cell(row, "track_number")),
        Year=_text(row, "year"),
        AverageBpm=_average_bpm(row, parsed["beatgrid"]),
        DateAdded=_date_added(_cell(row, "time_added")),
        BitRate=_bitrate(_cell(row, "file_bit_rate")),
        SampleRate=_whole(_cell(row, "file_sample_rate")),
        Comments=_text(row, "comments"),
        PlayCount=_whole(_cell(row, "dj_play_count")),
        Rating=_rating(_cell(row, "rating")),
        Location=location,
        Remixer=_text(row, "remixer"),
        Tonality=tonality,
        Label=_text(row, "label"),
        Mix="",
    )
    length_ms = _cell(row, "length_ms")
    duration_s = None
    if isinstance(length_ms, (int, float)) and not isinstance(length_ms, bool) and length_ms > 0:
        duration_s = float(length_ms) / 1000.0
    for tempo in tempo_entries(
        parsed["beatgrid"],
        shift,
        stats,
        duration_s=duration_s,
        grid_notes=grid_notes,
    ):
        element.append(ElementTree.Element("TEMPO", tempo))
    markers = parsed
    if omit_third_party_cues:
        markers = without_third_party_cues(parsed, omitted_third_party)
    marks = position_marks(
        markers,
        shift,
        memory_cues=memory_cues,
        hot_loops=hot_loops,
        stats=stats,
        deduped_names=deduped_names,
        trimmed_names=trimmed_names,
    )
    if marks:
        _note(stats, "marks_written", len(marks))
    colour = _track_colour(_cell(row, "color"))
    if colour:
        element.set("Colour", colour)
    for mark in marks:
        element.append(ElementTree.Element("POSITION_MARK", mark))
    return element


def _playlist(name: str, track_ids: Sequence[int]) -> ElementTree.Element:
    """Build a playlist NODE for one crate's own tracks.

    Args:
        name: Visible crate name.
        track_ids: Asset ids that are present in the collection, in list order.

    Returns:
        A Type 1 NODE. Entries matches the number of TRACK children.
    """
    node = ElementTree.Element(
        "NODE",
        Type="1",
        Name=name,
        KeyType="0",
        Entries=str(len(track_ids)),
    )
    for asset_id in track_ids:
        node.append(ElementTree.Element("TRACK", Key=str(asset_id)))
    return node


def _crate_tracks(
    crate_id: int,
    membership: Mapping[int, Sequence[int]],
    present: set[int],
) -> list[int]:
    """List the tracks in one crate that were written to the collection.

    Args:
        crate_id: Container id.
        membership: Crate id to asset ids.
        present: Asset ids included in COLLECTION.

    Returns:
        Asset ids, in playlist order, without duplicates.
    """
    tracks: list[int] = []
    seen: set[int] = set()
    for asset_id in membership.get(crate_id, []):
        if asset_id not in present or asset_id in seen:
            continue
        seen.add(asset_id)
        tracks.append(asset_id)
    return tracks


def _crate_node(
    crate: Mapping[str, object],
    crates: Sequence[Mapping[str, object]],
    selected: set[int],
    membership: Mapping[int, Sequence[int]],
    present: set[int],
    display_names: list[str],
    frozen_ids: set[int],
) -> ElementTree.Element:
    """Build the playlist node for one crate and its selected subcrates.

    The visible name is kept, including emoji and non-Latin letters. Those
    names are added to ``display_names`` so the loss report can name them.
    They are not rewritten as ASCII.

    Args:
        crate: Crate dict.
        crates: Every crate in the space, in list order.
        selected: Crate ids included in this export.
        membership: Crate id to asset ids.
        present: Asset ids included in COLLECTION.
        display_names: Crate names a player may not display. This crate is
            appended when its written name qualifies.
        frozen_ids: Smart crates whose stored tracks are written. A smart
            crate that is not in this set is an empty playlist.

    Returns:
        A folder NODE when the crate has subcrates, otherwise a playlist NODE.
        A folder's Count is the number of child nodes. A crate that has both
        tracks and subcrates keeps its tracks in a same-named playlist.
    """
    raw_name = library.display_name(str(crate["name"] or ""))
    name = _xml_text(raw_name).strip() or "Crate"
    if name_may_not_display(name):
        display_names.append(name)
    crate_id = int(cast(int, crate["id"]))
    children = [
        child
        for child in crates
        if child["parent_id"] == crate_id and int(cast(int, child["id"])) in selected
    ]
    tracks = _crate_tracks(crate_id, membership, present)
    if int(cast(int, crate["type"])) == 2 and crate_id not in frozen_ids:
        tracks = []
    if not children:
        return _playlist(name, tracks)
    folder = ElementTree.Element("NODE", Type="0", Name=name)
    if tracks:
        folder.append(_playlist(name, tracks))
    for child in children:
        folder.append(
            _crate_node(child, crates, selected, membership, present, display_names, frozen_ids)
        )
    folder.set("Count", str(len(list(folder))))
    return folder


def _parse_node(node: ElementTree.Element) -> dict[str, object]:
    """Read one playlist NODE into a dict.

    Args:
        node: A NODE element from PLAYLISTS.

    Returns:
        type, name, count, entries, track keys, and child nodes.
    """
    return {
        "type": node.get("Type") or "",
        "name": node.get("Name") or "",
        "count": node.get("Count"),
        "entries": node.get("Entries"),
        "tracks": [track.get("Key") or "" for track in node.findall("TRACK")],
        "children": [_parse_node(child) for child in node.findall("NODE")],
    }


def _refuse_library_database(path: Path) -> None:
    """Refuse an export path that would replace a Serato database file.

    Args:
        path: Destination path. It does not need to exist yet.

    Returns:
        None.

    Raises:
        library.LibraryError: If the path is master.sqlite, root.sqlite, or the open library file.
    """
    if path.name in {"master.sqlite", "root.sqlite"}:
        raise library.LibraryError(
            "Choose an XML file. The library database is not an export target."
        )
    try:
        candidate = path.resolve()
        master = Path(library.MASTER).resolve()
    except OSError:
        return
    if candidate == master:
        raise library.LibraryError(
            "Choose an XML file. The library database is not an export target."
        )


if __name__ == "__main__":
    raise SystemExit(main())
