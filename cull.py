"""Swipe one crate into a Cull crate (#527).

The keep-or-cull pass is the idea from SongSwipe (MIT); this module does not reuse that source.

Cull adds asset ids to a crate named Cull. It does not delete a file, remove a library row, remove a source-crate membership, or rewrite cues, tags, or audio. Preview starts are computed from the stored BPM, the beatgrid, and hot-cue names. Audio is opened only to read those tags.

One confirmed apply is one ``safe_write`` session. Undo puts that preimage back when the library still matches.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
from collections.abc import Mapping, Sequence
from pathlib import Path

import library
from library import LibraryError

CULL_NAME = "Cull"
STORE_NAME = "cull-undo.json"
NEEDS_CRATE = "Choose a crate to cull."
NOT_IN_CRATE = "That track is not in this crate."
NO_LIBRARY = "No Serato library was found on this computer."
UNDO_MISSING = "There is no cull to undo."
UNDO_STALE = "The library changed since this cull. Nothing was restored."
SMART_CRATE = "Smart crates choose their tracks from rules."
NOT_IN_SPACE = "That crate is not in this space."
INVALID = "That request is not valid."
UNAVAILABLE = "That action is not available."
SPACE_UNAVAILABLE = "That space is not available here."
_MISSING_SNAPSHOT = "The pre-write snapshot is missing."
REASON_NO_BPM = "no_bpm"
REASON_NO_CUE = "no_hot_cue"

_MEMBER_SQL = """
SELECT ca.asset_id FROM container_asset ca
JOIN location_container lc ON lc.id = ca.location_container_id
WHERE lc.container_id = ?
ORDER BY ca.list_order, ca.id
"""


def preview_clock(
    stored_bpm: object,
    cues: Sequence[Mapping[str, object]],
    beatgrid: Sequence[Mapping[str, object]],
) -> dict[str, object]:
    """Return the three preview starts for one track.

    Intro is always 0 seconds. Thirty-two bars is 32 beats from the start
    when a BPM is usable (``32 * 60 / bpm``). The last beatgrid marker's
    BPM wins when it is usable. Otherwise the stored BPM is used. Drop
    starts at the hot cue whose name contains ``drop``, or at the last
    hot cue. Memory cues are ignored.

    Args:
        stored_bpm: ``asset.bpm``. A bool is not a BPM.
        cues: Marker cues. Hot cues are index 0 through 7.
        beatgrid: Parsed beatgrid markers. The last marker carries ``bpm``.

    Returns:
        ``intro_seconds``, ``bars_32_seconds``, ``bars_32_reason``,
        ``drop_seconds``, and ``drop_reason``. A missing BPM or hot cue
        sets the seconds to None and names the reason.
    """
    bpm = _beatgrid_bpm(beatgrid)
    if bpm is None:
        bpm = _usable_bpm(stored_bpm)
    drop = _drop_seconds(cues)
    return {
        "intro_seconds": 0,
        "bars_32_seconds": None if bpm is None else (32.0 * 60.0) / bpm,
        "bars_32_reason": None if bpm is not None else REASON_NO_BPM,
        "drop_seconds": drop,
        "drop_reason": None if drop is not None else REASON_NO_CUE,
    }


def list_crate(database: Path, space: str, crate: object) -> dict[str, object]:
    """List one crate in track order with preview starts.

    Args:
        database: ``master.sqlite``.
        space: Space name.
        crate: Crate id. Missing, blank, ``all``, and a non-digit are refused.

    Returns:
        ``preview`` true, ``written`` false, and ``tracks`` in crate order.
        Each track has title, artist, path, and the preview clock.

    Raises:
        LibraryError: The library or the crate is missing, or the space
            is not available. This does not create a library file.
    """
    crate_id = _crate_id(crate)
    _require_space(space)
    conn = _open_read(database)
    try:
        _space_ready(conn, space)
        _source_row(conn, crate_id, space)
        tracks = _tracks(conn, crate_id)
    finally:
        conn.close()
    return {
        "ok": True,
        "preview": True,
        "written": False,
        "crate": crate_id,
        "space": space,
        "tracks": tracks,
    }


def action(payload: Mapping[str, object]) -> dict[str, object]:
    """Run one ``POST /api/cull`` request.

    Args:
        payload: ``action`` is ``preview``, ``apply``, or ``undo``.
            ``apply`` writes only when ``confirm`` is true and at least
            one id is not already in the Cull crate. ``undo`` without
            ``confirm`` reports ``snapshot_id`` and does not write.

    Returns:
        That action's result. ``written`` is false when nothing was saved.

    Raises:
        LibraryError: The action, crate, or ids are invalid, or undo
            cannot restore.
        library.SeratoOpen: A real apply or undo runs while Serato holds
            the library.
    """
    kind = payload.get("action")
    space = payload.get("space") or library.LIBRARY_SPACE
    if not isinstance(space, str):
        raise LibraryError(SPACE_UNAVAILABLE)
    _require_space(space)
    database = Path(library.MASTER)
    confirm = payload.get("confirm") is True
    if kind == "preview" or (kind == "apply" and not confirm):
        return _preview_ids(database, space, payload.get("crate"), _parse_ids(payload))
    if kind == "apply":
        return apply(database, space, payload.get("crate"), _parse_ids(payload))
    if kind == "undo":
        if not confirm:
            return {
                "ok": True,
                "preview": True,
                "written": False,
                "undone": False,
                "snapshot_id": _undo_snapshot(),
                "name": CULL_NAME,
            }
        raw_id = payload.get("snapshot_id")
        if not isinstance(raw_id, str) or not raw_id:
            raise LibraryError(UNDO_MISSING, 409)
        return undo(raw_id)
    raise LibraryError(UNAVAILABLE)


def apply(database: Path, space: str, crate: object, ids: Sequence[int]) -> dict[str, object]:
    """Add culled asset ids to the Cull crate in one write.

    An empty id list, or a list whose ids are already members, does not
    open ``safe_write``. A visible crate named Cull is reused. A smart
    crate with that name is refused and a second Cull crate is not created.

    Args:
        database: ``master.sqlite``.
        space: Space name.
        crate: Source crate id.
        ids: Asset ids, already validated as positive integers.

    Returns:
        ``written`` true and ``snapshot_id`` when a crate changed.
        ``written`` false when there was nothing new to add.

    Raises:
        LibraryError: The library, crate, or an id is not usable, or the
            only Cull crate is smart.
        library.SeratoOpen: Serato holds the library.
    """
    crate_id = _crate_id(crate)
    wanted = list(ids)
    conn = _open_read(database)
    try:
        _space_ready(conn, space)
        _source_row(conn, crate_id, space)
        source_members = _members(conn, crate_id)
        _require_in_crate(wanted, source_members)
        found = _find_cull(conn, space)
        if found is not None and found[1] != 1:
            raise LibraryError(SMART_CRATE)
        already = _members(conn, found[0]) if found is not None else []
    finally:
        conn.close()
    pending = [asset_id for asset_id in wanted if asset_id not in set(already)]
    if not pending:
        return _quiet(space, crate_id, wanted, found[0] if found is not None else None, False)

    def write(copied: sqlite3.Connection, session: object) -> dict[str, object]:
        import safe_write

        live = _find_cull(copied, space)
        created = False
        if live is None:
            made = library._create_crate(copied, space, None, CULL_NAME, False, None)
            raw_id = made.get("id")
            if isinstance(raw_id, bool) or not isinstance(raw_id, int):
                raise LibraryError("The crate could not be created.")
            cull_id = raw_id
            created = True
        else:
            cull_id, crate_type = live
            if crate_type != 1:
                raise LibraryError(SMART_CRATE)
        present = set(_members(copied, cull_id))
        added: list[int] = []
        for asset_id in wanted:
            if asset_id in present:
                continue
            library._membership(copied, cull_id, asset_id, space, True)
            present.add(asset_id)
            added.append(asset_id)
        if not added:
            raise LibraryError(INVALID)

        def check(
            verify: sqlite3.Connection,
            cull_id: int = cull_id,
            wanted: list[int] = list(wanted),
            source_members: list[int] = list(source_members),
        ) -> None:
            row = verify.execute(
                "SELECT name, type FROM container WHERE id = ?",
                (cull_id,),
            ).fetchone()
            if (
                row is None
                or library.display_name(str(row[0])) != CULL_NAME
                or int(row[1]) != 1
            ):
                raise safe_write.VerifyMismatch("The crate membership does not match.")
            stored = _members(verify, cull_id)
            source_now = _members(verify, crate_id)
            for asset_id in wanted:
                if asset_id not in stored:
                    raise safe_write.VerifyMismatch("The crate membership does not match.")
                asset = verify.execute(
                    "SELECT id FROM asset WHERE id = ?",
                    (asset_id,),
                ).fetchone()
                if asset is None:
                    raise safe_write.VerifyMismatch("The crate membership does not match.")
            for asset_id in source_members:
                if asset_id not in source_now:
                    raise safe_write.VerifyMismatch("The crate membership does not match.")

        session.check(check)  # type: ignore[attr-defined]
        session.set_target(CULL_NAME)  # type: ignore[attr-defined]
        snapshot_id = session.snapshot_id  # type: ignore[attr-defined]
        return {
            "ok": True,
            "preview": False,
            "written": True,
            "undone": False,
            "space": space,
            "crate": crate_id,
            "ids": wanted,
            "added": added,
            "snapshot_id": snapshot_id,
            "cull_id": cull_id,
            "created": created,
            "name": CULL_NAME,
        }

    import safe_write

    result = safe_write.run("cull", CULL_NAME, write)
    snapshot_id = result.get("snapshot_id")
    if result.get("written") and isinstance(snapshot_id, str) and snapshot_id:
        try:
            _remember(snapshot_id)
        except (OSError, sqlite3.Error, LibraryError):
            result["snapshot_id"] = None
    else:
        result["snapshot_id"] = None
    return result


def undo(snapshot_id: str) -> dict[str, object]:
    """Put the cull preimage back when the library still matches.

    Args:
        snapshot_id: Id returned by apply.

    Returns:
        ``undone`` true. The undo record is removed.

    Raises:
        LibraryError: The id does not match, the library changed, or the
            preimage is missing.
        library.SeratoOpen: Serato still holds the library.
    """
    import safe_write

    if not isinstance(snapshot_id, str) or not snapshot_id:
        raise LibraryError(UNDO_MISSING, 409)
    record = _record()
    if record is None or record.get("snapshot_id") != snapshot_id:
        raise LibraryError(UNDO_MISSING, 409)
    if not _preimage_ready(snapshot_id):
        _forget()
        raise LibraryError(UNDO_MISSING, 409)
    if _fingerprint() != record["fingerprint"]:
        raise LibraryError(UNDO_STALE, 409)
    try:
        safe_write.undo_preimage(snapshot_id, operation="cull_undo", target=CULL_NAME)
    except LibraryError as exc:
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
        "name": CULL_NAME,
    }


def _usable_bpm(value: object) -> float | None:
    """Return a finite BPM above 0 and at most 999."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if not math.isfinite(number) or number <= 0 or number > 999:
        return None
    return number


def _beatgrid_bpm(beatgrid: Sequence[Mapping[str, object]]) -> float | None:
    """Return the last marker BPM when that grid can time a beat."""
    if not beatgrid:
        return None
    last = beatgrid[-1]
    if not isinstance(last, Mapping):
        return None
    return _usable_bpm(last.get("bpm"))


def _drop_seconds(cues: Sequence[Mapping[str, object]]) -> float | None:
    """Return the drop start in seconds, or None when no hot cue exists."""
    hot: list[tuple[int, float, str]] = []
    for cue in cues:
        if not isinstance(cue, Mapping):
            continue
        index = cue.get("index")
        start = cue.get("start_ms")
        if isinstance(index, bool) or not isinstance(index, int) or index < 0 or index > 7:
            continue
        if isinstance(start, bool) or not isinstance(start, (int, float)):
            continue
        if not math.isfinite(float(start)):
            continue
        name = cue.get("name")
        hot.append((index, float(start), name if isinstance(name, str) else ""))
    if not hot:
        return None
    named = [item for item in hot if "drop" in item[2].casefold()]
    if named:
        named.sort(key=lambda item: (item[0], item[1]))
        return named[0][1] / 1000.0
    hot.sort(key=lambda item: (item[0], item[1]))
    return hot[-1][1] / 1000.0


def _crate_id(raw: object) -> int:
    """Return a crate id, or refuse a missing or whole-library query."""
    if isinstance(raw, bool) or raw is None:
        raise LibraryError(NEEDS_CRATE)
    if isinstance(raw, int):
        if raw <= 0:
            raise LibraryError(NEEDS_CRATE)
        return raw
    if not isinstance(raw, str):
        raise LibraryError(NEEDS_CRATE)
    text = raw.strip()
    if not text or text == "all" or not text.isdigit():
        raise LibraryError(NEEDS_CRATE)
    value = int(text)
    if value <= 0:
        raise LibraryError(NEEDS_CRATE)
    return value


def _parse_ids(payload: Mapping[str, object]) -> list[int]:
    """Return unique positive integer ids in request order.

    Omitted ``ids`` is an empty batch. A bool, float, or string is refused.
    """
    raw = payload.get("ids")
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise LibraryError(INVALID)
    ids: list[int] = []
    seen: set[int] = set()
    for item in raw:
        if isinstance(item, bool) or not isinstance(item, int) or item <= 0:
            raise LibraryError(INVALID)
        if item in seen:
            continue
        seen.add(item)
        ids.append(item)
    return ids


def _require_space(space: str) -> None:
    """Refuse a space this page does not edit."""
    if space not in library.ALLOWED_SPACES:
        raise LibraryError(SPACE_UNAVAILABLE)


def _require_library(path: Path) -> None:
    """Refuse a missing library without creating it or naming the path."""
    try:
        missing = path.is_symlink() or not path.is_file()
    except (OSError, ValueError):
        missing = True
    if missing:
        raise LibraryError(NO_LIBRARY, 404)


def _open_read(path: Path) -> sqlite3.Connection:
    """Open a read-only copy, mapping a missing file to the public sentence."""
    _require_library(path)
    try:
        return library.read_conn(path)
    except LibraryError as exc:
        if "Serato library not found" in exc.message:
            raise LibraryError(NO_LIBRARY, 404) from None
        raise


def _space_ready(conn: sqlite3.Connection, space: str) -> None:
    """Raise when the space is absent from this library."""
    library._space_id(conn, space)


def _source_row(conn: sqlite3.Connection, crate_id: int, space: str) -> sqlite3.Row:
    """Load the source crate. The space root is not a crate to cull."""
    try:
        row = library._container(conn, crate_id, space)
    except LibraryError as exc:
        if exc.message == NOT_IN_SPACE:
            raise LibraryError(NOT_IN_SPACE, 400) from None
        raise
    if int(row["type"]) == 0:
        raise LibraryError(NEEDS_CRATE)
    return row


def _members(conn: sqlite3.Connection, crate_id: int) -> list[int]:
    """Return asset ids in crate order."""
    rows = conn.execute(_MEMBER_SQL, (crate_id,)).fetchall()
    return [int(row[0]) for row in rows]


def _require_in_crate(ids: Sequence[int], members: Sequence[int]) -> None:
    """Refuse an id that is not a member of the source crate."""
    present = set(members)
    for asset_id in ids:
        if asset_id not in present:
            raise LibraryError(NOT_IN_CRATE)


def _find_cull(conn: sqlite3.Connection, space: str) -> tuple[int, int] | None:
    """Return the lowest-id visible Cull crate as ``(id, type)``."""
    rows = conn.execute(
        """
        SELECT c.id, c.name, c.type
        FROM container c
        JOIN space s ON s.id = c.space_id
        WHERE s.name = ? AND c.type != 0
        ORDER BY c.id
        """,
        (space,),
    ).fetchall()
    for row in rows:
        if library.display_name(str(row[1])) == CULL_NAME:
            return int(row[0]), int(row[2])
    return None


def _track_path(portable_id: object) -> tuple[str, bool]:
    """Return the path to show and whether the audio file is on disk.

    A resolved file is shown when it exists. Anything else keeps the
    stored portable id. A symlink is not treated as the audio file.
    """
    stored = portable_id if isinstance(portable_id, str) else ""
    resolved = library.resolved_path(stored or None)
    if not resolved:
        return stored, False
    candidate = Path(resolved)
    try:
        if candidate.is_symlink() or not candidate.is_file():
            return stored, False
    except (OSError, ValueError):
        return stored, False
    return str(candidate), True


def _clock_for(path: str, on_disk: bool, stored_bpm: object) -> dict[str, object]:
    """Read tags when the file is on disk and build the preview clock."""
    cues: list[Mapping[str, object]] = []
    beatgrid: list[Mapping[str, object]] = []
    if on_disk:
        parsed = library.markers_for(path, True)
        raw_cues = parsed.get("cues")
        raw_grid = parsed.get("beatgrid")
        if isinstance(raw_cues, list):
            cues = [item for item in raw_cues if isinstance(item, Mapping)]
        if isinstance(raw_grid, list):
            beatgrid = [item for item in raw_grid if isinstance(item, Mapping)]
    return preview_clock(stored_bpm, cues, beatgrid)


def _tracks(conn: sqlite3.Connection, crate_id: int) -> list[dict[str, object]]:
    """Return crate tracks in list order with preview starts."""
    rows = conn.execute(
        """
        SELECT a.id, a.name, a.artist, a.bpm, a.portable_id
        FROM container_asset ca
        JOIN location_container lc ON lc.id = ca.location_container_id
        JOIN asset a ON a.id = ca.asset_id
        WHERE lc.container_id = ?
        ORDER BY ca.list_order, ca.id
        """,
        (crate_id,),
    ).fetchall()
    tracks: list[dict[str, object]] = []
    for row in rows:
        shown, on_disk = _track_path(row[4])
        clock = _clock_for(shown, on_disk, row[3])
        title = row[1] if isinstance(row[1], str) else ""
        artist = row[2] if isinstance(row[2], str) else ""
        tracks.append(
            {
                "id": int(row[0]),
                "title": title,
                "artist": artist,
                "path": shown,
                "intro_seconds": clock["intro_seconds"],
                "bars_32_seconds": clock["bars_32_seconds"],
                "bars_32_reason": clock["bars_32_reason"],
                "drop_seconds": clock["drop_seconds"],
                "drop_reason": clock["drop_reason"],
            }
        )
    return tracks


def _preview_ids(
    database: Path,
    space: str,
    crate: object,
    ids: Sequence[int],
) -> dict[str, object]:
    """Validate the crate and list ids without writing."""
    crate_id = _crate_id(crate)
    conn = _open_read(database)
    try:
        _space_ready(conn, space)
        _source_row(conn, crate_id, space)
    finally:
        conn.close()
    return {
        "ok": True,
        "preview": True,
        "written": False,
        "undone": False,
        "space": space,
        "crate": crate_id,
        "ids": list(ids),
        "added": [],
        "snapshot_id": None,
        "cull_id": None,
        "created": False,
        "name": CULL_NAME,
    }


def _quiet(
    space: str,
    crate_id: int,
    ids: Sequence[int],
    cull_id: int | None,
    created: bool,
) -> dict[str, object]:
    """Return a completed apply that did not write."""
    return {
        "ok": True,
        "preview": False,
        "written": False,
        "undone": False,
        "space": space,
        "crate": crate_id,
        "ids": list(ids),
        "added": [],
        "snapshot_id": None,
        "cull_id": cull_id,
        "created": created,
        "name": CULL_NAME,
    }


def _store_path() -> Path:
    """Return ``cull-undo.json`` beside settings."""
    import app_config

    return app_config.config_dir() / STORE_NAME


def _library_key() -> str:
    """Key the undo record by the library file it belongs to."""
    return str(Path(library.MASTER).resolve())


def _read_store() -> dict[str, dict[str, object]]:
    """Read every remembered cull undo. A damaged file reads as empty."""
    try:
        data = json.loads(_store_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    found: dict[str, dict[str, object]] = {}
    for key, value in data.items():
        if isinstance(value, dict):
            found[str(key)] = value
    return found


def _write_store(data: Mapping[str, Mapping[str, object]]) -> None:
    """Replace the undo file. It stays beside settings, not in the library."""
    path = _store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _quote_ident(name: str) -> str:
    """Quote one SQLite identifier."""
    return '"' + name.replace('"', '""') + '"'


def _fingerprint_conn(conn: sqlite3.Connection) -> str:
    """Hash every user table so a later edit is visible."""
    digest = hashlib.sha256()
    tables = conn.execute(
        """
        SELECT name FROM sqlite_master
        WHERE type = 'table' AND name NOT LIKE 'sqlite_%'
        ORDER BY name
        """
    ).fetchall()
    for (name,) in tables:
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            continue
        quoted = _quote_ident(name)
        digest.update(name.encode())
        columns = conn.execute(f"PRAGMA table_info({quoted})").fetchall()
        for column in columns:
            digest.update(b"\0")
            digest.update(str(column[1]).encode())
        rows = conn.execute(f"SELECT * FROM {quoted} ORDER BY rowid").fetchall()
        for row in rows:
            for cell in row:
                digest.update(b"\x1f")
                if cell is None:
                    digest.update(b"\x00")
                elif isinstance(cell, bytes):
                    digest.update(cell)
                else:
                    digest.update(str(cell).encode())
            digest.update(b"\x1e")
    return digest.hexdigest()


def _fingerprint_file(path: Path) -> str | None:
    """Hash one database file without opening the live file for write."""
    try:
        if path.is_symlink() or not path.is_file():
            return None
    except (OSError, ValueError):
        return None
    conn = library.read_conn(path)
    try:
        return _fingerprint_conn(conn)
    finally:
        conn.close()


def _fingerprint() -> dict[str, str | None]:
    """Hash the master database and ``root.sqlite`` when it is present."""
    master = Path(library.MASTER).resolve()
    return {
        "master": _fingerprint_file(master),
        "root": _fingerprint_file(master.parent / "root.sqlite"),
    }


def _remember(snapshot_id: str) -> None:
    """Store the preimage id and the library fingerprint for this file."""
    data = _read_store()
    data[_library_key()] = {"snapshot_id": snapshot_id, "fingerprint": _fingerprint()}
    _write_store(data)


def _forget() -> None:
    """Drop the undo record for the open library."""
    data = _read_store()
    data.pop(_library_key(), None)
    _write_store(data)


def _record() -> dict[str, object] | None:
    """Return the undo record for the open library, if one was stored."""
    found = _read_store().get(_library_key())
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
    """Return whether that preimage directory is still a real folder."""
    import safe_write

    directory = safe_write._image_dir(snapshot_id)
    return directory is not None and not directory.is_symlink() and directory.is_dir()


def _undo_snapshot() -> str | None:
    """Return the snapshot id undo can still apply, or None."""
    record = _record()
    if record is None:
        return None
    snapshot_id = str(record["snapshot_id"])
    if not _preimage_ready(snapshot_id):
        _forget()
        return None
    if _fingerprint() != record["fingerprint"]:
        return None
    return snapshot_id
