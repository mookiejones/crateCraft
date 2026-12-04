"""Integrated loudness of one audio file, cached beside settings (#544).

The measure follows ITU-R BS.1770 on the decoded mono mix: K-weighting,
400 ms blocks with 75% overlap, an absolute gate at -70 LUFS, and a
relative gate 10 LU under the absolute-gated level. The K-weighting is
applied as a magnitude response on each 100 ms segment (Parseval), so the
whole file never sits in memory and no filter library is needed. A mono
mix reads up to 3 LU apart from a stereo meter, so this number is for
comparing tracks with each other, not for a broadcast spec.

Decoding uses the same readers as the waveform (``waveform.iter_pcm``).
The file is opened read-only. Results are cached in
``loudness-cache.json`` beside ``settings.json``, keyed by the real path,
size, mtime, and :data:`VERSION`. Nothing is written to the audio file or
to Serato.
"""

from __future__ import annotations

import json
import logging
import math
import os
import statistics
import threading
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np

logger = logging.getLogger("serato.library.loudness")

VERSION = 1
CACHE_NAME = "loudness-cache.json"
CACHE_LIMIT = 20_000
RATE = 44_100
SEGMENT = RATE // 10
ABSOLUTE_GATE = -70.0
RELATIVE_GATE = 10.0
_OFFSET = -0.691

_lock = threading.Lock()
_weights: np.ndarray | None = None


def cache_path() -> Path:
    """Return the cache file beside settings. The file is not created."""
    import app_config

    return app_config.config_dir() / CACHE_NAME


def _biquad_power(b: tuple[float, float, float], a: tuple[float, float, float], w: np.ndarray) -> np.ndarray:
    z1 = np.exp(-1j * w)
    z2 = z1 * z1
    response = (b[0] + b[1] * z1 + b[2] * z2) / (a[0] + a[1] * z1 + a[2] * z2)
    return np.abs(response) ** 2


def k_weights(size: int = SEGMENT, rate: int = RATE) -> np.ndarray:
    """Return |H(f)|² of the BS.1770 K-weighting filter on an rfft grid.

    Args:
        size: Segment length in samples.
        rate: Sample rate.

    Returns:
        One power gain per ``np.fft.rfft`` bin.
    """
    w = 2 * math.pi * np.fft.rfftfreq(size, 1 / rate) / rate
    # Bilinear designs that reproduce the BS.1770-4 48 kHz coefficients
    # at any rate (Brecht De Man's derivation, as used by pyloudnorm).
    # Stage 1: high shelf, +4 dB above about 1.7 kHz.
    gain, q, fc = 3.999843853973347, 0.7071752369554196, 1681.974450955533
    k = math.tan(math.pi * fc / rate)
    vh = 10 ** (gain / 20)
    vb = vh**0.4996667741545416
    a0 = 1 + k / q + k * k
    shelf_b = ((vh + vb * k / q + k * k) / a0, 2 * (k * k - vh) / a0, (vh - vb * k / q + k * k) / a0)
    shelf_a = (1.0, 2 * (k * k - 1) / a0, (1 - k / q + k * k) / a0)
    # Stage 2: RLB high-pass at about 38 Hz.
    q2, fc2 = 0.5003270373238773, 38.13547087602444
    k2 = math.tan(math.pi * fc2 / rate)
    a02 = 1 + k2 / q2 + k2 * k2
    pass_b = (1.0, -2.0, 1.0)
    pass_a = (1.0, 2 * (k2 * k2 - 1) / a02, (1 - k2 / q2 + k2 * k2) / a02)
    return _biquad_power(shelf_b, shelf_a, w) * _biquad_power(pass_b, pass_a, w)


def _segment_powers(chunks: Iterable[np.ndarray]) -> Iterator[float]:
    """Yield the K-weighted mean square of each full 100 ms segment."""
    global _weights
    if _weights is None:
        _weights = k_weights()
    weights = _weights
    double = np.full(SEGMENT // 2 + 1, 2.0)
    double[0] = 1.0
    if SEGMENT % 2 == 0:
        double[-1] = 1.0
    carry = np.zeros(0, dtype=np.float64)
    for chunk in chunks:
        mono = np.asarray(chunk, dtype=np.float64).ravel()
        if mono.size == 0:
            continue
        mono = np.nan_to_num(mono, nan=0.0, posinf=0.0, neginf=0.0)
        carry = np.concatenate((carry, mono))
        count = carry.size // SEGMENT
        if not count:
            continue
        frames = carry[: count * SEGMENT].reshape(count, SEGMENT)
        carry = carry[count * SEGMENT :]
        spectra = np.abs(np.fft.rfft(frames, axis=1)) ** 2
        powers = (spectra * weights * double).sum(axis=1) / (SEGMENT * SEGMENT)
        yield from (float(value) for value in powers)


def integrated(chunks: Iterable[np.ndarray]) -> float | None:
    """Return gated integrated loudness in LUFS for mono 44.1 kHz chunks.

    Args:
        chunks: Mono float samples at 44100 Hz, full scale ±1.

    Returns:
        LUFS rounded to 0.1, or None for silence or under 400 ms of audio.
    """
    segments = list(_segment_powers(chunks))
    if len(segments) < 4:
        return None
    window = np.convolve(np.asarray(segments), np.ones(4) / 4, mode="valid")
    with np.errstate(divide="ignore"):
        levels = _OFFSET + 10 * np.log10(window)
    kept = window[levels > ABSOLUTE_GATE]
    if kept.size == 0:
        return None
    relative = _OFFSET + 10 * math.log10(float(kept.mean())) - RELATIVE_GATE
    final = window[(levels > ABSOLUTE_GATE) & (levels > relative)]
    if final.size == 0:
        return None
    return round(_OFFSET + 10 * math.log10(float(final.mean())), 1)


def _key(path: Path) -> tuple[str, str] | None:
    try:
        real = path.resolve()
        stat = real.stat()
    except OSError:
        return None
    return str(real), f"{stat.st_size}:{stat.st_mtime_ns}:{VERSION}"


def _read_cache() -> dict[str, dict[str, object]]:
    try:
        data = json.loads(cache_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or data.get("version") != VERSION or not isinstance(data.get("entries"), dict):
        return {}
    return {key: value for key, value in data["entries"].items() if isinstance(value, dict)}


def _write_cache(entries: dict[str, dict[str, object]]) -> None:
    if len(entries) > CACHE_LIMIT:
        entries = dict(list(entries.items())[-CACHE_LIMIT:])
    path = cache_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps({"version": VERSION, "entries": entries}) + "\n", encoding="utf-8")
        os.replace(temporary, path)
    except OSError:
        # A cache that cannot be saved is measured again next time.
        logger.warning("Loudness cache could not be saved")


def cached(path: Path) -> tuple[bool, float | None]:
    """Return whether a fresh cache entry exists, and its value.

    Args:
        path: Audio file.

    Returns:
        ``(True, LUFS or None)`` when the cache has this file at this size
        and mtime, else ``(False, None)``. The file is not decoded.
    """
    key = _key(path)
    if key is None:
        return False, None
    with _lock:
        entry = _read_cache().get(key[0])
    if entry is None or entry.get("stamp") != key[1]:
        return False, None
    value = entry.get("lufs")
    return True, float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def measure_many(paths: Iterable[Path]) -> dict[Path, float | None]:
    """Measure several files and save every result in one cache write.

    A file that cannot be decoded is cached as None so it is not tried
    again until it changes.

    Args:
        paths: Audio files. They are opened read-only.

    Returns:
        LUFS, or None, for each path that could be stat'ed.
    """
    import waveform

    results: dict[Path, float | None] = {}
    fresh: dict[str, dict[str, object]] = {}
    for path in paths:
        key = _key(path)
        if key is None:
            continue
        try:
            value = integrated(waveform.iter_pcm(Path(key[0])))
        except (waveform.WaveformUnavailable, waveform.DecodeError, OSError, ValueError, MemoryError):
            value = None
        results[path] = value
        fresh[key[0]] = {"stamp": key[1], "lufs": value}
    if fresh:
        with _lock:
            entries = _read_cache()
            entries.update(fresh)
            _write_cache(entries)
    return results


GAP = 6.0
MIN_MEASURED = 3


@dataclass(frozen=True, slots=True)
class LoudnessOutlier:
    """One track whose loudness sits far from the crate.

    Attributes:
        path: Audio path.
        title: Track title.
        artist: Track artist.
        lufs: Measured loudness.
        gap: ``lufs`` minus the crate median, in LU. Negative is quieter.
    """

    path: str
    title: str
    artist: str
    lufs: float
    gap: float


@dataclass(frozen=True, slots=True)
class CrateLoudness:
    """Loudness of one crate against itself.

    Attributes:
        median: Median LUFS of the measured tracks, or None when fewer than
            :data:`MIN_MEASURED` were measured.
        measured: Tracks with a loudness value.
        unmeasured: Tracks with no cache entry yet. They are never flagged.
        unreadable: Tracks that were tried and could not be decoded.
        outliers: Tracks :data:`GAP` LU or more from the median.
    """

    median: float | None
    measured: int
    unmeasured: int
    unreadable: int
    outliers: tuple[LoudnessOutlier, ...]


def crate_check(tracks: Sequence[tuple[str, str, str]], *, measure: bool = False) -> CrateLoudness:
    """Compare each track's loudness with the rest of its crate.

    Args:
        tracks: ``(path, title, artist)`` for each present file in the crate.
        measure: Decode files that have no fresh cache entry. False reads the
            cache only, so a crate with no cache lists nothing and fails
            nothing.

    Returns:
        The crate summary. A track is flagged only when at least three tracks
        were measured and more tracks sit near the median than are flagged.
    """
    values: dict[str, float] = {}
    unknown: list[str] = []
    unreadable = 0
    for path, _title, _artist in tracks:
        found, value = cached(Path(path))
        if found:
            if value is None:
                unreadable += 1
            else:
                values[path] = value
        else:
            unknown.append(path)
    if measure and unknown:
        fresh = measure_many(Path(path) for path in unknown)
        by_name = {str(key): value for key, value in fresh.items()}
        still: list[str] = []
        for path in unknown:
            if path not in by_name:
                still.append(path)
            elif by_name[path] is None:
                unreadable += 1
            else:
                values[path] = float(by_name[path])  # type: ignore[arg-type]
        unknown = still
    if len(values) < MIN_MEASURED:
        return CrateLoudness(None, len(values), len(unknown), unreadable, ())
    median = round(float(statistics.median(values.values())), 1)
    flagged = [
        LoudnessOutlier(path, title, artist, values[path], round(values[path] - median, 1))
        for path, title, artist in tracks
        if path in values and abs(values[path] - median) >= GAP
    ]
    if len(values) - len(flagged) <= len(flagged):
        flagged = []
    return CrateLoudness(median, len(values), len(unknown), unreadable, tuple(flagged))
