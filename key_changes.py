"""Flag a key Serato changed after crateCraft wrote it (#601).

crateCraft already records the text it writes in ``last-written.json``.
This module compares the remembered key with the library row, and with
the file's TKEY when that file opens. The scan writes nothing. Restore
puts the remembered key back through ``safe_write`` while Serato is quit,
only for the ids the DJ accepted, then reads the key back. Markers2,
BeatGrid, and the audio bytes stay. A later undo is refused when the
live key is no longer the value that restore wrote.

The page tells the DJ to use Re-scan File Info in Serato. This module
does not launch Serato.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping, Sequence
from contextlib import closing
from pathlib import Path

import last_written
import library
import safe_write

NEEDS_CONFIRM = "Confirm before the key you wrote is put back."
EMPTY = "No keys were selected."
DID_NOT_STICK = "The key did not read back, so the library was put back."
OUTSIDE = "Serato changed this file after crateCraft wrote it, so that undo was refused."
LIST_STALE = "That list is out of date. Check again before restoring a key."
NOTE = "Re-scan File Info in Serato, or restore the key crateCraft wrote. This check does not launch Serato."

_FIELDS = frozenset({
    "name",
    "artist",
    "album",
    "genre",
    "year",
    "composer",
    "remixer",
    "label",
    "grouping",
    "comments",
    "key",
})


def file_key(path: Path) -> str | None:
    """Read an ID3 TKEY when the file opens.

    Args:
        path: Audio file.

    Returns:
        The key text, or None when the file is missing, is not an MP3
        with a TKEY frame, or cannot be read. Nothing is written.
    """
    try:
        present = path.is_file() and not path.is_symlink()
    except OSError:
        return None
    if not present:
        return None
    try:
        from mutagen import MutagenError
        from mutagen.id3 import ID3
    except ImportError:
        return None
    try:
        tags = ID3(path)
    except (MutagenError, OSError, ValueError):
        return None
    frame = tags.get("TKEY")
    text = getattr(frame, "text", None)
    if not text:
        return None
    value = str(text[0]).strip()
    return value or None


def scan(database: Path, space: str, *, disagree_only: bool = False) -> dict[str, object]:
    """List remembered keys and whether the library still matches.

    Args:
        database: ``master.sqlite``. The open library is ``library.MASTER``.
        space: Space name.
        disagree_only: When true, ``tracks`` keeps only rows that disagree.

    Returns:
        ``checked``, ``changed``, ``tracks``, ``note``, and ``written``
        false. Each track is ``id``, ``title``, ``artist``, ``path``,
        ``old``, ``new``, ``file_key``, and ``disagree``. ``changed``
        counts disagreements even when the filter is off. An empty
        library or a library with no remembered key returns ``changed`` 0.

    Raises:
        library.LibraryError: The space is unknown or the database cannot
            be read.
    """
    del database
    if space not in library.ALLOWED_SPACES:
        raise library.LibraryError("That space is not available here.")
    remembered = last_written.all_track_fields()
    hashes = last_written.all_track_hashes()
    tracks: list[dict[str, object]] = []
    changed = 0
    with closing(library.read_conn()) as conn:
        rows = conn.execute(
            """
            SELECT a.id, a.name, a.artist, a.key, a.portable_id
            FROM asset a
            JOIN space_asset sa ON sa.asset_id = a.id
            JOIN space s ON s.id = sa.space_id
            WHERE s.name = ?
            ORDER BY a.id
            """,
            (space,),
        ).fetchall()
        for row in rows:
            asset_id = int(row[0])
            key_name = last_written.track_key(asset_id)
            fields = remembered.get(key_name)
            if not fields or "key" not in fields:
                continue
            old = fields["key"]
            current = "" if row[3] is None else str(row[3])
            stored = "" if row[4] is None else str(row[4])
            opened = _opened_key(stored)
            hashed = hashes.get(key_name, {}).get("key")
            value_moved = current != old or (hashed is not None and hashed != last_written.field_hash(current))
            file_moved = opened is not None and opened != old
            disagree = value_moved or file_moved
            if disagree:
                changed += 1
            if disagree_only and not disagree:
                continue
            tracks.append({
                "id": asset_id,
                "title": "" if row[1] is None else str(row[1]),
                "artist": "" if row[2] is None else str(row[2]),
                "path": stored,
                "old": old,
                "new": current,
                "file_key": opened,
                "disagree": disagree,
            })
    return {
        "checked": len(rows),
        "changed": changed,
        "tracks": tracks,
        "note": NOTE,
        "written": False,
        "disagree_only": disagree_only,
    }


def restore(database: Path, space: str, ids: Sequence[int], expected: Mapping[int, str]) -> dict[str, object]:
    """Put the remembered key back on the accepted tracks.

    Args:
        database: ``master.sqlite``. ``safe_write`` opens ``library.MASTER``.
        space: Space name.
        ids: Asset ids the DJ accepted. Empty writes nothing.
        expected: Asset id to the ``new`` key the scan showed. A live key
            that differs refuses the write before the first update.

    Returns:
        The scan, ``written`` true, and ``snapshot_id`` when a key was
        saved. ``written`` false when nothing was accepted.

    Raises:
        library.LibraryError: The list is stale, the key did not read
            back, or the write is refused.
        library.SeratoOpen: Serato still holds the library.
    """
    del database
    report = scan(Path(library.MASTER), space)
    by_id = {
        int(item["id"]): item
        for item in _tracks(report)
        if isinstance(item.get("id"), int)
    }
    chosen = [asset_id for asset_id in ids if isinstance(asset_id, int) and asset_id in by_id]
    if not chosen:
        result = dict(report)
        result["written"] = False
        result["restored"] = 0
        return result
    for asset_id in chosen:
        live = str(by_id[asset_id]["new"])
        if asset_id not in expected or expected[asset_id] != live:
            raise library.LibraryError(LIST_STALE, 409)
        if not by_id[asset_id]["disagree"]:
            raise library.LibraryError(LIST_STALE, 409)
    plan = [(asset_id, str(by_id[asset_id]["old"])) for asset_id in chosen]

    def apply(conn: sqlite3.Connection, write: object) -> dict[str, object]:
        """Write the accepted keys and read them back."""
        for asset_id, old in plan:
            library._assign(  # pyright: ignore[reportPrivateUsage]
                conn,
                "asset",
                {"key": old, "key_value": library.serato_key_type(old)},
                "id = ?",
                asset_id,
            )
        for asset_id, old in plan:
            row = conn.execute("SELECT key FROM asset WHERE id = ?", (asset_id,)).fetchone()
            if row is None or row[0] != old:
                raise library.LibraryError(DID_NOT_STICK, 409)

        def check(copied: sqlite3.Connection) -> None:
            """Fail when the copy does not hold the restored key."""
            for asset_id, old in plan:
                row = copied.execute("SELECT key FROM asset WHERE id = ?", (asset_id,)).fetchone()
                if row is None or row[0] != old:
                    raise safe_write.VerifyMismatch(DID_NOT_STICK)

        write.check(check)  # type: ignore[attr-defined]
        made = dict(report)
        made["written"] = True
        made["restored"] = len(plan)
        snapshot_id = getattr(write, "snapshot_id", None)
        if isinstance(snapshot_id, str):
            made["snapshot_id"] = snapshot_id
            last_written.remember_key_restore(
                snapshot_id,
                [{"id": asset_id, "key": old} for asset_id, old in plan],
            )
        return made

    return safe_write.run("key_changes", "key", apply)


def undo(snapshot_id: str) -> dict[str, object]:
    """Put one key-restore snapshot back, unless the key moved again.

    Args:
        snapshot_id: ``snapshot_id`` from :func:`restore`.

    Returns:
        ``ok`` true and ``undone`` true.

    Raises:
        library.LibraryError: The id is missing, or a key no longer matches
            the value that restore wrote.
        library.SeratoOpen: Serato still holds the library.
    """
    if not isinstance(snapshot_id, str) or not snapshot_id:
        raise library.LibraryError("The pre-write snapshot is missing.", 409)
    rows = last_written.key_restore_rows(snapshot_id)
    if rows:
        _refuse_live(rows)
    safe_write.undo_preimage(snapshot_id, operation="key_changes_undo", target="key")
    return {"ok": True, "written": True, "undone": True, "snapshot_id": snapshot_id}


def refuse_changed_rows(asset_ids: Sequence[object], field: str) -> None:
    """Refuse a tag-write undo when Serato changed that field since the write.

    Args:
        asset_ids: Asset ids that write stored.
        field: Library column that write set. Anything outside the tag
            editor fields is ignored.

    Raises:
        library.LibraryError: A live value is not the value crateCraft wrote.
    """
    if field not in _FIELDS:
        return
    remembered = last_written.all_track_fields()
    ids = [asset_id for asset_id in asset_ids if isinstance(asset_id, int)]
    if not ids:
        return
    with closing(library.read_conn()) as conn:
        for asset_id in ids:
            base = remembered.get(last_written.track_key(asset_id), {}).get(field)
            if not isinstance(base, str):
                continue
            row = conn.execute(
                f"SELECT {field} FROM asset WHERE id = ?",
                (asset_id,),
            ).fetchone()
            current = "" if row is None or row[0] is None else str(row[0])
            if current != base:
                raise library.LibraryError(OUTSIDE, 409)


def action(payload: Mapping[str, object]) -> dict[str, object]:
    """Run one ``POST /api/key-changes`` request.

    Args:
        payload: ``action`` is ``preview``, ``restore``, or ``undo``.
            ``space`` defaults to the Serato Library space. ``restore``
            and ``undo`` write only when ``confirm`` is true. ``restore``
            also needs ``ids``. ``undo`` needs ``snapshot_id``.

    Returns:
        That action's result. ``restore`` without ``confirm``, or with an
        empty id list, writes nothing.

    Raises:
        library.LibraryError: The action, the space, or confirm is invalid.
        library.SeratoOpen: A write runs while Serato holds the library.
    """
    kind = payload.get("action")
    space = payload.get("space") or library.LIBRARY_SPACE
    if not isinstance(space, str) or space not in library.ALLOWED_SPACES:
        raise library.LibraryError("That space is not available here.")
    database = Path(library.MASTER)
    confirm = payload.get("confirm") is True
    disagree_only = payload.get("disagree_only") is True
    if kind == "preview" or (kind == "restore" and not confirm):
        return scan(database, space, disagree_only=disagree_only)
    if kind == "restore":
        ids = _ids(payload.get("ids"))
        if not ids:
            report = scan(database, space, disagree_only=disagree_only)
            report["written"] = False
            report["restored"] = 0
            return report
        return restore(database, space, ids, _expected(payload.get("expected")))
    if kind == "undo":
        if not confirm:
            raise library.LibraryError(NEEDS_CONFIRM, 400)
        snapshot_id = payload.get("snapshot_id")
        if not isinstance(snapshot_id, str):
            raise library.LibraryError("The pre-write snapshot is missing.", 409)
        return undo(snapshot_id)
    raise library.LibraryError("That action is not available.")


def _opened_key(stored: str) -> str | None:
    """Return the file key when the stored path opens.

    Args:
        stored: ``portable_id`` as the library saved it.

    Returns:
        TKEY text, or None when the file does not open or has no TKEY.
    """
    if not stored or "\x00" in stored:
        return None
    resolved = library.resolved_path(stored) or stored
    return file_key(Path(resolved))


def _tracks(report: Mapping[str, object]) -> list[dict[str, object]]:
    """Return the track dicts in a scan.

    Args:
        report: Scan result.

    Returns:
        Track rows. Empty when the field is missing.
    """
    raw = report.get("tracks")
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, dict)]


def _ids(raw: object) -> list[int]:
    """Return integer ids from a JSON list.

    Args:
        raw: Request field.

    Returns:
        Integers only. Other entries are dropped.
    """
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, int)]


def _expected(raw: object) -> dict[int, str]:
    """Return the scan's new keys the page still shows.

    Args:
        raw: ``{"<id>": "<key>"}`` or a list of ``{id, new}``.

    Returns:
        Asset id to key. Empty when the field is missing.
    """
    out: dict[int, str] = {}
    if isinstance(raw, dict):
        for key, value in raw.items():
            if isinstance(value, str) and str(key).isdigit():
                out[int(key)] = value
    elif isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict):
                continue
            asset_id = item.get("id")
            new = item.get("new")
            if isinstance(asset_id, int) and isinstance(new, str):
                out[asset_id] = new
    return out


def _refuse_live(rows: Sequence[Mapping[str, object]]) -> None:
    """Raise when a restored key is no longer in the library.

    Args:
        rows: ``id`` and ``key`` from the restore.

    Raises:
        library.LibraryError: A live key differs.
    """
    with closing(library.read_conn()) as conn:
        for row in rows:
            asset_id = row.get("id")
            key = row.get("key")
            if not isinstance(asset_id, int) or not isinstance(key, str):
                continue
            live = conn.execute("SELECT key FROM asset WHERE id = ?", (asset_id,)).fetchone()
            current = "" if live is None or live[0] is None else str(live[0])
            if current != key:
                raise library.LibraryError(OUTSIDE, 409)
