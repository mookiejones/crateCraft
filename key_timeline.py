"""Key changes inside a track, worked out on this computer (#540).

Serato stores one key per track. This module estimates the key over time
and lists where it changes, without touching that field.

Method: the decoded mono mix (``waveform.iter_pcm``, 44.1 kHz) is cut into
4-second windows with a 2-second hop. Each window's FFT magnitude between
55 Hz and 2 kHz is folded into a 12-bin chroma vector (log-frequency
weighting, one bin per pitch class). The vector is scored against the 24
Krumhansl–Kessler key profiles by correlation. A 7-window median of the key
labels smooths flicker, then runs shorter than :data:`MIN_SEGMENT` seconds
are merged into the neighbour they sit inside. Silent windows are skipped.

Results are cached in ``key-timelines.json`` beside ``settings.json``, keyed
by the real path, size, mtime, and :data:`VERSION`. ``rebuild`` drops the
cache. The Serato key field, the database, and the audio bytes are never
written.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from collections import Counter
from collections.abc import Iterable, Mapping
from pathlib import Path

import numpy as np

import library

logger = logging.getLogger("serato.library.key_timeline")

VERSION = 1
CACHE_NAME = "key-timelines.json"
CACHE_LIMIT = 5000
RATE = 44_100
WINDOW = RATE * 4
HOP = RATE * 2
SMOOTH = 7
MIN_SEGMENT = 16.0
LOW_HZ = 55.0
HIGH_HZ = 2000.0
SILENCE = 1e-4
INVALID = "That request is not valid."
SAVE_FAILED = "The key timeline could not be saved."
UNAVAILABLE = "This track could not be analysed."

_MAJOR = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
_MINOR = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])
NAMES = ("C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B")
# Camelot number for each tonic pitch class, major then minor.
_CAMELOT_MAJOR = (8, 3, 10, 5, 12, 7, 2, 9, 4, 11, 6, 1)
_CAMELOT_MINOR = (5, 12, 7, 2, 9, 4, 11, 6, 1, 8, 3, 10)

_lock = threading.Lock()


def cache_path() -> Path:
    """Return the cache file beside settings. The file is not created."""
    import app_config

    return app_config.config_dir() / CACHE_NAME


def camelot(tonic: int, minor: bool) -> str:
    """Camelot code for a tonic pitch class (0 = C)."""
    table = _CAMELOT_MINOR if minor else _CAMELOT_MAJOR
    return f"{table[tonic % 12]}{'A' if minor else 'B'}"


def key_name(tonic: int, minor: bool) -> str:
    """Plain name such as ``A minor``."""
    return f"{NAMES[tonic % 12]} {'minor' if minor else 'major'}"


def _profiles() -> np.ndarray:
    rows = [np.roll(_MAJOR, tonic) for tonic in range(12)] + [np.roll(_MINOR, tonic) for tonic in range(12)]
    matrix = np.array(rows, dtype=np.float64)
    matrix -= matrix.mean(axis=1, keepdims=True)
    matrix /= np.linalg.norm(matrix, axis=1, keepdims=True)
    return matrix


_PROFILES = _profiles()


def _chroma_map(size: int) -> np.ndarray:
    freqs = np.fft.rfftfreq(size, 1 / RATE)
    mapping = np.zeros((12, freqs.size))
    band = (freqs >= LOW_HZ) & (freqs <= HIGH_HZ)
    midi = 69 + 12 * np.log2(freqs[band] / 440.0)
    classes = np.mod(np.rint(midi), 12).astype(int)
    columns = np.nonzero(band)[0]
    mapping[classes, columns] = 1.0
    return mapping


_MAP = _chroma_map(WINDOW)
_HANN = np.hanning(WINDOW)


def window_keys(chunks: Iterable[np.ndarray]) -> list[tuple[float, int | None, float]]:
    """Return ``(start seconds, key index or None, score)`` per window.

    Key index 0–11 is a major key on that tonic, 12–23 the minor key.
    None marks a silent window.
    """
    out: list[tuple[float, int | None, float]] = []
    carry = np.zeros(0, dtype=np.float64)
    offset = 0
    for chunk in chunks:
        mono = np.nan_to_num(np.asarray(chunk, dtype=np.float64).ravel())
        if mono.size == 0:
            continue
        carry = np.concatenate((carry, mono))
        while carry.size >= WINDOW:
            frame = carry[:WINDOW]
            out.append((offset / RATE, *_score(frame)))
            carry = carry[HOP:]
            offset += HOP
    return out


def _score(frame: np.ndarray) -> tuple[int | None, float]:
    if float(np.sqrt(np.mean(frame * frame))) < SILENCE:
        return None, 0.0
    spectrum = np.abs(np.fft.rfft(frame * _HANN))
    chroma = _MAP @ spectrum
    if not np.any(chroma):
        return None, 0.0
    chroma = chroma - chroma.mean()
    norm = np.linalg.norm(chroma)
    if norm == 0:
        return None, 0.0
    scores = _PROFILES @ (chroma / norm)
    best = int(np.argmax(scores))
    return best, float(scores[best])


def segments(windows: list[tuple[float, int | None, float]], duration: float) -> list[dict[str, object]]:
    """Turn per-window keys into key segments with start and end times.

    Args:
        windows: Output of :func:`window_keys`.
        duration: Track length in seconds.

    Returns:
        One dict per segment: ``start``, ``end`` (seconds, 0.1 s steps),
        ``key`` (Camelot), ``name``, and ``confidence`` (mean correlation,
        0–1). Empty when every window was silent.
    """
    labels = [label for _start, label, _score in windows]
    if not any(label is not None for label in labels):
        return []
    half = SMOOTH // 2
    smoothed: list[int | None] = []
    for index in range(len(labels)):
        around = [label for label in labels[max(0, index - half) : index + half + 1] if label is not None]
        smoothed.append(Counter(around).most_common(1)[0][0] if around else None)
    filled: list[int] = []
    last: int | None = next(label for label in smoothed if label is not None)
    for label in smoothed:
        last = label if label is not None else last
        filled.append(int(last))  # type: ignore[arg-type]
    runs: list[list[float]] = []  # [key, start, end, score sum, count]
    for (start, _label, score), key in zip(windows, filled, strict=True):
        end = min(duration, start + HOP / RATE)
        if runs and int(runs[-1][0]) == key:
            runs[-1][2] = end
            runs[-1][3] += score
            runs[-1][4] += 1
        else:
            runs.append([float(key), start, end, score, 1.0])
    if runs:
        runs[0][1] = 0.0
        runs[-1][2] = duration
    changed = True
    while changed and len(runs) > 1:
        changed = False
        for index, run in enumerate(runs):
            if run[2] - run[1] >= MIN_SEGMENT:
                continue
            neighbour = index - 1 if index > 0 else index + 1
            if 0 < index < len(runs) - 1 and runs[index + 1][2] - runs[index + 1][1] > runs[index - 1][2] - runs[index - 1][1]:
                neighbour = index + 1
            target = runs[neighbour]
            target[1] = min(target[1], run[1])
            target[2] = max(target[2], run[2])
            target[3] += run[3]
            target[4] += run[4]
            del runs[index]
            changed = True
            break
        merged: list[list[float]] = []
        for run in runs:
            if merged and merged[-1][0] == run[0]:
                merged[-1][2] = run[2]
                merged[-1][3] += run[3]
                merged[-1][4] += run[4]
            else:
                merged.append(run)
        runs = merged
    result: list[dict[str, object]] = []
    for key, start, end, total, count in runs:
        tonic, minor = int(key) % 12, int(key) >= 12
        result.append(
            {
                "start": round(start, 1),
                "end": round(end, 1),
                "key": camelot(tonic, minor),
                "name": key_name(tonic, minor),
                "confidence": round(max(0.0, min(1.0, total / count)), 2),
            }
        )
    return result


def analyze(chunks: Iterable[np.ndarray]) -> dict[str, object]:
    """Analyze mono 44.1 kHz chunks.

    Returns:
        ``duration`` (seconds), ``segments``, and ``changes`` (segment
        count minus one).
    """
    total = 0

    def counted() -> Iterable[np.ndarray]:
        nonlocal total
        for chunk in chunks:
            total += int(np.asarray(chunk).size)
            yield chunk

    windows = window_keys(counted())
    duration = round(total / RATE, 1)
    found = segments(windows, duration)
    return {"duration": duration, "segments": found, "changes": max(0, len(found) - 1)}


def _stamp(path: Path) -> tuple[str, str] | None:
    try:
        real = path.resolve()
        info = real.stat()
    except OSError:
        return None
    return str(real), f"{info.st_size}:{info.st_mtime_ns}:{VERSION}"


def _read_cache() -> dict[str, dict[str, object]]:
    try:
        data = json.loads(cache_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or data.get("version") != VERSION or not isinstance(data.get("entries"), dict):
        return {}
    return {key: value for key, value in data["entries"].items() if isinstance(value, dict)}


def _write_cache(entries: Mapping[str, Mapping[str, object]]) -> None:
    items = list(entries.items())[-CACHE_LIMIT:]
    path = cache_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps({"version": VERSION, "entries": dict(items)}) + "\n", encoding="utf-8")
        os.replace(temporary, path)
    except OSError:
        logger.exception("Key timeline cache failed")
        raise library.LibraryError(SAVE_FAILED, 500) from None


def timeline(path: Path, *, analyze_now: bool = False) -> dict[str, object]:
    """Return the cached key timeline for one file, or build it when asked.

    Args:
        path: Real audio path that the id check already allowed.
        analyze_now: Decode and analyse when there is no fresh cache entry.

    Returns:
        ``available`` and, when true, ``cached``, ``duration``,
        ``segments``, and ``changes``.

    Raises:
        LibraryError: The file could not be decoded (422), or the cache
            could not be saved.
    """
    import waveform

    stamp = _stamp(path)
    if stamp is None:
        return {"available": False}
    with _lock:
        hit = _read_cache().get(stamp[0])
    if hit is not None and hit.get("stamp") == stamp[1]:
        return {"available": True, "cached": True, **{k: hit[k] for k in ("duration", "segments", "changes") if k in hit}}
    if not analyze_now:
        return {"available": False}
    try:
        result = analyze(waveform.iter_pcm(Path(stamp[0])))
    except (waveform.WaveformUnavailable, waveform.DecodeError, OSError, ValueError, MemoryError):
        raise library.LibraryError(UNAVAILABLE, 422) from None
    if not result["duration"]:
        # Nothing decoded: a file that is not audio is not a silent track.
        raise library.LibraryError(UNAVAILABLE, 422)
    with _lock:
        entries = _read_cache()
        entries.pop(stamp[0], None)
        entries[stamp[0]] = {"stamp": stamp[1], **result}
        _write_cache(entries)
    return {"available": True, "cached": False, **result}


def rebuild(path: Path | None = None) -> dict[str, object]:
    """Forget one cached timeline, or all of them.

    Returns:
        ``cleared``: how many entries were dropped.
    """
    with _lock:
        entries = _read_cache()
        if path is None:
            count = len(entries)
            try:
                cache_path().unlink(missing_ok=True)
            except OSError:
                raise library.LibraryError(SAVE_FAILED, 500) from None
            return {"cleared": count}
        stamp = _stamp(path)
        key = stamp[0] if stamp else str(path)
        if key not in entries:
            return {"cleared": 0}
        del entries[key]
        _write_cache(entries)
    return {"cleared": 1}


def _resolve(asset_id: object, space: object) -> Path:
    import audio_stream

    if not isinstance(asset_id, int) or isinstance(asset_id, bool) or asset_id < 0:
        raise library.LibraryError(INVALID)
    chosen = library.LIBRARY_SPACE if space is None else space
    if not isinstance(chosen, str) or chosen not in library.ALLOWED_SPACES:
        raise library.LibraryError("That space is not available here.")
    try:
        return audio_stream.resolve_audio(asset_id=asset_id, space=chosen).path
    except audio_stream.AudioRefusal as exc:
        raise library.LibraryError(exc.message, exc.status) from None


def report(asset_id: object, space: object = None) -> dict[str, object]:
    """``GET /api/key-timeline``: the cached timeline for one track id."""
    return timeline(_resolve(asset_id, space))


def action(payload: Mapping[str, object]) -> dict[str, object]:
    """``POST /api/key-timeline``: ``analyze`` one id, or ``rebuild``.

    ``rebuild`` with an ``id`` forgets that track; without one it forgets
    every cached timeline.
    """
    kind = payload.get("action")
    if kind == "analyze":
        return timeline(_resolve(payload.get("id"), payload.get("space")), analyze_now=True)
    if kind == "rebuild":
        if payload.get("id") is None:
            return rebuild()
        return rebuild(_resolve(payload.get("id"), payload.get("space")))
    raise library.LibraryError(INVALID)
