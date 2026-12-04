"""Batch auto-cue template for tracks that have no cues yet (#111).

The template is rule-based on the stored beatgrid, not on audio analysis:

* pad 1 at the first downbeat,
* pad 2 sixteen bars later,
* pad 3 thirty-two bars later,
* pad 4 at the start of the last thirty-two bars.

A bar is four beats. A pad whose time falls past the end of the track is
left out, and pad 4 is left out when it would not come after pad 3.

Only tracks with no hot cues at all get the template. A track with any cue,
no readable beatgrid, a missing or unsupported file, a damaged cue list, or
protected cues is listed with that reason and is never written. Preview is
read-only. Apply needs ``confirm`` true, runs while Serato is quit, and
writes every chosen file inside one ``safe_write`` session with all of
those audio files in the preimage. Each file is read back; a mismatch rolls
the whole batch back. Undo puts the pre-write Markers2 bytes back on every
file from that preimage. BeatGrid, Autotags, loops, and every other frame
stay byte-identical. ``master.sqlite`` is not changed.
"""

from __future__ import annotations

import math
import sqlite3
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import cue_edit
import library
import snapshot_frames
import tags

NEEDS_CRATE = "Choose a crate for auto cues."
NEEDS_CONFIRM = "Confirm before cue points are saved."
NEEDS_UNDO = "Confirm before cue points are put back."
MISSING_UNDO = "The pre-write snapshot is missing."
TOO_MANY = "Apply auto cues to at most 200 tracks at a time."
SAVE_FAILED = "The cue points could not be saved."
BATCH_LIMIT = 200
BEATS_PER_BAR = 4
TEMPLATE: tuple[tuple[str, int | None], ...] = (
    ("Start", 0),
    ("+16 bars", 16),
    ("+32 bars", 32),
    ("Last 32 bars", None),
)
LAST_BARS = 32
REASONS = (
    "ready",
    "has_cues",
    "no_beatgrid",
    "too_short",
    "missing",
    "unsupported",
    "corrupt",
    "protected",
)

Marker = Mapping[str, object]


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _segments(markers: Sequence[Marker]) -> list[tuple[float, float, int | None]] | None:
    """Turn beatgrid markers into ``(start, seconds_per_beat, beats)`` segments.

    The last segment has ``beats`` None: it runs to the end of the track.

    Args:
        markers: Parsed BeatGrid markers. Earlier markers carry ``beats``,
            the last one carries ``bpm``.

    Returns:
        Segments, or None when the grid is empty or not usable.
    """
    if not markers:
        return None
    segments: list[tuple[float, float, int | None]] = []
    for index, marker in enumerate(markers):
        start = _number(marker.get("position"))
        if start is None:
            return None
        if index == len(markers) - 1:
            bpm = _number(marker.get("bpm"))
            if bpm is None or bpm <= 0 or bpm > 999:
                return None
            segments.append((start, 60.0 / bpm, None))
            break
        beats = marker.get("beats")
        if isinstance(beats, bool) or not isinstance(beats, int) or beats <= 0:
            return None
        end = _number(markers[index + 1].get("position"))
        if end is None or end <= start:
            return None
        segments.append((start, (end - start) / beats, beats))
    return segments


def beat_time(markers: Sequence[Marker], beat: int) -> float | None:
    """Return the time in seconds of a beat counted from the first marker.

    Args:
        markers: Parsed BeatGrid markers.
        beat: Beat index, 0 at the first marker. Negative is not allowed.

    Returns:
        Seconds, or None when the grid is not usable.
    """
    segments = _segments(markers)
    if segments is None or beat < 0:
        return None
    remaining = beat
    for start, step, beats in segments:
        if beats is None or remaining < beats:
            return start + remaining * step
        remaining -= beats
    return None


def _beats_before(segments: Sequence[tuple[float, float, int | None]], seconds: float) -> int:
    """Count whole beats from the first marker that start before ``seconds``."""
    total = 0
    for start, step, beats in segments:
        if beats is None:
            if seconds <= start:
                return total
            return total + int(math.ceil((seconds - start) / step))
        end = start + beats * step
        if seconds <= end:
            if seconds <= start:
                return total
            return total + int(math.ceil((seconds - start) / step))
        total += beats
    return total


def template_pads(markers: Sequence[Marker], length_ms: int | None) -> list[dict[str, object] | None] | None:
    """Return eight pads for the template, or None when no grid is usable.

    Args:
        markers: Parsed BeatGrid markers.
        length_ms: Track length. None or zero means unknown, and then only
            pads before the last-32 pad are placed.

    Returns:
        Eight slots. Pads 1–4 are filled when they fit; 5–8 stay empty.
        An empty template (nothing fits) is a list of eight None.
    """
    segments = _segments(markers)
    if segments is None:
        return None
    first = 0
    while True:
        at = beat_time(markers, first)
        if at is None:
            return None
        if at >= 0:
            break
        first += BEATS_PER_BAR
        if first > 4096:
            return None
    length = (length_ms or 0) / 1000.0
    total_beats = _beats_before(segments, length) if length > 0 else None
    pads: list[dict[str, object] | None] = [None] * cue_edit.SLOT_COUNT
    previous_beat = -1
    for slot, (name, bars) in enumerate(TEMPLATE):
        if bars is None:
            if total_beats is None:
                continue
            last_bar = first + ((total_beats - first) // BEATS_PER_BAR) * BEATS_PER_BAR
            beat = last_bar - LAST_BARS * BEATS_PER_BAR
            if beat <= previous_beat or beat < first:
                continue
        else:
            beat = first + bars * BEATS_PER_BAR
        seconds = beat_time(markers, beat)
        if seconds is None or seconds < 0:
            continue
        if length > 0 and seconds >= length:
            continue
        pads[slot] = {
            "start_ms": int(round(seconds * 1000)),
            "name": name,
            "color": cue_edit.PALETTE[slot],
        }
        previous_beat = beat
    return pads


def require_crate(crate_id: int | None) -> int:
    """Refuse a whole-library batch.

    Raises:
        library.LibraryError: No crate (400).
    """
    if crate_id is None:
        raise library.LibraryError(NEEDS_CRATE, 400)
    return crate_id


def _crate_arg(value: object) -> int | None:
    if value is None or value == "all" or value == "":
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise library.LibraryError("That request is not valid.", 400)
    return value


def _ids_arg(value: object) -> list[int] | None:
    if value is None:
        return None
    if not isinstance(value, list):
        raise library.LibraryError("That request is not valid.", 400)
    unique: list[int] = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, int) or item < 1:
            raise library.LibraryError("That request is not valid.", 400)
        if item not in unique:
            unique.append(item)
    return unique


def _members(space: str, crate_id: int) -> list[dict[str, object]]:
    """Crate tracks and subcrates, by name, from a read-only copy."""
    # Imported here: gig_check reaches error_codes, which reads this module.
    import file_scan
    import gig_check

    if space not in library.ALLOWED_SPACES:
        raise library.LibraryError("That space is not available here.")
    conn = gig_check.open_read_only(Path(library.MASTER))
    try:
        library.container_in_space(conn, crate_id, space)
        members = file_scan._crate_assets(conn, library.descendant_ids(conn, crate_id))
        rows = conn.execute(
            """
            SELECT a.id, a.name, a.artist, a.length_ms
            FROM asset a
            JOIN space_asset sa ON sa.asset_id = a.id
            JOIN space s ON s.id = sa.space_id
            WHERE s.name = ?
            ORDER BY a.name COLLATE NOCASE, a.id
            """,
            (space,),
        ).fetchall()
        return [
            {
                "id": int(row["id"]),
                "name": str(row["name"] or ""),
                "artist": str(row["artist"] or ""),
                "length_ms": int(row["length_ms"]) if isinstance(row["length_ms"], int) else None,
            }
            for row in rows
            if int(row["id"]) in members
        ]
    finally:
        conn.close()


def _plan_track(row: Mapping[str, object], space: str) -> dict[str, object]:
    """Inspect one track and decide its template.

    Returns:
        Public row plus a private ``_state`` and ``_pads`` for apply.
    """
    track_id = int(str(row["id"]))
    state = cue_edit._inspect(track_id, space)
    reason = state.get("reason")
    pads: list[dict[str, object] | None] | None = None
    status: str
    if reason == "protected":
        status = "protected"
    elif state.get("cues"):
        status = "has_cues"
    elif reason in {"missing", "unsupported", "corrupt", "protected"}:
        status = str(reason)
    elif not state.get("editable"):
        status = "unsupported"
    else:
        grid = tags.read_serato_tags(str(state["path"]))["beatgrid"]
        length = row.get("length_ms")
        pads = template_pads(grid, length if isinstance(length, int) else None)
        if pads is None:
            status = "no_beatgrid"
        elif not any(pads):
            status = "too_short"
        else:
            status = "ready"
    return {
        "id": track_id,
        "name": row["name"],
        "artist": row["artist"],
        "status": status,
        "cues": [
            {"index": index, "start_ms": pad["start_ms"], "name": pad["name"], "color": pad["color"]}
            for index, pad in enumerate(pads or [])
            if pad is not None
        ]
        if status == "ready"
        else [],
        "_state": state,
        "_pads": pads,
    }


def _public(rows: Sequence[Mapping[str, object]], crate_id: int, **extra: object) -> dict[str, object]:
    counts = {reason: 0 for reason in REASONS}
    tracks: list[dict[str, object]] = []
    for row in rows:
        counts[str(row["status"])] += 1
        tracks.append({key: value for key, value in row.items() if not key.startswith("_")})
    return {
        "crate": crate_id,
        "tracks": tracks,
        "counts": counts,
        "ready": counts["ready"],
        "limit": BATCH_LIMIT,
        "template": [name for name, _bars in TEMPLATE],
        **extra,
    }


def preview(space: str, crate_id: int) -> dict[str, object]:
    """List each crate track with its template or the reason it is skipped.

    Nothing is written.
    """
    rows = [_plan_track(row, space) for row in _members(space, crate_id)]
    return _public(rows, crate_id, preview=True, written=False, snapshot_id=None)


def apply(space: str, crate_id: int, ids: list[int] | None = None) -> dict[str, object]:
    """Write the template to every chosen track that is still ready.

    The plan is computed again, so a track that gained cues since preview is
    skipped, not overwritten. An empty plan does not write.

    Args:
        space: Space name.
        crate_id: Crate id.
        ids: Track ids to write. None means every ready track.

    Returns:
        The plan with ``written`` and ``snapshot_id``. ``written_ids`` are
        the files that received cues.

    Raises:
        library.LibraryError: Too many tracks, or the write was refused or
            rolled back.
        library.SeratoOpen: Serato still holds the library.
    """
    rows = [_plan_track(row, space) for row in _members(space, crate_id)]
    wanted = set(ids) if ids is not None else None
    chosen = [row for row in rows if row["status"] == "ready" and (wanted is None or row["id"] in wanted)]
    if len(chosen) > BATCH_LIMIT:
        raise library.LibraryError(TOO_MANY, 400)
    if not chosen:
        return _public(rows, crate_id, preview=False, written=False, snapshot_id=None, written_ids=[])
    plans: list[tuple[Path, dict[str, object]]] = []
    for row in chosen:
        state = row["_state"]
        pads = row["_pads"]
        assert isinstance(state, dict) and isinstance(pads, list)
        plan = cue_edit._plan_write(state, pads, None)
        prepared = plan.get("prepared")
        if not plan.get("editable") or not isinstance(prepared, dict):
            row["status"] = "corrupt"
            continue
        plans.append((Path(str(state["path"])), prepared))
    if not plans:
        return _public(rows, crate_id, preview=False, written=False, snapshot_id=None, written_ids=[])

    def body(_conn: sqlite3.Connection, write: Any) -> str:
        import safe_write

        write.set_target(f"auto cues on {len(plans)} tracks")
        done: list[tuple[Path, dict[str, bytes]]] = []
        try:
            for path, prepared in plans:
                before_frames = prepared["before_frames"]
                snapshot_frames.restore_stored_frames(path, prepared["after_frames"])
                done.append((path, before_frames))
                if cue_edit._cue_map(path) != prepared["expected"]:
                    raise safe_write.VerifyMismatch("The cue points did not match after the write.")
                if not cue_edit._other_entries_match(path, prepared["other_before"]):
                    raise safe_write.VerifyMismatch("A non-cue Markers2 entry changed.")
                after = snapshot_frames.read_stored_frames(path)
                for kind in ("BeatGrid", "Autotags"):
                    if before_frames.get(kind) != after.get(kind):
                        raise safe_write.VerifyMismatch("A non-cue tag frame changed.")
        except (safe_write.VerifyMismatch, snapshot_frames.FrameRewriteError, OSError) as exc:
            for path, before_frames in reversed(done):
                try:
                    snapshot_frames.restore_stored_frames(path, before_frames)
                except (OSError, snapshot_frames.FrameRewriteError):
                    pass
            if isinstance(exc, snapshot_frames.FrameRewriteError):
                raise library.LibraryError(exc.message, 400) from exc
            if isinstance(exc, OSError):
                raise library.LibraryError(SAVE_FAILED, 500) from exc
            raise
        return str(write.snapshot_id)

    import safe_write

    snapshot_id = safe_write.run("auto_cues", "auto cues", body, extra_files=[path for path, _ in plans])
    written_ids = [int(str(row["id"])) for row in chosen if row["status"] == "ready"]
    fresh = [_plan_track(row, space) for row in _members(space, crate_id)]
    return _public(
        fresh,
        crate_id,
        preview=False,
        written=True,
        snapshot_id=snapshot_id,
        written_ids=written_ids,
    )


def undo(snapshot_id: str) -> dict[str, object]:
    """Put pre-write Markers2 back on every file from that batch."""
    import safe_write

    safe_write.restore_extra_markers2(snapshot_id, operation="auto_cues", target="auto cues")
    return {"preview": False, "written": True, "undone": snapshot_id}


def action(payload: Mapping[str, object]) -> dict[str, object]:
    """Run one ``POST /api/auto-cues`` request.

    Args:
        payload: ``action`` is ``preview``, ``apply``, or ``undo``.
            ``preview`` and ``apply`` need ``crate`` and take ``space``;
            ``apply`` takes optional ``ids``. ``apply`` and ``undo`` write
            only when ``confirm`` is true. ``undo`` needs ``snapshot_id``.

    Raises:
        library.LibraryError: The request is not valid.
        library.SeratoOpen: A write while Serato holds the library.
    """
    kind = payload.get("action")
    if kind == "undo":
        if payload.get("confirm") is not True:
            raise library.LibraryError(NEEDS_UNDO, 400)
        snapshot_id = payload.get("snapshot_id")
        if not isinstance(snapshot_id, str) or not snapshot_id:
            raise library.LibraryError(MISSING_UNDO, 409)
        return undo(snapshot_id)
    space = payload.get("space") or library.LIBRARY_SPACE
    if not isinstance(space, str) or space not in library.ALLOWED_SPACES:
        raise library.LibraryError("That space is not available here.")
    crate_id = require_crate(_crate_arg(payload.get("crate")))
    if kind == "preview":
        return preview(space, crate_id)
    if kind == "apply":
        ids = _ids_arg(payload.get("ids"))
        if payload.get("confirm") is not True:
            raise library.LibraryError(NEEDS_CONFIRM, 400)
        return apply(space, crate_id, ids)
    raise library.LibraryError("That action is not available.")
