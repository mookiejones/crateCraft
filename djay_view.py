"""What djay will see of the Serato library (#559). Read-only.

djay Pro's External Apps view reads ``master.sqlite`` directly. The rules
below come from the SQL text inside djay Pro 6.0.1 for macOS
(``ARMediaLibraryCore``), recorded in ``docs/djay-probe.md``:

- Only the space named ``Serato Library`` is read. Crates in Serato Video
  are not shown.
- Crates are containers of type 1 (crate) and 2 (smart crate) in that space.
- A track is listed only when ``asset.portable_id`` is not blank. A NULL or
  empty ``portable_id`` hides it.
- Crate membership is ``container_asset`` joined on ``space_asset``.
- Rating and ``dj_play_count`` are read from ``asset``. BPM, colour,
  label, and remixer are not.
- Cues come from the file's Serato Markers2 frame (ID3 GEOB, MP4 freeform,
  FLAC Vorbis comment). The Serato beatgrid is not read.

The check opens a read-only copy of the database and reads audio tags only
when a crate is chosen. Nothing is written: not the Serato library, not the
audio, and not djay's own files.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections.abc import Sequence
from pathlib import Path

import gig_check
import library
import tags
import volumes

DJAY_VERSION = "6.0.1"
VIDEO_SPACE = "Serato Video"
CRATE_TYPES = (1, 2)
# djay cuts a container name at this character. Serato stores a smart
# crate's id after it, so the shown name is the part before it.
NAME_CUT = "\U00105e8a"
# Containers djay reads with cues from the file. ID3 inside AIFF and WAV
# was not observed in the probe, so those stay unconfirmed.
UNCONFIRMED_CUE_FORMATS = frozenset({".aif", ".aiff", ".wav"})
READS = (
    "name",
    "artist",
    "album",
    "genre",
    "comments",
    "grouping",
    "composer",
    "year",
    "key",
    "length",
    "bitrate",
    "sample_rate",
    "date_added",
    "rating",
    "play_count",
    "cues",
)
NOT_READ = ("bpm", "color", "label", "remixer", "beatgrid")
CRATE_LIMIT = 500
TRACK_LIMIT = 500


def shown_name(name: object) -> str:
    """Return the crate name djay shows.

    Args:
        name: Stored ``container.name``.

    Returns:
        The text before U+105E8A, or the whole name.
    """
    text = name if isinstance(name, str) else ""
    return text.split(NAME_CUT, 1)[0]


def _space_id(conn: sqlite3.Connection, name: str) -> int | None:
    row = conn.execute("SELECT id FROM space WHERE name = ?", (name,)).fetchone()
    return int(row[0]) if row is not None else None


def _hidden_asset_ids(conn: sqlite3.Connection, space_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        """
        SELECT a.id, a.name, a.artist, a.file_name
        FROM asset a
        JOIN space_asset sa ON sa.asset_id = a.id
        WHERE sa.space_id = ? AND (a.portable_id IS NULL OR a.portable_id = '')
        ORDER BY a.name COLLATE NOCASE, a.id
        """,
        (space_id,),
    ).fetchall()


def _count_visible(conn: sqlite3.Connection, space_id: int) -> int:
    row = conn.execute(
        """
        SELECT COUNT(*) FROM asset a
        JOIN space_asset sa ON sa.asset_id = a.id
        WHERE sa.space_id = ? AND a.portable_id <> ''
        """,
        (space_id,),
    ).fetchone()
    return int(row[0])


def has_container_column(conn: sqlite3.Connection) -> bool:
    """Return True when ``container_asset`` has the column djay joins on.

    djay 6.0.1 reads crate membership through
    ``container_asset.container_id``. A Serato 5.1 library
    (``user_version`` 203) does not have that column.

    Args:
        conn: Open library connection.

    Returns:
        True when ``container_asset.container_id`` exists.
    """
    columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(container_asset)")}
    return "container_id" in columns


def _membership(conn: sqlite3.Connection, space_id: int) -> dict[int, list[int]]:
    """Return crate id to asset ids.

    With ``container_asset.container_id`` this is djay's own join. Without
    it, membership is read through ``location_container``, as Serato does.
    """
    found: dict[int, list[int]] = {}
    if has_container_column(conn):
        query = """
            SELECT container_asset.container_id, space_asset.asset_id
            FROM container_asset
            JOIN space_asset ON space_asset.id = container_asset.space_asset_id
            JOIN container ON container.id = container_asset.container_id
            WHERE container.space_id = ?
            """
    else:
        query = """
            SELECT location_container.container_id, space_asset.asset_id
            FROM container_asset
            JOIN location_container
                ON location_container.id = container_asset.location_container_id
            JOIN space_asset ON space_asset.id = container_asset.space_asset_id
            JOIN container ON container.id = location_container.container_id
            WHERE container.space_id = ?
            """
    rows = conn.execute(query, (space_id,))
    for crate_id, asset_id in rows:
        if crate_id is None or asset_id is None:
            continue
        found.setdefault(int(crate_id), []).append(int(asset_id))
    return found


def _crates(conn: sqlite3.Connection, space_id: int) -> list[sqlite3.Row]:
    marks = ",".join("?" for _ in CRATE_TYPES)
    return conn.execute(
        f"""
        SELECT id, parent_id, type, name FROM container
        WHERE space_id = ? AND type IN ({marks})
        ORDER BY list_order, id
        """,
        (space_id, *CRATE_TYPES),
    ).fetchall()


def _crate_rows(
    conn: sqlite3.Connection,
    library_id: int,
    hidden: set[int],
) -> tuple[int, list[dict[str, object]]]:
    """Return the crate count djay lists and the crates it shows differently."""
    rows: list[dict[str, object]] = []
    crates = _crates(conn, library_id)
    members = _membership(conn, library_id)
    for crate in crates:
        crate_id = int(crate["id"])
        assets = members.get(crate_id, [])
        if assets and all(asset in hidden for asset in assets):
            rows.append({
                "id": crate_id,
                "name": shown_name(crate["name"]),
                "space": library.LIBRARY_SPACE,
                "reason": "all_tracks_hidden",
                "tracks": len(assets),
            })
    video_id = _space_id(conn, VIDEO_SPACE)
    if video_id is not None:
        video_members = _membership(conn, video_id)
        for crate in _crates(conn, video_id):
            rows.append({
                "id": int(crate["id"]),
                "name": shown_name(crate["name"]),
                "space": VIDEO_SPACE,
                "reason": "video_space",
                "tracks": len(video_members.get(int(crate["id"]), [])),
            })
    return len(crates), rows


def _scope_assets(conn: sqlite3.Connection, crate_id: int, library_id: int) -> list[sqlite3.Row]:
    library.container_in_space(conn, crate_id, library.LIBRARY_SPACE)
    ids = library.descendant_ids(conn, crate_id)
    members = _membership(conn, library_id)
    wanted: list[int] = []
    seen: set[int] = set()
    for one in ids:
        for asset in members.get(int(one), []):
            if asset not in seen:
                seen.add(asset)
                wanted.append(asset)
    if not wanted:
        return []
    marks = ",".join("?" for _ in wanted)
    return conn.execute(
        f"""
        SELECT id, name, artist, file_name, portable_id FROM asset
        WHERE id IN ({marks}) ORDER BY name COLLATE NOCASE, id
        """,
        wanted,
    ).fetchall()


def _cue_count(path: Path) -> int | None:
    try:
        parsed = tags.read_serato_tags(str(path))
    except (OSError, ValueError):
        return None
    cues = parsed.get("cues") if isinstance(parsed, dict) else None
    return len(cues) if isinstance(cues, list) else 0


def _cue_rows(rows: list[sqlite3.Row]) -> dict[str, object]:
    mounts = volumes.Mounts()
    found: list[dict[str, object]] = []
    checked = 0
    unread = 0
    for row in rows:
        stored = row["portable_id"] if isinstance(row["portable_id"], str) else ""
        if not stored:
            reason = "track_hidden"
            cues = None
        elif volumes.absent_volume(stored, mounts=mounts) is not None:
            unread += 1
            continue
        else:
            resolved = library.resolved_path(stored)
            path = Path(resolved) if resolved else None
            try:
                present = path is not None and path.is_file()
            except (OSError, ValueError):
                present = False
            if path is None or not present:
                unread += 1
                continue
            cues = _cue_count(path)
            if cues is None:
                unread += 1
                continue
            checked += 1
            if cues == 0:
                continue
            if path.suffix.lower() in UNCONFIRMED_CUE_FORMATS:
                reason = "format_unconfirmed"
            else:
                continue
        found.append({
            "id": int(row["id"]),
            "name": str(row["name"] or ""),
            "artist": str(row["artist"] or ""),
            "file": str(row["file_name"] or ""),
            "cues": cues,
            "reason": reason,
        })
    return {"checked": checked, "unread": unread, "tracks": found}


def report(database: Path, crate_id: int | None = None) -> dict[str, object]:
    """Compare the Serato library with what djay's External Apps view lists.

    Args:
        database: ``master.sqlite``. A read-only copy is opened.
        crate_id: A Serato Library crate whose files are read for cues, or
            None to skip the file read.

    Returns:
        ``found`` is False when there is no Serato Library space; djay then
        lists nothing. ``crates`` lists crates djay leaves out or shows
        empty. ``tracks`` lists tracks djay does not list. ``cues`` is None
        without a crate. Otherwise it lists tracks in that crate whose
        Serato cues djay will not show or that the probe did not confirm.
        ``reads`` and ``not_read`` name the fields djay takes from Serato.
        ``membership_query`` is ``matches`` when the library has the column
        djay joins crates on, or ``column_missing`` when it does not; djay
        may then list those crates empty (unverified).

    Raises:
        library.LibraryError: A missing or unreadable database, or a crate
            that is not in the Serato Library space.
    """
    conn = gig_check.open_read_only(database)
    try:
        library_id = _space_id(conn, library.LIBRARY_SPACE)
        base: dict[str, object] = {
            "djay_version": DJAY_VERSION,
            "reads": list(READS),
            "not_read": list(NOT_READ),
            "crate": crate_id,
            "membership_query": "matches" if has_container_column(conn) else "column_missing",
        }
        if library_id is None:
            return {
                **base,
                "found": False,
                "crate_count": 0,
                "track_count": 0,
                "crates": [],
                "tracks": [],
                "hidden_tracks": 0,
                "cues": None,
            }
        hidden_rows = _hidden_asset_ids(conn, library_id)
        hidden = {int(row["id"]) for row in hidden_rows}
        crate_count, crate_rows = _crate_rows(conn, library_id, hidden)
        tracks = [
            {
                "id": int(row["id"]),
                "name": str(row["name"] or ""),
                "artist": str(row["artist"] or ""),
                "file": str(row["file_name"] or ""),
                "reason": "no_portable_id",
            }
            for row in hidden_rows
        ]
        cues = None
        if crate_id is not None:
            cues = _cue_rows(_scope_assets(conn, crate_id, library_id))
        return {
            **base,
            "found": True,
            "crate_count": crate_count,
            "track_count": _count_visible(conn, library_id),
            "crates": crate_rows[:CRATE_LIMIT],
            "tracks": tracks[:TRACK_LIMIT],
            "hidden_tracks": len(tracks),
            "cues": cues,
        }
    finally:
        conn.close()


def main(argv: Sequence[str] | None = None) -> int:
    """Print the report as JSON.

    Args:
        argv: Arguments, or None for ``sys.argv``.

    Returns:
        0 when the report was printed, 1 when the library could not be read.
    """
    parser = argparse.ArgumentParser(
        description="List Serato crates, tracks, and cues djay will not show. Read-only."
    )
    parser.add_argument("--database", type=Path, default=Path(library.MASTER))
    parser.add_argument("--crate", type=int, default=None)
    args = parser.parse_args(argv)
    try:
        result = report(args.database, args.crate)
    except library.LibraryError as exc:
        print(exc.message, file=sys.stderr)
        return 1
    json.dump(result, sys.stdout, indent=2, ensure_ascii=False)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
