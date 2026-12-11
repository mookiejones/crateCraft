"""Move, rename, rename from tags, replace, relink, and trash audio without dropping Serato crates.

Serato stores the file path on the library row. Cue points stay in the
audio file. This module rewrites path columns in ``master.sqlite`` and in
the mirrored location database after the file is in its new place, in one
transaction. Relink only rewrites those paths; the audio is not moved.
If that write fails, the files are put back. A file that cannot be moved
is left in place and listed. The other files still finish. If the database
write fails, the files that moved are put back.

A preview uses the same path checks and does not copy the database. The
save copies the database first. An interrupted save leaves a journal in
``Library/Backups`` that the next save finishes or undoes, and only while
Serato is quit. A bulk rename, move, or folder move of more than five
eligible tracks writes five first and waits for the receipt to be
accepted. A crate or folder marked left alone is listed and not written.

Two checks run before a new name is used. The name itself cannot be a
path. The resolved path must also stay inside the chosen folder, which is
what stops a shortcut from landing outside that folder.
"""

from __future__ import annotations

import errno
import json
import logging
import os
import shutil
import sqlite3
import sys
import time
import uuid
from collections.abc import Mapping
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote

import app_env
import library
import music_roots
import stems
import telemetry
import unfinished_writes
from tags import copy_serato_geob, plan_serato_geob, read_serato_tags, read_text_tags

logger = logging.getLogger("serato.files")

_ACTIONS = frozenset(
    {"rename", "rename_from_tags", "move", "move_folder", "replace", "relink", "delete"}
)
_MOVE_LIKE = frozenset({"rename", "rename_from_tags", "move", "move_folder"})
_HALTED = "The file could not be moved. Nothing was changed."
_SKIPPED = "The file could not be moved."
_SMART_CRATE = "Smart crates choose their tracks from rules."
_UNSAFE_CHARS = '<>:"/\\|?*'
_RESERVED_STEMS = frozenset(
    {"con", "prn", "aux", "nul", *[f"com{i}" for i in range(1, 10)], *[f"lpt{i}" for i in range(1, 10)]}
)
_AUDIO = frozenset(
    {
        ".mp3",
        ".wav",
        ".wave",
        ".aiff",
        ".aif",
        ".aifc",
        ".flac",
        ".m4a",
        ".aac",
        ".ogg",
        ".oga",
        ".mp4",
        ".wma",
        ".alac",
    }
)
_NAME_RE_MAX = 255
_CHANGE_CAP = 200
_FILE_CAP = 500
_TREE_CAP = 50000
_QUERY_MAX = 200
_SEARCH_SCAN = 20000
_SEARCH_HITS = 40
_SEARCH_SKIP_DIRS = frozenset({"_Serato_", ".git", "node_modules"})
_JOURNAL = "file-ops-journal.json"
_TRASH_ENV = app_env.name("TRASH")
FO_DELETE = 3
FOF_SILENT = 0x0004
FOF_NOCONFIRMATION = 0x0010
FOF_ALLOWUNDO = 0x0040
FOF_NOERRORUI = 0x0400
_SKIP_TABLES = frozenset(
    {
        "connection",
        "location",
        "lock",
        "serato",
        "sqlite_sequence",
        "sqlite_stat1",
    }
)


class _Refuse(Exception):
    """A file change the user can see, raised before anything is written."""

    def __init__(self, message: str) -> None:
        """Store the sentence returned to the page.

        Args:
            message: Refusal text. It does not include a traceback.
        """
        super().__init__(message)
        self.message = message


class _Expand(Exception):
    """A directory rename crossed drives and must be copied file by file."""

    def __init__(self, moves: list[dict[str, str]]) -> None:
        """Store the per-file moves that replace one directory rename.

        Args:
            moves: Journal move records.
        """
        super().__init__("expand")
        self.moves = moves


@dataclass
class _Skip:
    """One file left in place while the rest of the batch continues."""

    file: str
    attempted: str
    reason: str
    action: str
    retry: dict[str, object]


@dataclass
class FileChange:
    """One path the library should follow."""

    source: Path
    dest: Path
    asset_ids: tuple[int, ...] = ()
    external: tuple[tuple[int, int], ...] = ()
    crates: tuple[str, ...] = ()
    spaces: tuple[str, ...] = ()
    missing: bool = False


@dataclass
class Removal:
    """One file to take out of the library and, when it exists, the Trash."""

    path: Path | None
    name: str
    asset_ids: tuple[int, ...] = ()
    external: tuple[tuple[int, int], ...] = ()
    crates: tuple[str, ...] = ()
    spaces: tuple[str, ...] = ()
    missing: bool = False


@dataclass
class Plan:
    """A checked file change that has not been performed."""

    action: str
    ok: bool
    error: str | None = None
    changes: list[FileChange] = field(default_factory=list)
    removals: list[Removal] = field(default_factory=list)
    moves: list[dict[str, str]] = field(default_factory=list)
    directories: list[tuple[Path, Path]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    cues: str | None = None
    cue_source: Path | None = None
    cue_dest: Path | None = None
    summary: str = ""
    browse: str | None = None
    trash: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    code: str | None = None
    params: dict[str, str] | None = None
    stems_files: list[str] = field(default_factory=list)
    stems_crates: list[stems.CrateEdit] = field(default_factory=list)


def list_directory(
    path: str | None,
    *,
    elsewhere: bool = False,
    refresh: bool = False,
    query: str = "",
) -> dict[str, object]:
    """List the music roots, or one folder under a root.

    An empty path lists the folders Serato uses. ``elsewhere`` lists a
    folder outside those roots. The path is normalized first. A shortcut
    in the path is refused, and a rooted browse cannot leave its root.

    A non-empty ``query`` searches names instead of listing one folder.
    That search is read-only. It does not follow shortcuts, and it skips
    a root marked missing.

    Args:
        path: Folder to open. Empty selects the music roots. With a
            query, empty searches every music root that is on disk.
        elsewhere: When true, a folder outside the music roots may be
            listed. Path checks still apply. A query also needs a path.
        refresh: When true, drop the cached roots and read the library again.
        query: Name filter. Blank lists the folder. Longer than 200
            characters, or a null byte, is refused.

    Returns:
        The roots, the folder, its parent, and every entry. Folders are
        listed before files. Shortcuts are listed and are not followed.
        ``truncated`` is false for a listing. A search sets ``search``
        and ``query``, orders matches by score, and may set ``truncated``.
        ``parent`` is null at a music root.

    Raises:
        LibraryError: If the path is missing, outside the music roots,
            or a shortcut, or if the query is not valid.
    """
    if refresh:
        invalidate_browse_cache()
    text = _search_text(query)
    if text:
        return _search_listing(text, path, elsewhere=elsewhere)
    info = _browser_status()
    roots = music_roots.music_roots(refresh=refresh)
    if path is None or path == "":
        if not elsewhere:
            return _roots_payload(roots, info)
        directory = _resolve_directory(str(Path.home()), elsewhere=True, roots=roots)
    else:
        directory = _resolve_directory(path, elsewhere=elsewhere, roots=roots)
    entries = _scan(directory)
    indexed = _index_assets()
    listed: list[dict[str, object]] = []
    for entry in entries:
        assets = indexed.get(entry["path"], []) if entry["kind"] == "file" else []
        listed.append(
            {
                "name": entry["name"],
                "kind": entry["kind"],
                "path": str(entry["path"]),
                "audio": entry["audio"],
                "assets": assets,
                "in_library": bool(assets),
            }
        )
    root = None if elsewhere else _matching_root(directory, roots)
    return {
        "roots": roots,
        "root": root,
        "path": str(directory),
        "parent": _parent_path(directory, root, elsewhere=elsewhere),
        "breadcrumb": _breadcrumb(directory, root, elsewhere=elsewhere),
        "entries": listed,
        "truncated": False,
        "elsewhere": elsewhere,
        "writable": bool(info.get("writable")),
        "serato": info,
    }


def _search_text(query: str) -> str:
    """Return a name query, or an empty string when there is nothing to find.

    Args:
        query: Raw ``q`` value. Blank and whitespace are not a search.

    Returns:
        The query with its internal whitespace collapsed.

    Raises:
        LibraryError: If the value is too long or contains a null byte.
    """
    if not isinstance(query, str):
        raise library.LibraryError("That search is not valid.", 400)
    if "\x00" in query or len(query) > _QUERY_MAX:
        raise library.LibraryError("That search is not valid." if "\x00" in query else "That search is too long.", 400)
    return " ".join(query.split())


def _fuzzy_score(needle: str, haystack: str) -> int | None:
    """Score one word as a subsequence of a name.

    Consecutive letters, a whole word, and a prefix score higher. The
    same rules are in ``src/lib/fuzzy.ts``.

    Args:
        needle: One word. An empty word does not match.
        haystack: File name or folder name.

    Returns:
        A higher score for a tighter match, or None when ``needle`` is
        not a subsequence.
    """
    folded_needle = needle.casefold()
    folded = haystack.casefold()
    if not folded_needle:
        return None
    score = 0
    previous = -2
    start = 0
    for character in folded_needle:
        found = folded.find(character, start)
        if found < 0:
            return None
        score += 8
        if found == previous + 1:
            score += 16
        if found == 0 or folded[found - 1] in " ._-/\\":
            score += 12
        previous = found
        start = found + 1
    if folded_needle in folded:
        score += 40
    if folded.startswith(folded_needle):
        score += 30
    score -= max(0, len(folded) - len(folded_needle)) // 4
    return score


def _match_score(terms: list[str], name: str, parent_name: str) -> int | None:
    """Score every word against a file name or its parent folder.

    A word that matches the file name scores higher than a word that
    matches only the folder.

    Args:
        terms: Words from the query. Each one must match.
        name: File or folder name.
        parent_name: Name of the folder that contains it.

    Returns:
        The total score, or None when a word matches neither string.
    """
    total = 0
    for term in terms:
        name_score = _fuzzy_score(term, name)
        if name_score is not None:
            total += name_score + 20
            continue
        parent_score = _fuzzy_score(term, parent_name)
        if parent_score is None:
            return None
        total += parent_score
    return total


def _asset_ids(indexed: dict[Path, list[int]], path: Path, *, link: bool) -> list[int]:
    """Return library asset ids for a scanned path.

    A shortcut is not resolved, so the lookup cannot follow it out of
    the folder.

    Args:
        indexed: Resolved paths from the asset table.
        path: Path from the scan.
        link: When true, do not resolve the path.

    Returns:
        Asset ids, or an empty list when the file is not in the library.
    """
    found = indexed.get(path, [])
    if found or link:
        return found
    try:
        return indexed.get(path.resolve(strict=False), [])
    except OSError:
        return []


def _dir_ident(directory: Path) -> tuple[int, int] | None:
    """Return a device and inode, without following a shortcut.

    Args:
        directory: Folder about to be scanned.

    Returns:
        The identity, or None when the folder cannot be statted.
    """
    try:
        stat = directory.stat(follow_symlinks=False)
    except OSError:
        return None
    return (stat.st_dev, stat.st_ino)


def _search_listing(text: str, path: str | None, *, elsewhere: bool) -> dict[str, object]:
    """Find files and folders by name without writing anything.

    Missing roots are skipped. Shortcuts are not followed. The walk stops
    after ``_SEARCH_SCAN`` entries. The response keeps the best
    ``_SEARCH_HITS`` matches.

    Args:
        text: Collapsed query.
        path: Folder to search. Empty searches the music roots.
        elsewhere: When true, ``path`` may sit outside the music roots.
            An empty path is refused so the home directory is not walked.

    Returns:
        A listing whose ``entries`` are the matches. ``search`` is true.

    Raises:
        LibraryError: If the path is not a folder this browse may open,
            or if ``elsewhere`` is set without a path.
    """
    info = _browser_status()
    roots = music_roots.music_roots(refresh=False)
    if path:
        starts = [_resolve_directory(path, elsewhere=elsewhere, roots=roots)]
    elif elsewhere:
        raise library.LibraryError("Choose a folder before searching outside the music folders.", 400)
    else:
        starts = []
        for root in roots:
            if root.get("missing"):
                continue
            root_path = root.get("path")
            if not isinstance(root_path, str) or root_path == "":
                continue
            candidate = Path(root_path)
            try:
                if candidate.is_symlink() or not candidate.is_dir():
                    continue
            except OSError:
                continue
            starts.append(candidate)
    terms = text.split()
    indexed = _index_assets()
    found: list[dict[str, object]] = []
    seen: set[tuple[int, int]] = set()
    start_keys = {os.path.normcase(str(start)) for start in starts}
    budget = 0
    truncated = False
    for start in starts:
        if truncated:
            break
        stack = [start]
        while stack and not truncated:
            directory = stack.pop()
            ident = _dir_ident(directory)
            if ident is not None:
                if ident in seen:
                    continue
                seen.add(ident)
            try:
                scanner = os.scandir(directory)
            except OSError:
                continue
            parent_name = "" if os.path.normcase(str(directory)) in start_keys else directory.name
            with scanner:
                for entry in scanner:
                    budget += 1
                    if budget > _SEARCH_SCAN:
                        truncated = True
                        break
                    name = entry.name
                    if name in {".", ".."} or name.startswith("."):
                        continue
                    child = Path(entry.path)
                    try:
                        link = entry.is_symlink()
                    except OSError:
                        continue
                    if link:
                        _consider_match(name, child, "link", False, parent_name, terms, indexed, found)
                        continue
                    try:
                        is_dir = entry.is_dir(follow_symlinks=False)
                    except OSError:
                        continue
                    if is_dir:
                        if name not in _SEARCH_SKIP_DIRS:
                            stack.append(child)
                        _consider_match(name, child, "dir", False, parent_name, terms, indexed, found)
                        continue
                    audio = Path(name).suffix.lower() in _AUDIO
                    _consider_match(name, child, "file", audio, parent_name, terms, indexed, found)
    found.sort(key=lambda item: (-int(item["score"]), str(item["name"]).casefold(), str(item["path"]).casefold()))
    if len(found) > _SEARCH_HITS:
        truncated = True
    scope = "" if not path else str(starts[0]) if starts else ""
    return {
        "roots": roots,
        "root": None,
        "path": scope,
        "parent": None,
        "breadcrumb": [],
        "entries": found[:_SEARCH_HITS],
        "truncated": truncated,
        "elsewhere": elsewhere and bool(path),
        "writable": bool(info.get("writable")),
        "serato": info,
        "search": True,
        "query": text,
    }


def _consider_match(
    name: str,
    path: Path,
    kind: str,
    audio: bool,
    parent_name: str,
    terms: list[str],
    indexed: dict[Path, list[int]],
    found: list[dict[str, object]],
) -> None:
    """Append one name when it matches the query.

    Args:
        name: Directory entry name.
        path: That entry's path.
        kind: ``file``, ``dir``, or ``link``.
        audio: True when the file is an audio suffix.
        parent_name: Folder that contains the entry.
        terms: Query words.
        indexed: Library path index.
        found: Matches collected so far.
    """
    score = _match_score(terms, name, parent_name)
    if score is None:
        return
    assets = _asset_ids(indexed, path, link=kind == "link") if kind == "file" else []
    found.append(
        {
            "name": name,
            "kind": kind,
            "path": str(path),
            "audio": audio,
            "assets": assets,
            "in_library": bool(assets),
            "detail": str(path.parent),
            "score": score,
        }
    )


def plan(payload: Mapping[str, object]) -> dict[str, object]:
    """Describe a file change without writing it.

    The path checks match the save. Serato being open is included here so
    the page can show the refusal before confirm. The database is not
    copied, and an interrupted journal is not repaired here.

    Args:
        payload: JSON body with an action and the paths that action uses.

    Returns:
        A preview dict. ``ok`` is false when the save would refuse.

    Raises:
        LibraryError: If the body is not a file action.
    """
    built = _build(payload)
    _preview_unverified_delete(built)
    body = _public(built)
    info = library.status()
    body["serato"] = info
    body["writable"] = bool(info.get("writable"))
    body["preview"] = True
    if info.get("open"):
        body["ok"] = False
        body["error"] = str(info.get("message"))
    if _journal_path().is_file():
        note = "A previous file change will be finished or put back when you confirm."
        warnings = list(body["warnings"])
        warnings.append(note)
        body["warnings"] = warnings
        body["warning"] = " ".join(str(item) for item in warnings)
    _annotate_sample(payload, built, body)
    return body


def execute(payload: Mapping[str, object]) -> dict[str, object]:
    """Perform a file change that the page has confirmed.

    Serato must be quit. The database is copied first. Files move next.
    A file that cannot be moved is left in place and listed. The other
    files still finish. If the database write fails, the files that moved
    are put back.

    Args:
        payload: The same body as ``plan``, with ``confirm`` set to true.

    Returns:
        The result, including a summary, any cue warning, and
        ``unfinished`` for files left in place.

    Raises:
        SeratoOpen: If Serato holds the library.
        LibraryError: If the change is refused or the database write fails.
    """
    if payload.get("confirm") is not True:
        raise library.LibraryError("Confirm the change before it is saved.")
    info = library.status()
    if info.get("open"):
        raise library.SeratoOpen(info)
    import snapshots

    blocked = snapshots.write_block_message()
    if blocked:
        raise library.LibraryError(blocked, 409)
    if recover_interrupted() == "blocked":
        raise library.LibraryError(
            "An interrupted file change does not match the library. Restore the copy in Library/Backups."
        )
    import sample_run

    if payload.get("accept") is True:
        return _accept_file_sample(payload)
    request_key = sample_run.file_request_key(payload)
    held = sample_run.open_for(request_key) if request_key else None
    if held is not None:
        body = sample_run.held_files(held)
        body["unfinished"] = unfinished_writes.public_list()
        return body
    built = _build(payload)
    if not built.ok:
        raise library.LibraryError(built.error or "That change was not saved.")
    _refuse_unverified_delete(built)
    gate = _classify_file_gate(payload, built)
    if gate.nowrite is not None:
        return gate.nowrite
    body, snapshot_id = _commit_file_plan(gate.plan)
    return _attach_file_sample(body, snapshot_id, gate.spec)


@dataclass
class _FileGate:
    """How one bulk file plan should run."""

    plan: Plan
    nowrite: dict[str, object] | None = None
    spec: dict[str, object] | None = None


def _commit_file_plan(built: Plan) -> tuple[dict[str, object], str | None]:
    """Write one checked plan through the safe-write session.

    Args:
        built: Plan that already passed confirm, Serato, and the sample gate.

    Returns:
        The public result and the pre-write snapshot id.

    Raises:
        SeratoOpen: If Serato holds the library.
        LibraryError: If the database write fails. Moved files are put back.
    """
    import safe_write

    extra = _snapshot_paths(built)
    holder: dict[str, dict[str, object]] = {}

    def undo_files() -> None:
        """Put moved files back from the in-memory journal.

        The journal file may already have been removed. The dict still
        describes the moves.
        """
        journal = holder.get("journal")
        if journal is None:
            return
        _undo_journal(journal)

    snapshot_id: str | None = None
    cue_status = built.cues
    skips: list[_Skip] = []
    with safe_write.session(
        built.action,
        _file_target(built),
        extra,
        on_rollback=undo_files,
    ) as write:
        snapshot_id = write.snapshot_id
        journal = _journal_for(built)
        holder["journal"] = journal
        _write_journal(journal)
        try:
            cue_status, skips = _perform_files(built, journal)
            _settle_partial(built, journal, skips)
            _write_journal(journal)
            if _needs_database(built):
                for edit in built.stems_crates:
                    stems.write_crate(edit)
                _commit_database(built, journal)
            journal["done"] = True
            _write_journal(journal)
            write.mark_committed()
        except library.SeratoOpen:
            _undo_and_drop(journal)
            raise
        except library.LibraryError:
            _undo_and_drop(journal)
            raise
        except Exception as exc:
            logger.exception("File change failed")
            _undo_and_drop(journal)
            raise library.LibraryError(
                "The files could not be changed. Nothing was left halfway."
            ) from exc
        _finish_journal(journal)
        _delete_journal()
    if skips and isinstance(snapshot_id, str):
        unfinished_writes.record(
            [
                {
                    "file": skip.file,
                    "attempted": skip.attempted,
                    "reason": skip.reason,
                    "action": skip.action,
                    "retry": skip.retry,
                    "snapshot_id": snapshot_id,
                }
                for skip in skips
            ],
            unfinished_writes.fingerprint(),
        )
    related_notes = _retarget_related(built)
    _capture(built, cue_status)
    body = _public(built)
    body["preview"] = False
    body["ok"] = True
    body["cues"] = cue_status
    if built.action == "replace" and cue_status:
        detail = _cue_detail(cue_status)
        warnings = [
            str(item)
            for item in body["warnings"]
            if str(item) != "Cue points will be copied onto the new file."
        ]
        if detail not in warnings:
            warnings.append(detail)
        body["warnings"] = warnings
        body["warning"] = " ".join(warnings) or None
    if related_notes:
        warnings = [str(item) for item in body["warnings"]]
        for note in related_notes:
            if note not in warnings:
                warnings.append(note)
        body["warnings"] = warnings
        body["warning"] = " ".join(warnings) or None
    body["unfinished"] = unfinished_writes.public_list()
    return body, snapshot_id


def _annotate_sample(payload: Mapping[str, object], built: Plan, body: dict[str, object]) -> None:
    """Add left-alone and sample fields to a bulk preview when they apply.

    Args:
        payload: File action body. Unused. The plan already carries the action.
        built: Checked plan. A refusal is left unchanged.
        body: Preview dict ``plan`` is about to return.
    """
    del payload
    import sample_run

    if not built.ok or built.action not in sample_run.FILE_TOOLS:
        return
    if not sample_run.has_rules() and len(built.changes) <= sample_run.SAMPLE_SIZE:
        return
    held_dirs = _held_directories(built)
    if _source_folder_held(built, held_dirs):
        body["left_alone"] = held_dirs
        return
    left, eligible = _split_held(built)
    shown = left + held_dirs
    if shown:
        body["left_alone"] = shown
    if len(eligible) > sample_run.SAMPLE_SIZE:
        body["sample_required"] = True
        body["eligible"] = len(eligible)


def _classify_file_gate(payload: Mapping[str, object], built: Plan) -> _FileGate:
    """Decide whether a confirmed file plan writes as-is, slices, or skips.

    Args:
        payload: Confirmed file body. Used for the sample request key.
        built: Checked plan.

    Returns:
        The plan to write. ``nowrite`` is set when every change is left
        alone. ``spec`` is set when a receipt must list left-alone items
        or lock the rest of the run.
    """
    import sample_run

    if built.action not in sample_run.FILE_TOOLS:
        return _FileGate(built)
    if not sample_run.has_rules() and len(built.changes) <= sample_run.SAMPLE_SIZE:
        return _FileGate(built)
    left, eligible = _split_held(built)
    held_dirs = _held_directories(built)
    if _source_folder_held(built, held_dirs):
        return _nowrite_file_gate(built, held_dirs)
    if not eligible:
        if built.action == "move_folder" and built.directories and not held_dirs:
            return _FileGate(built)
        return _nowrite_file_gate(built, left + held_dirs)
    remember = len(eligible) > sample_run.SAMPLE_SIZE
    if not remember and not left and not held_dirs:
        return _FileGate(built)
    chosen = eligible[: sample_run.SAMPLE_SIZE] if remember else list(eligible)
    rest = eligible[sample_run.SAMPLE_SIZE :] if remember else []
    per_file = built.action == "move_folder" and bool(left or held_dirs or remember)
    sliced = _slice_file_plan(built, chosen, per_file=per_file)
    spec: dict[str, object] = {
        "tool": built.action,
        "request_key": sample_run.file_request_key(payload),
        "changed": [_receipt_change(change) for change in chosen],
        "left_alone": left + held_dirs,
        "remaining": [_remaining_pair(change) for change in rest],
        "remember": remember,
    }
    return _FileGate(sliced, spec=spec)


def _nowrite_file_gate(built: Plan, left: list[dict[str, object]]) -> _FileGate:
    """Return a confirmed result that lists held items and writes nothing.

    Args:
        built: Checked plan. The action name is kept.
        left: Receipt rows. Each uses reason ``Left alone.``

    Returns:
        A gate whose ``nowrite`` body is the public skip.
    """
    import sample_run

    empty = Plan(action=built.action, ok=True, summary=sample_run.NOTHING)
    body = _public(empty)
    body["preview"] = False
    body["ok"] = True
    body["wrote"] = False
    body["left_alone"] = left
    body["sample"] = False
    body["full_locked"] = False
    body["unfinished"] = unfinished_writes.public_list()
    return _FileGate(built, nowrite=body)


def _held_directories(built: Plan) -> list[dict[str, object]]:
    """Return left-alone folder receipts for a folder move.

    A folder with no library tracks still counts. When the source folder
    itself is left alone, that folder is the only receipt. A saved folder
    under the source is listed even when it holds no tracks.

    Args:
        built: Checked plan.

    Returns:
        Receipts with from, to, assets, and reason. Empty when this plan
        is not a folder move, or no saved folder sits in that tree.
    """
    import sample_run

    if built.action != "move_folder" or not built.directories:
        return []
    src, dest = built.directories[0]
    try:
        src_resolved = src.resolve()
    except OSError:
        return []
    rules = sample_run.status().get("left_alone")
    saved: list[str] = []
    if isinstance(rules, dict):
        raw = rules.get("folders")
        if isinstance(raw, list):
            saved = [item for item in raw if isinstance(item, str)]
    if sample_run.path_left_alone(str(src_resolved), saved):
        return [
            {
                "from": str(src),
                "to": str(dest),
                "assets": [],
                "reason": sample_run.LEFT,
            }
        ]
    found: list[dict[str, object]] = []
    for folder in saved:
        root = Path(folder)
        if not root.is_absolute():
            continue
        try:
            resolved = root.resolve()
            relative = resolved.relative_to(src_resolved)
        except (OSError, ValueError):
            continue
        if relative == Path("."):
            continue
        found.append(
            {
                "from": str(resolved),
                "to": str(dest / relative),
                "assets": [],
                "reason": sample_run.LEFT,
            }
        )
    return found


def _source_folder_held(built: Plan, held_dirs: list[dict[str, object]]) -> bool:
    """Return whether the folder being moved is itself left alone.

    Args:
        built: Checked plan. Only a folder move has a source directory.
        held_dirs: Receipts from :func:`_held_directories`. The source
            receipt is first when the source folder is held.

    Returns:
        True when the first receipt is that source folder.
    """
    if not held_dirs or not built.directories:
        return False
    raw = held_dirs[0].get("from")
    if not isinstance(raw, str):
        return False
    try:
        return Path(raw).resolve() == built.directories[0][0].resolve()
    except OSError:
        return False


def _split_held(built: Plan) -> tuple[list[dict[str, object]], list[FileChange]]:
    """Split a plan into left-alone receipts and eligible changes.

    Args:
        built: Checked plan.

    Returns:
        Left-alone receipts, then the changes a write may touch.
    """
    import sample_run

    flags = sample_run.held_flags([(str(change.source), change.asset_ids) for change in built.changes])
    left: list[dict[str, object]] = []
    eligible: list[FileChange] = []
    for change, held in zip(built.changes, flags, strict=True):
        if held:
            left.append(
                {
                    "from": str(change.source),
                    "to": str(change.dest),
                    "assets": list(change.asset_ids),
                    "reason": sample_run.LEFT,
                }
            )
        else:
            eligible.append(change)
    return left, eligible


def _slice_file_plan(plan: Plan, chosen: list[FileChange], *, per_file: bool) -> Plan:
    """Copy a plan down to the changes this write will perform.

    A folder move that must leave a file behind, or that is only a sample,
    becomes one rename per file. The directory rename is dropped so a
    left-alone file inside the folder stays put.

    Args:
        plan: Full checked plan.
        chosen: Changes to keep, in plan order.
        per_file: True when a folder move must not rename the directory.

    Returns:
        A new plan. Stems are rebuilt for the kept changes.

    Raises:
        _Refuse: If a stems file's new name is already taken. The caller
            is inside execute, which turns that into a library error only
            when ``_build`` raised it. A slice that cannot place stems
            raises ``_Refuse`` here; execute does not catch it, so wrap it.
    """
    action = "move" if per_file and plan.action == "move_folder" else plan.action
    sliced = Plan(
        action=action,
        ok=True,
        changes=list(chosen),
        moves=[{"src": str(change.source), "dst": str(change.dest), "kind": "rename"} for change in chosen],
        warnings=list(plan.warnings),
        browse=plan.browse,
        skipped=list(plan.skipped),
    )
    sliced.summary = _summary(action, sliced.changes, sliced.warnings)
    try:
        _add_stems(sliced)
    except _Refuse as exc:
        raise library.LibraryError(exc.message) from exc
    return sliced


def _receipt_change(change: FileChange) -> dict[str, object]:
    """Return the public receipt row for one written change.

    Args:
        change: File that this sample moved.

    Returns:
        From, to, and asset ids.
    """
    return {"from": str(change.source), "to": str(change.dest), "assets": list(change.asset_ids)}


def _remaining_pair(change: FileChange) -> dict[str, object]:
    """Return the stored pair a later accept replays.

    Args:
        change: File the sample did not write.

    Returns:
        From, to, and asset ids. Accept does not rebuild the original plan.
    """
    return {"from": str(change.source), "to": str(change.dest), "asset_ids": list(change.asset_ids)}


def _attach_file_sample(
    body: dict[str, object],
    snapshot_id: str | None,
    spec: dict[str, object] | None,
) -> dict[str, object]:
    """Store a sample receipt after the five-item write commits.

    Args:
        body: Public result of the write that just committed.
        snapshot_id: Pre-write snapshot of that write.
        spec: Gate spec. None when the plan was not gated.

    Returns:
        ``body``, with the receipt fields when a sample was stored.
    """
    if not spec:
        return body
    import sample_run

    tool = str(spec["tool"])
    body["action"] = tool
    left = spec["left_alone"]
    if isinstance(left, list) and left:
        body["left_alone"] = left
    request_key = spec.get("request_key")
    remaining = spec["remaining"] if isinstance(spec.get("remaining"), list) else []
    changed = spec["changed"] if isinstance(spec.get("changed"), list) else []
    if spec.get("remember") is True and isinstance(snapshot_id, str) and isinstance(request_key, str) and request_key:
        sample_id = sample_run.remember(
            tool=tool,
            request_key=request_key,
            snapshot_id=snapshot_id,
            finger=sample_run.fingerprint(),
            changed=changed,
            left_alone=list(left) if isinstance(left, list) else [],
            remaining=remaining,
        )
        body["sample"] = True
        body["full_locked"] = True
        body["sample_id"] = sample_id
        body["remaining_count"] = len(remaining)
    return body


def _accept_file_sample(payload: Mapping[str, object]) -> dict[str, object]:
    """Write the rest of a sample from the stored pairs.

    Args:
        payload: Confirmed body with ``sample_id`` and ``accept`` true.
            The original path list is not rebuilt.

    Returns:
        The full-run result. ``full_locked`` is false.

    Raises:
        LibraryError: If the receipt is missing, the library changed, or a
            stored path is no longer the file the sample left behind.
    """
    import sample_run

    sample_id = str(payload.get("sample_id") or "")
    if not sample_id:
        raise library.LibraryError(sample_run.NEEDS_ACCEPT, 409)
    row = sample_run.get(sample_id)
    tool = str(row.get("tool") or "") if row is not None else ""
    if row is None or tool not in sample_run.FILE_TOOLS or row.get("status") != "sample":
        raise library.LibraryError(sample_run.MISSING, 404)
    if not sample_run.same_fingerprint(sample_run.fingerprint(), row.get("fingerprint")):
        raise library.LibraryError(sample_run.STALE, 409)
    remaining = row.get("remaining") if isinstance(row.get("remaining"), list) else []
    if not remaining:
        sample_run.complete(sample_id, None, row.get("fingerprint"))
        fresh = sample_run.get(sample_id) or row
        body = sample_run.held_files(fresh)
        body["unfinished"] = unfinished_writes.public_list()
        return body
    plan = _plan_from_pairs(tool, remaining)
    body, snapshot_id = _commit_file_plan(plan)
    sample_run.complete(
        sample_id,
        snapshot_id if isinstance(snapshot_id, str) else None,
        sample_run.fingerprint(),
    )
    body["action"] = tool
    body["sample"] = False
    body["full_locked"] = False
    body["sample_id"] = sample_id
    left = row.get("left_alone")
    body["left_alone"] = list(left) if isinstance(left, list) else []
    body["remaining_count"] = 0
    return body


def _plan_from_pairs(tool: str, pairs: list[object]) -> Plan:
    """Build a per-file plan from the pairs a sample stored.

    Args:
        tool: ``rename_from_tags``, ``move``, or ``move_folder``.
        pairs: Stored ``from``, ``to``, and ``asset_ids`` dicts.

    Returns:
        A plan whose moves match those pairs. A folder tool is written as
        one rename per file.

    Raises:
        LibraryError: If a source is gone or a destination is taken.
    """
    import sample_run

    action = "move" if tool == "move_folder" else tool
    changes: list[FileChange] = []
    moves: list[dict[str, str]] = []
    try:
        for pair in pairs:
            if not isinstance(pair, dict):
                raise library.LibraryError(sample_run.STALE, 409)
            src = _real_file(Path(str(pair.get("from") or "")))
            dest = Path(str(pair.get("to") or ""))
            _guard_target(dest)
            if dest.exists() and not _same_file(src, dest):
                raise library.LibraryError(sample_run.STALE, 409)
            raw_ids = pair.get("asset_ids")
            if not isinstance(raw_ids, list):
                raw_ids = pair.get("assets") if isinstance(pair.get("assets"), list) else []
            asset_ids = tuple(
                int(item) for item in raw_ids if isinstance(item, int) and not isinstance(item, bool)
            )
            changes.append(FileChange(source=src, dest=dest, asset_ids=asset_ids))
            moves.append({"src": str(src), "dst": str(dest), "kind": "rename"})
    except library.LibraryError:
        raise
    except _Refuse as exc:
        raise library.LibraryError(sample_run.STALE, 409) from exc
    plan = Plan(action=action, ok=True, changes=changes, moves=moves)
    plan.summary = _summary(action, changes, [])
    try:
        _add_stems(plan)
    except _Refuse as exc:
        raise library.LibraryError(sample_run.STALE, 409) from exc
    return plan


def list_unfinished() -> list[dict[str, object]]:
    """Return unfinished file writes for this library.

    Returns:
        Rows the page can show. The store sits beside settings, not in
        the Serato folder.
    """
    return unfinished_writes.public_list()


def retry_unfinished(payload: Mapping[str, object]) -> dict[str, object]:
    """Run one listed file through the same save path.

    Args:
        payload: ``id`` of the unfinished write and ``confirm`` true.

    Returns:
        The execute result, with the unfinished list after the retry.

    Raises:
        LibraryError: If confirm is missing, the id is gone, or the save refuses.
    """
    if payload.get("confirm") is not True:
        raise library.LibraryError("Confirm the change before it is saved.")
    item_id = str(payload.get("id") or "")
    item = unfinished_writes.get(item_id)
    if item is None:
        raise library.LibraryError(unfinished_writes.MISSING, 404)
    retry = dict(item["retry"]) if isinstance(item.get("retry"), dict) else {}
    retry["confirm"] = True
    result = execute(retry)
    unfinished_writes.drop(item_id)
    result["unfinished"] = unfinished_writes.public_list()
    return result


def restore_unfinished(payload: Mapping[str, object]) -> dict[str, object]:
    """Put the pre-batch snapshot back for one unfinished write.

    Sibling files from that same save go back too. A library change after
    the save is refused until ``overwrite`` is true.

    Args:
        payload: ``id``, ``confirm`` true, and ``overwrite`` true when the
            library changed after that save.

    Returns:
        ``ok``, ``restored``, and the unfinished list. Rows that share the
        snapshot are removed.

    Raises:
        LibraryError: If confirm is missing, the id is gone, or a later
            change would be overwritten without ``overwrite``.
    """
    if payload.get("confirm") is not True:
        raise library.LibraryError("Confirm the change before it is saved.")
    item_id = str(payload.get("id") or "")
    item = unfinished_writes.get(item_id)
    if item is None:
        raise library.LibraryError(unfinished_writes.MISSING, 404)
    if (
        not unfinished_writes.same_fingerprint(unfinished_writes.fingerprint(), item.get("fingerprint"))
        and payload.get("overwrite") is not True
    ):
        raise library.LibraryError(unfinished_writes.LATER, 409)
    import safe_write

    name = Path(str(item.get("file") or "")).name or "file"
    safe_write.undo_preimage(
        str(item.get("snapshot_id") or ""),
        operation="unfinished-restore",
        target=name,
    )
    unfinished_writes.drop_snapshot(str(item.get("snapshot_id") or ""))
    return {"ok": True, "restored": True, "unfinished": unfinished_writes.public_list()}


def recover_interrupted() -> str:
    """Finish or undo a file change that stopped between the disk and the database.

    Returns:
        ``clear`` when there is no journal or it was resolved.
        ``blocked`` when the database and the journal disagree; the files
        are left as they are.

    Serato being open leaves the journal untouched.
    """
    path = _journal_path()
    if not path.is_file():
        return "clear"
    try:
        info = library.status()
    except (library.LibraryError, sqlite3.Error):
        return "blocked"
    if info.get("open"):
        return "clear"
    try:
        journal = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        logger.exception("File journal could not be read")
        return "blocked"
    if not isinstance(journal, dict):
        return "blocked"
    state = _expect_state(journal.get("expect"))
    try:
        if state == "mixed":
            logger.error(
                "An interrupted file change does not match the library. Restore the copy in Library/Backups."
            )
            return "blocked"
        if state == "new" or (state == "empty" and journal.get("done") is True):
            _finish_journal(journal)
            logger.info("Finished an interrupted file change")
        else:
            _undo_journal(journal)
            logger.info("Put an interrupted file change back")
        _delete_journal()
    except (OSError, library.LibraryError, sqlite3.Error):
        logger.exception("Could not repair an interrupted file change")
        return "blocked"
    return "clear"


def _list_root(path: str | None) -> Path:
    """Resolve a folder the setup wizard is allowed to open.

    The wizard looks through the computer for the library folder. The
    Files page uses :func:`_resolve_directory`, which stays inside the
    music roots unless the request asks to browse elsewhere.

    Args:
        path: Requested folder, or empty for the home directory.

    Returns:
        A real directory.

    Raises:
        LibraryError: If the path is missing, not a directory, or a shortcut.
    """
    if path is None or path == "":
        return Path.home().resolve()
    if not isinstance(path, str) or "\x00" in path or len(path) > 4096:
        raise library.LibraryError("That request is not valid.")
    normalized = os.path.normpath(os.path.abspath(path))
    drive, _rest = os.path.splitdrive(normalized)
    root = drive + os.sep if drive else os.path.abspath(os.sep)
    if not normalized.startswith(root):
        raise library.LibraryError("That folder could not be read.", 404)
    directory = Path(normalized)
    if directory.is_symlink():
        raise library.LibraryError("Shortcuts are left alone.")
    try:
        resolved = directory.resolve(strict=False)
    except OSError as exc:
        raise library.LibraryError("That folder could not be read.", 404) from exc
    if not resolved.is_dir():
        raise library.LibraryError("That folder could not be read.", 404)
    return resolved


def _browser_status() -> dict[str, object]:
    """Return the library lock status, or a closed status when it is missing.

    Returns:
        The status dict. A missing library is not open and is not writable.
    """
    try:
        return library.status()
    except library.LibraryError:
        return {
            "open": False,
            "writable": False,
            "message": "No Serato library was found on this computer.",
        }


def _roots_payload(roots: list[dict[str, str]], info: dict[str, object]) -> dict[str, object]:
    """Return the top-level music-folder list.

    Args:
        roots: Named folders and drives.
        info: Lock status included for the page.

    Returns:
        A listing with no folder entries and no parent.
    """
    return {
        "roots": roots,
        "root": None,
        "path": "",
        "parent": None,
        "breadcrumb": [],
        "entries": [],
        "truncated": False,
        "elsewhere": False,
        "writable": bool(info.get("writable")),
        "serato": info,
    }


def _bare_root(path: str) -> bool:
    """Return whether ``path`` is a root the browse must not open.

    Args:
        path: Requested or normalized path.

    Returns:
        True for ``/``, ``/Volumes``, a drive root such as ``C:\\``, and
        the root of a UNC share such as ``\\\\server\\share``.
    """
    text = _without_extended_prefix(path)
    if text.startswith("\\\\") or text.startswith("//"):
        parts = [part for part in text.replace("/", "\\").split("\\") if part]
        return len(parts) <= 2
    folded = os.path.normpath(text).replace("\\", "/").rstrip("/").casefold()
    if folded in {"", "/"} or folded == "/volumes":
        return True
    if len(text) >= 2 and text[1] == ":":
        rest = os.path.normpath(text)[2:].replace("/", "\\").strip("\\")
        return rest == ""
    return False


def _without_extended_prefix(path: str) -> str:
    """Drop a Windows ``\\\\?\\`` prefix so the root check sees the real path.

    Args:
        path: Requested path, possibly in extended form.

    Returns:
        ``\\\\server\\share`` for ``\\\\?\\UNC\\server\\share``, the path
        after ``\\\\?\\`` for a drive, or ``path`` when it has no prefix.
    """
    if path.startswith("\\\\?\\"):
        rest = path[4:]
        if rest[:4].upper() == "UNC\\":
            return "\\\\" + rest[4:]
        return rest
    if path.startswith("//?/"):
        rest = path[4:]
        if rest[:4].upper() == "UNC/":
            return "//" + rest[4:]
        return rest
    return path


def _is_missing_root(path: str, roots: list[dict[str, str]]) -> bool:
    """Return whether ``path`` is a root whose drive is not connected.

    Args:
        path: Requested folder.
        roots: Named roots. A root with ``missing`` true cannot be opened.

    Returns:
        True when the normalized path matches a missing root.
    """
    folded = os.path.normcase(os.path.normpath(path))
    for root in roots:
        if not root.get("missing"):
            continue
        if os.path.normcase(os.path.normpath(str(root.get("path") or ""))) == folded:
            return True
    return False


def _resolve_directory(path: str, *, elsewhere: bool, roots: list[dict[str, str]]) -> Path:
    """Normalize a browse path and keep it inside a music root.

    ``..`` is collapsed before the folder is opened. A shortcut below the
    top of the disk is refused. When ``elsewhere`` is false, the resolved
    path must sit inside one of ``roots``.

    Args:
        path: Requested folder.
        elsewhere: When true, a path outside the music roots is allowed.
        roots: Named roots from :func:`music_roots.music_roots`.

    Returns:
        The real directory.

    Raises:
        LibraryError: If the path is not a folder, leaves a root, or is a shortcut.
    """
    if not isinstance(path, str) or "\x00" in path or len(path) > 4096 or not path.strip():
        raise library.LibraryError("That request is not valid.")
    if _bare_root(path) or _is_missing_root(path, roots):
        raise library.LibraryError(
            "That folder could not be read." if _is_missing_root(path, roots) else "That folder is outside the music folders.",
            404 if _is_missing_root(path, roots) else 403,
        )
    normalized = os.path.normpath(os.path.abspath(path))
    if _bare_root(normalized):
        raise library.LibraryError("That folder is outside the music folders.", 403)
    drive, _rest = os.path.splitdrive(normalized)
    anchor = drive + os.sep if drive else os.path.abspath(os.sep)
    probe = os.path.normcase(normalized)
    if not probe.endswith(os.sep):
        probe = probe + os.sep
    prefix = os.path.normcase(anchor)
    if not prefix.endswith(os.sep):
        prefix = prefix + os.sep
    if probe.startswith(prefix):
        requested = Path(probe)
        _refuse_deep_symlink(requested)
        try:
            resolved = requested.resolve(strict=True)
        except OSError as exc:
            raise library.LibraryError("That folder could not be read.", 404) from exc
        if not resolved.is_dir():
            raise library.LibraryError("That folder could not be read.", 404)
        if _bare_root(str(resolved)):
            raise library.LibraryError("That folder is outside the music folders.", 403)
        if elsewhere:
            return resolved
        match = _matching_root(resolved, roots)
        if match is None:
            raise library.LibraryError("That folder is outside the music folders.", 403)
        _refuse_symlink_under_root(Path(match["path"]), requested)
        return resolved
    raise library.LibraryError("That folder could not be read.", 404)


def _refuse_deep_symlink(path: Path) -> None:
    """Refuse a shortcut that is not an alias at the top of the disk.

    macOS uses shortcuts for ``/tmp`` and ``/var``. Those sit one level
    below the anchor. A shortcut in a music folder is deeper, and opening
    it would leave the folder the path names.

    Args:
        path: Normalized request path.

    Raises:
        LibraryError: If a shortcut below the top of the disk is in the path.
    """
    current = path
    while True:
        try:
            linked = current.is_symlink()
        except OSError as exc:
            raise library.LibraryError("That folder could not be read.", 404) from exc
        # Depth 1 is /tmp or /var. Depth 2 is the next system alias, such as
        # /var/folders. A shortcut deeper than that is inside a folder the
        # user named, so following it would leave the path on screen.
        if linked and _path_depth(current) > 2:
            raise library.LibraryError("Shortcuts are left alone.")
        if current.parent == current:
            break
        current = current.parent


def _path_depth(path: Path) -> int:
    """Count the components below the drive anchor.

    Args:
        path: Absolute path.

    Returns:
        The number of parts below the anchor.
    """
    anchor = Path(path.anchor) if path.anchor else Path(os.sep)
    try:
        return len(path.relative_to(anchor).parts)
    except ValueError:
        return 99


def _refuse_symlink_under_root(root: Path, requested: Path) -> None:
    """Refuse a shortcut on the path from a music root down to the folder.

    Args:
        root: Music root the browse is allowed to use.
        requested: Normalized request path, before shortcuts are followed.

    Raises:
        LibraryError: If a component inside the root is a shortcut.
    """
    try:
        root_resolved = root.resolve()
    except OSError as exc:
        raise library.LibraryError("That folder could not be read.", 404) from exc
    matched: Path | None = None
    probe = requested
    while True:
        try:
            if probe.exists() and probe.resolve() == root_resolved:
                matched = probe
                break
        except OSError as exc:
            raise library.LibraryError("That folder could not be read.", 404) from exc
        if probe.parent == probe:
            break
        probe = probe.parent
    if matched is None:
        return
    try:
        relative = requested.relative_to(matched)
    except ValueError:
        return
    current = matched
    for part in relative.parts:
        current = current / part
        try:
            if current.is_symlink():
                raise library.LibraryError("Shortcuts are left alone.")
        except OSError as exc:
            raise library.LibraryError("That folder could not be read.", 404) from exc


def _matching_root(directory: Path, roots: list[dict[str, str]]) -> dict[str, str] | None:
    """Return the longest music root that contains ``directory``.

    Args:
        directory: Real folder.
        roots: Named roots.

    Returns:
        The matching root, or None when the folder is outside all of them.
    """
    best: dict[str, str] | None = None
    best_len = -1
    for root in roots:
        root_path = Path(root["path"])
        if not _within(directory, root_path):
            continue
        length = len(os.path.normcase(os.path.normpath(root["path"])))
        if length > best_len:
            best = root
            best_len = length
    return best


def _within(child: Path, parent: Path) -> bool:
    """Return whether ``child`` is ``parent`` or a folder inside it.

    The check uses the resolved paths, so a shortcut that lands outside
    ``parent`` does not count as inside. A sibling whose name starts with
    the parent name does not count either.

    Args:
        child: Folder that was opened.
        parent: Allowed root.

    Returns:
        True when the resolved child stays inside the resolved parent.
    """
    try:
        child_text = os.path.normcase(os.path.normpath(str(child.resolve())))
        parent_text = os.path.normcase(os.path.normpath(str(parent.resolve())))
    except OSError:
        return False
    if child_text == parent_text:
        return True
    try:
        return os.path.commonpath([child_text, parent_text]) == parent_text
    except ValueError:
        return False


def _parent_path(directory: Path, root: dict[str, str] | None, *, elsewhere: bool) -> str | None:
    """Return the parent a browse is allowed to open, or None at a root.

    Args:
        directory: Folder that was listed.
        root: Music root that contains it, when the browse is rooted.
        elsewhere: When true, the parent may sit above a music root.

    Returns:
        The parent path, or None when Up must stay put.
    """
    if directory.parent == directory:
        return None
    if elsewhere:
        return str(directory.parent)
    if root is None:
        return None
    try:
        if directory.resolve() == Path(root["path"]).resolve():
            return None
    except OSError:
        return None
    return str(directory.parent)


def _breadcrumb(directory: Path, root: dict[str, str] | None, *, elsewhere: bool) -> list[dict[str, str]]:
    """Return the path crumbs, starting at the music-root name.

    Args:
        directory: Folder that was listed.
        root: Music root that contains it.
        elsewhere: When true, the first crumb is Home or the drive.

    Returns:
        ``name`` and ``path`` for each crumb. The last crumb is the open folder.
    """
    if root is not None:
        root_path = Path(root["path"])
        crumbs = [{"name": root["name"], "path": str(root_path)}]
        try:
            relative = directory.resolve().relative_to(root_path.resolve())
        except (OSError, ValueError):
            return crumbs
        current = root_path
        for part in relative.parts:
            current = current / part
            crumbs.append({"name": part, "path": str(current)})
        return crumbs
    if elsewhere:
        return _elsewhere_breadcrumb(directory)
    return [{"name": directory.name or "Folder", "path": str(directory)}]


def _elsewhere_breadcrumb(directory: Path) -> list[dict[str, str]]:
    """Return crumbs for a browse that started outside the music roots.

    Args:
        directory: Folder that was listed.

    Returns:
        Crumbs from Home when the folder is under the home directory,
        otherwise from the drive.
    """
    try:
        home = Path.home().resolve()
        resolved = directory.resolve()
    except OSError:
        home = Path.home()
        resolved = directory
    if resolved == home or _within(resolved, home):
        start = home
        label = "Home"
    else:
        start = Path(directory.anchor) if directory.anchor else Path(os.sep)
        label = directory.drive.rstrip("\\") or "Computer"
    crumbs = [{"name": label, "path": str(start)}]
    try:
        relative = resolved.relative_to(start)
    except ValueError:
        return crumbs
    current = start
    for part in relative.parts:
        current = current / part
        crumbs.append({"name": part, "path": str(current)})
    return crumbs


def _is_backup_root(directory: Path) -> bool:
    """Return whether a listing is the library backup folder.

    Args:
        directory: Folder being scanned.

    Returns:
        True when ``directory`` is ``Library/Backups`` beside the master
        database. An unreadable path is not that folder.
    """
    try:
        return directory.resolve() == _backups().resolve()
    except OSError:
        return False


def _hide_incomplete_backup(name: str, path: Path, kind: str) -> bool:
    """Return whether a backup listing must omit this entry.

    Args:
        name: Directory entry name.
        path: Path of that entry.
        kind: ``dir``, ``file``, or ``link`` from the scan.

    Returns:
        True for a directory under ``Library/Backups`` that
        :func:`library.is_complete` rejects, when the name is a backup
        folder or the entry contains the incomplete marker. Other files,
        including the file-ops journal, stay visible.
    """
    if kind != "dir":
        return False
    if library._is_staging_name(name) or library._is_failed_name(name):
        return True
    if (path / library.BACKUP_INCOMPLETE_NAME).exists():
        return True
    if (path / library.BACKUP_COMPLETE_NAME).exists() and not library.is_complete(path):
        return True
    return False


def _scan(directory: Path) -> list[dict[str, object]]:
    """Read one folder without following shortcuts.

    Every entry is returned. Folders are ordered before files, and files
    before shortcuts.

    Args:
        directory: Real directory to scan.

    Returns:
        Entry dicts for the whole folder.

    Raises:
        LibraryError: If the folder cannot be read.
    """
    found: list[dict[str, object]] = []
    backup_root = _is_backup_root(directory)
    try:
        with os.scandir(directory) as scanner:
            for entry in scanner:
                kind = "link" if entry.is_symlink() else "dir" if entry.is_dir(follow_symlinks=False) else "file"
                path = Path(entry.path)
                if backup_root and _hide_incomplete_backup(entry.name, path, kind):
                    continue
                audio = kind == "file" and Path(entry.name).suffix.lower() in _AUDIO
                found.append(
                    {
                        "name": entry.name,
                        "kind": kind,
                        "path": Path(entry.path),
                        "audio": audio,
                    }
                )
    except OSError as exc:
        raise library.LibraryError("That folder could not be read.", 404) from exc
    rank = {"dir": 0, "file": 1, "link": 2}
    found.sort(key=lambda item: (rank.get(str(item["kind"]), 3), str(item["name"]).casefold()))
    return found


_asset_cache: tuple[tuple[object, ...], dict[Path, list[int]]] | None = None


def invalidate_browse_cache() -> None:
    """Drop the cached music roots and the cached library path index.

    A library write, a settings save, and an explicit refresh call this
    so the next folder open reads the database again.
    """
    global _asset_cache
    _asset_cache = None
    music_roots.invalidate()


def _index_assets() -> dict[Path, list[int]]:
    """Map resolved audio paths to asset ids.

    The map is cached with the music roots. A folder click does not read
    every track again until the library, the settings, or a refresh
    changes that cache.

    Returns:
        Paths that are on the asset table. A missing database yields an
        empty map so the folder can still be listed.
    """
    global _asset_cache
    stamp = music_roots.cache_stamp()
    if _asset_cache is not None and _asset_cache[0] == stamp:
        return _asset_cache[1]
    indexed: dict[Path, list[int]] = {}
    try:
        conn_cm = closing(library.read_conn())
    except (library.LibraryError, sqlite3.Error, OSError):
        return indexed
    with conn_cm as conn:
        if not _has(conn, "main", "asset"):
            return indexed
        for row in _asset_rows(conn, "main"):
            resolved = resolve_stored(str(row.get("portable_id") or ""))
            if resolved is None:
                continue
            indexed.setdefault(resolved, []).append(int(row["id"]))
    _asset_cache = (stamp, indexed)
    return indexed


def _build(payload: Mapping[str, object]) -> Plan:
    """Check one request and return the plan with its stems, or a refusal.

    Args:
        payload: JSON body.

    Returns:
        :func:`_build_plan`'s plan. A plan that can be saved also carries
        each track's stems files and the Stems crate edits (#528).

    Raises:
        LibraryError: If the action or the types are not valid.
    """
    built = _build_plan(payload)
    if not built.ok:
        return built
    try:
        _add_stems(built)
    except _Refuse as exc:
        return _failed(built.action, exc.message)
    return built


def _add_stems(plan: Plan) -> None:
    """Carry each track's stems files and Stems crate entry with the change.

    A rename or move moves ``<track>.<version>.serato-stems`` beside the
    new name, keeping the version. A folder move already carries them. A
    delete sends them to the Trash with the track, after the same confirm.
    The Stems crate's entry follows a rename or move and is dropped for a
    delete. Relink and replace leave stems alone: relink does not move a
    file, and replace swaps the audio the stems were cut from.

    Args:
        plan: A plan that can be saved. Changed in place.

    Raises:
        _Refuse: If a stems file's new name is already taken.
    """
    if plan.action in {"relink", "replace"}:
        return
    if plan.action == "delete":
        extra: list[str] = []
        for raw in list(plan.trash):
            for sidecar in stems.sidecars(Path(raw)):
                extra.append(str(sidecar))
        plan.trash.extend(extra)
        plan.stems_files = extra
        plan.stems_crates = stems.plan_crate_edits(
            (), [str(item.path) for item in plan.removals if item.path is not None]
        )
        return
    moved: list[dict[str, str]] = []
    taken = {str(Path(move["dst"])) for move in plan.moves}
    if plan.action != "move_folder":
        for move in plan.moves:
            src, dst = Path(move["src"]), Path(move["dst"])
            if move.get("kind") != "rename" or not src.is_file():
                continue
            for sidecar in stems.sidecars(src):
                target = stems.renamed(sidecar, src, dst)
                if str(target) in taken or (target.exists() and not _same_file(sidecar, target)):
                    raise _Refuse("A stems file already has that name.")
                taken.add(str(target))
                moved.append({"src": str(sidecar), "dst": str(target), "kind": "rename"})
    plan.moves.extend(moved)
    plan.stems_files = [item["src"] for item in moved]
    plan.stems_crates = stems.plan_crate_edits(
        [(str(change.source), str(change.dest)) for change in plan.changes], ()
    )


def _build_plan(payload: Mapping[str, object]) -> Plan:
    """Check one request and return the plan, or a refusal.

    Args:
        payload: JSON body.

    Returns:
        A plan. ``ok`` is false when the files would not change.

    Raises:
        LibraryError: If the action or the types are not valid.
    """
    action = payload.get("action")
    if not isinstance(action, str) or action not in _ACTIONS:
        raise library.LibraryError("That file action is not available.")
    try:
        with closing(library.read_conn()) as conn:
            rows = _asset_rows(conn, "main") if _has(conn, "main", "asset") else []
            if action == "rename":
                return _plan_rename(payload, rows, conn)
            if action == "rename_from_tags":
                return _plan_rename_from_tags(payload, rows, conn)
            if action == "move":
                return _plan_move(payload, rows, conn)
            if action == "move_folder":
                return _plan_folder(payload, rows, conn)
            if action == "replace":
                return _plan_replace(payload, rows, conn)
            if action == "relink":
                return _plan_relink(payload, rows, conn)
            return _plan_delete(payload, rows, conn)
    except _Refuse as exc:
        return _failed(action, exc.message)


def _plan_rename(
    payload: Mapping[str, object],
    rows: list[dict[str, object]],
    conn: sqlite3.Connection,
) -> Plan:
    """Plan a new name in the same folder.

    Args:
        payload: Request with ``path`` and ``name``.
        rows: Asset rows.
        conn: Read connection, used to name crates.

    Returns:
        The rename plan.
    """
    src = _real_file(_as_path(payload.get("path")))
    name = _validate_filename(payload.get("name"))
    dest = _contained(src.parent, name)
    if name == src.name:
        raise _Refuse("That file already has this name.")
    if dest.exists() and not _same_file(src, dest):
        raise _Refuse("A file already has that name.")
    _guard_target(dest)
    change = _change_for(src, dest, rows, missing=False, conn=conn)
    summary = _summary("rename", [change], [])
    return Plan(
        action="rename",
        ok=True,
        changes=[change],
        moves=[{"src": str(src), "dst": str(dest), "kind": "rename"}],
        summary=summary,
        browse=str(src.parent),
    )


def _plan_rename_from_tags(
    payload: Mapping[str, object],
    rows: list[dict[str, object]],
    conn: sqlite3.Connection,
) -> Plan:
    """Plan renaming library files to ``Artist - Title`` plus the extension.

    Each selected file, or each member of a crate, keeps its folder.
    A file already named that way, a missing artist or title, a name
    collision, and a file that is not in the library are skipped. The
    rest go through the same path rewrite as a single rename.

    Args:
        payload: Request with ``paths``, or ``crate`` and ``space``.
        rows: Asset rows.
        conn: Read connection, used to name crates and read crate members.

    Returns:
        The plan. ``ok`` is false when nothing would be renamed.
    """
    sources, skips = _tag_sources(payload, rows, conn)
    if not sources and not skips:
        raise _Refuse("Choose files to rename.")
    if len(sources) > _FILE_CAP:
        raise _Refuse("Choose fewer files at once.")
    proposed: list[tuple[Path, Path, list[dict[str, object]]]] = []
    dest_owners: dict[str, list[Path]] = {}
    for src, matched in sources:
        dest_name, skip = _name_from_tags(src, matched)
        if skip is not None:
            skips.append(skip)
            continue
        assert dest_name is not None
        try:
            dest = _contained(src.parent, dest_name)
        except _Refuse as exc:
            skips.append(f"Skip {src.name}: {exc.message}")
            continue
        if dest == src or dest.name == src.name:
            skips.append(f"Skip {src.name}: already named {dest.name}.")
            continue
        if dest.exists() and not _same_file(src, dest):
            skips.append(f"Skip {src.name}: {dest.name} is already taken.")
            continue
        proposed.append((src, dest, matched))
        dest_owners.setdefault(str(dest).casefold(), []).append(src)
    collided: set[str] = set()
    for key, owners in dest_owners.items():
        if len(owners) > 1:
            collided.add(key)
            for src in owners:
                skips.append(
                    f"Skip {src.name}: another selected file would use that name."
                )
    changes: list[FileChange] = []
    moves: list[dict[str, str]] = []
    for src, dest, matched in proposed:
        if str(dest).casefold() in collided:
            continue
        try:
            _guard_target(dest)
        except _Refuse as exc:
            skips.append(f"Skip {src.name}: {exc.message}")
            continue
        changes.append(
            _change_for(src, dest, rows, missing=False, conn=conn, matched=matched)
        )
        moves.append({"src": str(src), "dst": str(dest), "kind": "rename"})
    if not changes:
        message = "Nothing to rename."
        if skips:
            message = f"{message} {skips[0]}"
        return Plan(
            action="rename_from_tags",
            ok=False,
            error=message,
            summary=message,
            warnings=skips,
            skipped=skips,
        )
    browse = str(changes[0].source.parent)
    summary = _summary("rename_from_tags", changes, skips)
    return Plan(
        action="rename_from_tags",
        ok=True,
        changes=changes,
        moves=moves,
        summary=summary,
        browse=browse,
        warnings=skips,
        skipped=skips,
    )


def _tag_sources(
    payload: Mapping[str, object],
    rows: list[dict[str, object]],
    conn: sqlite3.Connection,
) -> tuple[list[tuple[Path, list[dict[str, object]]]], list[str]]:
    """Resolve the files a tag rename should consider.

    Args:
        payload: Request with ``paths``, or ``crate`` and ``space``.
        rows: Asset rows.
        conn: Read connection.

    Returns:
        Source files with matching asset rows, and skip sentences.

    Raises:
        LibraryError: If a path list is the wrong type.
        _Refuse: If the crate is the space root or a Smart Crate.
    """
    if payload.get("crate") is not None:
        return _crate_tag_sources(payload, rows, conn)
    paths = _path_list(payload.get("paths"))
    skips: list[str] = []
    sources: list[tuple[Path, list[dict[str, object]]]] = []
    for raw in paths:
        path = _as_path(raw)
        if path.is_symlink():
            skips.append(f"Skip {path.name}: shortcuts are left alone.")
            continue
        resolved = path.resolve(strict=False)
        if resolved.is_symlink():
            skips.append(f"Skip {path.name}: shortcuts are left alone.")
            continue
        if not resolved.is_file():
            skips.append(f"Skip {path.name}: that file is not on disk.")
            continue
        matched = _assets_at(rows, resolved)
        if not matched:
            skips.append(f"Skip {resolved.name}: not in the library.")
            continue
        sources.append((resolved, matched))
    return sources, skips


def _crate_tag_sources(
    payload: Mapping[str, object],
    rows: list[dict[str, object]],
    conn: sqlite3.Connection,
) -> tuple[list[tuple[Path, list[dict[str, object]]]], list[str]]:
    """Resolve crate members for a tag rename.

    Args:
        payload: Request with ``crate`` and ``space``.
        rows: Asset rows.
        conn: Read connection.

    Returns:
        Source files with matching asset rows, and skip sentences.

    Raises:
        LibraryError: If the crate is missing from the space.
        _Refuse: If the crate is the space root or a Smart Crate.
    """
    space = payload.get("space")
    if not isinstance(space, str) or space not in library.ALLOWED_SPACES:
        raise library.LibraryError("That space is not available here.")
    crate_id = payload.get("crate")
    if isinstance(crate_id, bool) or not isinstance(crate_id, int):
        raise _Refuse("Choose a crate.")
    crate = library.container_in_space(conn, crate_id, space)
    if int(crate["type"]) == 0:
        raise _Refuse("Choose a crate.")
    if int(crate["type"]) == 2:
        raise _Refuse(_SMART_CRATE)
    member_ids = _crate_asset_ids(conn, [crate_id])
    by_id: dict[int, list[dict[str, object]]] = {}
    for row in rows:
        by_id.setdefault(int(row["id"]), []).append(row)
    sources: list[tuple[Path, list[dict[str, object]]]] = []
    skips: list[str] = []
    for asset_id in sorted(member_ids):
        matched = by_id.get(asset_id, [])
        if not matched:
            continue
        stored = matched[0].get("portable_id")
        resolved = resolve_stored(stored if isinstance(stored, str) else "")
        name = str(matched[0].get("file_name") or asset_id)
        if resolved is None:
            skips.append(f"Skip {name}: that file is not on disk.")
            continue
        if resolved.is_symlink():
            skips.append(f"Skip {resolved.name}: shortcuts are left alone.")
            continue
        if not resolved.is_file():
            skips.append(f"Skip {resolved.name}: that file is not on disk.")
            continue
        sources.append((resolved, matched))
    return sources, skips


def _crate_asset_ids(conn: sqlite3.Connection, crate_ids: list[int]) -> set[int]:
    """Return asset ids stored in these crates.

    A live Serato library links ``container_asset`` through
    ``location_container``. The test schema also stores ``container_id``
    on the membership row. Both are read.

    Args:
        conn: Read connection.
        crate_ids: Container ids.

    Returns:
        Asset ids in those crates.
    """
    if not crate_ids:
        return set()
    marks = ",".join("?" for _ in crate_ids)
    found: set[int] = set()
    columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(container_asset)")}
    if "location_container_id" in columns:
        query = (
            "SELECT ca.asset_id FROM container_asset ca JOIN location_container lc "
            f"ON lc.id = ca.location_container_id WHERE lc.container_id IN ({marks})"
        )
        found.update(int(row[0]) for row in conn.execute(query, crate_ids) if row[0] is not None)
    if "container_id" in columns:
        query = f"SELECT asset_id FROM container_asset WHERE container_id IN ({marks})"
        found.update(int(row[0]) for row in conn.execute(query, crate_ids) if row[0] is not None)
    return found


def _name_from_tags(
    src: Path, matched: list[dict[str, object]]
) -> tuple[str | None, str | None]:
    """Build ``Artist - Title.ext`` from the library row, then the file tags.

    Args:
        src: Audio file.
        matched: Asset rows for that file.

    Returns:
        The new file name and no skip, or no name and a skip sentence.
    """
    title = ""
    artist = ""
    row = matched[0]
    stored_title = row.get("name")
    stored_artist = row.get("artist")
    if isinstance(stored_title, str):
        title = stored_title.strip()
    if isinstance(stored_artist, str):
        artist = stored_artist.strip()
    if not title or not artist:
        found = read_text_tags(src)
        if not title:
            title = found["title"]
        if not artist:
            artist = found["artist"]
    if not title or not artist:
        return None, f"Skip {src.name}: needs an artist and a title."
    built = _artist_title_name(artist, title, src.suffix)
    if built is None:
        return None, f"Skip {src.name}: that name is not a usable file name."
    return built, None


def _artist_title_name(artist: str, title: str, suffix: str) -> str | None:
    """Return a single-folder file name, or None when it cannot be used.

    Args:
        artist: Artist text.
        title: Title text.
        suffix: Current extension, including the dot.

    Returns:
        ``Artist - Title`` plus the extension, or None.
    """
    left = _safe_stem(artist)
    right = _safe_stem(title)
    if not left or not right:
        return None
    ext = suffix if suffix.startswith(".") or suffix == "" else f".{suffix}"
    max_stem = _NAME_RE_MAX - len(ext)
    if max_stem < 5:
        return None
    stem = f"{left} - {right}"
    if len(stem) > max_stem:
        keep_left = min(len(left), max(1, max_stem // 3))
        rest = max_stem - keep_left - 3
        if rest < 1:
            return None
        stem = f"{left[:keep_left].rstrip()} - {right[:rest].rstrip()}"
        stem = stem.strip(" .")
    if not stem or stem.casefold() in _RESERVED_STEMS:
        return None
    name = stem + ext
    try:
        return _validate_filename(name)
    except _Refuse:
        return None


def _safe_stem(text: str) -> str:
    """Strip characters a file name cannot use.

    Args:
        text: Artist or title.

    Returns:
        A stem with no path separators, no reserved punctuation, and no
        trailing dot or space.
    """
    chars: list[str] = []
    for char in text:
        code = ord(char)
        if code < 32 or code == 127 or char in _UNSAFE_CHARS:
            chars.append(" ")
        else:
            chars.append(char)
    collapsed = " ".join("".join(chars).split())
    return collapsed.strip(" .")


def _plan_move(
    payload: Mapping[str, object],
    rows: list[dict[str, object]],
    conn: sqlite3.Connection,
) -> Plan:
    """Plan moving files into an existing folder.

    Args:
        payload: Request with ``paths`` and ``destination``.
        rows: Asset rows.
        conn: Read connection, used to name crates.

    Returns:
        The move plan.
    """
    paths = _path_list(payload.get("paths"))
    if not paths:
        raise _Refuse("Choose files to move.")
    if len(paths) > _FILE_CAP:
        raise _Refuse("Choose fewer files at once.")
    destination = _real_dir(_as_path(payload.get("destination")))
    names: list[str] = []
    changes: list[FileChange] = []
    moves: list[dict[str, str]] = []
    for raw in paths:
        src = _real_file(_as_path(raw))
        if src.parent == destination:
            raise _Refuse("That file is already in this folder.")
        name = _validate_filename(src.name)
        names.append(name)
        dest = _contained(destination, name)
        if dest.exists() and not _same_file(src, dest):
            raise _Refuse("A file already has that name.")
        _guard_target(dest)
        changes.append(_change_for(src, dest, rows, missing=False, conn=conn))
        moves.append({"src": str(src), "dst": str(dest), "kind": "rename"})
    if len(names) != len(set(names)):
        raise _Refuse("Two of those files have the same name.")
    return Plan(
        action="move",
        ok=True,
        changes=changes,
        moves=moves,
        summary=_summary("move", changes, []),
        browse=str(destination),
    )


def _plan_folder(
    payload: Mapping[str, object],
    rows: list[dict[str, object]],
    conn: sqlite3.Connection,
) -> Plan:
    """Plan moving one folder and every library path inside it.

    Args:
        payload: Request with ``path`` and ``destination``.
        rows: Asset rows.
        conn: Read connection, used for crate names.

    Returns:
        The folder plan. A shortcut inside the folder refuses the move.
    """
    src = _real_dir(_as_path(payload.get("path")))
    _guard_tree(src)
    destination = _real_dir(_as_path(payload.get("destination")))
    _validate_filename(src.name)
    dest = _contained(destination, src.name)
    if dest == src:
        raise _Refuse("That folder is already there.")
    if src in dest.parents:
        raise _Refuse("A folder cannot be moved into itself.")
    if dest.exists():
        raise _Refuse("A file already has that name.")
    _guard_target(dest)
    _iter_files(src)
    changes: list[FileChange] = []
    for row, resolved in _assets_under(rows, src):
        relative = Path(".") if resolved == src else resolved.relative_to(src)
        new_path = dest if resolved == src else dest / relative
        missing = not resolved.exists() or resolved.is_dir()
        if resolved.is_file():
            missing = False
        changes.append(
            _change_for(resolved, new_path, [row], missing=missing, conn=conn, matched=[row])
        )
    return Plan(
        action="move_folder",
        ok=True,
        changes=changes,
        moves=[{"src": str(src), "dst": str(dest), "kind": "rename"}],
        directories=[(src, dest)],
        summary=_summary("move_folder", changes, []),
        browse=str(dest),
    )


def _plan_replace(
    payload: Mapping[str, object],
    rows: list[dict[str, object]],
    conn: sqlite3.Connection,
) -> Plan:
    """Plan pointing an existing track at another audio file.

    Args:
        payload: Request with ``replacement`` and either ``path`` or ``asset_id``.
        rows: Asset rows.
        conn: Read connection.

    Returns:
        The replace plan. The old file stays on disk.
    """
    replacement = _real_file(_as_path(payload.get("replacement")))
    _guard_target(replacement)
    selected = _replace_sources(payload, rows)
    if not selected:
        raise _Refuse("Choose a file that is in the library.")
    old_ids = {int(row["id"]) for row in selected}
    for other in _assets_at(rows, replacement):
        if int(other["id"]) not in old_ids:
            raise _Refuse("Another library track already uses that file.")
    source_path = resolve_stored(str(selected[0].get("portable_id") or ""))
    if source_path is not None and source_path == replacement:
        raise _Refuse("That file is already this track.")
    warnings: list[str] = []
    cues: str | None = "skipped"
    cue_source: Path | None = None
    if source_path is not None and source_path.is_file() and not source_path.is_symlink():
        cue_source = source_path
        decision = plan_serato_geob(source_path, replacement)
        cues = str(decision["status"])
        if cues == "copied":
            warnings.append("Cue points will be copied onto the new file.")
        else:
            warnings.append(str(decision["detail"]))
    else:
        warnings.append("The old file is not on disk, so its cue points were not copied.")
        cues = "skipped"
    changes = [
        _change_for(
            source_path or replacement,
            replacement,
            selected,
            missing=cue_source is None,
            conn=conn,
            matched=selected,
        )
    ]
    return Plan(
        action="replace",
        ok=True,
        changes=changes,
        warnings=warnings,
        cues=cues,
        cue_source=cue_source,
        cue_dest=replacement,
        summary=_summary("replace", changes, warnings),
        browse=str(replacement.parent),
    )


def _plan_relink(
    payload: Mapping[str, object],
    rows: list[dict[str, object]],
    conn: sqlite3.Connection,
) -> Plan:
    """Plan pointing missing library tracks at files that are on disk.

    Audio is not moved. Each match is one asset id and one dest path.
    Cue tags on the dest are checked and warned about, not copied.

    Args:
        payload: Request with ``matches`` as ``[{id, path}, ...]``.
        rows: Asset rows.
        conn: Read connection, used to name crates.

    Returns:
        The relink plan.

    Raises:
        _Refuse: If a match is refused.
        LibraryError: If a match is not a usable object.
    """
    raw = payload.get("matches")
    if not isinstance(raw, list) or not raw:
        raise _Refuse("Choose tracks to relink.")
    if len(raw) > _FILE_CAP:
        raise _Refuse("Choose fewer files at once.")
    by_id = {int(row["id"]): row for row in rows}
    seen_ids: set[int] = set()
    seen_dests: set[Path] = set()
    changes: list[FileChange] = []
    dests: list[Path] = []
    for item in raw:
        if not isinstance(item, dict):
            raise library.LibraryError("That request is not valid.")
        try:
            asset_id = int(str(item.get("id")))
        except (TypeError, ValueError) as exc:
            raise library.LibraryError("That request is not valid.") from exc
        if asset_id in seen_ids:
            raise _Refuse("Two of those tracks are the same.")
        seen_ids.add(asset_id)
        dest = _real_file(_as_path(item.get("path")))
        if dest.suffix.lower() not in _AUDIO:
            raise _Refuse("That file is not an audio file.")
        if dest in seen_dests:
            raise _Refuse("Two of those files are the same.")
        seen_dests.add(dest)
        row = by_id.get(asset_id)
        if row is None:
            raise _Refuse("That track is not in the library.")
        stored = str(row.get("portable_id") or "")
        source = resolve_stored(stored)
        if source is not None and source.is_file() and not source.is_symlink():
            raise _Refuse("That track is still on disk.")
        if source is not None and source == dest:
            raise _Refuse("That file is already this track.")
        others = [other for other in _assets_at(rows, dest) if int(other["id"]) != asset_id]
        if others:
            raise _Refuse("Another library track already uses that file.")
        origin = Path(stored) if stored else dest
        changes.append(
            _change_for(origin, dest, [row], missing=True, conn=conn, matched=[row])
        )
        dests.append(dest)
    warnings: list[str] = []
    geob = _missing_geob_warning(dests)
    if geob is not None:
        warnings.append(geob)
    return Plan(
        action="relink",
        ok=True,
        changes=changes,
        moves=[],
        warnings=warnings,
        summary=_summary("relink", changes, warnings),
        browse=str(changes[0].dest.parent) if changes else None,
    )


def _missing_geob_warning(paths: list[Path]) -> str | None:
    """Warn when a dest file has no Serato cue tags.

    Args:
        paths: Destination audio files.

    Returns:
        A sentence, or None when every file has tags.
    """
    missing = 0
    for path in paths:
        try:
            found = bool(read_serato_tags(str(path)).get("found"))
        except (OSError, ValueError, TypeError, KeyError):
            found = False
        if not found:
            missing += 1
    if missing == 0:
        return None
    if missing == 1:
        return "Cue tags were not found on 1 of the new files. That may be a different edit."
    return (
        f"Cue tags were not found on {missing} of the new files. "
        "Those may be different edits."
    )


def _plan_delete(
    payload: Mapping[str, object],
    rows: list[dict[str, object]],
    conn: sqlite3.Connection,
) -> Plan:
    """Plan moving files to the Trash and removing their library rows.

    Args:
        payload: Request with ``paths``.
        rows: Asset rows.
        conn: Read connection.

    Returns:
        The delete plan. Folders are refused.
    """
    paths = _path_list(payload.get("paths"))
    if not paths:
        raise _Refuse("Choose files to delete.")
    if len(paths) > _FILE_CAP:
        raise _Refuse("Choose fewer files at once.")
    removals: list[Removal] = []
    trash: list[str] = []
    for raw in paths:
        path = _as_path(raw)
        if path.is_symlink():
            raise _Refuse("Shortcuts are left alone.")
        if path.is_dir():
            raise _Refuse("Choose files to delete. Folders stay.")
        if path.exists():
            src = _real_file(path)
            matched = _assets_at(rows, src)
            crates, spaces = _membership(conn, [int(row["id"]) for row in matched])
            removals.append(
                Removal(
                    path=src,
                    name=src.name,
                    asset_ids=tuple(int(row["id"]) for row in matched),
                    external=_externals(matched),
                    crates=crates,
                    spaces=spaces,
                    missing=False,
                )
            )
            trash.append(str(src))
        else:
            resolved = path.resolve(strict=False)
            matched = _assets_at(rows, resolved)
            if not matched:
                raise _Refuse("That file is not on disk.")
            _guard_target(resolved)
            crates, spaces = _membership(conn, [int(row["id"]) for row in matched])
            removals.append(
                Removal(
                    path=resolved,
                    name=resolved.name,
                    asset_ids=tuple(int(row["id"]) for row in matched),
                    external=_externals(matched),
                    crates=crates,
                    spaces=spaces,
                    missing=True,
                )
            )
    parent = removals[0].path.parent if removals and removals[0].path is not None else None
    count = len(removals)
    if count == 1:
        summary = "Move this file to the Trash and remove it from the library and its crates."
    else:
        summary = f"Move {count} files to the Trash and remove them from the library and their crates."
    return Plan(
        action="delete",
        ok=True,
        removals=removals,
        trash=trash,
        summary=summary,
        browse=str(parent) if parent is not None else None,
        warnings=[
            "Play history stays. The file leaves the library, its crates, and Prepare."
        ],
    )


def _replace_sources(
    payload: Mapping[str, object], rows: list[dict[str, object]]
) -> list[dict[str, object]]:
    """Find the library rows a replace should keep.

    Args:
        payload: Request body.
        rows: Asset rows.

    Returns:
        Matching asset dicts. Empty when nothing in the library matches.
    """
    if "asset_id" in payload and payload.get("asset_id") is not None:
        try:
            asset_id = int(str(payload.get("asset_id")))
        except (TypeError, ValueError) as exc:
            raise library.LibraryError("That request is not valid.") from exc
        return [row for row in rows if int(row["id"]) == asset_id]
    if "path" not in payload:
        raise library.LibraryError("That request is not valid.")
    raw = payload.get("path")
    path = _as_path(raw)
    if path.is_symlink():
        raise _Refuse("Shortcuts are left alone.")
    resolved = path.resolve(strict=False) if not path.exists() else _real_file(path)
    return _assets_at(rows, resolved)


def _failed(action: str, message: str) -> Plan:
    """Build a refusal plan.

    Args:
        action: Requested action.
        message: Sentence for the page.

    Returns:
        A plan with ``ok`` false.
    """
    return Plan(action=action, ok=False, error=message, summary=message)


def _public(plan: Plan) -> dict[str, object]:
    """Convert a plan to the JSON the page reads.

    Args:
        plan: Checked plan.

    Returns:
        A dict. At most 200 changes are included. ``more`` counts the rest.
    """
    changes: list[dict[str, object]] = []
    for change in plan.changes:
        changes.append(
            {
                "from": str(change.source),
                "to": str(change.dest),
                "effect": "move",
                "assets": list(change.asset_ids),
                "crates": list(change.crates),
                "spaces": list(change.spaces),
                "missing": change.missing,
            }
        )
    for removal in plan.removals:
        changes.append(
            {
                "from": "" if removal.path is None else str(removal.path),
                "to": "",
                "effect": "trash",
                "assets": list(removal.asset_ids),
                "crates": list(removal.crates),
                "spaces": list(removal.spaces),
                "missing": removal.missing,
            }
        )
    shown = changes[:_CHANGE_CAP]
    warnings = list(plan.warnings)
    body: dict[str, object] = {
        "ok": plan.ok,
        "action": plan.action,
        "needs_confirm": True,
        "summary": plan.summary,
        "error": plan.error,
        "changes": shown,
        "more": max(0, len(changes) - len(shown)),
        "count": len(changes),
        "warnings": warnings,
        "warning": " ".join(warnings) or None,
        "cues": plan.cues,
        "browse": plan.browse,
        "skipped": list(plan.skipped[:_CHANGE_CAP]),
        "stems": {
            "files": list(plan.stems_files[:_CHANGE_CAP]),
            "file_count": len(plan.stems_files),
            "crates": [str(edit.path) for edit in plan.stems_crates],
            "crate_entries": sum(len(edit.renamed) + len(edit.removed) for edit in plan.stems_crates),
        },
    }
    if plan.code:
        body["code"] = plan.code
        if plan.params:
            body["params"] = dict(plan.params)
    return body


def _delete_paths(plan: Plan) -> list[str]:
    """Return stored paths a delete plan would trash.

    Args:
        plan: Checked delete plan.

    Returns:
        Path strings for remaining-copy checks.
    """
    return [str(item.path) for item in plan.removals if item.path is not None]


def _refuse_unverified_delete(plan: Plan) -> None:
    """Refuse trashing a duplicate when too few copies stay verified.

    Args:
        plan: Checked plan. Unique files are left to the existing path.

    Raises:
        LibraryError: If a duplicate group would fall below ``min_copies``.
    """
    if plan.action != "delete" or not plan.ok:
        return
    import verified_copies

    verified_copies.require_audio_delete(_delete_paths(plan))


def _preview_unverified_delete(plan: Plan) -> None:
    """Mark a delete preview refused when the copy gate would raise.

    Args:
        plan: Plan that ``_public`` will send. Nothing is written.
    """
    try:
        _refuse_unverified_delete(plan)
    except library.LibraryError as exc:
        plan.ok = False
        plan.error = str(exc)
        plan.code = exc.code
        plan.params = dict(exc.params) if exc.params else None


def _summary(action: str, changes: list[FileChange], warnings: list[str]) -> str:
    """Describe a plan in one or two sentences.

    Args:
        action: File action.
        changes: Path updates.
        warnings: Extra sentences. They are not repeated here.

    Returns:
        Text for the confirm dialog. ``warnings`` is accepted so callers
        can pass the cue note through without changing this sentence.
    """
    del warnings
    library_n = sum(1 for change in changes if change.asset_ids)
    missing_n = sum(1 for change in changes if change.missing)
    if action in {"rename", "rename_from_tags"}:
        text = f"Rename {_count(len(changes), 'file', 'files')} to Artist - Title. {_count(library_n, 'library track keeps', 'library tracks keep')} its crates."
        if action == "rename":
            text = f"Rename {_count(len(changes), 'file', 'files')}. {_count(library_n, 'library track keeps', 'library tracks keep')} its crates."
        if library_n != 1:
            text = text.replace(" its crates.", " their crates.")
    elif action == "move":
        text = (
            f"Move {_count(len(changes), 'file', 'files')}. "
            f"{_count(library_n, 'library track keeps', 'library tracks keep')} "
            f"{'its' if library_n == 1 else 'their'} crates."
        )
    elif action == "move_folder":
        text = (
            "Move this folder. "
            f"{_count(library_n, 'library track keeps', 'library tracks keep')} "
            f"{'its' if library_n == 1 else 'their'} crates."
        )
    elif action == "replace":
        text = "Point this track at the new file. Crates, history, and the other fields stay on this track."
    elif action == "relink":
        text = (
            f"Point {_count(len(changes), 'missing track', 'missing tracks')} at the matched files. "
            "Crates, history, and related links stay attached."
        )
    else:
        text = "Move the file to the Trash and remove it from the library and its crates."
    if missing_n and action != "relink":
        text += f" {_count(missing_n, 'stored path changes', 'stored paths change')} even though the file is not on disk."
    return text


def _count(number: int, singular: str, plural: str) -> str:
    """Format a count with the matching noun.

    Args:
        number: How many.
        singular: Noun phrase for one.
        plural: Noun phrase for any other count.

    Returns:
        The count and the noun.
    """
    noun = singular if number == 1 else plural
    return f"{number} {noun}"


def _journal_for(plan: Plan) -> dict[str, object]:
    """Build the journal written before the first file changes.

    Args:
        plan: Checked plan.

    Returns:
        A JSON-ready dict. Paths are included because the journal stays
        on this computer and is deleted after a successful save.
    """
    paths: list[dict[str, object]] = []
    absent: list[int] = []
    for change in plan.changes:
        portable = to_portable(change.dest)
        for asset_id in change.asset_ids:
            paths.append({"id": asset_id, "portable_id": portable})
    for removal in plan.removals:
        absent.extend(removal.asset_ids)
    return {
        "version": 1,
        "action": plan.action,
        "moves": [dict(move) for move in plan.moves],
        "trash": [],
        "cue_backup": None,
        "expect": {"paths": paths, "absent": absent},
        "done": False,
        "directories": [[str(old), str(new)] for old, new in plan.directories],
    }


def _snapshot_paths(plan: Plan) -> list[Path]:
    """Return files the pre-write snapshot should cover.

    A rename or move also lists the destination, which does not exist yet,
    so a later restore can remove it. Replace and relink do not list an
    existing destination. Trash destinations are chosen after the snapshot
    and are not listed.

    Args:
        plan: Checked plan.

    Returns:
        Paths, without duplicates.
    """
    seen: set[Path] = set()
    extra: list[Path] = []

    def add(path: Path | None) -> None:
        if path is None or path in seen:
            return
        seen.add(path)
        extra.append(path)

    for change in plan.changes:
        add(change.source)
        if plan.action in _MOVE_LIKE:
            add(change.dest)
    for removal in plan.removals:
        add(removal.path)
    for edit in plan.stems_crates:
        add(edit.path)
    if plan.action in _MOVE_LIKE:
        for move in plan.moves:
            src = Path(move["src"])
            if not src.name.casefold().endswith(stems.STEMS_SUFFIX):
                continue
            add(src)
            dst = move.get("dst")
            if dst:
                add(Path(dst))
    return extra


def _needs_database(plan: Plan) -> bool:
    """Return whether this plan still has a database commit to attempt.

    A folder that holds no library tracks still commits after its files
    move. A failed commit then puts those files back. An all-skip leaves
    no moves and does not open a write.

    Args:
        plan: Plan after failed files were removed.

    Returns:
        True when a delete still removes rows, a replace still points at
        the new file, path changes remain, or files already moved.
    """
    if plan.action == "delete":
        return bool(plan.removals)
    if plan.action == "replace":
        return True
    if plan.changes:
        return True
    return bool(plan.moves)


def _settle_partial(plan: Plan, journal: dict[str, object], skips: list[_Skip]) -> None:
    """Drop failed files from the plan and point the journal at what finished.

    The journal's move list is left as the performer wrote it, including a
    cross-drive expansion. Only the expected rows and directory map are
    replaced. A stems file that failed does not drop its track.

    Args:
        plan: Plan updated in place.
        journal: Journal updated in place. ``moves`` and ``cue_backup`` stay.
        skips: Files left in place.
    """
    failed = [Path(skip.file) for skip in skips if skip.file]
    if plan.action in _MOVE_LIKE:
        if failed:
            plan.changes = [
                change for change in plan.changes if not _change_failed(change.source, failed)
            ]
            plan.directories = [
                pair for pair in plan.directories if not _directory_failed(pair[0], failed)
            ]
        moves = journal.get("moves")
        if isinstance(moves, list):
            synced: list[dict[str, str]] = []
            for move in moves:
                if not isinstance(move, dict):
                    continue
                synced.append(
                    {
                        str(key): str(value)
                        for key, value in move.items()
                        if isinstance(key, str) and isinstance(value, str)
                    }
                )
            plan.moves = synced
        if failed:
            plan.stems_crates = stems.plan_crate_edits(
                [(str(change.source), str(change.dest)) for change in plan.changes],
                (),
            )
    elif plan.action == "delete":
        original_trash = {Path(raw) for raw in plan.trash}
        trashed = _trashed_sources(journal)
        kept: list[Removal] = []
        for removal in plan.removals:
            path = removal.path
            if path is None:
                kept.append(removal)
                continue
            if _path_failed(path, failed):
                continue
            if path in trashed or (removal.missing and path not in original_trash):
                kept.append(removal)
        plan.removals = kept
        if failed:
            plan.stems_crates = stems.plan_crate_edits(
                (),
                [str(item.path) for item in plan.removals if item.path is not None],
            )
    if plan.action in _MOVE_LIKE or plan.action == "delete":
        fresh = _journal_for(plan)
        journal["expect"] = fresh["expect"]
        journal["directories"] = fresh["directories"]


def _change_failed(source: Path, failed: list[Path]) -> bool:
    """Return whether a path change belongs to a file that was left in place.

    Args:
        source: Path the library row still names.
        failed: Files or folders that did not move.

    Returns:
        True when the source is that file or sits inside that folder.
    """
    return any(source == item or item in source.parents for item in failed)


def _directory_failed(old: Path, failed: list[Path]) -> bool:
    """Return whether a folder mapping covers a file that was left in place.

    Args:
        old: Folder before the move.
        failed: Files or folders that did not move.

    Returns:
        True when the folder is the failed path, contains it, or sits inside it.
    """
    return any(item == old or old in item.parents or item in old.parents for item in failed)


def _path_failed(path: Path, failed: list[Path]) -> bool:
    """Return whether a removal path is one that was left in place.

    Args:
        path: File the delete planned to remove.
        failed: Files that could not be trashed.

    Returns:
        True when the paths are equal.
    """
    return any(path == item for item in failed)


def _trashed_sources(journal: dict[str, object]) -> set[Path]:
    """Return the original paths already moved to the Trash.

    Args:
        journal: Journal whose ``trash`` list may hold move records.

    Returns:
        Source paths. A malformed record is ignored.
    """
    found: set[Path] = set()
    records = journal.get("trash")
    if not isinstance(records, list):
        return found
    for record in records:
        if not isinstance(record, dict):
            continue
        src = record.get("src")
        if isinstance(src, str) and src:
            found.add(Path(src))
    return found


def _perform_files(
    plan: Plan, journal: dict[str, object]
) -> tuple[str | None, list[_Skip]]:
    """Move, trash, or copy cue tags. The database is still unchanged.

    A file that cannot be moved or trashed is returned in the skip list.
    The other files still run. A malformed journal still stops the batch.

    Args:
        plan: Checked plan.
        journal: Journal dict updated in place and on disk.

    Returns:
        The cue status, and the files left in place.

    Raises:
        LibraryError: If the journal is malformed or Serato opens mid-write.
        SeratoOpen: If Serato holds the library.
    """
    if plan.action == "replace":
        return _perform_cues(plan, journal), []
    if plan.action == "delete":
        return plan.cues, _perform_trash(plan, journal)
    if plan.action == "relink":
        return plan.cues, []
    return plan.cues, _perform_moves(journal, plan)


def _perform_cues(plan: Plan, journal: dict[str, object]) -> str | None:
    """Copy cue tags when the plan said that was safe.

    Args:
        plan: Replace plan.
        journal: Journal that records the pre-image until the database commits.

    Returns:
        The status from the copy, or the planned status when nothing was written.
    """
    if plan.cues != "copied" or plan.cue_source is None or plan.cue_dest is None:
        return plan.cues
    backup = _cue_hold(plan.cue_dest)
    journal["cue_backup"] = {"file": str(plan.cue_dest), "backup": str(backup)}
    _write_journal(journal)
    try:
        result = copy_serato_geob(plan.cue_source, plan.cue_dest)
    except OSError:
        _restore_cue(journal)
        return "failed"
    status = str(result["status"])
    if status != "copied":
        _restore_cue(journal)
        return status if status in {"kept", "skipped", "unsupported", "failed"} else "failed"
    return "copied"


def _perform_trash(plan: Plan, journal: dict[str, object]) -> list[_Skip]:
    """Move each existing file to the Trash and record where it went.

    A file that cannot be trashed stays where it is and is listed. Later
    files still run. A stems file whose track already failed is left alone
    and is not listed a second time.

    Args:
        plan: Delete plan.
        journal: Journal updated after each file so a crash can put it back.

    Returns:
        Files left in place.

    Raises:
        LibraryError: If the trash list is malformed, or Serato opens.
        SeratoOpen: If Serato holds the library.
    """
    records = journal["trash"]
    if not isinstance(records, list):
        raise library.LibraryError("The file could not be moved to the Trash.")
    skips: list[_Skip] = []
    failed: set[Path] = set()
    for raw in plan.trash:
        src = Path(raw)
        if _stem_owned_by(src, failed):
            continue
        try:
            record = trash_file(src)
        except library.SeratoOpen:
            raise
        except library.LibraryError as exc:
            skip = _skip_for(plan, {"src": str(src), "dst": "", "kind": "trash"}, exc.message)
            skips.append(skip)
            failed.add(src)
            continue
        records.append(record)
        _write_journal(journal)
    return skips


def _perform_moves(journal: dict[str, object], plan: Plan) -> list[_Skip]:
    """Move every journalled path, expanding a cross-drive folder if needed.

    One file that cannot be moved is left in place and listed. The other
    files still run. A cross-drive folder is one group: any failure in that
    group puts that folder back and lists the folder, and the other groups
    still run. A malformed journal still stops the batch.

    Args:
        journal: Journal whose ``moves`` list may grow.
        plan: Checked plan. It names the retry action.

    Returns:
        Files left in place.

    Raises:
        LibraryError: If the journal is malformed, Serato opens, or putting
            a failed group back fails.
        SeratoOpen: If Serato holds the library.
        OSError: If putting a failed file back fails. The caller restores
            the whole batch.
    """
    moves_obj = journal.get("moves")
    if not isinstance(moves_obj, list):
        raise library.LibraryError(_HALTED)
    moves: list[object] = moves_obj
    skips: list[_Skip] = []
    failed: set[Path] = set()
    index = 0
    while index < len(moves):
        move = moves[index]
        if not isinstance(move, dict) or not move.get("src"):
            raise library.LibraryError(_HALTED)
        src = Path(str(move["src"]))
        if _stem_owned_by(src, failed):
            del moves[index]
            _write_journal(journal)
            continue
        try:
            _attempt_move(move, journal)
        except _Expand as exc:
            moves[index : index + 1] = exc.moves
            _write_journal(journal)
            skip = _run_group(moves, index, len(exc.moves), plan, journal)
            if skip is not None:
                skips.append(skip)
                if skip.file:
                    failed.add(Path(skip.file))
                continue
            index += len(exc.moves)
            continue
        except library.SeratoOpen:
            raise
        except library.LibraryError as exc:
            if exc.message == _HALTED:
                raise
            _drop_move(moves, index, journal)
            skip = _skip_for(plan, move, exc.message)
            skips.append(skip)
            if skip.file:
                failed.add(Path(skip.file))
            continue
        except OSError:
            _undo_move(move)
            _drop_move(moves, index, journal)
            skip = _skip_for(plan, move, _SKIPPED)
            skips.append(skip)
            if skip.file:
                failed.add(Path(skip.file))
            continue
        index += 1
    return skips


def _run_group(
    moves: list[object],
    start: int,
    count: int,
    plan: Plan,
    journal: dict[str, object],
) -> _Skip | None:
    """Run one expanded folder. A failure undoes that folder only.

    Args:
        moves: Live journal move list. The group occupies ``count`` slots
            from ``start``.
        start: Index of the first move in the group.
        count: How many moves the group occupies.
        plan: Checked plan.
        journal: Journal rewritten when the group is removed.

    Returns:
        One skip for the original folder, or None when every move finished.

    Raises:
        LibraryError: If a move record is malformed, Serato opens, or the
            long halt sentence is raised.
        SeratoOpen: If Serato holds the library.
        OSError: If putting the group back fails.
        _Expand: A nested cross-drive expand is not caught here.
    """
    offset = 0
    while offset < count:
        move = moves[start + offset]
        if not isinstance(move, dict) or not move.get("src"):
            raise library.LibraryError(_HALTED)
        try:
            _attempt_move(move, journal)
        except library.SeratoOpen:
            raise
        except library.LibraryError as exc:
            if exc.message == _HALTED:
                raise
            anchor = _group_anchor(moves, start, count)
            _fail_group(moves, start, offset, move, count, journal)
            return _skip_for(plan, anchor, exc.message)
        except OSError:
            anchor = _group_anchor(moves, start, count)
            _fail_group(moves, start, offset, move, count, journal)
            return _skip_for(plan, anchor, _SKIPPED)
        offset += 1
    return None


def _fail_group(
    moves: list[object],
    start: int,
    done: int,
    failed_move: dict[str, object],
    count: int,
    journal: dict[str, object],
) -> None:
    """Put one group back and drop it from the journal.

    Moves that finished go back first. The move that stopped goes back
    next. An error from either undo propagates.

    Args:
        moves: Live journal move list.
        start: Index of the first move in the group.
        done: How many moves in the group finished.
        failed_move: The move that stopped the group.
        count: How many slots the group still occupies.
        journal: Journal rewritten after the group is removed.

    Raises:
        OSError: If a file cannot be put back.
        LibraryError: If a file cannot be put back.
    """
    _undo_span(moves, start, done)
    _undo_move(failed_move)
    del moves[start : start + count]
    _write_journal(journal)


def _undo_span(moves: list[object], start: int, count: int) -> None:
    """Put journal moves back, last first.

    Args:
        moves: Journal move list.
        start: First index.
        count: How many to undo.

    Raises:
        OSError: If a file cannot be put back.
        LibraryError: If a file cannot be put back.
    """
    for offset in range(count - 1, -1, -1):
        item = moves[start + offset]
        if isinstance(item, dict):
            _undo_move(item)


def _drop_move(moves: list[object], index: int, journal: dict[str, object]) -> None:
    """Remove one move from the journal so a crash does not retry it.

    Args:
        moves: Live journal move list.
        index: Index to remove.
        journal: Journal rewritten after the removal.
    """
    del moves[index]
    _write_journal(journal)


def _group_anchor(moves: list[object], start: int, count: int) -> dict[str, object]:
    """Return the move that names the original folder.

    Args:
        moves: Journal move list. The group is still present.
        start: Index of the first move in the group.
        count: How many moves the group occupies.

    Returns:
        The drop-tree record when the group ends with one, otherwise the
        first move. An empty group returns an empty record.
    """
    if count <= 0 or start < 0 or start >= len(moves):
        return {}
    last = moves[start + count - 1] if start + count - 1 < len(moves) else None
    if isinstance(last, dict) and str(last.get("kind") or "") == "drop-tree" and last.get("src"):
        return last
    first = moves[start]
    return first if isinstance(first, dict) else {}


def _skip_for(plan: Plan, move: dict[str, object], reason: str) -> _Skip:
    """Build the list row for one file that stayed in place.

    Args:
        plan: Checked plan. Its action is the retry action, except a stems
            file, which retries as a rename or a move.
        move: Journal move, or a trash stand-in with an empty destination.
        reason: Sentence that explains why the file stayed.

    Returns:
        The skip row. ``retry`` is the payload Retry posts later.
    """
    src = str(move.get("src") or "")
    dst = _move_dst(move)
    return _Skip(
        file=src,
        attempted=_attempted_text(plan.action, dst),
        reason=reason,
        action=plan.action,
        retry=_retry_payload(plan.action, src, dst),
    )


def _move_dst(move: dict[str, object]) -> Path | None:
    """Return the destination path on a journal move.

    Args:
        move: Journal move record.

    Returns:
        The destination, or None when this was a trash with no destination.
    """
    raw = move.get("dst")
    if not isinstance(raw, str) or not raw:
        return None
    return Path(raw)


def _attempted_text(action: str, dst: Path | None) -> str:
    """Return the Attempted column for one skip.

    Args:
        action: Plan action.
        dst: Destination path, or None for a trash.

    Returns:
        ``Trash``, ``Rename to {name}``, or ``Move to {folder}``.
    """
    if action == "delete" or dst is None:
        return "Trash"
    if action in {"rename", "rename_from_tags"}:
        return f"Rename to {dst.name}"
    return f"Move to {dst.parent}"


def _retry_payload(action: str, src: str, dst: Path | None) -> dict[str, object]:
    """Return the execute payload that tries one file again.

    A stems file is not a library track. Same folder retries as a rename.
    Another folder retries as a move. Confirm is added by the retry caller.

    Args:
        action: Plan action.
        src: Original path.
        dst: Destination path, or None for a trash.

    Returns:
        Payload without ``confirm``.
    """
    path = Path(src) if src else None
    if (
        path is not None
        and dst is not None
        and path.name.casefold().endswith(stems.STEMS_SUFFIX)
    ):
        if stems._fold(str(path.parent)) == stems._fold(str(dst.parent)):
            return {"action": "rename", "path": src, "name": dst.name}
        return {"action": "move", "paths": [src], "destination": str(dst.parent)}
    if action == "rename":
        return {"action": "rename", "path": src, "name": dst.name if dst is not None else ""}
    if action == "rename_from_tags":
        return {"action": "rename_from_tags", "paths": [src]}
    if action == "move":
        return {
            "action": "move",
            "paths": [src],
            "destination": str(dst.parent) if dst is not None else "",
        }
    if action == "move_folder":
        return {
            "action": "move_folder",
            "path": src,
            "destination": str(dst.parent) if dst is not None else "",
        }
    return {"action": "delete", "paths": [src]}


def _stem_owned_by(src: Path, failed: set[Path]) -> bool:
    """Return whether ``src`` is a stems file of a track that already failed.

    Args:
        src: Path about to be moved or trashed.
        failed: Tracks and folders already left in place.

    Returns:
        True when the stems file should be left alone without a second row.
        A failed stems sibling is not treated as the owner.
    """
    owner = stems._owner_stem(src.name)
    if owner is None:
        return False
    folded_owner = stems._fold(owner)
    folded_parent = stems._fold(str(src.parent))
    for item in failed:
        if item.name.casefold().endswith(stems.STEMS_SUFFIX):
            continue
        if stems._fold(item.stem) != folded_owner:
            continue
        if stems._fold(str(item.parent)) != folded_parent:
            continue
        return True
    return False


def _attempt_move(move: dict[str, object], journal: dict[str, object]) -> None:
    """Perform one journal move.

    Args:
        move: A src, dst, and kind record.
        journal: Journal rewritten before a cross-drive copy.

    Raises:
        LibraryError: If the file cannot be moved.
        _Expand: If a directory rename has to become per-file copies.
    """
    src = Path(str(move.get("src")))
    dst = Path(str(move.get("dst")))
    kind = str(move.get("kind") or "rename")
    if kind == "drop-tree":
        if src.exists():
            shutil.rmtree(src)
        return
    if kind == "copy":
        _copy_unlink(src, dst)
        return
    if dst.exists() and not _same_file(src, dst):
        raise library.LibraryError("A file already has that name.")
    dst.parent.mkdir(parents=True, exist_ok=True)
    if src.is_symlink() or (dst.exists() and dst.is_symlink()):
        raise library.LibraryError("Shortcuts are left alone.")
    if src.is_dir():
        try:
            _iter_files(src)
        except _Refuse as exc:
            raise library.LibraryError(exc.message) from exc
    try:
        os.rename(src, dst)
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise library.LibraryError(_SKIPPED) from exc
        if src.is_dir():
            raise _Expand(_expand_dir_copy(src, dst)) from exc
        move["kind"] = "copy"
        _write_journal(journal)
        _copy_unlink(src, dst)


def _expand_dir_copy(src: Path, dst: Path) -> list[dict[str, str]]:
    """List a cross-drive folder move as file copies plus a cleanup.

    Args:
        src: Folder that is still in place.
        dst: Folder that does not exist yet.

    Returns:
        Journal move records.
    """
    records: list[dict[str, str]] = []
    for file in _iter_files(src):
        records.append(
            {
                "src": str(file),
                "dst": str(dst / file.relative_to(src)),
                "kind": "copy",
            }
        )
    records.append({"src": str(src), "dst": str(dst), "kind": "drop-tree"})
    return records


def _copy_unlink(src: Path, dst: Path) -> None:
    """Copy one file and remove the source only after the sizes match.

    Args:
        src: Existing file.
        dst: New path. Parent directories are created.

    Raises:
        LibraryError: If the copy does not match or the file is a shortcut.
    """
    if src.is_symlink() or src.is_dir():
        raise library.LibraryError(_SKIPPED)
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst, follow_symlinks=False)
    if not dst.is_file() or dst.stat().st_size != src.stat().st_size:
        dst.unlink(missing_ok=True)
        raise library.LibraryError("The copy did not match, so the file was left in place.")
    src.unlink()


def _commit_database(plan: Plan, journal: dict[str, object]) -> None:
    """Apply path updates or deletions and commit master and location databases together.

    Args:
        plan: Checked plan.
        journal: Unused except to keep the call next to the journal the
            caller already wrote. The expect block was stored before this.

    Raises:
        LibraryError: If a location database cannot be updated.
        sqlite3.Error: If the commit fails. The caller puts the files back.
    """
    del journal
    import safe_write

    active = safe_write.current_session()
    if active is not None:
        _expect_file_plan(active, plan)
    conn = library.begin_write()
    schemas: dict[Path, str] = {}
    try:
        schemas = _attach(conn)
        if plan.action == "delete":
            _purge_all(conn, schemas, plan)
        else:
            exact = {change.source: change.dest for change in plan.changes}
            _rewrite(conn, "main", exact, plan.directories)
            for schema in schemas.values():
                _rewrite(conn, schema, exact, plan.directories)
            _rewrite_history(conn, plan.changes)
        _commit(conn)
    except Exception:
        try:
            conn.rollback()
        except sqlite3.Error:
            pass
        raise
    finally:
        for schema in schemas.values():
            try:
                conn.execute(f"DETACH DATABASE {_q(schema)}")
            except sqlite3.Error:
                pass
        conn.close()


def _file_target(plan: Plan) -> str:
    """Return the file name a person would recognize for this change.

    Args:
        plan: Checked plan.

    Returns:
        The destination or removal name. Several files are joined, up to three.
    """
    names = [change.dest.name for change in plan.changes]
    if not names:
        names = [removal.name for removal in plan.removals]
    if not names:
        return plan.action
    shown = names[:3]
    if len(names) > 3:
        shown.append(f"and {len(names) - 3} more")
    return ", ".join(shown)


def _expect_file_plan(session: safe_write.Session, plan: Plan) -> None:
    """Register the path check for a file change.

    Args:
        session: The write session that will open the temporary copy.
        plan: Checked plan. Delete expects the asset rows to be gone.
            Other actions expect each asset's file name and portable id.
    """
    import safe_write as safe

    if plan.action == "delete":
        ids = tuple(asset_id for removal in plan.removals for asset_id in removal.asset_ids)

        def check_gone(copied: sqlite3.Connection, ids: tuple[int, ...] = ids) -> None:
            """Fail when a deleted track is still in the library.

            Args:
                copied: Read-only connection to the temporary database copy.
                ids: Asset ids that should be gone.

            Raises:
                VerifyMismatch: If an asset row remains.
            """
            for asset_id in ids:
                row = copied.execute("SELECT COUNT(*) FROM asset WHERE id = ?", (asset_id,)).fetchone()
                if row is None or int(row[0]) != 0:
                    raise safe.VerifyMismatch("A deleted track is still in the library.")

        session.check(check_gone)
        return
    expected = tuple(
        (asset_id, change.dest.name, to_portable(change.dest))
        for change in plan.changes
        for asset_id in change.asset_ids
    )

    def check_paths(
        copied: sqlite3.Connection,
        expected: tuple[tuple[int, str, str], ...] = expected,
    ) -> None:
        """Fail when a moved track does not store its new path.

        Args:
            copied: Read-only connection to the temporary database copy.
            expected: Asset id, file name, and portable id.

        Raises:
            VerifyMismatch: If the row is missing or still has the old path.
        """
        for asset_id, name, portable in expected:
            row = copied.execute(
                "SELECT file_name, portable_id FROM asset WHERE id = ?",
                (asset_id,),
            ).fetchone()
            if row is None or row[0] != name or row[1] != portable:
                raise safe.VerifyMismatch("The saved file path does not match.")

    session.check(check_paths)


def _commit(conn: sqlite3.Connection) -> None:
    """Commit one write transaction.

    Args:
        conn: Connection inside a transaction. Tests replace this function
            when they need the commit itself to fail.
    """
    conn.commit()


def _attach(conn: sqlite3.Connection) -> dict[Path, str]:
    """Attach each allowed location database.

    Args:
        conn: Open master write connection.

    Returns:
        Resolved location path to the attached schema name.

    Raises:
        LibraryError: If a connected database cannot be attached.
    """
    attached: dict[Path, str] = {}
    index = 0
    for path in library._location_paths(conn).values():
        if not path.is_file() or not library._mirror_allowed(path):
            continue
        resolved = path.resolve()
        if resolved in attached:
            continue
        schema = f"loc{index}"
        index += 1
        try:
            conn.execute(f"ATTACH DATABASE ? AS {_q(schema)}", (str(resolved),))
        except sqlite3.Error as exc:
            raise library.LibraryError(
                "The drive database could not be updated. Nothing was changed."
            ) from exc
        attached[resolved] = schema
    return attached


def _rewrite(
    conn: sqlite3.Connection,
    schema: str,
    exact: dict[Path, Path],
    directories: list[tuple[Path, Path]],
) -> None:
    """Rewrite path columns whose stored value points at a moved file.

    Args:
        conn: Write connection.
        schema: ``main`` or an attached schema name.
        exact: Resolved old file to its new path.
        directories: Folders that moved, used for other path columns.
    """
    now = int(time.time())
    revision = _bump_revision(conn, schema)
    for table in _tables(conn, schema):
        columns = _table_columns(conn, schema, table)
        path_columns = [name for name in columns if _is_path_column(name)]
        if not path_columns:
            continue
        keys = _primary_key(conn, schema, table)
        if not keys:
            continue
        selected = [*keys, *path_columns]
        if "file_name" in columns and "file_name" not in selected:
            selected.append("file_name")
        rows = conn.execute(
            f"SELECT {', '.join(_q(name) for name in selected)} FROM {_q(schema)}.{_q(table)}"
        ).fetchall()
        for row in rows:
            updates: dict[str, object] = {}
            new_path: Path | None = None
            for name in path_columns:
                value = row[name]
                if not isinstance(value, str) or value == "":
                    continue
                mapped = _map_stored(value, exact, directories)
                if mapped is None:
                    continue
                updates[name] = to_portable(mapped)
                if name.lower() == "portable_id":
                    new_path = mapped
            if new_path is not None and "file_name" in columns:
                updates["file_name"] = new_path.name
            if not updates:
                continue
            if table == "asset" and new_path is not None:
                if new_path.is_file():
                    if "is_missing" in columns:
                        updates["is_missing"] = 0
                    if "file_size" in columns:
                        try:
                            updates["file_size"] = new_path.stat().st_size
                        except OSError:
                            pass
                elif "is_missing" in columns:
                    updates["is_missing"] = 1
                if "time_modified" in columns:
                    updates["time_modified"] = now
                if revision is not None and "revision" in columns:
                    updates["revision"] = revision
            assignments = ", ".join(f"{_q(name)} = ?" for name in updates)
            where = " AND ".join(f"{_q(name)} = ?" for name in keys)
            params = [*updates.values(), *[row[name] for name in keys]]
            conn.execute(
                f"UPDATE {_q(schema)}.{_q(table)} SET {assignments} WHERE {where}",
                params,
            )


def _rewrite_history(conn: sqlite3.Connection, changes: list[FileChange]) -> None:
    """Point history rows at a file's new name.

    Args:
        conn: Master write connection.
        changes: Path updates that include asset ids.
    """
    if not _has(conn, "main", "history_entry"):
        return
    columns = _table_columns(conn, "main", "history_entry")
    if "asset_id" not in columns:
        return
    name_column = "file_name" if "file_name" in columns else "filename" if "filename" in columns else ""
    for change in changes:
        if not name_column or change.source.name == change.dest.name:
            continue
        for asset_id in change.asset_ids:
            conn.execute(
                f"UPDATE history_entry SET {_q(name_column)} = ? WHERE asset_id = ?",
                (change.dest.name, asset_id),
            )


def _purge_all(
    conn: sqlite3.Connection, schemas: dict[Path, str], plan: Plan
) -> None:
    """Remove library rows for a delete, including the mirrored asset.

    Args:
        conn: Master write connection with location databases attached.
        schemas: Location path to schema name.
        plan: Delete plan.
    """
    locations = {path.resolve(): schema for path, schema in schemas.items()}
    by_location = {path.resolve(): path for path in library._location_paths(conn).values()}
    del by_location
    path_schema = {path.resolve(): schema for path, schema in schemas.items()}
    location_paths = library._location_paths(conn)
    for removal in plan.removals:
        for asset_id in removal.asset_ids:
            _clear_history(conn, asset_id)
            _purge_asset(conn, "main", asset_id)
        for location_id, external_id in removal.external:
            path = location_paths.get(location_id)
            schema = path_schema.get(path.resolve()) if path is not None else None
            if schema is None:
                continue
            _purge_asset(conn, schema, external_id)
    del locations


def _clear_history(conn: sqlite3.Connection, asset_id: int) -> None:
    """Keep a play record and drop the link to a deleted asset when the column allows it.

    Args:
        conn: Master write connection.
        asset_id: Asset id being removed.
    """
    if not _has(conn, "main", "history_entry"):
        return
    if "asset_id" not in _table_columns(conn, "main", "history_entry"):
        return
    if _notnull(conn, "main", "history_entry", "asset_id"):
        return
    conn.execute("UPDATE history_entry SET asset_id = NULL WHERE asset_id = ?", (asset_id,))


def _purge_asset(conn: sqlite3.Connection, schema: str, asset_id: int) -> None:
    """Delete one asset and its crate and space membership.

    Args:
        conn: Write connection.
        schema: Database schema name.
        asset_id: Asset id in that database.
    """
    tables = set(_tables(conn, schema))
    if "space_asset" in tables and "asset_id" in _table_columns(conn, schema, "space_asset"):
        space_ids = [
            int(row[0])
            for row in conn.execute(
                f"SELECT id FROM {_q(schema)}.space_asset WHERE asset_id = ?",
                (asset_id,),
            ).fetchall()
        ]
        if space_ids and "container_asset" in tables:
            container_columns = _table_columns(conn, schema, "container_asset")
            if "space_asset_id" in container_columns:
                marks = ",".join("?" for _ in space_ids)
                conn.execute(
                    f"DELETE FROM {_q(schema)}.container_asset WHERE space_asset_id IN ({marks})",
                    space_ids,
                )
        conn.execute(
            f"DELETE FROM {_q(schema)}.space_asset WHERE asset_id = ?",
            (asset_id,),
        )
    if "container_asset" in tables and "asset_id" in _table_columns(conn, schema, "container_asset"):
        conn.execute(
            f"DELETE FROM {_q(schema)}.container_asset WHERE asset_id = ?",
            (asset_id,),
        )
    for table in ("dj_asset_metadata",):
        if table in tables and "asset_id" in _table_columns(conn, schema, table):
            conn.execute(
                f"DELETE FROM {_q(schema)}.{_q(table)} WHERE asset_id = ?",
                (asset_id,),
            )
    if "asset" in tables:
        conn.execute(f"DELETE FROM {_q(schema)}.asset WHERE id = ?", (asset_id,))


def _map_stored(
    stored: str,
    exact: dict[Path, Path],
    directories: list[tuple[Path, Path]],
) -> Path | None:
    """Map one stored path onto its new location.

    Args:
        stored: Value from a path column.
        exact: File moves.
        directories: Folder moves.

    Returns:
        The new path, or None when this value is not part of the change.
    """
    resolved = resolve_stored(stored)
    if resolved is None:
        return None
    if resolved in exact:
        return exact[resolved]
    for old, new in exact.items():
        mapped = resolve_stored(str(old))
        if mapped is not None and mapped == resolved:
            return new
    for old, new in directories:
        if resolved == old or old in resolved.parents:
            suffix = Path(".") if resolved == old else resolved.relative_to(old)
            return new if suffix == Path(".") else new / suffix
    return None


def _undo_and_drop(journal: dict[str, object]) -> None:
    """Put files back and remove the journal.

    Args:
        journal: The journal for the change that failed.

    Raises:
        LibraryError: If the files cannot be put back.
    """
    try:
        _undo_journal(journal)
    except (OSError, library.LibraryError) as exc:
        logger.exception("Could not put files back")
        raise library.LibraryError(
            "The files could not be put back. Restore the copy in Library/Backups."
        ) from exc
    _delete_journal()


def _undo_journal(journal: dict[str, object]) -> None:
    """Reverse file moves, trash, and a cue copy.

    Args:
        journal: Journal written before the change.
    """
    moves = [item for item in _records(journal.get("moves")) if item.get("kind") != "drop-tree"]
    drops = [item for item in _records(journal.get("moves")) if item.get("kind") == "drop-tree"]
    for move in reversed(moves):
        _undo_move(move)
    for drop in drops:
        dst = Path(str(drop.get("dst")))
        if dst.exists():
            shutil.rmtree(dst)
    for record in _records(journal.get("trash")):
        _undo_trash(record)
    _restore_cue(journal)


def _finish_journal(journal: dict[str, object]) -> None:
    """Complete file moves that the database already points at.

    Args:
        journal: Journal whose database half already committed, or an
            untracked change marked done.
    """
    for move in _records(journal.get("moves")):
        kind = str(move.get("kind") or "rename")
        src = Path(str(move.get("src")))
        dst = Path(str(move.get("dst")))
        if kind == "drop-tree":
            if src.exists():
                shutil.rmtree(src)
            continue
        if kind == "copy":
            _finish_copy(src, dst)
        elif src.exists() and not dst.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            os.rename(src, dst)
    for record in _records(journal.get("trash")):
        if record.get("mode") == "safety":
            Path(str(record.get("dst"))).unlink(missing_ok=True)
    backup = _cue_record(journal)
    if backup is not None:
        Path(backup["backup"]).unlink(missing_ok=True)


def _finish_copy(src: Path, dst: Path) -> None:
    """Finish one cross-drive copy.

    Args:
        src: Original file.
        dst: Copied file.

    Raises:
        LibraryError: If both copies exist and their sizes differ.
    """
    if src.exists() and not dst.exists():
        _copy_unlink(src, dst)
    elif src.exists() and dst.exists():
        if src.is_file() and dst.is_file() and src.stat().st_size == dst.stat().st_size:
            src.unlink()
        else:
            raise library.LibraryError(
                "A previous file change is incomplete. Restore the copy in Library/Backups."
            )


def _undo_move(move: dict[str, object]) -> None:
    """Put one moved file or folder back.

    Args:
        move: Journal move record.
    """
    src = Path(str(move.get("src")))
    dst = Path(str(move.get("dst")))
    kind = str(move.get("kind") or "rename")
    if kind == "copy":
        if dst.exists() and src.exists() and dst.is_file():
            dst.unlink()
        elif dst.exists() and not src.exists():
            _relocate_back(dst, src)
        return
    if dst.exists() and not src.exists():
        _relocate_back(dst, src)


def _relocate_back(src: Path, dst: Path) -> None:
    """Move a file or folder back to where it started.

    Args:
        src: Current path.
        dst: Original path.

    Raises:
        OSError: If the move fails.
    """
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.rename(src, dst)
    except OSError as exc:
        if exc.errno != errno.EXDEV or src.is_dir():
            raise
        _copy_unlink(src, dst)


def _undo_trash(record: dict[str, object]) -> None:
    """Put one trashed file back.

    Args:
        record: Trash journal record.
    """
    src = Path(str(record.get("src")))
    dst = Path(str(record.get("dst")))
    info = record.get("info")
    if record.get("mode") == "safety":
        if not src.exists() and dst.exists():
            _relocate_back(dst, src)
        elif dst.exists() and dst.is_file():
            dst.unlink()
        return
    if dst.exists() and src.exists() and dst.is_file():
        dst.unlink()
    elif dst.exists() and not src.exists():
        _relocate_back(dst, src)
    if isinstance(info, str):
        Path(info).unlink(missing_ok=True)


def _restore_cue(journal: dict[str, object]) -> None:
    """Restore a replacement file if a cue copy needs to be undone.

    Args:
        journal: Journal that may contain a cue backup.
    """
    record = _cue_record(journal)
    if record is None:
        return
    backup = Path(record["backup"])
    target = Path(record["file"])
    if backup.is_file():
        shutil.copy2(backup, target)
        backup.unlink()
    journal["cue_backup"] = None


def _cue_record(journal: dict[str, object]) -> dict[str, str] | None:
    """Return the cue backup record when it has both paths.

    Args:
        journal: Journal dict.

    Returns:
        The file and backup paths, or None.
    """
    raw = journal.get("cue_backup")
    if not isinstance(raw, dict):
        return None
    file_name = raw.get("file")
    backup = raw.get("backup")
    if not isinstance(file_name, str) or not isinstance(backup, str):
        return None
    return {"file": file_name, "backup": backup}


def _expect_state(expect: object) -> str:
    """Compare the journal's expected rows with the database.

    Args:
        expect: The journal expect object.

    Returns:
        ``new`` when the database already has the change, ``old`` when it
        does not, ``empty`` when the change did not touch rows, and
        ``mixed`` when only some rows match.
    """
    if not isinstance(expect, dict):
        return "empty"
    paths = expect.get("paths")
    absent = expect.get("absent")
    path_rows = paths if isinstance(paths, list) else []
    absent_ids = absent if isinstance(absent, list) else []
    if not path_rows and not absent_ids:
        return "empty"
    try:
        conn_cm = closing(library.read_conn())
    except library.LibraryError:
        return "mixed"
    new_hits = 0
    old_hits = 0
    with conn_cm as conn:
        for item in path_rows:
            if not isinstance(item, dict):
                return "mixed"
            asset_id = item.get("id")
            portable = item.get("portable_id")
            if not isinstance(asset_id, int) or isinstance(asset_id, bool) or not isinstance(portable, str):
                return "mixed"
            row = conn.execute("SELECT portable_id FROM asset WHERE id = ?", (asset_id,)).fetchone()
            if row is None:
                return "mixed"
            stored = row["portable_id"]
            if isinstance(stored, str) and _same_portable(stored, portable):
                new_hits += 1
            else:
                old_hits += 1
        gone = 0
        here = 0
        for asset_id in absent_ids:
            if not isinstance(asset_id, int) or isinstance(asset_id, bool):
                return "mixed"
            row = conn.execute("SELECT 1 FROM asset WHERE id = ?", (asset_id,)).fetchone()
            if row is None:
                gone += 1
            else:
                here += 1
    if new_hits == len(path_rows) and gone == len(absent_ids) and old_hits == 0 and here == 0:
        return "new"
    if new_hits == 0 and gone == 0:
        return "old"
    return "mixed"


def _same_portable(stored: str, expected: str) -> bool:
    """Return whether two stored paths are the same file.

    Args:
        stored: Value currently in the database.
        expected: Value the journal wanted to write.

    Returns:
        True when the strings match or both resolve to the same path.
    """
    if stored == expected:
        return True
    left = resolve_stored(stored)
    right = resolve_stored(expected)
    return left is not None and left == right


def _retarget_related(plan: Plan) -> list[str]:
    """Point saved related-track links at files after they move.

    Args:
        plan: The change that already committed. Delete has no pairs.

    Returns:
        Warning sentences. A missing link is not a warning. A path that
        already identifies another track is. The file move stays.
    """
    notes: list[str] = []
    for old, new in _moved_pairs(plan):
        try:
            library.update_related_path(old, new)
        except library.LibraryError as exc:
            if exc.message not in notes:
                notes.append(exc.message)
        except Exception:
            logger.exception("Related tracks could not follow a moved file")
            note = "Related tracks could not follow this change."
            if note not in notes:
                notes.append(note)
    return notes


def _moved_pairs(plan: Plan) -> list[tuple[str, str]]:
    """List old and new paths for a committed move.

    Args:
        plan: The change that already committed.

    Returns:
        Pairs of the path before the move and the path after it. Folder
        moves include every file now inside the folder, not only library
        rows. Shortcuts are skipped.
    """
    pairs: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()

    def add(old: Path, new: Path) -> None:
        key = (str(old), str(new))
        if key in seen or old == new:
            return
        seen.add(key)
        pairs.append(key)

    for change in plan.changes:
        add(change.source, change.dest)
        if change.missing:
            resolved = resolve_stored(str(change.source))
            if resolved is not None:
                add(resolved, change.dest)
    for old, new in plan.directories:
        if not new.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(new, followlinks=False):
            current = Path(dirpath)
            dirnames[:] = [name for name in dirnames if not (current / name).is_symlink()]
            for name in filenames:
                file = current / name
                if file.is_symlink() or not file.is_file():
                    continue
                try:
                    relative = file.relative_to(new)
                except ValueError:
                    continue
                add(old / relative, file)
    return pairs


def _capture(plan: Plan, cues: str | None) -> None:
    """Record a file change without paths or names.

    Args:
        plan: The change that committed.
        cues: Cue result for a replace, or None.
    """
    properties: dict[str, object] = {
        "file_count": _file_count(plan),
        "change": plan.action,
    }
    if plan.action == "replace" and cues in {"copied", "kept", "skipped", "unsupported", "failed"}:
        properties["cues"] = cues
    telemetry.capture(telemetry.EVENT_FILES_CHANGED, properties)


def _file_count(plan: Plan) -> int:
    """Count files for the telemetry bucket.

    Args:
        plan: Performed plan.

    Returns:
        A non-negative count. Names are not included.
    """
    if plan.action == "delete":
        return len(plan.removals)
    if plan.action == "replace":
        return 1
    if plan.action == "move_folder":
        return max(len(plan.changes), 1)
    if plan.action == "relink":
        return len(plan.changes)
    return len(plan.moves)


def _cue_detail(status: str) -> str:
    """Return the page sentence for a cue status.

    Args:
        status: copied, kept, skipped, unsupported, or failed.

    Returns:
        A sentence without a path.
    """
    if status == "copied":
        return "Cue points were copied onto the new file."
    if status == "kept":
        return "The new file already has Serato cue points, so they were left as they are."
    if status == "skipped":
        return "The old file has no Serato cue points to copy."
    if status == "failed":
        return "Cue points could not be copied. The new file was left unchanged."
    return "Cue points stay on the old file. This file type cannot take a Serato tag safely."


def trash_file(path: Path) -> dict[str, object]:
    """Move one file to the operating-system Trash.

    ``CRATECRAFT_TRASH`` (or the older ``SERATO_LIBRARY_TRASH``) overrides the destination when it is an
    absolute path. A relative value is ignored. The suite sets it so a
    test does not touch the real Trash.

    Args:
        path: Existing file.

    Returns:
        A journal record with the original path and where the bytes went.

    Raises:
        LibraryError: If the file cannot be moved.
    """
    original = path
    override = _trash_override()
    if override is not None:
        return _trash_move(original, override)
    if sys.platform == "win32":
        return _trash_windows(original)
    if sys.platform == "darwin":
        return _trash_move(original, _darwin_trash_dir(original))
    return _trash_linux(original)


def _trash_override() -> Path | None:
    """Return the test trash directory when the environment sets an absolute path.

    Returns:
        The directory, or None when the variable is missing or relative.
    """
    raw = (app_env.get("TRASH", "") or "").strip()
    if not raw:
        return None
    path = Path(raw)
    if not path.is_absolute() or path.is_symlink():
        return None
    path.mkdir(parents=True, exist_ok=True)
    return path


def _trash_linux(path: Path) -> dict[str, object]:
    """Move a file into the FreeDesktop trash.

    Args:
        path: Existing file.

    Returns:
        A move-mode journal record, including the trashinfo path.
    """
    files, info_dir = _linux_trash_dirs()
    files.mkdir(parents=True, exist_ok=True)
    info_dir.mkdir(parents=True, exist_ok=True)
    record = _trash_move(path, files)
    info = info_dir / (Path(str(record["dst"])).name + ".trashinfo")
    info.write_text(_trashinfo(path), encoding="utf-8")
    record["info"] = str(info)
    return record


def _linux_trash_dirs() -> tuple[Path, Path]:
    """Return the FreeDesktop files and info directories.

    Returns:
        ``Trash/files`` and ``Trash/info`` under the XDG data home.
        A relative ``XDG_DATA_HOME`` is ignored.
    """
    raw = os.environ.get("XDG_DATA_HOME", "").strip()
    root = Path(raw) if raw and Path(raw).is_absolute() else Path.home() / ".local" / "share"
    return root / "Trash" / "files", root / "Trash" / "info"


def _darwin_trash_dir(path: Path) -> Path:
    """Return the Trash folder for a file on macOS.

    Args:
        path: File being trashed.

    Returns:
        ``~/.Trash`` when it is on the same drive, otherwise the volume's
        ``.Trashes`` folder.
    """
    home_trash = Path.home() / ".Trash"
    try:
        home_trash.mkdir(parents=True, exist_ok=True)
        if path.stat().st_dev == home_trash.stat().st_dev:
            return home_trash
    except OSError:
        pass
    parts = path.resolve().parts
    if len(parts) >= 3 and parts[1] == "Volumes":
        return Path(parts[0]) / parts[1] / parts[2] / ".Trashes" / str(os.getuid())
    return home_trash


def _trash_windows(path: Path) -> dict[str, object]:
    """Move a file to the Windows Recycle Bin and keep a copy until the database commits.

    Args:
        path: Existing file.

    Returns:
        A safety-mode journal record. The safety copy is removed after
        the database commit. If the commit fails, the copy is put back.

    Raises:
        LibraryError: If the Recycle Bin refuses the file.
    """
    hold = _backups() / "trash-hold"
    hold.mkdir(parents=True, exist_ok=True)
    safety = _unique_name(hold, path.name)
    shutil.copy2(path, safety)
    try:
        _shell_delete(path)
    except library.LibraryError:
        safety.unlink(missing_ok=True)
        raise
    except OSError as exc:
        safety.unlink(missing_ok=True)
        raise library.LibraryError("The file could not be moved to the Recycle Bin.") from exc
    return {"src": str(path), "dst": str(safety), "info": None, "mode": "safety"}


def _shell_delete(path: Path) -> None:
    """Ask the Windows shell to delete a file into the Recycle Bin.

    Args:
        path: Existing file.

    Raises:
        LibraryError: If the shell returns an error.
    """
    import ctypes
    from ctypes import wintypes

    class SHFILEOPSTRUCTW(ctypes.Structure):
        """The shell file-operation struct used for a Recycle Bin delete."""

        _fields_ = [
            ("hwnd", ctypes.c_void_p),
            ("wFunc", ctypes.c_uint),
            ("pFrom", ctypes.c_wchar_p),
            ("pTo", ctypes.c_wchar_p),
            ("fFlags", ctypes.c_ushort),
            ("fAnyOperationsAborted", wintypes.BOOL),
            ("hNameMappings", ctypes.c_void_p),
            ("lpszProgressTitle", ctypes.c_wchar_p),
        ]

    operation = SHFILEOPSTRUCTW()
    operation.wFunc = FO_DELETE
    source = ctypes.create_unicode_buffer(str(path) + "\0")
    operation.pFrom = ctypes.cast(source, ctypes.c_wchar_p)
    operation.fFlags = FOF_SILENT | FOF_NOCONFIRMATION | FOF_ALLOWUNDO | FOF_NOERRORUI
    result = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(operation))
    if result != 0 or operation.fAnyOperationsAborted:
        raise library.LibraryError("The file could not be moved to the Recycle Bin.")


def _trash_move(path: Path, directory: Path) -> dict[str, object]:
    """Move a file into a trash directory.

    Args:
        path: Existing file.
        directory: Folder that receives it.

    Returns:
        A move-mode journal record.
    """
    directory.mkdir(parents=True, exist_ok=True)
    dest = _unique_name(directory, path.name)
    try:
        os.rename(path, dest)
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise library.LibraryError("The file could not be moved to the Trash.") from exc
        _copy_unlink(path, dest)
    return {"src": str(path), "dst": str(dest), "info": None, "mode": "move"}


def _trashinfo(path: Path) -> str:
    """Build a FreeDesktop trashinfo document.

    Args:
        path: Original file path.

    Returns:
        The document text. The path is percent-encoded.
    """
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S")
    return f"[Trash Info]\nPath={quote(str(path), safe='/')}\nDeletionDate={stamp}\n"


def _unique_name(directory: Path, name: str) -> Path:
    """Pick a name that does not exist in a directory.

    Args:
        directory: Destination folder.
        name: Preferred file name.

    Returns:
        A path inside ``directory``.

    Raises:
        LibraryError: If a thousand variants already exist.
    """
    candidate = directory / name
    if not candidate.exists():
        return candidate
    stem = Path(name).stem
    suffix = Path(name).suffix
    for number in range(2, 1000):
        candidate = directory / f"{stem} {number}{suffix}"
        if not candidate.exists():
            return candidate
    raise library.LibraryError("The Trash already has too many copies of that file.")


def _cue_hold(path: Path) -> Path:
    """Copy a file into the backup folder before its tags change.

    Args:
        path: File that may be rewritten.

    Returns:
        The backup path.
    """
    folder = _backups() / "cue-hold"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{uuid.uuid4().hex}{path.suffix}"
    shutil.copy2(path, target)
    return target


def _journal_path() -> Path:
    """Return the path of the in-progress file journal.

    Returns:
        ``Library/Backups/file-ops-journal.json`` beside the master database.
    """
    return _backups() / _JOURNAL


def _write_journal(journal: dict[str, object]) -> None:
    """Atomically write the file journal.

    Args:
        journal: JSON-ready dict.
    """
    folder = _backups()
    folder.mkdir(parents=True, exist_ok=True)
    target = _journal_path()
    temporary = target.with_suffix(".json.tmp")
    payload = json.dumps(journal).encode("utf-8")
    with temporary.open("wb") as handle:
        handle.write(payload)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, target)


def _delete_journal() -> None:
    """Remove the file journal after a change is resolved."""
    path = _journal_path()
    path.unlink(missing_ok=True)
    temporary = path.with_suffix(".json.tmp")
    temporary.unlink(missing_ok=True)


def _backups() -> Path:
    """Return the backup directory beside the master database.

    Returns:
        ``Library/Backups``.
    """
    return Path(library.MASTER).resolve().parent / "Backups"


def _records(value: object) -> list[dict[str, object]]:
    """Return dict items from a journal list.

    Args:
        value: A journal field.

    Returns:
        The dict entries. Anything else is skipped.
    """
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict)]


def resolve_stored(value: str) -> Path | None:
    """Resolve a portable id the way the page resolves a stored path.

    Args:
        value: Stored path. Relative values are tried under the home
            directory and then at the filesystem root.

    Returns:
        The resolved path, or None when the value is empty. A shortcut is
        returned as itself so a later check can refuse to follow it.
    """
    if not isinstance(value, str) or value == "":
        return None
    raw = Path(value)
    candidates = [raw] if raw.is_absolute() else [Path.home() / value, Path("/") / value]
    chosen = candidates[0]
    for candidate in candidates:
        try:
            if candidate.exists():
                chosen = candidate
                break
        except OSError:
            continue
    try:
        if chosen.is_symlink():
            return chosen.absolute()
        return chosen.resolve(strict=False)
    except OSError:
        return None


def to_portable(path: Path) -> str:
    """Store a path the way a track edit stores a portable id.

    Args:
        path: File or folder path.

    Returns:
        A home-relative path with forward slashes when the file is under
        the home directory, otherwise the absolute path.
    """
    resolved = path
    try:
        if not path.is_symlink():
            resolved = path.resolve(strict=False)
    except OSError:
        resolved = path
    try:
        return resolved.relative_to(Path.home()).as_posix()
    except ValueError:
        return str(resolved)


def _validate_filename(name: object) -> str:
    """Refuse a name that is a path rather than a single file name.

    Args:
        name: Submitted file name.

    Returns:
        The name.

    Raises:
        _Refuse: If the name is empty, a path, or ``.`` or ``..``.
    """
    if not isinstance(name, str):
        raise _Refuse("Use a file name without a folder.")
    if (
        not name
        or name != name.strip()
        or len(name) > _NAME_RE_MAX
        or name in {".", ".."}
        or "/" in name
        or "\\" in name
        or "\x00" in name
    ):
        raise _Refuse("Use a file name without a folder.")
    return name


def _contained(directory: Path, name: str) -> Path:
    """Join a file name onto a folder and refuse a path that escapes it.

    The name check and this check are separate. A name with no slash can
    still be a shortcut whose target is outside the folder.

    Args:
        directory: Real destination folder.
        name: A single file name that has already been validated.

    Returns:
        The destination path.

    Raises:
        _Refuse: If the folder or the result is a shortcut, or the
            resolved parent is not the folder.
    """
    if directory.is_symlink():
        raise _Refuse("Shortcuts are left alone.")
    base = directory.resolve()
    candidate = base / name
    if candidate.is_symlink():
        raise _Refuse("Shortcuts are left alone.")
    resolved = candidate.resolve(strict=False)
    if resolved.parent != base:
        raise _Refuse("Use a file name without a folder.")
    return resolved


def _as_path(value: object) -> Path:
    """Return a caller path after rejecting embedded nulls.

    Args:
        value: JSON value.

    Returns:
        A path.

    Raises:
        LibraryError: If the value is not a usable path string.
    """
    if not isinstance(value, str) or not value.strip() or "\x00" in value or len(value) > 4096:
        raise library.LibraryError("That request is not valid.")
    return Path(value)


def _path_list(value: object) -> list[str]:
    """Return a list of path strings.

    Args:
        value: JSON value.

    Returns:
        The strings.

    Raises:
        LibraryError: If the value is not a list of strings.
    """
    if value is None:
        return []
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise library.LibraryError("That request is not valid.")
    return list(value)


def _real_file(path: Path) -> Path:
    """Resolve a file the operation is allowed to change.

    Args:
        path: Caller path.

    Returns:
        The resolved file.

    Raises:
        _Refuse: If the path is missing, a shortcut, or protected.
    """
    if path.is_symlink():
        raise _Refuse("Shortcuts are left alone.")
    if not path.is_file():
        raise _Refuse("That file is not on disk.")
    resolved = path.resolve()
    _guard_target(resolved)
    return resolved


def _real_dir(path: Path) -> Path:
    """Resolve a folder the operation is allowed to use.

    Args:
        path: Caller path.

    Returns:
        The resolved folder.

    Raises:
        _Refuse: If the path is not a real folder or is protected.
    """
    if path.is_symlink():
        raise _Refuse("Shortcuts are left alone.")
    if not path.is_dir():
        raise _Refuse("Choose a folder.")
    resolved = path.resolve()
    if _inside_backups(resolved) or resolved in _database_files():
        raise _Refuse("The library backup cannot be changed from here.")
    return resolved


def _guard_target(path: Path) -> None:
    """Refuse the database files and anything inside the backup folder.

    Args:
        path: Resolved path.

    Raises:
        _Refuse: If the path is protected. A sibling of the backup folder
            is not protected.
    """
    if path in _database_files() or _inside_backups(path):
        raise _Refuse("The library backup cannot be changed from here.")


def _guard_tree(path: Path) -> None:
    """Refuse moving the library folder, the home directory, or a filesystem root.

    Args:
        path: Folder the user asked to move.

    Raises:
        _Refuse: If the folder is too broad.
    """
    root = Path(library.MASTER).resolve().parent
    home = Path.home().resolve()
    if path == root or path in root.parents or path == home or path == Path(path.anchor):
        raise _Refuse("That folder is too large to move from here.")


def _inside_backups(path: Path) -> bool:
    """Return whether a path is the backup folder or inside it.

    Args:
        path: Resolved path.

    Returns:
        True for ``Library/Backups`` and its children. A sibling such as
        ``Library/Backups-extra`` is outside.
    """
    backups = _backups()
    return path == backups or backups in path.parents


def _database_files() -> set[Path]:
    """Return the database files this tool must not move or delete.

    Returns:
        The master database, its sidecars, and ``root.sqlite``.
    """
    master = Path(library.MASTER).resolve()
    parent = master.parent
    return {
        master,
        parent / "root.sqlite",
        parent / "master.sqlite-wal",
        parent / "master.sqlite-shm",
        Path(str(master) + "-wal"),
        Path(str(master) + "-shm"),
    }


def _iter_files(root: Path) -> list[Path]:
    """List files under a folder and refuse any shortcut.

    Args:
        root: Folder to walk. Shortcuts are not followed.

    Returns:
        File paths.

    Raises:
        _Refuse: If a shortcut is inside the folder or the tree is too large.
    """
    found: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        current = Path(dirpath)
        if current != root and current.is_symlink():
            raise _Refuse("Shortcuts are left alone.")
        for name in dirnames:
            if (current / name).is_symlink():
                raise _Refuse("Shortcuts are left alone.")
        for name in filenames:
            file = current / name
            if file.is_symlink():
                raise _Refuse("Shortcuts are left alone.")
            found.append(file)
            if len(found) > _TREE_CAP:
                raise _Refuse("Choose a smaller folder.")
    return found


def _same_file(left: Path, right: Path) -> bool:
    """Return whether two paths are the same directory entry.

    Args:
        left: First path.
        right: Second path.

    Returns:
        True when both exist and share an inode.
    """
    try:
        return left.exists() and right.exists() and os.path.samefile(left, right)
    except OSError:
        return False


def _asset_rows(conn: sqlite3.Connection, schema: str) -> list[dict[str, object]]:
    """Read the asset columns a file change needs.

    Args:
        conn: Database connection.
        schema: Schema name.

    Returns:
        One dict per asset row.
    """
    columns = _table_columns(conn, schema, "asset")
    wanted = ["id", "portable_id"]
    for name in ("file_name", "name", "artist", "location_id", "external_id"):
        if name in columns:
            wanted.append(name)
    rows = conn.execute(
        f"SELECT {', '.join(_q(name) for name in wanted)} FROM {_q(schema)}.asset"
    ).fetchall()
    copied: list[dict[str, object]] = []
    for row in rows:
        item: dict[str, object] = {}
        for name in wanted:
            item[name] = row[name]
        copied.append(item)
    return copied


def _assets_at(rows: list[dict[str, object]], path: Path) -> list[dict[str, object]]:
    """Return assets whose stored path is this file.

    Args:
        rows: Asset dicts.
        path: Resolved file path.

    Returns:
        Matching rows.
    """
    found = []
    for row in rows:
        stored = row.get("portable_id")
        resolved = resolve_stored(stored if isinstance(stored, str) else "")
        if resolved == path:
            found.append(row)
    return found


def _assets_under(
    rows: list[dict[str, object]], root: Path
) -> list[tuple[dict[str, object], Path]]:
    """Return assets stored inside a folder.

    Args:
        rows: Asset dicts.
        root: Folder being moved.

    Returns:
        Pairs of the asset row and its resolved path.
    """
    found: list[tuple[dict[str, object], Path]] = []
    for row in rows:
        stored = row.get("portable_id")
        resolved = resolve_stored(stored if isinstance(stored, str) else "")
        if resolved is not None and (resolved == root or root in resolved.parents):
            found.append((row, resolved))
    return found


def _bump_revision(conn: sqlite3.Connection, schema: str) -> int | None:
    """Advance one database's serato revision.

    Args:
        conn: Write connection.
        schema: Schema whose ``serato`` table should move forward.

    Returns:
        The new revision, or None when that table is absent.
    """
    if not _has(conn, schema, "serato"):
        return None
    columns = _table_columns(conn, schema, "serato")
    if "revision" not in columns:
        return None
    row = conn.execute(f"SELECT revision FROM {_q(schema)}.serato").fetchone()
    current = int(row[0]) if row is not None and row[0] is not None else 0
    revision = max(current + 1, int(time.time()))
    conn.execute(f"UPDATE {_q(schema)}.serato SET revision = ?", (revision,))
    return revision


def _change_for(
    source: Path,
    dest: Path,
    rows: list[dict[str, object]],
    missing: bool,
    conn: sqlite3.Connection | None = None,
    matched: list[dict[str, object]] | None = None,
) -> FileChange:
    """Build one library change for a file.

    Args:
        source: Current path.
        dest: New path.
        rows: Asset rows to search when ``matched`` is not given.
        missing: True when the source file is not on disk.
        conn: Read connection used to name crates.
        matched: Asset rows the caller already chose.

    Returns:
        The change, including crate names when ``conn`` is open.
    """
    chosen = matched if matched is not None else _assets_at(rows, source)
    asset_ids = tuple(int(row["id"]) for row in chosen)
    crates: tuple[str, ...] = ()
    spaces: tuple[str, ...] = ()
    if conn is not None and asset_ids:
        crates, spaces = _membership(conn, list(asset_ids))
    return FileChange(
        source=source,
        dest=dest,
        asset_ids=asset_ids,
        external=_externals(chosen),
        crates=crates,
        spaces=spaces,
        missing=missing,
    )


def _externals(rows: list[dict[str, object]]) -> tuple[tuple[int, int], ...]:
    """Collect location and external ids.

    Args:
        rows: Asset dicts.

    Returns:
        Pairs used to update the mirrored database.
    """
    found: list[tuple[int, int]] = []
    for row in rows:
        location_id = row.get("location_id")
        external_id = row.get("external_id")
        if location_id is None or external_id is None:
            continue
        if isinstance(location_id, bool) or isinstance(external_id, bool):
            continue
        if isinstance(location_id, int) and isinstance(external_id, int):
            found.append((location_id, external_id))
    return tuple(found)


def _membership(
    conn: sqlite3.Connection, asset_ids: list[int]
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """List crate and space names for a set of assets.

    Args:
        conn: Read connection.
        asset_ids: Asset ids.

    Returns:
        Crate display names and space names.
    """
    crates: list[str] = []
    spaces: list[str] = []
    for asset_id in asset_ids:
        for label in _crate_names(conn, asset_id):
            if label not in crates:
                crates.append(label)
        for label in _space_names(conn, asset_id):
            if label not in spaces:
                spaces.append(label)
    return tuple(crates), tuple(spaces)


def _crate_names(conn: sqlite3.Connection, asset_id: int) -> list[str]:
    """Return crate names that contain one asset.

    Args:
        conn: Read connection.
        asset_id: Asset id.

    Returns:
        Display names. A schema without the membership tables returns an
        empty list.
    """
    names: list[str] = []
    queries = (
        """
        SELECT c.name FROM container c
        JOIN location_container lc ON lc.container_id = c.id
        JOIN container_asset ca ON ca.location_container_id = lc.id
        WHERE ca.asset_id = ?
        """,
        """
        SELECT c.name FROM container c
        JOIN container_asset ca ON ca.container_id = c.id
        WHERE ca.asset_id = ?
        """,
    )
    for sql in queries:
        try:
            for row in conn.execute(sql, (asset_id,)).fetchall():
                raw = row["name"]
                if isinstance(raw, str) and raw:
                    label = library.display_name(raw)
                    if label and label not in names:
                        names.append(label)
        except sqlite3.OperationalError:
            continue
    return names


def _space_names(conn: sqlite3.Connection, asset_id: int) -> list[str]:
    """Return space names that contain one asset.

    Args:
        conn: Read connection.
        asset_id: Asset id.

    Returns:
        Space names.
    """
    try:
        rows = conn.execute(
            """
            SELECT s.name FROM space s
            JOIN space_asset sa ON sa.space_id = s.id
            WHERE sa.asset_id = ?
            """,
            (asset_id,),
        ).fetchall()
    except sqlite3.OperationalError:
        return []
    return [row["name"] for row in rows if isinstance(row["name"], str) and row["name"]]


def _has(conn: sqlite3.Connection, schema: str, table: str) -> bool:
    """Return whether a table exists.

    Args:
        conn: Database connection.
        schema: Schema name.
        table: Table name.

    Returns:
        True when ``sqlite_master`` lists the table.
    """
    row = conn.execute(
        f"SELECT 1 FROM {_q(schema)}.sqlite_master WHERE type = 'table' AND name = ?",
        (table,),
    ).fetchone()
    return row is not None


def _tables(conn: sqlite3.Connection, schema: str) -> list[str]:
    """List ordinary tables in one schema.

    Args:
        conn: Database connection.
        schema: Schema name.

    Returns:
        Table names that are safe to quote. Internal tables are skipped.
    """
    rows = conn.execute(
        f"SELECT name FROM {_q(schema)}.sqlite_master WHERE type = 'table'"
    ).fetchall()
    names: list[str] = []
    for row in rows:
        name = row[0]
        if not isinstance(name, str) or name in _SKIP_TABLES or name.startswith("sqlite_"):
            continue
        if _ident(name):
            names.append(name)
    return names


def _table_columns(conn: sqlite3.Connection, schema: str, table: str) -> set[str]:
    """Return column names for one table.

    Args:
        conn: Database connection.
        schema: Schema name.
        table: Table name.

    Returns:
        Column names.
    """
    rows = conn.execute(f"PRAGMA {_q(schema)}.table_info({_q(table)})").fetchall()
    return {str(row[1]) for row in rows}


def _primary_key(conn: sqlite3.Connection, schema: str, table: str) -> list[str]:
    """Return the primary key columns, or rowid.

    Args:
        conn: Database connection.
        schema: Schema name.
        table: Table name.

    Returns:
        Column names that identify one row. Empty when the table has no
        usable key.
    """
    rows = conn.execute(f"PRAGMA {_q(schema)}.table_info({_q(table)})").fetchall()
    keyed = sorted((int(row[5]), str(row[1])) for row in rows if int(row[5]) > 0)
    if keyed:
        return [name for _, name in keyed]
    try:
        conn.execute(f"SELECT rowid FROM {_q(schema)}.{_q(table)} LIMIT 0")
    except sqlite3.OperationalError:
        return []
    return ["rowid"]


def _notnull(conn: sqlite3.Connection, schema: str, table: str, column: str) -> bool:
    """Return whether a column is declared NOT NULL.

    Args:
        conn: Database connection.
        schema: Schema name.
        table: Table name.
        column: Column name.

    Returns:
        True when the column cannot store NULL.
    """
    rows = conn.execute(f"PRAGMA {_q(schema)}.table_info({_q(table)})").fetchall()
    for row in rows:
        if str(row[1]) == column:
            return bool(row[3])
    return False


def _is_path_column(name: str) -> bool:
    """Return whether a column stores a file path.

    Args:
        name: Column name from the database.

    Returns:
        True for portable ids, file paths, and columns that end in those.
        File names are not paths; they are updated with the row that owns
        the portable id.
    """
    lowered = name.lower()
    if lowered in {"portable_id", "video_portable_id", "file_path", "filepath", "path"}:
        return True
    return lowered.endswith("_path") or lowered.endswith("_portable_id")


def _q(name: str) -> str:
    """Quote a SQL identifier this module generated or checked.

    Args:
        name: Schema, table, or column name.

    Returns:
        The quoted identifier.

    Raises:
        LibraryError: If the name is not a plain identifier.
    """
    if not _ident(name):
        raise library.LibraryError("The library table could not be updated.")
    return '"' + name + '"'


def _ident(name: str) -> bool:
    """Return whether a name is a safe SQL identifier.

    Args:
        name: Candidate identifier.

    Returns:
        True for an ASCII letter or underscore followed by letters, digits,
        or underscores.
    """
    if not name:
        return False
    first = name[0]
    if not (first == "_" or "A" <= first <= "Z" or "a" <= first <= "z"):
        return False
    return all(char == "_" or "A" <= char <= "Z" or "a" <= char <= "z" or "0" <= char <= "9" for char in name[1:])
