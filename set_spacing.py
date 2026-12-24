"""Warn-only same-song and same-artist spacing for a set crate (#582).

The check reads crate order, titles, and artists. It never deletes, hides,
or reorders a track, and it does not write a review crate. Venue repeats
across History stay on #520.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass

import library

_PAREN_RE = re.compile(r"[\(\[\{]([^()\[\]{}]*)[\)\]\}]")
_VERSION_WORD = re.compile(
    r"\b("
    r"remix|edit|rework|bootleg|vip|remaster|instrumental|"
    r"acapella|a cappella|original mix|radio mix|club mix|"
    r"extended mix|dub mix|mix|version"
    r")\b"
)
_TRAILING_VERSION = re.compile(
    r"[\s_\-–—]+("
    r"remix|radio edit|club mix|original mix|extended mix|"
    r"dub mix|instrumental|acapella|a cappella|edit|rework"
    r")\s*$"
)


@dataclass(frozen=True, slots=True)
class SpacingTrack:
    """One crate member used by the spacing check.

    Attributes:
        asset_id: Library asset id.
        title: Stored title, or the file name when the title is blank.
        artist: Stored artist. Blank artists are not matched.
        crate: Display label of the crate that holds this row.
    """

    asset_id: int
    title: str
    artist: str
    crate: str


@dataclass(frozen=True, slots=True)
class SameSong:
    """Two or more versions of one song by the same artist.

    Attributes:
        artist: Artist text from the first track.
        stem: Title stem after version words are removed.
        tracks: The versions, in crate order.
    """

    artist: str
    stem: str
    tracks: tuple[SpacingTrack, ...]


@dataclass(frozen=True, slots=True)
class SameArtist:
    """The same artist on two neighbouring tracks in one crate.

    Attributes:
        artist: Artist text from the first track.
        crate: Display label of that crate.
        first: Earlier track in crate order.
        second: Next track in crate order.
    """

    artist: str
    crate: str
    first: SpacingTrack
    second: SpacingTrack


@dataclass(frozen=True, slots=True)
class SetSpacing:
    """Spacing warnings for one selected crate tree.

    Attributes:
        same_song: Version groups in the selected crate and its subcrates.
        same_artist: Back-to-back pairs, each inside one crate's order.
    """

    same_song: tuple[SameSong, ...]
    same_artist: tuple[SameArtist, ...]

    def flagged(self) -> bool:
        """Return whether any spacing warning is present."""
        return bool(self.same_song or self.same_artist)


def collapse(text: str) -> str:
    """Fold case and treat dashes as spaces.

    Args:
        text: Raw title or artist.

    Returns:
        A single-spaced lower-case string. Empty when the input is blank.
    """
    folded = text.casefold().replace("\u2019", "'").replace("`", "'")
    return re.sub(r"[\s_\-–—]+", " ", folded).strip()


def song_stem(title: str) -> str:
    """Return the song title with remix, edit, and mix markers removed.

    Args:
        title: Track title as stored.

    Returns:
        The collapsed stem. Empty when nothing remains.
    """
    current = title
    for _ in range(8):
        updated = _PAREN_RE.sub(_drop_version_group, current)
        updated = re.sub(r"[ \t]+", " ", updated).strip()
        if updated == current:
            break
        current = updated
    folded = collapse(current)
    for _ in range(8):
        stripped = _TRAILING_VERSION.sub("", folded).strip()
        if stripped == folded:
            break
        folded = stripped
    return folded


def _drop_version_group(match: re.Match[str]) -> str:
    """Keep a parenthetical unless it names a remix, edit, or mix."""
    inner = collapse(match.group(1))
    if inner and _VERSION_WORD.search(inner):
        return " "
    return match.group(0)


def check_crates(crates: Sequence[tuple[str, Sequence[SpacingTrack]]]) -> SetSpacing:
    """Flag same-song versions and same-artist neighbours.

    Same-song looks across every crate in the sequence. The same artist
    back to back is checked inside each crate's own order. A blank artist
    is skipped. Two copies of the same title are not a version pair.

    Args:
        crates: ``(crate label, tracks in crate order)`` rows.

    Returns:
        The warnings. Empty tuples when nothing is flagged.
    """
    seen: set[int] = set()
    flat: list[SpacingTrack] = []
    artist_pairs: list[SameArtist] = []
    for label, tracks in crates:
        ordered = tuple(tracks)
        previous: SpacingTrack | None = None
        for track in ordered:
            if track.asset_id not in seen:
                seen.add(track.asset_id)
                flat.append(track)
            artist_key = collapse(track.artist)
            if previous is not None and artist_key and artist_key == collapse(previous.artist):
                artist_pairs.append(
                    SameArtist(previous.artist or track.artist, label, previous, track)
                )
            previous = track
    return SetSpacing(_same_song(flat), tuple(artist_pairs))


def _same_song(tracks: Sequence[SpacingTrack]) -> tuple[SameSong, ...]:
    """Group versions that share an artist and a song stem."""
    buckets: dict[tuple[str, str], list[SpacingTrack]] = {}
    for track in tracks:
        artist_key = collapse(track.artist)
        stem = song_stem(track.title)
        if not artist_key or not stem:
            continue
        buckets.setdefault((artist_key, stem), []).append(track)
    groups: list[SameSong] = []
    for (_artist_key, stem), members in buckets.items():
        titles = {collapse(item.title) for item in members}
        if len(members) < 2 or len(titles) < 2:
            continue
        groups.append(SameSong(members[0].artist, stem, tuple(members)))
    groups.sort(key=lambda item: (collapse(item.artist), item.stem))
    return tuple(groups)


def scan(conn: sqlite3.Connection, space: str, crate_id: int) -> SetSpacing:
    """Read one crate tree and return spacing warnings.

    Args:
        conn: Open read-only connection.
        space: Space name.
        crate_id: Selected crate, including its subcrates.

    Returns:
        Warnings for that tree. The connection is not written.
    """
    crate_ids = [int(item) for item in library.descendant_ids(conn, crate_id)]
    labels = _crate_labels(conn, space, crate_ids)
    assets = _space_assets(conn, space)
    ordered = _ordered_membership(conn, crate_ids)
    crates: list[tuple[str, tuple[SpacingTrack, ...]]] = []
    for current in crate_ids:
        label = labels.get(current, "Crate")
        rows: list[SpacingTrack] = []
        for asset_id in ordered.get(current, ()):
            asset = assets.get(asset_id)
            if asset is None:
                continue
            rows.append(SpacingTrack(asset_id, asset[0], asset[1], label))
        crates.append((label, tuple(rows)))
    return check_crates(crates)


def _crate_labels(
    conn: sqlite3.Connection, space: str, crate_ids: Sequence[int]
) -> dict[int, str]:
    """Map crate ids in this space to display names."""
    wanted = set(crate_ids)
    labels: dict[int, str] = {}
    for row in conn.execute(
        """
        SELECT c.id, c.name
        FROM container c
        JOIN space s ON s.id = c.space_id
        WHERE s.name = ?
        """,
        (space,),
    ):
        crate = int(row["id"])
        if crate not in wanted:
            continue
        stored = row["name"] if isinstance(row["name"], str) else ""
        labels[crate] = library.display_name(stored) or "Crate"
    return labels


def _space_assets(conn: sqlite3.Connection, space: str) -> dict[int, tuple[str, str]]:
    """Return title and artist for each asset in the space."""
    columns = {row[1] for row in conn.execute("PRAGMA table_info(asset)")}
    name_sql = "a.name" if "name" in columns else "''"
    artist_sql = "a.artist" if "artist" in columns else "''"
    file_sql = "a.file_name" if "file_name" in columns else "''"
    found: dict[int, tuple[str, str]] = {}
    for row in conn.execute(
        f"""
        SELECT a.id, {name_sql} AS name, {artist_sql} AS artist, {file_sql} AS file_name
        FROM asset a
        JOIN space_asset sa ON sa.asset_id = a.id
        JOIN space s ON s.id = sa.space_id
        WHERE s.name = ?
        """,
        (space,),
    ):
        title = _text(row["name"]) or _text(row["file_name"]) or "Untitled"
        found[int(row["id"])] = (title, _text(row["artist"]))
    return found


def _ordered_membership(
    conn: sqlite3.Connection, crate_ids: Sequence[int]
) -> dict[int, tuple[int, ...]]:
    """Read crate members in ``list_order``, then row id."""
    if not crate_ids:
        return {}
    columns = {row[1] for row in conn.execute("PRAGMA table_info(container_asset)")}
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    found: dict[int, list[tuple[int, int, int]]] = {crate: [] for crate in crate_ids}
    marks = ",".join("?" for _ in crate_ids)
    order_sql = "ca.list_order" if "list_order" in columns else "0"
    id_sql = "ca.id" if "id" in columns else "ca.asset_id"
    if "location_container_id" in columns and "location_container" in tables:
        query = (
            f"SELECT lc.container_id AS crate_id, ca.asset_id, {order_sql} AS list_order, {id_sql} AS row_id "
            "FROM container_asset ca "
            "JOIN location_container lc ON lc.id = ca.location_container_id "
            f"WHERE lc.container_id IN ({marks})"
        )
        _collect_members(conn, query, crate_ids, found)
    if "container_id" in columns:
        query = (
            f"SELECT ca.container_id AS crate_id, ca.asset_id, {order_sql} AS list_order, {id_sql} AS row_id "
            f"FROM container_asset ca WHERE ca.container_id IN ({marks})"
        )
        _collect_members(conn, query, crate_ids, found)
    ordered: dict[int, tuple[int, ...]] = {}
    for crate, rows in found.items():
        rows.sort(key=lambda item: (item[0], item[1]))
        seen: set[int] = set()
        ids: list[int] = []
        for _order, _row, asset in rows:
            if asset in seen:
                continue
            seen.add(asset)
            ids.append(asset)
        ordered[crate] = tuple(ids)
    return ordered


def _collect_members(
    conn: sqlite3.Connection,
    query: str,
    crate_ids: Sequence[int],
    found: dict[int, list[tuple[int, int, int]]],
) -> None:
    """Append membership rows for the requested crates."""
    for row in conn.execute(query, tuple(crate_ids)):
        crate = _optional_int(row["crate_id"])
        asset = _optional_int(row["asset_id"])
        if crate is None or asset is None or crate not in found:
            continue
        order = _optional_int(row["list_order"]) or 0
        row_id = _optional_int(row["row_id"]) or 0
        found[crate].append((order, row_id, asset))


def _text(value: object) -> str:
    """Return a stripped string, or empty."""
    return value.strip() if isinstance(value, str) else ""


def _optional_int(value: object) -> int | None:
    """Return an int, or None when the value is missing or not a number."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value)
    return None


def to_dict(check: SetSpacing | None) -> dict[str, object] | None:
    """Serialize spacing warnings for the page.

    Args:
        check: Crate spacing, or None for the whole space.

    Returns:
        JSON-ready lists, or None when no crate was selected.
    """
    if check is None:
        return None
    return {
        "same_song": [
            {
                "artist": group.artist,
                "stem": group.stem,
                "tracks": [_track_dict(item) for item in group.tracks],
            }
            for group in check.same_song
        ],
        "same_artist": [
            {
                "artist": pair.artist,
                "crate": pair.crate,
                "first": _track_dict(pair.first),
                "second": _track_dict(pair.second),
            }
            for pair in check.same_artist
        ],
    }


def _track_dict(track: SpacingTrack) -> dict[str, object]:
    return {
        "id": track.asset_id,
        "title": track.title,
        "artist": track.artist,
        "crate": track.crate,
    }


def holding_summary(check: SetSpacing) -> str:
    """Return the English Holding it back sentence.

    Args:
        check: Spacing result for the selected crate.

    Returns:
        One sentence. The page also lists the pairs.
    """
    songs = len(check.same_song)
    artists = len(check.same_artist)
    parts: list[str] = []
    if songs:
        noun = "song" if songs == 1 else "songs"
        parts.append(f"{songs} {noun} with more than one version")
    if artists:
        noun = "pair" if artists == 1 else "pairs"
        parts.append(f"{artists} same-artist {noun} back to back")
    joined = " and ".join(parts)
    return (
        f"This set crate has {joined}. "
        "Nothing was removed, hidden, or reordered."
    )


def cli_lines(check: SetSpacing) -> list[str]:
    """Return CLI lines for ``python3 gig_check.py``.

    Args:
        check: Spacing result for the selected crate.

    Returns:
        A heading and one line per warning, or a quiet line.
    """
    lines = ["Set spacing"]
    if not check.flagged():
        lines.append("- No same-song versions and no same artist back to back.")
        return lines
    for group in check.same_song:
        names = "; ".join(item.title for item in group.tracks)
        artist = group.artist or "Unknown artist"
        lines.append(f"- Same song: {artist} — {names}")
    for pair in check.same_artist:
        lines.append(
            f"- Same artist back to back: {pair.artist} — "
            f"{pair.first.title} then {pair.second.title} ({pair.crate})"
        )
    lines.append("Nothing was removed, hidden, or reordered.")
    return lines
