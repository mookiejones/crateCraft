"""On-device mix-compatibility suggestions next to related tracks (#543).

A candidate "will mix" with the open track only when both its key and its
tempo fit: the key is the same, the relative major or minor, or one step
around the Camelot wheel, and the BPM is within the related-tracks pitch
window (6%), counting half and double time. Energy and shared crates are
not used here; those stay in the broader related-tracks suggestions.

The score is the key points plus a tempo-closeness share, as a percentage
of a perfect match. The open track itself is never listed.

Rankings are cached in ``mix-compat.json`` beside ``settings.json``, never
in the Serato library. A cache entry is keyed by the library file, the
space, the open track, and an optional crate, and carries a fingerprint of
every candidate's id, path, key, and BPM. A changed key or BPM anywhere in
that scope makes the entry stale, and it is rebuilt on the next request.
``POST /api/mix-compat`` with ``action`` ``rebuild`` drops the whole cache.
No network call is made and Serato is not written.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time
from collections.abc import Mapping, Sequence
from pathlib import Path

import library
import related

logger = logging.getLogger("serato.library.mix_compat")

CACHE_NAME = "mix-compat.json"
CACHE_LIMIT = 300
SUGGEST_LIMIT = 12
SAVE_FAILED = "The mix suggestions could not be saved."
INVALID = "That request is not valid."
_PERFECT = related.SCORE_SAME_KEY + related.SCORE_BPM

_lock = threading.Lock()


def cache_path() -> Path:
    """Return the cache file beside settings. The file is not created."""
    import app_config

    return app_config.config_dir() / CACHE_NAME


def compatibility(
    anchor: related.CatalogTrack, other: related.CatalogTrack
) -> dict[str, object] | None:
    """Score how well ``other`` mixes out of ``anchor``.

    Args:
        anchor: Open track.
        other: Candidate.

    Returns:
        ``score`` (1–100), ``key_relation`` (``same``, ``relative``, or
        ``adjacent``), ``tempo_relation`` (``tempo``, ``half``, or
        ``double``), and ``tempo_delta`` as a percentage. None when the key
        or the tempo does not fit, or either one is unknown.
    """
    key = related.key_relation(anchor.key, other.key)
    if key is None or anchor.bpm is None or other.bpm is None:
        return None
    tempo = related.bpm_relation(anchor.bpm, other.bpm)
    if tempo is None:
        return None
    kind, delta = tempo
    tolerance = related.BPM_TOLERANCE
    tempo_points = max(1, round(related.SCORE_BPM * (1 - min(delta, tolerance) / tolerance)))
    points = related._KEY_POINTS[key] + tempo_points
    return {
        "score": max(1, min(100, round(100 * points / _PERFECT))),
        "key_relation": key,
        "tempo_relation": kind,
        "tempo_delta": round(delta * 100, 1),
    }


def rank(
    anchor: related.CatalogTrack,
    catalog: Sequence[related.CatalogTrack],
    crate_id: int | None = None,
) -> list[dict[str, object]]:
    """Return up to 12 tracks that mix with ``anchor``, best first.

    Ties break on title, then asset id, so the order is stable. The anchor,
    and any track that shares its file path, is left out.
    """
    anchor_path = anchor.path.casefold() if anchor.path else ""
    ranked: list[tuple[int, str, int, related.CatalogTrack, dict[str, object]]] = []
    for track in catalog:
        if track.asset_id == anchor.asset_id:
            continue
        if anchor_path and track.path and track.path.casefold() == anchor_path:
            continue
        if crate_id is not None and crate_id not in track.crate_ids:
            continue
        scored = compatibility(anchor, track)
        if scored is None:
            continue
        score = scored["score"]
        assert isinstance(score, int)
        ranked.append((-score, track.title.casefold(), track.asset_id, track, scored))
    ranked.sort(key=lambda item: (item[0], item[1], item[2]))
    return [
        {
            "asset_id": track.asset_id,
            "path": track.path,
            "title": track.title,
            "artist": track.artist,
            "bpm": track.bpm,
            "key": track.key,
            "length_ms": track.length_ms,
            **scored,
        }
        for _neg, _title, _id, track, scored in ranked[:SUGGEST_LIMIT]
    ]


def _fingerprint(
    anchor: related.CatalogTrack,
    catalog: Sequence[related.CatalogTrack],
    crate_id: int | None,
) -> str:
    digest = hashlib.sha256()
    for track in [anchor, *catalog]:
        if crate_id is not None and track is not anchor and crate_id not in track.crate_ids:
            continue
        digest.update(
            json.dumps([track.asset_id, track.path, track.title, track.key, track.bpm]).encode("utf-8")
        )
    return digest.hexdigest()


def _entry_key(space: str, path: str, crate_id: int | None) -> str:
    master = str(Path(library.MASTER).resolve())
    return json.dumps([master, space, path, crate_id])


def _read_cache() -> dict[str, dict[str, object]]:
    try:
        data = json.loads(cache_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or data.get("version") != 1:
        return {}
    entries = data.get("entries")
    if not isinstance(entries, dict):
        return {}
    return {key: value for key, value in entries.items() if isinstance(key, str) and isinstance(value, dict)}


def _write_cache(entries: Mapping[str, Mapping[str, object]]) -> None:
    kept = sorted(entries.items(), key=lambda item: float(str(item[1].get("built_at", 0))), reverse=True)
    trimmed = dict(kept[:CACHE_LIMIT])
    path = cache_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps({"version": 1, "entries": trimmed}, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(temporary, path)
    except OSError:
        logger.exception("Mix suggestion cache failed")
        raise library.LibraryError(SAVE_FAILED, 500) from None


def report(path: str, *, space: str = library.LIBRARY_SPACE, crate: int | None = None) -> dict[str, object]:
    """Return mix suggestions for one track, from the cache when it is fresh.

    Args:
        path: File path or Serato ``portable_id`` of the open track.
        space: Space whose tracks are ranked.
        crate: When set, only members of that crate are ranked.

    Returns:
        ``path``, ``cached`` (true when read from a fresh cache entry),
        ``built_at`` (seconds since the epoch), and ``suggestions``. A track
        that is not in the library has no suggestions and is not cached.

    Raises:
        LibraryError: Unknown space, missing library, or a cache that could
            not be saved.
    """
    if space not in library.ALLOWED_SPACES:
        raise library.LibraryError("That space is not available here.")
    catalog = related.load_catalog(space)
    anchor = related.match_catalog(catalog, path)
    if anchor is None:
        return {"path": path, "cached": False, "built_at": None, "suggestions": []}
    key = _entry_key(space, anchor.path or path, crate)
    fingerprint = _fingerprint(anchor, catalog, crate)
    with _lock:
        entries = _read_cache()
        hit = entries.get(key)
        if hit is not None and hit.get("fingerprint") == fingerprint and isinstance(hit.get("suggestions"), list):
            return {
                "path": anchor.path or path,
                "cached": True,
                "built_at": hit.get("built_at"),
                "suggestions": hit["suggestions"],
            }
        suggestions = rank(anchor, catalog, crate)
        built_at = time.time()
        entries[key] = {"fingerprint": fingerprint, "built_at": built_at, "suggestions": suggestions}
        _write_cache(entries)
    return {"path": anchor.path or path, "cached": False, "built_at": built_at, "suggestions": suggestions}


def rebuild() -> dict[str, object]:
    """Drop every cached ranking so the next request recomputes it.

    Returns:
        ``cleared``: how many entries were dropped.

    Raises:
        LibraryError: The cache file could not be removed.
    """
    with _lock:
        count = len(_read_cache())
        try:
            cache_path().unlink(missing_ok=True)
        except OSError:
            logger.exception("Mix suggestion cache could not be removed")
            raise library.LibraryError(SAVE_FAILED, 500) from None
    return {"cleared": count}


def action(payload: Mapping[str, object]) -> dict[str, object]:
    """Run ``POST /api/mix-compat``. Only ``rebuild`` is accepted."""
    if payload.get("action") != "rebuild":
        raise library.LibraryError(INVALID)
    return rebuild()
