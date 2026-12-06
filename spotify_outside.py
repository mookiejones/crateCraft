"""Classify a Serato outside change that only analyzed Spotify tracks.

The compare reads two snapshot database copies and the frame hashes stored
beside them. It does not open the live library for writing. A row is
Spotify only when ``portable_id``, ``file_name``, ``type``, or a stored
URI or path names Spotify as a URI scheme, a path segment, or a type name.
A title, an artist, and a ``third_party_type`` integer are not markers.

Analysis columns are BPM, key, key value, analysis flags, and the pending
tempo-map flag. BeatGrid and Serato Overview are analysis frames. Markers2
and crate membership are material. ``revision``, ``time_added``, and
``time_modified`` are ignored so an analyze clock does not hide a real edit.
"""

from __future__ import annotations

import re
import sqlite3
import sys
from collections.abc import Mapping, Sequence
from contextlib import closing
from pathlib import Path

_AUDIO_SUFFIXES = frozenset({
    ".mp3", ".wav", ".wave", ".aiff", ".aif", ".aifc", ".flac", ".m4a",
    ".aac", ".ogg", ".oga", ".mp4", ".wma", ".alac",
})
_SPOTIFY_WORD = re.compile(r"(?i)(?<![a-z0-9])spotify(?![a-z0-9])")
_ANALYSIS = ("bpm", "key", "key_value", "analysis_flags", "pending_tempo_map_analysis")
_ANALYSIS_SET = frozenset(_ANALYSIS)
_IGNORED = frozenset({"id", "revision", "time_modified", "time_added"})
_FRAME_KINDS = ("Markers2", "BeatGrid")

Asset = dict[str, object]
FrameMap = dict[str, dict[str, str | None]]


def spotify_marker(value: object) -> str | None:
    """Return ``spotify`` when this identity names Spotify.

    Args:
        value: One stored identity field. Titles, artists, and
            ``third_party_type`` integers are not passed as markers.

    Returns:
        ``spotify``, or None when the value is blank, names an audio file,
        or does not name Spotify.
    """
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or "\x00" in text:
        return None
    if text.casefold().startswith("spotify:"):
        return "spotify"
    parts = [part for part in re.split(r"[\\/]+", text) if part]
    if parts and Path(parts[-1]).suffix.casefold() in _AUDIO_SUFFIXES:
        return None
    for part in parts:
        if part.casefold() == "spotify":
            return "spotify"
    if _SPOTIFY_WORD.search(text):
        return "spotify"
    return None


def is_spotify(row: Mapping[str, object]) -> bool:
    """Return whether this asset row is a Spotify track.

    Args:
        row: Asset columns. Only ``portable_id``, ``uri``, ``file_name``,
            and ``type`` are read.

    Returns:
        True when one of those fields names Spotify.
    """
    for key in ("portable_id", "uri", "file_name", "type"):
        if spotify_marker(row.get(key)) is not None:
            return True
    return False


def frame_index(manifest: Mapping[str, object]) -> FrameMap:
    """Index Markers2, BeatGrid, and Overview hashes by path.

    Overview is included only when the track record has ``overview_sha256``.
    Older snapshots omit that key and are not treated as an Overview change.

    Args:
        manifest: Snapshot manifest, or a dict with a ``tracks`` list.

    Returns:
        Path to frame name to hash. A missing frame is None.
    """
    tracks = manifest.get("tracks")
    if not isinstance(tracks, list):
        return {}
    index: FrameMap = {}
    for track in tracks:
        if not isinstance(track, dict):
            continue
        path = track.get("path")
        if not isinstance(path, str) or not path:
            continue
        frames = track.get("frames")
        stored = frames if isinstance(frames, dict) else {}
        row: dict[str, str | None] = {}
        for kind in _FRAME_KINDS:
            value = stored.get(kind)
            row[kind] = value if isinstance(value, str) else None
        if "overview_sha256" in track:
            overview = track.get("overview_sha256")
            row["Overview"] = overview if isinstance(overview, str) else None
        index[path] = row
    return index


def classify_databases(
    before_db: Path,
    after_db: Path,
    before_frames: Mapping[str, Mapping[str, str | None]],
    after_frames: Mapping[str, Mapping[str, str | None]],
) -> dict[str, object]:
    """Compare two snapshot copies and name the outside change.

    Args:
        before_db: Previous snapshot's master database copy.
        after_db: New snapshot's master database copy.
        before_frames: Frame index for the previous snapshot.
        after_frames: Frame index for the new snapshot.

    Returns:
        ``kind`` is ``spotify-analysis``, ``mixed``, or ``other``.
        ``spotify_count`` is how many Spotify assets had analysis move,
        including a window that also changed something else.

    Raises:
        sqlite3.Error: If either copy cannot be read.
    """
    before_assets = _assets(before_db)
    after_assets = _assets(after_db)
    before_members = _membership(before_db)
    after_members = _membership(after_db)
    assets = _merged_assets(before_assets, after_assets)
    flags = _frame_flags(before_frames, after_frames, assets)
    return _kind_from(before_assets, after_assets, before_members, after_members, flags)


def apply_restore_filter(
    diff: dict[str, object],
    live_db: Path,
    snapshot_db: Path,
    live_frames: Mapping[str, Mapping[str, str | None]],
    snapshot_frames: Mapping[str, Mapping[str, str | None]],
    include_analysis: bool,
) -> dict[str, object]:
    """Hide analysis-only Spotify rows unless the caller asked for them.

    Args:
        diff: Restore plan to update. Cue and crate rows stay.
        live_db: Live master database, opened read-only.
        snapshot_db: Snapshot master copy, opened read-only.
        live_frames: Frame index for the library as it is now.
        snapshot_frames: Frame index for the snapshot being reviewed.
        include_analysis: When false, analysis-only Spotify rows move to
            ``analysis_hidden`` and their grids leave the shown plan.

    Returns:
        The same ``diff`` dict, with ``analysis``, ``analysis_hidden``,
        ``include_analysis``, and ``spotify_analysis_count`` set.

    Raises:
        sqlite3.Error: If either database cannot be read.
    """
    live_assets = _assets(live_db)
    snap_assets = _assets(snapshot_db)
    assets = _merged_assets(live_assets, snap_assets)
    live_members = _membership(live_db)
    snap_members = _membership(snapshot_db)
    flags = _frame_flags(snapshot_frames, live_frames, assets)
    cue_ids = _ids_for_paths(_paths_of(diff.get("cues")), assets)
    grid_ids = _ids_for_paths(_paths_of(diff.get("grids")), assets)
    material_ids = _material_ids(live_assets, snap_assets, live_members, snap_members, flags, cue_ids)
    rows: list[dict[str, object]] = []
    hidden_ids: set[int] = set()
    for asset_id in sorted(set(live_assets) | set(snap_assets)):
        live = live_assets.get(asset_id)
        snap = snap_assets.get(asset_id)
        if live is None or snap is None:
            continue
        fields = _analysis_fields(live, snap)
        frame_names = _analysis_frame_names(flags, asset_id, grid_ids)
        if not fields and not frame_names:
            continue
        identity = live if live else snap
        spotify = is_spotify(identity)
        analysis_only = spotify and asset_id not in material_ids
        row = _analysis_row(asset_id, identity, fields, frame_names, spotify, assets)
        if analysis_only:
            hidden_ids.add(asset_id)
        rows.append(row)
    shown: list[dict[str, object]] = []
    hidden: list[dict[str, object]] = []
    for row in rows:
        asset_id = row.get("id")
        if not include_analysis and isinstance(asset_id, int) and asset_id in hidden_ids:
            hidden.append(row)
        else:
            shown.append(row)
    diff["analysis"] = shown
    diff["analysis_hidden"] = hidden
    diff["include_analysis"] = bool(include_analysis)
    diff["spotify_analysis_count"] = len(hidden_ids)
    if hidden_ids and not include_analysis:
        _drop_hidden_grids(diff, hidden_ids, assets)
    return diff


def connect_ro(path: Path) -> sqlite3.Connection:
    """Open a SQLite file in read-only URI mode.

    Args:
        path: Database file.

    Returns:
        An open connection with ``query_only`` set. Rows are tuples.
        The caller closes it. A ``sqlite3.Row`` would keep the file open
        after ``close`` until garbage collection.

    Raises:
        sqlite3.Error: If every URI spelling fails.
    """
    uris: list[str] = []
    try:
        uris.append(path.resolve().as_uri() + "?mode=ro")
    except (OSError, ValueError):
        pass
    posix = f"file:{path.as_posix()}?mode=ro"
    if posix not in uris:
        uris.append(posix)
    plain = f"file:{path}?mode=ro"
    if plain not in uris:
        uris.append(plain)
    last: sqlite3.Error | None = None
    for uri in uris:
        try:
            conn = sqlite3.connect(uri, uri=True)
        except sqlite3.Error as exc:
            last = exc
            continue
        conn.execute("PRAGMA query_only=ON")
        return conn
    if last is None:
        raise sqlite3.OperationalError("The database URI could not be opened.")
    raise last


def _copied(
    conn: sqlite3.Connection, sql: str
) -> tuple[list[str], list[tuple[object, ...]]]:
    """Copy query rows as tuples and close the cursor.

    Args:
        conn: Open connection. Tuple rows. A ``sqlite3.Row`` pins the file.
        sql: Statement with no parameters.

    Returns:
        Column names and plain tuples. The cursor is closed before return.
    """
    cursor = conn.execute(sql)
    try:
        names = [str(item[0]) for item in cursor.description or ()]
        copied = [tuple(row) for row in cursor]
    finally:
        cursor.close()
    return names, copied


def _assets(db: Path) -> dict[int, Asset]:
    """Return asset rows keyed by id."""
    found: dict[int, Asset] = {}
    with closing(connect_ro(db)) as conn:
        names, copied = _copied(conn, "SELECT * FROM asset")
    for values in copied:
        record = dict(zip(names, values))
        asset_id = _asset_id(record.get("id"))
        if asset_id is None:
            continue
        found[asset_id] = record
    return found


def _membership(db: Path) -> dict[int, set[tuple[object, object, object]]]:
    """Return crate membership tuples keyed by asset id."""
    found: dict[int, set[tuple[object, object, object]]] = {}
    with closing(connect_ro(db)) as conn:
        _names, copied = _copied(
            conn,
            "SELECT container_id, asset_id, list_order FROM container_asset",
        )
    for container_id, asset_id, list_order in copied:
        parsed = _asset_id(asset_id)
        if parsed is None:
            continue
        found.setdefault(parsed, set()).add((container_id, asset_id, list_order))
    return found


def _merged_assets(
    before: Mapping[int, Asset],
    after: Mapping[int, Asset],
) -> dict[int, Asset]:
    """Prefer the later row when both copies have the asset."""
    merged = dict(before)
    merged.update(after)
    return merged


def _kind_from(
    before_assets: Mapping[int, Asset],
    after_assets: Mapping[int, Asset],
    before_members: Mapping[int, set[tuple[object, object, object]]],
    after_members: Mapping[int, set[tuple[object, object, object]]],
    flags: _FrameFlags,
) -> dict[str, object]:
    """Turn column and frame changes into a kind and a Spotify count."""
    ids = set(before_assets) | set(after_assets) | set(before_members) | set(after_members)
    ids.update(flags.by_asset)
    spotify_count = 0
    has_material = bool(flags.unlinked_markers)
    has_non_spotify = False
    has_spotify_change = False
    for asset_id in ids:
        before = before_assets.get(asset_id)
        after = after_assets.get(asset_id)
        both = before is not None and after is not None
        analysis: list[str] = []
        material_cols: list[str] = []
        if both and before is not None and after is not None:
            analysis, material_cols = _split_columns(before, after)
        new_or_gone = before is None or after is None
        membership = before_members.get(asset_id, set()) != after_members.get(asset_id, set())
        if new_or_gone and before is None and after is None and not membership:
            continue
        frame_names = flags.by_asset.get(asset_id, set())
        markers = "Markers2" in frame_names
        analysis_frames = "BeatGrid" in frame_names or "Overview" in frame_names
        changed = bool(analysis or material_cols or new_or_gone or membership or frame_names)
        if not changed:
            continue
        identity = after if after is not None else before
        spotify = identity is not None and is_spotify(identity)
        material = bool(material_cols or new_or_gone or membership or markers)
        if material:
            has_material = True
        if both and (analysis or analysis_frames) and spotify:
            spotify_count += 1
        if spotify and (analysis or analysis_frames or material):
            has_spotify_change = True
        if not spotify:
            has_non_spotify = True
    unlinked_analysis = flags.unlinked_analysis
    if (
        spotify_count > 0
        and has_spotify_change
        and not has_material
        and not has_non_spotify
        and not unlinked_analysis
    ):
        kind = "spotify-analysis"
    elif not has_material and spotify_count == 0:
        kind = "other"
    else:
        kind = "mixed"
    return {"kind": kind, "spotify_count": spotify_count}


class _FrameFlags:
    """Frame changes grouped by linked asset, plus unlinked leftovers."""

    def __init__(self) -> None:
        self.by_asset: dict[int, set[str]] = {}
        self.unlinked_markers = False
        self.unlinked_analysis = False


def _frame_flags(
    before_frames: Mapping[str, Mapping[str, str | None]],
    after_frames: Mapping[str, Mapping[str, str | None]],
    assets: Mapping[int, Asset],
) -> _FrameFlags:
    """Diff frame hashes and link each path to one asset."""
    flags = _FrameFlags()
    asset_rows = list(assets.values())
    for path in set(before_frames) | set(after_frames):
        before = before_frames.get(path, {})
        after = after_frames.get(path, {})
        changed = _changed_kinds(before, after)
        if not changed:
            continue
        asset_id = _link_path(path, asset_rows)
        if asset_id is None:
            if "Markers2" in changed:
                flags.unlinked_markers = True
            if "BeatGrid" in changed or "Overview" in changed:
                flags.unlinked_analysis = True
            continue
        flags.by_asset.setdefault(asset_id, set()).update(changed)
    return flags


def _changed_kinds(
    before: Mapping[str, str | None],
    after: Mapping[str, str | None],
) -> set[str]:
    """Return frame names whose hash changed."""
    changed: set[str] = set()
    for kind in _FRAME_KINDS:
        if _side(before, kind) != _side(after, kind):
            changed.add(kind)
    if "Overview" in before and "Overview" in after and before.get("Overview") != after.get("Overview"):
        changed.add("Overview")
    return changed


def _side(frames: Mapping[str, str | None], kind: str) -> str | None:
    """Return one hash, or None when the path or the frame is missing."""
    if kind not in frames:
        return None
    value = frames.get(kind)
    return value if isinstance(value, str) else None


def _split_columns(before: Mapping[str, object], after: Mapping[str, object]) -> tuple[list[str], list[str]]:
    """Split changed columns into analysis names and material names."""
    analysis: list[str] = []
    material: list[str] = []
    for key in sorted(set(before) & set(after)):
        if key in _IGNORED or _same(before.get(key), after.get(key)):
            continue
        if key in _ANALYSIS_SET:
            analysis.append(key)
        else:
            material.append(key)
    return analysis, material


def _analysis_fields(live: Mapping[str, object], snap: Mapping[str, object]) -> list[str]:
    """Return analysis column names that differ."""
    analysis, _material = _split_columns(snap, live)
    return analysis


def _analysis_frame_names(flags: _FrameFlags, asset_id: int, grid_ids: set[int]) -> list[str]:
    """Return BeatGrid then Overview when those frames moved."""
    names: list[str] = []
    frames = flags.by_asset.get(asset_id, set())
    if "BeatGrid" in frames or asset_id in grid_ids:
        names.append("BeatGrid")
    if "Overview" in frames:
        names.append("Overview")
    return names


def _material_ids(
    live_assets: Mapping[int, Asset],
    snap_assets: Mapping[int, Asset],
    live_members: Mapping[int, set[tuple[object, object, object]]],
    snap_members: Mapping[int, set[tuple[object, object, object]]],
    flags: _FrameFlags,
    cue_ids: set[int],
) -> set[int]:
    """Return assets whose plan row must stay visible."""
    material: set[int] = set(cue_ids)
    for asset_id in set(live_assets) | set(snap_assets):
        live = live_assets.get(asset_id)
        snap = snap_assets.get(asset_id)
        if live is None or snap is None:
            material.add(asset_id)
            continue
        _analysis, columns = _split_columns(snap, live)
        if columns:
            material.add(asset_id)
        if "Markers2" in flags.by_asset.get(asset_id, set()):
            material.add(asset_id)
    for asset_id in set(live_members) | set(snap_members):
        if live_members.get(asset_id, set()) != snap_members.get(asset_id, set()):
            material.add(asset_id)
    return material


def _analysis_row(
    asset_id: int,
    identity: Mapping[str, object],
    fields: Sequence[str],
    frames: Sequence[str],
    spotify: bool,
    assets: Mapping[int, Asset],
) -> dict[str, object]:
    """Build one analysis row for the restore plan."""
    portable = identity.get("portable_id")
    file_name = identity.get("file_name")
    if isinstance(portable, str) and portable.strip():
        path = portable
    elif isinstance(file_name, str) and file_name.strip():
        path = file_name
    else:
        path = _linked_path(asset_id, assets) or ""
    name = identity.get("name")
    return {
        "id": asset_id,
        "path": path,
        "name": name if isinstance(name, str) else "",
        "fields": list(fields),
        "frames": list(frames),
        "spotify": spotify,
    }


def _drop_hidden_grids(
    diff: dict[str, object],
    hidden_ids: set[int],
    assets: Mapping[int, Asset],
) -> None:
    """Remove grids that belong to a hidden Spotify analysis row."""
    asset_rows = list(assets.values())

    def keep(item: object) -> bool:
        if not isinstance(item, dict):
            return True
        path = item.get("path")
        if not isinstance(path, str):
            return True
        return _link_path(path, asset_rows) not in hidden_ids

    grids = diff.get("grids")
    if isinstance(grids, list):
        diff["grids"] = [item for item in grids if keep(item)]
    deleted = diff.get("deleted")
    if isinstance(deleted, dict):
        gone = deleted.get("grids")
        if isinstance(gone, list):
            deleted["grids"] = [item for item in gone if keep(item)]


def _paths_of(rows: object) -> list[str]:
    """Return path strings from a plan list."""
    if not isinstance(rows, list):
        return []
    found: list[str] = []
    for item in rows:
        if isinstance(item, dict) and isinstance(item.get("path"), str):
            found.append(item["path"])
    return found


def _ids_for_paths(paths: Sequence[str], assets: Mapping[int, Asset]) -> set[int]:
    """Return the asset id for each path that links to exactly one asset."""
    rows = list(assets.values())
    found: set[int] = set()
    for path in paths:
        asset_id = _link_path(path, rows)
        if asset_id is not None:
            found.add(asset_id)
    return found


def _link_path(path: str, assets: Sequence[Mapping[str, object]]) -> int | None:
    """Link a frame path to one asset, preferring portable id.

    More than one portable-id match stays unlinked. File name is used only
    when no portable id matches.
    """
    portable = _match_field(path, assets, "portable_id")
    if len(portable) > 1:
        return None
    if len(portable) == 1:
        return portable[0]
    named = _match_field(path, assets, "file_name")
    if len(named) == 1:
        return named[0]
    return None


def _match_field(
    path: str,
    assets: Sequence[Mapping[str, object]],
    field: str,
) -> list[int]:
    """Return asset ids whose field equals the path or is its suffix."""
    found: list[int] = []
    for asset in assets:
        ident = asset.get(field)
        asset_id = _asset_id(asset.get("id"))
        if asset_id is None or not isinstance(ident, str) or not ident.strip():
            continue
        if _path_match(path, ident):
            found.append(asset_id)
    return found


def _path_match(path: str, ident: str) -> bool:
    """Return whether a stored id is this path or its trailing suffix."""
    if "\x00" in ident:
        return False
    left = path.replace("\\", "/")
    right = ident.replace("\\", "/").lstrip("/")
    if sys.platform == "win32":
        left = left.casefold()
        right = right.casefold()
    return left == right or left.endswith("/" + right)


def _linked_path(asset_id: int, assets: Mapping[int, Asset]) -> str | None:
    """Return nothing. The row path comes from the asset identity."""
    del asset_id, assets
    return None


def _asset_id(value: object) -> int | None:
    """Return an asset id, ignoring bools."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _same(left: object, right: object) -> bool:
    """Return whether two column values are the same analysis fact."""
    if isinstance(left, memoryview):
        left = left.tobytes()
    if isinstance(right, memoryview):
        right = right.tobytes()
    if isinstance(left, bool) or isinstance(right, bool):
        return isinstance(left, bool) and isinstance(right, bool) and bool(left) is bool(right)
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return float(left) == float(right)
    return left == right
