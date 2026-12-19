"""Re-parse the live library after an outside change (#562).

The check reads ``database V2``, crate files, and a sample of Serato tags.
It does not repair a file, rewrite audio, or invent a snapshot. Restore
goes through ``SnapshotStore.restore``: Serato must be closed, a
pre-restore snapshot is taken first, the restore is undoable, and the
restored files are read back. Salvage (#546) is named only when no good
snapshot exists and the person wants to rebuild instead of restoring.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from contextlib import closing
from pathlib import Path

import cloud_files
import library
import tags

SAMPLE_LIMIT = 24
NO_SNAPSHOT = "There is no good snapshot to restore."
NEEDS_CONFIRM = "Confirm before the last good snapshot is restored."
UNAVAILABLE = "That action is not available."
SALVAGE_HINT = (
    "Salvage can rebuild a partly readable file if you want that instead of restoring."
)

_CRATE_SUFFIXES = frozenset({".crate", ".scrate"})


def check(
    master: Path | None = None,
    *,
    drives: Sequence[object] | None = None,
    store: object | None = None,
    space: str = library.LIBRARY_SPACE,
) -> dict[str, object]:
    """Re-parse database V2, crates, and a sample of tags. Does not write.

    Args:
        master: ``master.sqlite``. None uses the open library.
        drives: Drives to scan. None discovers them, and also reads a
            ``_Serato_`` folder beside ``master`` when that folder exists.
        store: Snapshot store. None opens one only when a manifest key
            already exists, so the check cannot create that key.
        space: Space whose tracks are sampled.

    Returns:
        Problems, the last good snapshot or None, and ``written`` false.
        Each problem names the crate, the track, or ``database V2``.
    """
    path = Path(library.MASTER) if master is None else Path(master)
    problems: list[dict[str, object]] = []
    seen: set[tuple[str, str, str]] = set()
    roots = _serato_roots(path, drives)
    names = _crate_ids(path, space)
    tracks = _track_ids(path, space)
    for root in roots:
        _scan_folder(root, names, problems, seen)
    sampled = _sample_tags(path, space, tracks, problems, seen)
    good = _last_good(path, store)
    return {
        "problems": problems,
        "problem_count": len(problems),
        "sampled_tags": sampled,
        "good_snapshot": good,
        "no_snapshot": NO_SNAPSHOT if good is None else "",
        "salvage": SALVAGE_HINT if good is None and problems else "",
        "written": False,
        "preview": False,
    }


def action(
    payload: object,
    master: Path | None = None,
    *,
    drives: Sequence[object] | None = None,
    store: object | None = None,
    space: str = library.LIBRARY_SPACE,
) -> dict[str, object]:
    """Preview the check, or restore the last good snapshot after confirm.

    Args:
        payload: ``action`` is ``preview`` or ``restore``. Restore needs
            ``confirm`` true. ``snapshot_id`` must be the last good snapshot.
        master: Open library file. Defaults to the process library.
        drives: Same as :func:`check`.
        store: Same as :func:`check`. Restore uses this store when given.
        space: Space whose tracks are sampled.

    Returns:
        The check. Restore adds the restore result, ``written`` true, and
        the parse check run again. Default restore keeps a crate added
        after the snapshot, so a later broken crate can still be named.

    Raises:
        library.LibraryError: The action is unknown, confirm is missing,
            there is no good snapshot, or the snapshot id is not that copy.
    """
    if not isinstance(payload, Mapping):
        raise library.LibraryError(UNAVAILABLE, 400)
    kind = payload.get("action")
    if kind not in ("preview", "restore"):
        raise library.LibraryError(UNAVAILABLE, 400)
    report = check(master, drives=drives, store=store, space=space)
    if kind == "preview" or payload.get("confirm") is not True:
        report["preview"] = True
        if kind == "restore" and payload.get("confirm") is not True:
            report["message"] = NEEDS_CONFIRM
        return report
    good = report.get("good_snapshot")
    if not isinstance(good, dict) or not isinstance(good.get("id"), str) or not good["id"]:
        raise library.LibraryError(NO_SNAPSHOT, 400)
    asked = payload.get("snapshot_id")
    if asked is not None and asked != good["id"]:
        raise library.LibraryError(NO_SNAPSHOT, 400)
    path = Path(library.MASTER) if master is None else Path(master)
    opened = store if store is not None else _open_store(path, drives, write=True)
    if opened is None:
        raise library.LibraryError(NO_SNAPSHOT, 400)
    import snapshots

    try:
        result = opened.restore(str(good["id"]))  # type: ignore[attr-defined]
    except snapshots.SnapshotError as exc:
        raise library.LibraryError(exc.message, exc.status) from exc
    body = dict(result) if isinstance(result, dict) else {"ok": True}
    after = check(path, drives=drives, store=opened, space=space)
    body["problems"] = after["problems"]
    body["problem_count"] = after["problem_count"]
    body["written"] = True
    body["preview"] = False
    body["good_snapshot"] = after["good_snapshot"]
    return body


def parse_issue(data: bytes) -> str | None:
    """Name a cut-off record or an unread tail.

    Args:
        data: ``database V2`` or crate bytes.

    Returns:
        ``truncated-header``, ``truncated-body``, or ``unreadable``.
        None when every byte was a complete record.
    """
    import snapshots

    chunks, error = snapshots.parse_chunks(data)
    if error:
        return error
    consumed = sum(8 + len(payload) for _tag, payload in chunks)
    if data and consumed < len(data):
        return "unreadable"
    if data and not chunks:
        return "unreadable"
    return None


def _serato_roots(
    master: Path,
    drives: Sequence[object] | None,
) -> list[Path]:
    """Return present ``_Serato_`` folders to scan.

    Args:
        master: Library file.
        drives: Injected drives, or None to discover.

    Returns:
        Folders that exist and are not shortcuts. ``Lexicon`` and
        ``Export Backups`` are not roots.
    """
    found: list[Path] = []
    seen: set[str] = set()

    def add(root: Path | None) -> None:
        if root is None:
            return
        try:
            if root.is_symlink() or not root.is_dir():
                return
            key = str(root.resolve())
        except OSError:
            return
        if key in seen:
            return
        seen.add(key)
        found.append(root)

    if drives is not None:
        for spec in drives:
            if spec.present:
                add(spec.serato_root)
    else:
        import snapshots

        for spec in snapshots.discover_drives():
            if spec.present:
                add(spec.serato_root)
    add(master.parent / "_Serato_")
    return found


def _scan_folder(
    root: Path,
    names: Mapping[str, int],
    problems: list[dict[str, object]],
    seen: set[tuple[str, str, str]],
) -> None:
    """Parse ``database V2`` and crate files under one ``_Serato_`` folder.

    Args:
        root: Drive ``_Serato_`` folder.
        names: Casefolded crate file name to crate id.
        problems: Rows collected so far.
        seen: Problem keys already recorded.
    """
    drive = root.parent.name or str(root)
    database = root / "database V2"
    if database.is_file() and not database.is_symlink():
        issue = _read_issue(database)
        if issue:
            _add(
                problems,
                seen,
                kind="database",
                name="database V2",
                issue=issue,
                drive=drive,
            )
    for folder_name in ("Subcrates", "SmartCrates"):
        folder = root / folder_name
        if not folder.is_dir() or folder.is_symlink():
            continue
        try:
            entries = list(folder.iterdir())
        except OSError:
            continue
        for path in entries:
            if path.suffix.lower() not in _CRATE_SUFFIXES:
                continue
            if path.is_symlink() or not path.is_file():
                continue
            issue = _read_issue(path)
            if not issue:
                continue
            label = path.stem.replace("%%", " / ")
            crate_id = names.get(path.name.casefold())
            _add(
                problems,
                seen,
                kind="crate",
                name=label,
                issue=issue,
                crate_id=crate_id,
                drive=drive,
            )


def _read_issue(path: Path) -> str | None:
    """Read one Serato chunk file and name a parse problem.

    Args:
        path: File to read. Opened read-only.

    Returns:
        The issue token, or None when the file parses.
    """
    try:
        data = path.read_bytes()
    except OSError:
        return "unreadable"
    return parse_issue(data)


def _sample_tags(
    master: Path,
    space: str,
    tracks: Mapping[str, int],
    problems: list[dict[str, object]],
    seen: set[tuple[str, str, str]],
) -> int:
    """Read a sample of local Serato tags. Audio bytes are not written.

    Args:
        master: Library file.
        space: Space to sample.
        tracks: Stored path to asset id.
        problems: Rows collected so far.
        seen: Problem keys already recorded.

    Returns:
        How many local files were opened.
    """
    if not master.is_file() or master.is_symlink():
        return 0
    sampled = 0
    roots = cloud_files.discover_roots()
    try:
        with closing(library.read_conn(master)) as conn:
            rows = conn.execute(
                """
                SELECT a.id, a.name, a.portable_id
                FROM asset a
                JOIN space_asset sa ON sa.asset_id = a.id
                JOIN space s ON s.id = sa.space_id
                WHERE s.name = ?
                ORDER BY a.id
                """,
                (space,),
            ).fetchall()
    except Exception:
        return 0
    for row in rows:
        if sampled >= SAMPLE_LIMIT:
            break
        stored = row["portable_id"] if row["portable_id"] is not None else ""
        if not isinstance(stored, str) or not stored or stored.startswith("streaming"):
            continue
        resolved = library.resolved_path(stored)
        if not resolved:
            continue
        audio = Path(resolved)
        if not audio.is_file():
            continue
        try:
            probe = cloud_files.probe_path(audio)
            availability = cloud_files.classify(
                probe,
                cloud_files.provider_for(str(audio), roots),
            )
        except OSError:
            continue
        if availability.status != "local":
            continue
        sampled += 1
        issue = _tag_issue(audio)
        if not issue:
            continue
        title = row["name"] if isinstance(row["name"], str) and row["name"] else audio.name
        asset_id = int(row["id"])
        _add(
            problems,
            seen,
            kind="tag",
            name=str(title),
            issue=issue,
            asset_id=asset_id if asset_id else tracks.get(stored),
        )
    return sampled


def _tag_issue(path: Path) -> str | None:
    """Return a tag problem for one local audio file.

    Args:
        path: Audio file. Opened read-only by the tag reader.

    Returns:
        ``beatgrid`` when the BeatGrid frame is out of spec, ``markers``
        when a Markers2 frame is present and not a Serato payload, or
        None when the sample parses.
    """
    parsed = tags.read_serato_tags(str(path))
    if parsed.get("beatgrid_warning_code"):
        return "beatgrid"
    try:
        size = path.stat().st_size
        with path.open("rb") as handle:
            head = handle.read(min(size, 2_000_000))
    except OSError:
        return "unreadable"
    for name, payload in tags._geob_frames(head):
        if name == "Serato Markers2" and (len(payload) < 2 or payload[:2] != b"\x01\x01"):
            return "markers"
        if name == "Serato BeatGrid" and tags.beatgrid_issue_code(payload):
            return "beatgrid"
    return None


def _crate_ids(master: Path, space: str) -> dict[str, int]:
    """Map crate export file names to crate ids.

    Args:
        master: Library file.
        space: Space to read.

    Returns:
        Casefolded basename to id. Empty when the library cannot be read.
    """
    found: dict[str, int] = {}
    if not master.is_file() or master.is_symlink():
        return found
    try:
        with closing(library.read_conn(master)) as conn:
            rows = conn.execute(
                """
                SELECT c.id, c.name, c.type
                FROM container c
                JOIN space s ON s.id = c.space_id
                WHERE s.name = ?
                """,
                (space,),
            ).fetchall()
            for row in rows:
                crate_id = int(row["id"])
                crate_type = int(row["type"] or 1)
                filename = library._filename(conn, crate_id, crate_type)
                found[Path(filename).name.casefold()] = crate_id
                name = row["name"]
                if isinstance(name, str) and name:
                    suffix = ".scrate" if crate_type == 2 else ".crate"
                    found[(library.display_name(name) + suffix).casefold()] = crate_id
    except Exception:
        return found
    return found


def _track_ids(master: Path, space: str) -> dict[str, int]:
    """Map stored track paths to asset ids.

    Args:
        master: Library file.
        space: Space to read.

    Returns:
        Path to id. Empty when the library cannot be read.
    """
    found: dict[str, int] = {}
    if not master.is_file() or master.is_symlink():
        return found
    try:
        with closing(library.read_conn(master)) as conn:
            rows = conn.execute(
                """
                SELECT a.id, a.portable_id
                FROM asset a
                JOIN space_asset sa ON sa.asset_id = a.id
                JOIN space s ON s.id = sa.space_id
                WHERE s.name = ?
                """,
                (space,),
            ).fetchall()
    except Exception:
        return found
    for row in rows:
        stored = row["portable_id"]
        if isinstance(stored, str) and stored:
            found[stored] = int(row["id"])
    return found


def _last_good(
    master: Path,
    store: object | None,
) -> dict[str, object] | None:
    """Return the newest snapshot whose copies still parse.

    Prefers the snapshot from before the last outside change when that
    copy still parses.

    Args:
        master: Library file.
        store: Open store, or None to open one when a key already exists.

    Returns:
        ``id`` and ``label``, or None when no complete copy parses.
    """
    opened = store if store is not None else _open_store(master, None, write=False)
    if opened is None:
        return None
    import snapshots
    preferred = None
    try:
        pending = opened.pending_undo()  # type: ignore[attr-defined]
    except (OSError, snapshots.SnapshotError):
        pending = None
    if isinstance(pending, dict) and isinstance(pending.get("restore_id"), str):
        preferred = pending["restore_id"]
    try:
        rows = list(opened.list_snapshots())  # type: ignore[attr-defined]
    except (OSError, snapshots.SnapshotError):
        return None
    ordered: list[str] = []
    if preferred:
        ordered.append(preferred)
    for row in rows:
        snap_id = row.get("id")
        if isinstance(snap_id, str) and snap_id not in ordered:
            ordered.append(snap_id)
    for snap_id in ordered:
        if _snapshot_parses(opened, snap_id):
            label = ""
            for row in rows:
                if row.get("id") == snap_id:
                    raw = row.get("label") or row.get("reason") or ""
                    label = raw if isinstance(raw, str) else ""
                    break
            return {"id": snap_id, "label": label}
    return None


def _snapshot_parses(store: object, snapshot_id: str) -> bool:
    """Return whether one snapshot's crate, database V2, and tag copies parse.

    Args:
        store: Open store.
        snapshot_id: Snapshot to read.

    Returns:
        True when every stored crate and ``database V2`` parses and a
        sample of stored frames has no BeatGrid or Markers2 problem.
        A snapshot that cannot be read is not good.
    """
    import snapshots

    try:
        manifest = store._manifest(snapshot_id)  # type: ignore[attr-defined]
    except (OSError, snapshots.SnapshotError):
        return False
    drives = manifest.get("drives")
    if isinstance(drives, list):
        for record in drives:
            if not isinstance(record, dict):
                continue
            files = record.get("files")
            if not isinstance(files, list):
                continue
            for item in files:
                if not isinstance(item, dict):
                    continue
                rel = item.get("path")
                digest = item.get("sha256")
                if not isinstance(rel, str) or not isinstance(digest, str):
                    continue
                name = Path(rel).name
                if name != "database V2" and Path(name).suffix.lower() not in _CRATE_SUFFIXES:
                    continue
                try:
                    data = store._read_blob(digest)  # type: ignore[attr-defined]
                except (OSError, snapshots.SnapshotError):
                    return False
                if parse_issue(data):
                    return False
    tracks = manifest.get("tracks")
    sampled = 0
    if isinstance(tracks, list):
        for track in tracks:
            if sampled >= SAMPLE_LIMIT:
                break
            if not isinstance(track, dict):
                continue
            frames = track.get("frames")
            if not isinstance(frames, dict):
                continue
            sampled += 1
            for key, digest in frames.items():
                if not isinstance(digest, str):
                    continue
                try:
                    stored = store._read_blob(digest)  # type: ignore[attr-defined]
                except (OSError, snapshots.SnapshotError):
                    return False
                import snapshot_frames

                payload = snapshot_frames.payload_from_stored(stored)
                label = str(key)
                if "BeatGrid" in label and tags.beatgrid_issue_code(payload):
                    return False
                if "Markers2" in label and (len(payload) < 2 or payload[:2] != b"\x01\x01"):
                    return False
    return True


def _open_store(
    master: Path,
    drives: Sequence[object] | None,
    *,
    write: bool,
) -> object | None:
    """Open the snapshot store without creating a missing key on a read.

    Args:
        master: Library file.
        drives: Drives for a restore. None discovers them.
        write: True when a restore will follow. A read refuses to create
            ``manifest.key``.

    Returns:
        The store, or None when a read has no existing key.
    """
    import snapshots

    root = master.resolve().parent / "Backups" / "snapshots"
    key = root / "manifest.key"
    if not write and (not key.is_file() or key.is_symlink()):
        return None
    try:
        return snapshots.SnapshotStore(
            master,
            None if drives is None else list(drives),  # type: ignore[arg-type]
            recover=False,
        )
    except (OSError, snapshots.SnapshotError):
        return None


def _add(
    problems: list[dict[str, object]],
    seen: set[tuple[str, str, str]],
    *,
    kind: str,
    name: str,
    issue: str,
    crate_id: int | None = None,
    asset_id: int | None = None,
    drive: str = "",
) -> None:
    """Record one problem once.

    Args:
        problems: Rows collected so far.
        seen: Keys already recorded.
        kind: ``database``, ``crate``, or ``tag``.
        name: Crate name, track title, or ``database V2``.
        issue: Parse token.
        crate_id: Crate to show, when known.
        asset_id: Track to show, when known.
        drive: Drive folder name, so the same crate name on two drives
            stays two problems.
    """
    key = (kind, name, drive)
    if key in seen:
        return
    seen.add(key)
    row: dict[str, object] = {"kind": kind, "name": name, "issue": issue}
    if drive:
        row["drive"] = drive
    if crate_id is not None:
        row["crate_id"] = crate_id
    if asset_id is not None:
        row["asset_id"] = asset_id
    problems.append(row)
