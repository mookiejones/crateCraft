"""Waveform thumbnails and a sound-shape sort for the crate list (#541).

Both read the existing waveform cache (``<config>/waveforms``, beside
``settings.json``). A thumbnail never decodes audio: a track with no cached
waveform has no thumbnail. The sort reads the same cache and, only when
asked, decodes uncached files through :func:`waveform.load`, which stores
the result in that cache. Nothing is written to Serato or to an audio file.

The shape of a track is a short vector taken from the three-band overview:
a 16-step energy contour (normalised to the track's own peak), the share of
low, mid, and high energy, and how far in the track first reaches half of
its peak energy (a long intro reads high). The sort is a greedy
nearest-neighbour chain from an anchor track. Ties keep the incoming order.
Tracks with no shape go to the end in the incoming order.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

import library
import waveform

THUMB_POINTS = 48
CONTOUR_STEPS = 16
ANALYZE_LIMIT = 200
BAND_WEIGHT = 2.0
INTRO_WEIGHT = 1.5
INVALID = "That request is not valid."
TOO_MANY = "Sort at most 2000 tracks at a time."
SORT_LIMIT = 2000

Shape = tuple[float, ...]


def cached_body(path: Path) -> bytes | None:
    """Return the cached ``SWF1`` body for ``path`` without decoding audio."""
    try:
        info = path.lstat()
    except OSError:
        return None
    key = waveform.cache_key(path, info.st_size, info.st_mtime_ns, waveform.ANALYZER_VERSION)
    return waveform._read_cache(key)


def _overview_rows(body: bytes) -> tuple[list[tuple[int, ...]], int]:
    parts = waveform.parse_waveform(body)
    raw = parts["overview"]
    rows = [tuple(raw[index : index + 6]) for index in range(0, len(raw) - 5, 6)]
    return rows, int(parts["duration_ms"])


def thumb(body: bytes | None, points: int = THUMB_POINTS) -> dict[str, object]:
    """Return a small peak outline from a cached waveform.

    Args:
        body: Cached ``SWF1`` body, or None.
        points: Number of bars.

    Returns:
        ``available``, ``duration_ms``, and ``points`` (0–255 peaks). With
        no body, ``available`` is false and ``points`` is empty.
    """
    if body is None:
        return {"available": False, "duration_ms": 0, "points": []}
    try:
        rows, duration = _overview_rows(body)
    except ValueError:
        return {"available": False, "duration_ms": 0, "points": []}
    if not rows:
        return {"available": False, "duration_ms": duration, "points": []}
    peaks = [max(row[0], row[2], row[4]) for row in rows]
    out: list[int] = []
    for index in range(points):
        start = index * len(peaks) // points
        end = max(start + 1, (index + 1) * len(peaks) // points)
        out.append(max(peaks[start:end]))
    return {"available": True, "duration_ms": duration, "points": out}


def shape(body: bytes) -> Shape | None:
    """Return the shape vector of one cached waveform, or None for silence."""
    try:
        rows, _duration = _overview_rows(body)
    except ValueError:
        return None
    if not rows:
        return None
    energy = [(row[1] + row[3] + row[5]) / 3.0 for row in rows]
    top = max(energy)
    if top <= 0:
        return None
    contour: list[float] = []
    for index in range(CONTOUR_STEPS):
        start = index * len(energy) // CONTOUR_STEPS
        end = max(start + 1, (index + 1) * len(energy) // CONTOUR_STEPS)
        part = energy[start:end]
        contour.append(sum(part) / len(part) / top)
    bands = [sum(row[column] for row in rows) for column in (1, 3, 5)]
    total = sum(bands) or 1
    balance = [BAND_WEIGHT * value / total for value in bands]
    intro = next((index for index, value in enumerate(energy) if value >= top / 2), 0) / len(energy)
    return (*contour, *balance, INTRO_WEIGHT * intro)


def distance(first: Shape, second: Shape) -> float:
    """Euclidean distance between two shapes."""
    return math.sqrt(sum((a - b) ** 2 for a, b in zip(first, second, strict=True)))


def order(ids: Sequence[int], shapes: Mapping[int, Shape], anchor: int | None) -> list[int]:
    """Chain tracks so each one sounds most like the one before it.

    Args:
        ids: Incoming order. Duplicate ids keep their first place.
        shapes: Shape per id. Ids without one go last, in incoming order.
        anchor: First track. When it has no shape, or is not in ``ids``,
            the first shaped id is the start.

    Returns:
        Every id once. Equal distances keep the incoming order.
    """
    seen: dict[int, int] = {}
    for index, value in enumerate(ids):
        seen.setdefault(value, index)
    unique = list(seen)
    shaped = [value for value in unique if value in shapes]
    rest = [value for value in unique if value not in shapes]
    if not shaped:
        return unique
    start = anchor if anchor in shapes and anchor in seen else shaped[0]
    chain = [start]
    left = [value for value in shaped if value != start]
    while left:
        here = shapes[chain[-1]]
        best = min(left, key=lambda value: (distance(here, shapes[value]), seen[value]))
        chain.append(best)
        left.remove(best)
    return chain + rest


def _resolve(asset_id: int, space: str) -> Path | None:
    import audio_stream

    try:
        return audio_stream.resolve_audio(asset_id=asset_id, space=space).path
    except (audio_stream.AudioRefusal, library.LibraryError):
        return None


def sort_report(
    ids: Sequence[int],
    *,
    space: str = library.LIBRARY_SPACE,
    anchor: int | None = None,
    analyze: bool = False,
    resolve: Callable[[int, str], Path | None] = _resolve,
) -> dict[str, object]:
    """Return the sound-shape order for one list.

    Args:
        ids: Track ids in the list's current order.
        space: Space the ids belong to.
        anchor: Track to start from, usually the selected one.
        analyze: Decode up to :data:`ANALYZE_LIMIT` tracks with no cached
            waveform. False reads only the cache.
        resolve: Id to real path. Tests pass a stub.

    Returns:
        ``order`` (every id once), ``shaped`` (count), ``unshaped`` (ids
        with no shape, in incoming order), and ``analyzed`` (how many were
        decoded now).
    """
    shapes: dict[int, Shape] = {}
    analyzed = 0
    for asset_id in dict.fromkeys(ids):
        path = resolve(asset_id, space)
        if path is None:
            continue
        body = cached_body(path)
        if body is None and analyze and analyzed < ANALYZE_LIMIT:
            try:
                body, _cached = waveform.load(path)
                analyzed += 1
            except waveform.WaveformUnavailable:
                body = None
        if body is None:
            continue
        found = shape(body)
        if found is not None:
            shapes[asset_id] = found
    ordered = order(ids, shapes, anchor)
    return {
        "order": ordered,
        "shaped": len(shapes),
        "unshaped": [value for value in ordered if value not in shapes],
        "analyzed": analyzed,
    }


def action(payload: Mapping[str, object]) -> dict[str, object]:
    """Run ``POST /api/track-shapes``: ``action`` ``sort`` with ``ids``."""
    if payload.get("action") != "sort":
        raise library.LibraryError(INVALID)
    raw = payload.get("ids")
    if not isinstance(raw, list) or not all(isinstance(value, int) and not isinstance(value, bool) for value in raw):
        raise library.LibraryError(INVALID)
    if len(raw) > SORT_LIMIT:
        raise library.LibraryError(TOO_MANY)
    space = payload.get("space", library.LIBRARY_SPACE)
    if not isinstance(space, str) or space not in library.ALLOWED_SPACES:
        raise library.LibraryError("That space is not available here.")
    anchor = payload.get("anchor")
    if anchor is not None and (not isinstance(anchor, int) or isinstance(anchor, bool)):
        raise library.LibraryError(INVALID)
    return sort_report(
        [int(value) for value in raw],
        space=space,
        anchor=anchor,
        analyze=payload.get("analyze") is True,
    )


def thumb_for(path: Path) -> dict[str, object]:
    """Thumbnail for one resolved path. No audio is decoded."""
    return thumb(cached_body(path))


__all__ = [
    "ANALYZE_LIMIT",
    "action",
    "cached_body",
    "distance",
    "order",
    "shape",
    "sort_report",
    "thumb",
    "thumb_for",
]
