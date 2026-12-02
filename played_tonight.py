"""Mark a track and its versions as played tonight (#387).

The mark lives in ``played-tonight.json`` beside ``settings.json``. It is
not a Serato history row and it does not change ``dj_play_count``. Tracks
Serato already played since local midnight are included by reading
``history_entry``. Linked versions come from version families (including
clean, dirty, explicit, and radio edits) and from related-track links
whose note is ``version``.

Saving a crate is a separate confirmed write. It creates ``Played tonight``
under ``_crateCraft generated`` through ``safe_write`` while Serato is
quit, and undo puts that preimage back. An empty plan does not write.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import threading
from collections.abc import Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

import library
import related
import version_family

logger = logging.getLogger("serato.library.played_tonight")

GENERATED_FOLDER = "_crateCraft generated"
CRATE_NAME = "Played tonight"
OVERLAY_NAME = "played-tonight.json"
UNDO_NAME = "played-tonight-undo.json"
UNDO_MISSING = "That undo does not match the Played tonight crate."
UNDO_STALE = "The library changed after the Played tonight crate was saved."
OVERLAY_FAILED = "The played tonight list could not be saved."
_MISSING_SNAPSHOT = "The pre-write snapshot is missing."
_EXTRA_SUFFIXES = ("radio edit", "radio mix", "explicit", "clean", "dirty")
_PAREN_INNER = re.compile(r"[\(\[\{]([^()\[\]{}]*)[\)\]\}]")

_lock = threading.Lock()


@dataclass(frozen=True)
class _Night:
    """One space's played-tonight picture. Nothing here is written yet.

    Attributes:
        day: Local calendar day ``YYYY-MM-DD``.
        catalog: Tracks in the space, in asset id order.
        by_id: Those tracks keyed by asset id.
        groups: Version component for each asset id.
        stored: Overlay ids for this day, including other spaces.
        history: Asset ids with a played history row since local midnight.
        visible: Stored marks and history plays, spread to versions.
        snapshot_id: Undo id when a preimage is still on disk.
        existing: True when ``Played tonight`` already sits under the
            generated folder.
    """

    day: str
    catalog: tuple[related.CatalogTrack, ...]
    by_id: dict[int, related.CatalogTrack]
    groups: dict[int, frozenset[int]]
    stored: tuple[int, ...]
    history: frozenset[int]
    visible: frozenset[int]
    snapshot_id: str | None
    existing: bool


def overlay_path() -> Path:
    """Return the session file beside settings.

    Returns:
        ``played-tonight.json``. The file is not created.
    """
    import app_config

    return app_config.config_dir() / OVERLAY_NAME


def _undo_path() -> Path:
    """Return the crate-undo file beside settings.

    Returns:
        ``played-tonight-undo.json``. The file is not created.
    """
    import app_config

    return app_config.config_dir() / UNDO_NAME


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
        moment = _clock()
    else:
        moment = now
    if moment.tzinfo is None:
        raise library.LibraryError("That request is not valid.")
    return moment


def _window(moment: datetime) -> tuple[int, int, str]:
    """Return local midnight, the next midnight, and the calendar day.

    Args:
        moment: Timezone-aware instant.

    Returns:
        Unix ``start`` inclusive, ``end`` exclusive, and ``YYYY-MM-DD``.
    """
    start = moment.replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=1)
    return int(start.timestamp()), int(end.timestamp()), start.date().isoformat()


def _collapse(text: str) -> str:
    """Fold case and treat dashes as spaces.

    Args:
        text: Title or artist text.

    Returns:
        A single-spaced lower-case string.
    """
    folded = text.casefold().replace("\u2019", "'").replace("`", "'")
    return re.sub(r"[\s_\-–—]+", " ", folded).strip()


def _extra_marker(title: str) -> bool:
    """Return whether a title uses a clean, dirty, explicit, or radio suffix.

    The word has to be the whole title, a trailing suffix, or the whole
    parenthetical. ``Dirty South`` is not a marker.

    Args:
        title: Track title as stored.

    Returns:
        True when one of those suffixes is present.
    """
    folded = _collapse(title)
    for suffix in _EXTRA_SUFFIXES:
        if folded == suffix or folded.endswith(" " + suffix):
            return True
    for inner in _PAREN_INNER.findall(title):
        inner_folded = _collapse(inner)
        if not inner_folded:
            continue
        for suffix in _EXTRA_SUFFIXES:
            if inner_folded == suffix or inner_folded.endswith(" " + suffix):
                return True
    return False


def _read_ids(day: str) -> tuple[int, ...]:
    """Read overlay ids for one calendar day.

    A missing, damaged, or other-day file reads as empty and is not
    rewritten.

    Args:
        day: ``YYYY-MM-DD`` from :func:`_window`.

    Returns:
        Positive asset ids, in stored order, without duplicates.
    """
    path = overlay_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ()
    if not isinstance(data, dict) or data.get("day") != day:
        return ()
    raw = data.get("ids")
    if not isinstance(raw, list):
        return ()
    found: list[int] = []
    seen: set[int] = set()
    for item in raw:
        if isinstance(item, bool) or not isinstance(item, int) or item < 1:
            continue
        if item in seen:
            continue
        seen.add(item)
        found.append(item)
    return tuple(found)


def _write_ids(day: str, ids: Sequence[int]) -> None:
    """Replace the overlay file. It stays beside settings.

    Args:
        day: Calendar day the ids belong to.
        ids: Asset ids. Duplicates are dropped.

    Raises:
        LibraryError: If the file cannot be replaced.
    """
    path = overlay_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"day": day, "ids": sorted({int(item) for item in ids})}
        text = json.dumps(payload, indent=2, sort_keys=True) + "\n"
        temporary = path.with_suffix(".json.tmp")
        temporary.write_text(text, encoding="utf-8")
        os.replace(temporary, path)
    except OSError:
        logger.exception("Played tonight file failed")
        raise library.LibraryError(OVERLAY_FAILED, 500) from None


def _library_key() -> str:
    """Key the undo record by the open library file.

    Returns:
        The resolved path of ``library.MASTER``.
    """
    return str(Path(library.MASTER).resolve())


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
        path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    except OSError:
        logger.exception("Played tonight undo file failed")
        raise library.LibraryError(OVERLAY_FAILED, 500) from None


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

    This does not hash the library and does not delete the record. Undo
    checks the fingerprint and refuses a library that has changed.

    Returns:
        The snapshot id, or None.
    """
    record = _record()
    if record is None:
        return None
    snapshot_id = str(record["snapshot_id"])
    if not _preimage_ready(snapshot_id):
        return None
    return snapshot_id


def _path_key(value: str) -> str:
    """Return the canonical path key, or an empty string.

    Args:
        value: A stored related-track path.

    Returns:
        :func:`related.identity_path`, or ``""`` when the path is unusable.
    """
    try:
        return related.identity_path(value)
    except library.LibraryError:
        return ""


def _version_link_edges(by_path: Mapping[str, int]) -> list[tuple[int, int]]:
    """Return undirected edges for links whose note is ``version``.

    A missing sidecar is no edges. The file is opened read-only and is
    not created. Any other note, including ``Version``, is not an edge.

    Args:
        by_path: Canonical path to asset id for this space.

    Returns:
        Pairs of asset ids. A path that is not in this space is dropped.
    """
    path = related.related_db_path()
    if not path.is_file():
        return []
    uri = path.resolve().as_uri() + "?mode=ro"
    try:
        conn = sqlite3.connect(uri, uri=True)
    except sqlite3.Error:
        return []
    try:
        rows = conn.execute(
            """
            SELECT t1.path AS source, t2.path AS target
            FROM link l
            JOIN track t1 ON t1.id = l.from_track_id
            JOIN track t2 ON t2.id = l.to_track_id
            WHERE l.note = ?
            """,
            (version_family.VERSION_NOTE,),
        ).fetchall()
    except sqlite3.Error:
        return []
    finally:
        conn.close()
    edges: list[tuple[int, int]] = []
    for source, target in rows:
        left = by_path.get(_path_key(str(source or "")))
        right = by_path.get(_path_key(str(target or "")))
        if left is None or right is None or left == right:
            continue
        edges.append((left, right))
    return edges


def _groups(catalog: Sequence[related.CatalogTrack]) -> dict[int, frozenset[int]]:
    """Group asset ids that are versions of one recording.

    Version families, clean/dirty/explicit/radio titles that share an
    artist and a stem, and ``version`` links are one component. A remix
    whose stem differs stays out. A title with no version marker is not
    grouped with a same-titled remix.

    Args:
        catalog: Tracks in one space.

    Returns:
        Asset id to the frozenset of ids in its component, including itself.
    """
    parent = {track.asset_id: track.asset_id for track in catalog}

    def find(item: int) -> int:
        while parent[item] != item:
            parent[item] = parent[parent[item]]
            item = parent[item]
        return item

    def union(left: int, right: int) -> None:
        root_left, root_right = find(left), find(right)
        if root_left != root_right:
            parent[root_right] = root_left

    for family in version_family.group_tracks(catalog):
        ids = [track.asset_id for track in family.tracks]
        for asset_id in ids[1:]:
            union(ids[0], asset_id)
    buckets: dict[tuple[str, str], list[related.CatalogTrack]] = {}
    for track in catalog:
        artist_key = _collapse(track.artist)
        title_stem = version_family.stem(track.title)
        if not artist_key or not title_stem:
            continue
        buckets.setdefault((artist_key, title_stem), []).append(track)
    for tracks in buckets.values():
        if len(tracks) < 2:
            continue
        if not any(_extra_marker(track.title) for track in tracks):
            continue
        anchor = tracks[0].asset_id
        for track in tracks[1:]:
            union(anchor, track.asset_id)
    by_path = {track.path: track.asset_id for track in catalog if track.path}
    for left, right in _version_link_edges(by_path):
        if left in parent and right in parent:
            union(left, right)
    groups: dict[int, set[int]] = {}
    for asset_id in parent:
        groups.setdefault(find(asset_id), set()).add(asset_id)
    frozen = {root: frozenset(ids) for root, ids in groups.items()}
    return {asset_id: frozen[find(asset_id)] for asset_id in parent}


def _history_ids(start: int, end: int, catalog_ids: set[int]) -> frozenset[int]:
    """Return asset ids played in ``[start, end)``.

    Only rows with ``played`` equal to 1 count. The library is opened
    read-only. Play counts are not changed.

    Args:
        start: Inclusive unix seconds.
        end: Exclusive unix seconds.
        catalog_ids: Asset ids in this space.

    Returns:
        The subset of those ids that were played in the window.
    """
    conn = library.read_conn()
    try:
        rows = conn.execute(
            """
            SELECT asset_id FROM history_entry
            WHERE played = 1 AND start_time >= ? AND start_time < ?
            """,
            (start, end),
        ).fetchall()
    finally:
        conn.close()
    found: set[int] = set()
    for row in rows:
        asset_id = row["asset_id"]
        if isinstance(asset_id, bool) or not isinstance(asset_id, int):
            continue
        if asset_id in catalog_ids:
            found.add(asset_id)
    return frozenset(found)


def _existing_crate() -> bool:
    """Return whether the generated Played tonight crate is already there.

    Returns:
        True when that child exists. A same-named crate elsewhere does
        not count. The library is opened read-only.
    """
    conn = library.read_conn()
    try:
        root_id = library._space_root(conn, library.LIBRARY_SPACE)
        generated = library._find_child(conn, root_id, GENERATED_FOLDER, 1)
        if generated is None:
            return False
        return library._find_child(conn, int(generated), CRATE_NAME, 1) is not None
    except library.LibraryError:
        return False
    finally:
        conn.close()


def _spread(seeds: set[int], groups: Mapping[int, frozenset[int]]) -> frozenset[int]:
    """Return seeds plus every version component they touch.

    Args:
        seeds: Asset ids that were marked or played.
        groups: Component for each asset id.

    Returns:
        The visible set. A seed that is not in ``groups`` is dropped.
    """
    visible: set[int] = set()
    for asset_id in seeds:
        component = groups.get(asset_id)
        if component is None:
            continue
        visible.update(component)
    return frozenset(visible)


def _load(space: str, moment: datetime) -> _Night:
    """Read the catalog, history, overlay, and version graph.

    Args:
        space: Space name.
        moment: Timezone-aware instant used for local midnight.

    Returns:
        The night picture. No file is written.

    Raises:
        LibraryError: If the space or the library cannot be read.
    """
    if space not in library.ALLOWED_SPACES:
        raise library.LibraryError("That space is not available here.")
    start, end, day = _window(moment)
    catalog = tuple(related.load_catalog(space))
    by_id = {track.asset_id: track for track in catalog}
    groups = _groups(catalog)
    stored = _read_ids(day)
    history = _history_ids(start, end, set(by_id))
    seeds = (set(stored) & set(by_id)) | set(history)
    return _Night(
        day=day,
        catalog=catalog,
        by_id=by_id,
        groups=groups,
        stored=stored,
        history=history,
        visible=_spread(seeds, groups),
        snapshot_id=_stored_snapshot(),
        existing=_existing_crate() if space == library.LIBRARY_SPACE else False,
    )


def _reasons(asset_id: int, night: _Night) -> list[str]:
    """Return why one track is in the visible set.

    Args:
        asset_id: Asset id.
        night: The picture that contains it.

    Returns:
        ``marked``, ``history``, and ``version``, in that order, for the
        reasons that apply. ``version`` means the track itself was not
        marked and was not played; a linked version was.
    """
    reasons: list[str] = []
    if asset_id in night.stored:
        reasons.append("marked")
    if asset_id in night.history:
        reasons.append("history")
    if not reasons:
        reasons.append("version")
    return reasons


def _payload(
    night: _Night,
    *,
    preview: bool,
    written: bool,
    changed: bool,
    overlay_written: bool,
) -> dict[str, object]:
    """Build the JSON object the page reads.

    Args:
        night: Picture to describe.
        preview: True when this response did not write the library.
        written: True when a crate write finished.
        changed: True when the overlay set changed.
        overlay_written: True when the session file was replaced.

    Returns:
        The report. ``written`` is the library, not the session file.
    """
    tracks = []
    for asset_id in sorted(night.visible):
        track = night.by_id[asset_id]
        tracks.append(
            {
                "id": asset_id,
                "title": track.title,
                "artist": track.artist,
                "reasons": _reasons(asset_id, night),
            }
        )
    overlay = sorted(asset_id for asset_id in night.stored if asset_id in night.by_id)
    return {
        "day": night.day,
        "preview": preview,
        "written": written,
        "changed": changed,
        "overlay_written": overlay_written,
        "tracks": tracks,
        "ids": [track["id"] for track in tracks],
        "overlay": overlay,
        "from_history": sorted(night.history),
        "count": len(tracks),
        "folder": GENERATED_FOLDER,
        "crate": CRATE_NAME,
        "existing": night.existing,
        "snapshot_id": night.snapshot_id,
    }


def report(space: str, *, now: datetime | None = None) -> dict[str, object]:
    """Describe played tonight for one space. Writes nothing.

    Args:
        space: Space name.
        now: Clock for tests. None uses the local time.

    Returns:
        The report with ``preview`` true and ``written`` false.

    Raises:
        LibraryError: If the space or the library cannot be read.
    """
    night = _load(space, _moment(now))
    return _payload(night, preview=True, written=False, changed=False, overlay_written=False)


def _one_id(value: object) -> int:
    """Return one asset id.

    Args:
        value: JSON id. Booleans are rejected.

    Returns:
        The id.

    Raises:
        LibraryError: If the value is not a positive integer.
    """
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise library.LibraryError("That request is not valid.")
    return value


def _request_ids(payload: Mapping[str, object]) -> list[int]:
    """Read ``id`` or ``ids`` from a request.

    Args:
        payload: JSON object.

    Returns:
        The ids, in request order, without duplicates.

    Raises:
        LibraryError: If both are missing or a value is the wrong type.
            The message is ``Track id is required.`` when the field is absent.
    """
    if "ids" in payload and payload.get("ids") is not None:
        raw = payload.get("ids")
        if not isinstance(raw, list) or isinstance(raw, str):
            raise library.LibraryError("That request is not valid.")
        found = [_one_id(item) for item in raw]
    elif "id" in payload and payload.get("id") is not None:
        found = [_one_id(payload.get("id"))]
    else:
        raise library.LibraryError("Track id is required.")
    unique: list[int] = []
    seen: set[int] = set()
    for asset_id in found:
        if asset_id in seen:
            continue
        seen.add(asset_id)
        unique.append(asset_id)
    if not unique:
        raise library.LibraryError("Track id is required.")
    return unique


def _component_of(night: _Night, asset_ids: Sequence[int]) -> frozenset[int]:
    """Return the version component for each requested id.

    Args:
        night: Picture for this space.
        asset_ids: Ids the request named.

    Returns:
        Every id in those components.

    Raises:
        LibraryError: If an id is not in this space. Nothing is written
            when this raises.
    """
    found: set[int] = set()
    for asset_id in asset_ids:
        component = night.groups.get(asset_id)
        if component is None:
            raise library.LibraryError("Track is not in this space.", 404)
        found.update(component)
    return frozenset(found)


def _replace_overlay(day: str, ids: Sequence[int], previous: Sequence[int]) -> bool:
    """Write ids when they differ from what is already stored.

    Args:
        day: Calendar day.
        ids: New id set.
        previous: Ids read for this day.

    Returns:
        True when the file was replaced.
    """
    new_ids = tuple(sorted({int(item) for item in ids}))
    old_ids = tuple(sorted(previous))
    if new_ids == old_ids:
        return False
    _write_ids(day, new_ids)
    return True


def mark(
    space: str,
    asset_ids: Sequence[int],
    *,
    now: datetime | None = None,
) -> dict[str, object]:
    """Add a track and its versions to the session overlay.

    The Serato library is not written. A second mark of the same component
    leaves the file as it was.

    Args:
        space: Space name.
        asset_ids: Tracks the DJ marked.
        now: Clock for tests.

    Returns:
        The report. ``written`` is false. ``overlay_written`` is true when
        the session file changed.

    Raises:
        LibraryError: If an id is not in this space, before any write.
    """
    moment = _moment(now)
    with _lock:
        night = _load(space, moment)
        component = _component_of(night, asset_ids)
        updated = set(night.stored) | set(component)
        wrote = _replace_overlay(night.day, tuple(updated), night.stored)
    fresh = _load(space, moment)
    return _payload(fresh, preview=False, written=False, changed=wrote, overlay_written=wrote)


def clear(
    space: str,
    asset_ids: Sequence[int] | None,
    *,
    clear_all: bool,
    now: datetime | None = None,
) -> dict[str, object]:
    """Remove overlay marks. History plays stay visible.

    Args:
        space: Space name.
        asset_ids: Tracks to clear, including their versions. Ignored when
            ``clear_all`` is true.
        clear_all: True clears every overlay id for today.
        now: Clock for tests.

    Returns:
        The report. The library is not written.

    Raises:
        LibraryError: If an id is not in this space, before any write.
    """
    moment = _moment(now)
    with _lock:
        night = _load(space, moment)
        if clear_all:
            updated: set[int] = set()
        else:
            component = _component_of(night, asset_ids or ())
            updated = set(night.stored) - set(component)
        wrote = _replace_overlay(night.day, tuple(updated), night.stored)
    fresh = _load(space, moment)
    return _payload(fresh, preview=False, written=False, changed=wrote, overlay_written=wrote)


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


def _members(conn: sqlite3.Connection, crate_id: int) -> list[int]:
    """List asset ids in one crate.

    Args:
        conn: Open connection.
        crate_id: Container id.

    Returns:
        Asset ids in list order.
    """
    return [
        int(row[0])
        for row in conn.execute(
            """
            SELECT ca.asset_id FROM container_asset ca
            JOIN location_container lc ON lc.id = ca.location_container_id
            WHERE lc.container_id = ?
            ORDER BY ca.list_order, ca.id
            """,
            (crate_id,),
        )
    ]


def create(space: str, *, now: datetime | None = None) -> dict[str, object]:
    """Write the Played tonight crate through ``safe_write``.

    Members are the visible set: overlay marks, history since local
    midnight, and their versions. Serato must be quit. An empty set does
    not write. A crate that already holds that set does not write. A
    same-named crate outside the generated folder is left alone. History
    rows and play counts are not changed.

    Args:
        space: Space name. Only the Serato Library space is written.
        now: Clock for tests.

    Returns:
        ``written`` true with ``id``, ``snapshot_id``, and ``replaced``
        when a previous generated crate was removed. ``written`` false
        when nothing would change.

    Raises:
        LibraryError: If the space cannot be read, or the write is refused.
        library.SeratoOpen: If Serato still holds the library.
    """
    import safe_write
    import smart_presets

    if space not in library.ALLOWED_SPACES:
        raise library.LibraryError("That space is not available here.")
    if space != library.LIBRARY_SPACE:
        raise library.LibraryError("That space is not available here.")
    moment = _moment(now)
    night = _load(space, moment)
    wanted = tuple(sorted(night.visible))
    if not wanted:
        body = _payload(night, preview=False, written=False, changed=False, overlay_written=False)
        return body
    conn = library.read_conn()
    try:
        root_id = library._space_root(conn, space)
        generated = library._find_child(conn, root_id, GENERATED_FOLDER, 1)
        current = None if generated is None else library._find_child(conn, int(generated), CRATE_NAME, 1)
        same = current is not None and sorted(_members(conn, int(current))) == list(wanted)
    finally:
        conn.close()
    if same:
        body = _payload(night, preview=False, written=False, changed=False, overlay_written=False)
        return body

    def apply(write_conn: sqlite3.Connection, write: safe_write.Session) -> dict[str, object]:
        """Replace the generated crate in one session."""
        ids = wanted
        root = library._space_root(write_conn, space)
        generated_id = library._find_child(write_conn, root, GENERATED_FOLDER, 1)
        warning: object = None
        if generated_id is None:
            made = library._create_crate(write_conn, space, root, GENERATED_FOLDER, False, None)
            generated_id = made["id"]
            if not isinstance(generated_id, int):
                raise library.LibraryError("The crate could not be created.")
            _expect_named(write, generated_id, GENERATED_FOLDER)
            warning = made.get("warning")
        else:
            generated_id = int(generated_id)
        replaced: dict[str, object] | None = None
        old = library._find_child(write_conn, generated_id, CRATE_NAME, 1)
        if old is not None:
            replaced = {"id": int(old), "name": CRATE_NAME}
            library._delete_crate(write_conn, space, int(old))
        created = library._create_crate(write_conn, space, generated_id, CRATE_NAME, False, None)
        crate_id = created["id"]
        if not isinstance(crate_id, int):
            raise library.LibraryError("The crate could not be created.")
        write.set_target(CRATE_NAME)
        _expect_named(write, crate_id, CRATE_NAME)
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

    result = safe_write.run("played_tonight", CRATE_NAME, apply)
    snapshot_id = result.get("snapshot_id")
    if isinstance(snapshot_id, str) and snapshot_id:
        try:
            _remember(snapshot_id)
        except (OSError, sqlite3.Error, library.LibraryError):
            result.pop("snapshot_id", None)
    else:
        result.pop("snapshot_id", None)
    fresh = _load(space, moment)
    body = _payload(fresh, preview=False, written=True, changed=False, overlay_written=False)
    body.update(result)
    body["written"] = True
    body["preview"] = False
    return body


def undo(snapshot_id: str) -> dict[str, object]:
    """Put the crate preimage back when the library still matches.

    Args:
        snapshot_id: Id returned by :func:`create`.

    Returns:
        ``undone`` true. The overlay file is left as it was.

    Raises:
        LibraryError: The id does not match, the library changed, or the
            preimage is missing.
        library.SeratoOpen: Serato still holds the library.
    """
    import safe_write
    import tonight_crates

    if not isinstance(snapshot_id, str) or not snapshot_id:
        raise library.LibraryError(UNDO_MISSING, 409)
    record = _record()
    if record is None or record.get("snapshot_id") != snapshot_id:
        raise library.LibraryError(UNDO_MISSING, 409)
    if not _preimage_ready(snapshot_id):
        _forget()
        raise library.LibraryError(UNDO_MISSING, 409)
    if tonight_crates._fingerprint() != record["fingerprint"]:
        raise library.LibraryError(UNDO_STALE, 409)
    try:
        safe_write.undo_preimage(snapshot_id, operation="played_tonight_undo", target=CRATE_NAME)
    except library.LibraryError as exc:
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
        "crate": CRATE_NAME,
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
        raise library.LibraryError("That space is not available here.")
    return space


def action(payload: Mapping[str, object], *, now: datetime | None = None) -> dict[str, object]:
    """Run one ``POST /api/played-tonight`` request.

    ``mark`` and ``clear`` write the session file only. ``create`` and
    ``undo`` write the library only when ``confirm`` is true. A clock in
    the JSON body is ignored.

    Args:
        payload: ``action`` is ``preview``, ``mark``, ``clear``, ``create``,
            or ``undo``. ``mark`` and ``clear`` take ``id`` or ``ids``.
            ``clear`` with ``all`` true clears the session. ``create`` and
            ``undo`` take ``confirm``. ``undo`` with ``confirm`` also takes
            ``snapshot_id``.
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
        if payload.get("id") is None and payload.get("ids") is None:
            return report(space, now=now)
        asset_ids = _request_ids(payload)
        night = _load(space, _moment(now))
        component = _component_of(night, asset_ids)
        body = report(space, now=now)
        body["would_add"] = sorted(component - set(night.stored))
        return body
    if kind == "mark":
        return mark(space, _request_ids(payload), now=now)
    if kind == "clear":
        if payload.get("all") is True:
            return clear(space, None, clear_all=True, now=now)
        return clear(space, _request_ids(payload), clear_all=False, now=now)
    if kind == "create":
        if payload.get("confirm") is not True:
            return report(space, now=now)
        return create(space, now=now)
    if kind == "undo":
        if payload.get("confirm") is not True:
            night = _load(space, _moment(now))
            body = _payload(night, preview=True, written=False, changed=False, overlay_written=False)
            body["undone"] = False
            return body
        snapshot_id = payload.get("snapshot_id")
        if not isinstance(snapshot_id, str):
            raise library.LibraryError(UNDO_MISSING, 409)
        return undo(snapshot_id)
    raise library.LibraryError("That action is not available.")
