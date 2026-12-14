"""Content-addressed snapshots of a Serato library.

A snapshot stores the master database, each drive's ``_Serato_`` crates and
``database V2``, and the Serato frames inside audio files (Markers2, BeatGrid,
Autotags). Blob names are the SHA-256 of their bytes, and every read checks
that hash. Nothing in the store is deleted because of age.

``Export Backups`` and ``Lexicon`` inside ``_Serato_`` are never listed,
read, snapshotted, or restored. Lexicon keeps its own zip files there.
A change Lexicon makes to the Serato files outside that folder is an outside
change: the snapshot is taken after the write, the log names Lexicon when
that can be inferred, and undo restores the previous snapshot.

Probed Serato 5.0.0, 5.1.0, and 5.2.0 writes and restores run when Protect
Library is off. Protect Library is the plist key ``library_protect`` (1 on,
0 off). A missing or unreadable value is unknown and blocks. 5.1.0 and 5.2.0
also stay read-only when ``master.sqlite`` ``user_version`` is not 203, the
value recorded from copied 5.1.0 and 5.2.0 libraries. An unlisted dotted
version is unknown
and blocks. A listed version with no recorded probe stays read-only. Lucid and Flexible beatgrid storage has no confirmed
layout, so it is not parsed or written. Pioneer ``export.pdb`` is not a
Serato file and is not parsed. Crate and database writes do not
touch those bytes. Snapshots stay available. A restore also refuses while
a Serato DJ process is running.

Restoring writes a snapshot first, so the restore itself can be undone.
A snapshot whose tracks are not in this library stops before that snapshot
until a second confirm. Fewer than one matching track in a hundred is named
and does not stop.
Serato 4 and 5 delete a ``.crate`` or ``.scrate`` the database has never
heard of the next time they launch. After the crate files are put back,
restore registers those files through the same write guards as a crate
edit, without a second snapshot while the restore journal is open.
After the files are replaced, the restore checks them again. When no
crate was registered, the database files are compared by byte hash.
When crates were registered, row counts are compared: the snapshot's
rows plus exactly those crates. That read copies the database and its
WAL and opens the copy with ``mode=ro`` and ``query_only``, so the live
file, ``-wal``, and ``-shm`` stay unchanged. Indexes, triggers, views,
and ``PRAGMA integrity_check`` must match, and in the ``serato`` table
only ``revision`` may change. A crate whose snapshot copy could not be
read is left out of the file check and reported as skipped. A mismatch
puts the pre-restore snapshot back. ``plan`` reports crate, track, cue,
and grid differences, including crates that registration will write,
and writes nothing. When Serato analyzes Spotify tracks, the outside-change
record says how many. ``plan`` leaves that BPM, key, beatgrid, and waveform
out of the shown diff until ``include_analysis`` is true. A cue or a crate
change stays listed. Confirm restores the database, crates, and cue
frames unless the request names a smaller set. A saved key is stored only
when the snapshot was asked to include it, and it is restored only when
that part is chosen. A saved key is copied into ``secrets.json`` inside
that snapshot only when asked. The manifest records a hash of those bytes
and not the key. Receipts and restore notes sit beside settings, not in
the snapshot store. Restore does not write the note file.
"""

from __future__ import annotations

import csv
import hashlib
import hmac
import io
import json
import os
import plistlib
import re
import secrets
import shutil
import sqlite3
import struct
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol, TypedDict

import app_env
import app_log
import error_codes
import serato_logs
import serato_schema
import snapshot_frames
from serato_web.completeness import (
    LEGACY_STATUS,
    CompletenessError,
    backup_status,
    is_complete,
    verify_legacy_backup,
    write_complete_marker,
)

FORMAT = 1
# Bump only when the on-disk shape of a crateCraft write changes.
# The first number a library sees is recorded and does not snapshot.
WRITE_FORMAT = 1
EXCLUDED_DIRS = frozenset({"Export Backups", "Lexicon"})
_EXCLUDED_FOLDED = frozenset(name.casefold() for name in EXCLUDED_DIRS)
# Audio Serato stores under ``_Serato_``. A plain backup copies crates and
# ``database V2``, not these folders. Snapshots do not use this set.
BACKUP_SKIP_DIRS = frozenset({"Recording", "DJ Sessions"})
_BACKUP_SKIP_FOLDED = _EXCLUDED_FOLDED | frozenset(name.casefold() for name in BACKUP_SKIP_DIRS)
FRAME_KINDS = snapshot_frames.FRAME_KINDS
TRIGGERS = frozenset({
    "manual",
    "before-write",
    "before-restore",
    "external-change",
    "version-change",
    "app-upgrade",
    "format-upgrade",
})
AUDIO_SUFFIXES = {".mp3", ".flac", ".m4a", ".aiff", ".aif"}
# Serato 5 Lucid and Flexible beatgrids have no confirmed on-disk format.
# Crate and database writes do not use this flag. Do not invent a layout.
LUCID_BEATGRID_VERIFIED = False
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,200}$")
_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
_VERSION_RE = re.compile(r"^[0-9]+(?:\.[0-9]+)*$")
_JOURNAL_NAME = "restore-journal.json"
_KEY_NAME = "manifest.key"
_SECRETS_NAME = "secrets.json"
_RECEIPTS_NAME = "restore-receipts"
_FEEDBACK_NAME = "restore-feedback.json"
_LIBRARY_PARTS = frozenset({"database", "drives", "frames"})
_RESTORE_PARTS = _LIBRARY_PARTS | frozenset({"secrets"})
_NOTE_LIMIT = 500
_MAX_FILE = 512 * 1024 * 1024
_LEXICON_WINDOW = 3.0

SERATO_RUNNING_MESSAGE = (
    "Quit Serato DJ Pro before restoring. Serato DJ is still running, "
    "so nothing was restored."
)
CRATE_NOT_IN_BACKUP = "That crate is not in this backup."
CRATE_RESTORE_MISMATCH = "The restored crate did not match the backup."
APP_UPGRADE_WRITE_BLOCK = (
    "A snapshot before this crateCraft update could not be saved. "
    "Library writes stay off until that snapshot succeeds."
)
SNAPSHOT_HELD = "This backup is held. Release the hold before pruning it."
SNAPSHOT_LABEL_NEWLINE = "A backup label cannot contain a new line."
_LABEL_LIMIT = 80
EXACT_REWIND_CONFIRM = "Confirm exact rewind before it is saved."
KEEP_COLLISION = "That later crate could not be kept."
KEEP_UNREADABLE = "Later crates could not be read. Nothing was restored."
CUE_NOT_KEPT = "Cue edits were not kept. No preimage for that edit."
# Fewer than one matching track in a hundred is low. One in a hundred is not.
OVERLAP_LOW_RATIO = 0.01
OVERLAP_FOREIGN = "This backup looks like it's from a different library or drive"
_KEEP_TABLES = ("container", "asset", "container_asset")
_PORTABLE_SQL = """
SELECT asset.portable_id
FROM asset
JOIN space_asset ON space_asset.asset_id = asset.id
JOIN space ON space.id = space_asset.space_id
WHERE space.name = ?
"""
_UNIX_SECONDS = 1_000_000_000
_UNIX_MILLIS = 10_000_000_000

_library_write_block: str | None = None
_library_write_block_code: str | None = None
_library_write_block_params: dict[str, str] | None = None

_stores: dict[str, SnapshotStore] = {}
_watch: FolderWatch | None = None
_LOAD_FINGERPRINTS: dict[str, str] = {}
_ALLOW_FORCE = False

LIBRARY_CHANGED = (
    "The library files changed on disk since they were loaded. "
    "Confirm to write anyway."
)


class SnapshotError(Exception):
    """Raised when a snapshot cannot be saved or read.

    Attributes:
        message: Text safe to show. It does not include a file path.
        status: HTTP status for the failure.
    """

    def __init__(self, message: str, status: int = 400):
        """Store the message and status.

        Args:
            message: Text safe to show.
            status: HTTP status. Defaults to 400.
        """
        super().__init__(message)
        self.message = message
        self.status = status


@dataclass
class RestoreFault:
    """A test seam for one restore.

    Production leaves this unset. ``after_apply`` runs after the snapshot
    files are written and before they are hashed again. ``before_apply``
    runs after the manifest is accepted and before any file is replaced.
    """

    after_apply: Callable[[], None] | None = None
    before_apply: Callable[[str], None] | None = None


class SnapshotBlocked(SnapshotError):
    """Raised when a restore or write is refused before anything changes."""

    def __init__(self, message: str):
        """Store a refusal that must not be retried with a force flag.

        Args:
            message: The reason the operation was refused.
        """
        super().__init__(message, 409)


class SnapshotInfo(TypedDict):
    """One row in the snapshot list."""

    id: str
    created: str
    trigger: str
    reason: str
    source: str | None
    serato_version: str
    serato_build: str
    unavailable_drives: list[str]
    integrity: str
    touched: list[str]
    label: str
    held: bool
    contains_secrets: bool


class CrateView(TypedDict):
    """One crate, or the track list from database V2."""

    drive_id: str
    drive_label: str
    present: bool
    name: str
    path: str
    source: str
    tracks: list[str]


class CueTrackView(TypedDict):
    """Parsed Markers2 data for one audio file."""

    path: str
    drive_id: str
    present: bool
    sha256: str
    cues: list[dict[str, object]]
    loops: list[dict[str, object]]
    flips: list[dict[str, object]]


class GridTrackView(TypedDict):
    """Parsed BeatGrid data for one audio file."""

    path: str
    drive_id: str
    present: bool
    sha256: str
    markers: list[dict[str, object]]


class TagView(TypedDict):
    """One Autotags frame. The bytes are not parsed into a guessed layout."""

    path: str
    drive_id: str
    present: bool
    kind: str
    sha256: str
    size: int


class SnapshotContents(TypedDict):
    """What ``SnapshotReader.load`` returns for one snapshot."""

    info: SnapshotInfo
    crates: list[CrateView]
    cues: list[CueTrackView]
    grids: list[GridTrackView]
    tags: list[TagView]


class SnapshotReader(Protocol):
    """Read-only snapshot access for a later gig check.

    ``list_snapshots`` returns the newest snapshot first. ``load`` returns
    crates, cues, grids, and autotags. Neither method writes.
    """

    def list_snapshots(self) -> Sequence[SnapshotInfo]:
        """Return stored snapshots, newest first."""

    def load(self, snapshot_id: str) -> SnapshotContents:
        """Return crates, cues, grids, and tags for one snapshot.

        Args:
            snapshot_id: Id from ``list_snapshots``.
        """


@dataclass(frozen=True)
class DriveSpec:
    """One drive the snapshot should cover.

    ``serato_root`` is the ``_Serato_`` directory. ``music_root`` is the
    folder whose tracks that database points at. A missing drive has
    ``present`` false and both roots None.
    """

    drive_id: str
    label: str
    serato_root: Path | None
    music_root: Path | None
    role: str = "external"
    present: bool = True


@dataclass(frozen=True)
class SeratoInstall:
    """Version, build, and Protect Library as read from this machine."""

    version: str
    build: str
    protect: str


@dataclass(frozen=True)
class CodedNotice:
    """An English refusal plus the catalog code that translates it.

    ``code`` is None when the sentence has no translation yet. ``params``
    fills ``{name}`` placeholders in ``error.<code>``.
    """

    text: str
    code: str | None = None
    params: dict[str, str] | None = None


def read_install() -> SeratoInstall:
    """Read the Serato app version and Protect Library.

    A relocated test library does not read the machine's real app or
    preferences unless ``CRATECRAFT_APP_INFO`` or
    ``CRATECRAFT_PREFERENCES`` is set (or the older ``SERATO_LIBRARY_`` names). An unreadable file becomes
    ``unknown`` and does not raise.

    Returns:
        Version, build, and ``on``, ``off``, or ``unknown``.
    """
    version, build = _read_version()
    protect = _read_protect() if _is_serato_5(version) else "unknown"
    return SeratoInstall(version, build, protect)


def write_block_notice(install: SeratoInstall | None = None) -> CodedNotice | None:
    """Return why a library cannot be written or restored.

    An unknown version blocks. So does an unreadable version plist, because
    that is stored as unknown. That notice carries ``serato_version_unknown``
    and the build, so the page can translate it. A session log that does not
    name a dotted version uses that same notice. A listed version whose
    schema has not been probed blocks with ``serato_version_unprobed``.
    Probed Serato 5.0.0, 5.1.0, and 5.2.0 block when Protect Library is on or
    unknown. 5.1.0 and 5.2.0 also block when the library header
    ``user_version`` is not 203. Protect Library off allows crate and
    database writes through the same verify-and-rollback path as Serato 4.
    Those sentences stay English. An explicit ``install`` is judged on its
    own. It does not read the session logs or the library header.

    Args:
        install: Version to judge. None reads the install and the session logs.

    Returns:
        The refusal, or None when a probed Serato 4, or probed 5.0.0,
        5.1.0, or 5.2.0 with Protect Library off and a matching
        ``user_version``, may be written. An explicit install does not read
        ``user_version``.
    """
    notice, _generation = library_gate(install)
    return notice


def library_gate(
    install: SeratoInstall | None = None,
    *,
    check_schema: bool | None = None,
) -> tuple[CodedNotice | None, dict[str, object]]:
    """Decide the write gate and the generation the page shows.

    Session logs are read only when ``install`` is None. A missing or empty
    log folder leaves the installed version in place. The log can only make
    the gate stricter. An installed version that is not a dotted number stays
    ``serato_version_unknown`` no matter what the log says. Probed Serato
    5.0.0, 5.1.0, and 5.2.0, from the log or from the installed app, write
    when Protect Library is off. 5.1.0 and 5.2.0 also need ``user_version``
    203 when this call reads the library. A log that names a database other
    than this ``master.sqlite`` refuses a write.

    Args:
        install: Version to judge. None reads the install and the logs.
        check_schema: When True, a probed version with a recorded
            ``user_version`` must match the library header. None uses True
            when ``install`` is None, so an explicit install does not read
            the database.

    Returns:
        The refusal, or None, and the ``generation`` object for ``status``.
    """
    if check_schema is None:
        check_schema = install is None
    base = install if install is not None else read_install()
    read = serato_logs.LogRead.missing() if install is not None else serato_logs.read_session_log()
    generation = _generation(base, read)
    return _notice_for(base, generation, check_schema=check_schema), generation


def _generation(base: SeratoInstall, read: serato_logs.LogRead) -> dict[str, object]:
    """Build the generation object from the install and one log read.

    Args:
        base: Installed Serato version.
        read: Session-log read. Missing means the logs were not used.

    Returns:
        The ``generation`` fields ``status`` sends to the page.
    """
    if read.state == "missing":
        return _generation_row(
            base.version,
            base.build,
            "",
            "",
            "",
            None,
            False,
            None,
            "fallback",
            "fallback",
            base.version,
        )
    # A log must not unlock writes. An unreadable install stays unknown
    # even when the log names Serato 4, with or without a [Library] line.
    if _parsed_version(base.version) is None:
        confirmed = _log_confirms(read)
        return _generation_row(
            "unknown",
            base.build or "unknown",
            read.newest_version,
            read.database,
            read.log_name,
            read.mounted,
            False,
            confirmed,
            "log" if read.database else "version",
            "installUnknown",
            base.version,
        )
    version = read.version
    build = read.build or "unknown"
    reason = "unknown" if read.state == "unknown" else ("log" if read.database else "version")
    if read.downgrade and _is_serato_5(version):
        reason = "downgrade"
    elif _is_serato_5(base.version) and not _is_serato_5(version):
        version = base.version
        build = base.build
        reason = "installed"
    elif read.state == "unknown":
        version = "unknown"
        build = "unknown"
        reason = "unknown"
    confirmed = _log_confirms(read)
    if reason not in {"downgrade", "installed", "unknown"}:
        if read.mounted is False:
            reason = "unmounted"
        elif read.database and confirmed is False:
            reason = "mismatch"
        elif read.database:
            reason = "log"
        else:
            reason = "version"
    return _generation_row(
        version,
        build,
        read.newest_version,
        read.database,
        read.log_name,
        read.mounted,
        read.downgrade,
        confirmed,
        "log" if read.database else "version",
        reason,
        base.version,
    )


def _log_confirms(read: serato_logs.LogRead) -> bool | None:
    """Return whether the logged database is the open master file.

    Args:
        read: Session-log read.

    Returns:
        None when the log names no database. True or False otherwise.
    """
    if not read.database:
        return None
    import library

    return serato_logs.confirms_library(read.database_path, read.database, Path(library.MASTER))


def _generation_row(
    version: str,
    build: str,
    newest: str,
    database: str,
    log_name: str,
    mounted: bool | None,
    downgrade: bool,
    confirmed: bool | None,
    source: str,
    reason: str,
    install_version: str,
) -> dict[str, object]:
    """Return one generation object with the keys the page reads.

    Args:
        version: Version the write gate uses.
        build: Build that goes with ``version``.
        newest: Version in the newest log, or empty.
        database: ``master.sqlite``, ``database V2``, or empty.
        log_name: Log file name, or empty.
        mounted: Whether an external volume is connected.
        downgrade: True when an older log is Serato 5 and the newest is not.
        confirmed: Whether the logged path is this master file.
        source: ``log``, ``version``, or ``fallback``.
        reason: Which sentence the page shows.
        install_version: Version read from the installed app.

    Returns:
        A JSON-ready dict.
    """
    kind = _generation_kind(version)
    return {
        "kind": kind,
        "source": source,
        "version": version or "unknown",
        "build": build or "unknown",
        "newest_version": newest,
        "database": database,
        "log_name": Path(log_name).name if log_name else "",
        "mounted": mounted,
        "downgrade": downgrade,
        "confirmed": confirmed,
        "reason": reason,
        "install_version": install_version or "unknown",
    }


def _generation_kind(version: str) -> str:
    """Return the generation name for a version string.

    Args:
        version: A dotted version, or ``unknown``.

    Returns:
        ``serato5``, ``serato4``, ``legacy``, or ``unknown``.
    """
    parsed = _parsed_version(version)
    if parsed is None:
        return "unknown"
    if parsed[0] >= 5:
        return "serato5"
    if parsed[0] == 4:
        return "serato4"
    return "legacy"


def _notice_for(
    base: SeratoInstall,
    generation: dict[str, object],
    *,
    check_schema: bool = False,
) -> CodedNotice | None:
    """Return the write refusal for one generation.

    Args:
        base: Installed version, used for Protect Library on Serato 5.
        generation: Object from :func:`_generation`.
        check_schema: When True, compare the library header with the probed
            ``user_version`` for this version.

    Returns:
        The refusal, or None when a probed Serato may be written and the log
        names this library file. Probed Serato 5.0.0, 5.1.0, and 5.2.0 also
        need Protect Library off. 5.1.0 and 5.2.0 need ``user_version`` 203
        when ``check_schema`` is True.
    """
    version = str(generation.get("version") or "unknown")
    build = str(generation.get("build") or "unknown")
    parsed = _parsed_version(version)
    kind = _write_gate_kind(version)
    if kind == "unknown" or parsed is None:
        params = {"build": build}
        return CodedNotice(
            error_codes.render("serato_version_unknown", params),
            "serato_version_unknown",
            params,
        )
    if kind == "unprobed":
        params = {"version": version, "build": build}
        return CodedNotice(
            error_codes.render("serato_version_unprobed", params),
            "serato_version_unprobed",
            params,
        )
    if check_schema:
        schema = _schema_notice(version, build)
        if schema is not None:
            return schema
    if parsed[0] >= 5:
        protect = base.protect if _is_serato_5(base.version) else _read_protect()
        notice = _serato5_notice(SeratoInstall(version, build, protect))
        if notice is not None:
            return notice
    database = str(generation.get("database") or "")
    confirmed = generation.get("confirmed")
    mounted = generation.get("mounted")
    if database and (confirmed is False or mounted is False):
        params = {"database": database}
        return CodedNotice(
            error_codes.render("library_log_unconfirmed", params),
            "library_log_unconfirmed",
            params,
        )
    return None


def _schema_notice(version: str, build: str) -> CodedNotice | None:
    """Return a refusal when the library header is not the probed schema.

    Args:
        version: Dotted Serato version the write gate is using.
        build: Build that goes with ``version``.

    Returns:
        None when this version has no recorded ``user_version``, when the
        library file is missing, or when the header matches. A file that is
        not a SQLite database, and a header with a different number, refuse
        the write. The check reads 64 bytes and does not open the database.
    """
    expected = serato_schema.PROBED_USER_VERSIONS.get(version)
    if expected is None:
        return None
    import library

    path = Path(library.MASTER)
    try:
        exists = path.is_file()
    except OSError:
        exists = True
    if not exists:
        return None
    found = serato_schema.read_user_version(path)
    if found == expected:
        return None
    if found is None:
        params = {"version": version, "build": build, "expected": str(expected)}
        return CodedNotice(
            error_codes.render("serato_schema_unreadable", params),
            "serato_schema_unreadable",
            params,
        )
    params = {
        "version": version,
        "build": build,
        "expected": str(expected),
        "found": str(found),
    }
    return CodedNotice(
        error_codes.render("serato_schema_mismatch", params),
        "serato_schema_mismatch",
        params,
    )


def _serato5_notice(chosen: SeratoInstall) -> CodedNotice | None:
    """Return the Serato 5 write refusal when Protect Library is not off.

    Args:
        chosen: Version, build, and Protect Library.

    Returns:
        The refusal, or None when Protect Library is off. Lucid beatgrid
        storage is still not parsed.
    """
    if chosen.protect == "off":
        return None
    if chosen.protect == "on":
        protect = "Protect Library is on (library_protect is 1)."
    else:
        protect = "Protect Library is unknown because library_protect could not be read."
    return CodedNotice(
        f"Serato {chosen.version} (build {chosen.build}): writes and restores are off. "
        f"{protect} "
        "Turn Protect Library off in Serato DJ Pro before this app can save crates or restore. "
        "Snapshots can still be taken and read."
    )


def write_block_message(install: SeratoInstall | None = None) -> str | None:
    """Return the English text of :func:`write_block_notice`.

    Args:
        install: Version to judge. None reads the install on this machine.

    Returns:
        The refusal sentence, or None when a write is allowed.
    """
    notice = write_block_notice(install)
    return None if notice is None else notice.text


def block_library_writes(
    message: str,
    *,
    code: str | None = None,
    params: Mapping[str, str] | None = None,
) -> None:
    """Refuse later library writes in this process.

    This is not the Serato Protect Library gate. :func:`write_block_notice`
    is unchanged. The block lasts until this process exits, or until
    :func:`clear_library_write_block`. A call that omits ``code`` clears
    any code left by an earlier block.

    Args:
        message: Sentence ``library.begin_write`` raises. A blank message
            is refused.
        code: Catalog key for a parameterized sentence. None keeps the
            English text as sent.
        params: Placeholder values for ``code``.

    Raises:
        ValueError: If ``message`` is empty.
    """
    global _library_write_block, _library_write_block_code, _library_write_block_params
    text = message.strip()
    if not text:
        raise ValueError("A write block needs a message.")
    _library_write_block = text
    _library_write_block_code = code
    _library_write_block_params = None if params is None else dict(params)


def library_write_block() -> str | None:
    """Return the process-level write refusal, if one is set.

    Returns:
        The sentence from :func:`block_library_writes`, or None. This is
        not :func:`write_block_message`.
    """
    return _library_write_block


def library_write_block_notice() -> CodedNotice | None:
    """Return the process-level write refusal, including its catalog code.

    Returns:
        The sentence from :func:`block_library_writes` with ``code`` and
        ``params``, or None. This is not :func:`write_block_notice`.
    """
    if _library_write_block is None:
        return None
    return CodedNotice(
        _library_write_block,
        _library_write_block_code,
        None if _library_write_block_params is None else dict(_library_write_block_params),
    )


def clear_library_write_block() -> None:
    """Drop the process-level write refusal.

    Returns:
        None. A later ``begin_write`` is not refused by this gate.
    """
    global _library_write_block, _library_write_block_code, _library_write_block_params
    _library_write_block = None
    _library_write_block_code = None
    _library_write_block_params = None


def shown_write_block() -> CodedNotice | None:
    """Return the write refusal the page should show.

    A failed crateCraft update or write-format upgrade is shown ahead of
    the Serato version gate. When no process block is set, the version
    gate is returned.

    Returns:
        The process block, or :func:`write_block_notice`, or None.
    """
    upgrade = library_write_block_notice()
    if upgrade is not None:
        return upgrade
    return write_block_notice()


def detection_command(platform: str) -> list[str]:
    """Return the process-list command for an operating system.

    Args:
        platform: A ``sys.platform`` value.

    Returns:
        ``tasklist`` on Windows and ``ps`` on macOS and other systems.
    """
    if platform == "win32":
        return ["tasklist", "/FO", "CSV", "/NH"]
    return ["ps", "-ax", "-o", "comm="]


def serato_dj_running(runner: Callable[[list[str]], str] | None = None) -> bool:
    """Return whether a Serato DJ process is running.

    macOS uses ``ps``. Windows uses ``tasklist``. The command name must
    contain both ``serato`` and ``dj``. This process and a path that only
    contains ``serato-library`` do not count. A command failure, a non-zero
    exit, or a timeout is treated as running, so a restore stops. The result
    is not cached.

    Args:
        runner: Replacement for the process command. Tests pass one.

    Returns:
        True when Serato DJ is running, or when the process list could not
        be read.
    """
    command = detection_command(sys.platform)
    try:
        text = runner(command) if runner is not None else _run(command)
    except (OSError, subprocess.TimeoutExpired):
        return True
    if sys.platform == "win32":
        return _serato_in_tasklist(text)
    return _serato_in_ps(text)


def _serato_in_ps(text: str) -> bool:
    """Return whether ``ps`` output names Serato DJ.

    Args:
        text: ``ps -ax -o comm=`` output.

    Returns:
        True when a command basename is Serato DJ.
    """
    return any(_is_serato_dj_name(line) for line in text.splitlines())


def _serato_in_tasklist(text: str) -> bool:
    """Return whether ``tasklist`` output names Serato DJ.

    Args:
        text: ``tasklist /FO CSV /NH`` output.

    Returns:
        True when an image name is Serato DJ.
    """
    for row in csv.reader(io.StringIO(text)):
        if row and _is_serato_dj_name(row[0]):
            return True
    return False


def _is_serato_dj_name(command: str) -> bool:
    """Return whether a process command is Serato DJ.

    Args:
        command: A process command or image name.

    Returns:
        True when the base name contains ``serato`` and ``dj`` and is not
        this library app.
    """
    name = Path(command.strip()).name.lower()
    if "serato-library" in name or "serato_library" in name:
        return False
    return "serato" in name and "dj" in name


def parse_serato_bytes(data: bytes) -> list[str]:
    """Return track paths from a database V2 file or a crate file.

    Both files are a run of four-byte tags, a big-endian length, and that
    many bytes. In a crate, ``otrk`` holds a ``ptrk`` path. In
    ``database V2``, ``otrk`` holds a ``pfil`` path. Both are UTF-16-BE.
    The first non-empty path in an ``otrk`` is used, so a track is listed
    once. Serato 5.0 still writes this ``database V2`` layout.

    Args:
        data: File bytes.

    Returns:
        Track paths in file order. A short or unfamiliar file returns the
        paths it could parse.
    """
    tracks: list[str] = []
    for tag, body in _chunks(data):
        if tag == "ptrk":
            text = _utf16be(body)
            if text:
                tracks.append(text)
        elif tag == "otrk":
            text = _otrk_path(body)
            if text:
                tracks.append(text)
    return tracks


_TRACK_PATH_TAGS = ("ptrk", "pfil")
"""Path fields inside an ``otrk``: ``ptrk`` in a crate, ``pfil`` in ``database V2``."""


def _otrk_path(body: bytes, tags: tuple[str, ...] = _TRACK_PATH_TAGS) -> str:
    """Return the first non-empty path in one ``otrk``.

    Args:
        body: The ``otrk`` payload.
        tags: Path fields to accept. ``database V2`` rows pass only
            ``pfil`` so a crate is never read as a database.

    Returns:
        The first non-empty text among ``tags``, or an empty string. One
        track gives at most one path.
    """
    for inner, payload in _chunks(body):
        if inner in tags:
            text = _utf16be(payload)
            if text:
                return text
    return ""


_DATABASE_V2_FIELDS = {
    "tsng": "title",
    "tart": "artist",
    "talb": "album",
    "tbpm": "bpm",
    "ttyp": "type",
}


def parse_database_v2(data: bytes) -> list[dict[str, object]]:
    """Return track rows from a ``database V2`` file.

    ``database V2`` stores each track as an ``otrk`` whose ``pfil`` field
    is the path relative to the drive root, encoded as UTF-16-BE. The path
    comes from :func:`_otrk_path`, the same reader :func:`parse_serato_bytes`
    uses. Title, artist, album, BPM, and type are ``tsng``, ``tart``,
    ``talb``, ``tbpm``, and ``ttyp``. ``bmis`` is Serato's missing flag.

    Args:
        data: File bytes. Nothing is written.

    Returns:
        One dict per ``otrk`` that has a non-empty ``pfil``, in file
        order. Each has ``path`` and may have ``title``, ``artist``,
        ``album``, ``bpm``, ``type``, and ``serato_missing``. A truncated
        or unfamiliar file returns the rows it could parse.
    """
    rows: list[dict[str, object]] = []
    for tag, body in _chunks(data):
        if tag != "otrk":
            continue
        row: dict[str, object] = {}
        for inner, payload in _chunks(body):
            key = _DATABASE_V2_FIELDS.get(inner)
            if key is not None:
                row[key] = _utf16be(payload)
            elif inner == "bmis":
                row["serato_missing"] = payload[:1] == b"\x01"
        path = _otrk_path(body, ("pfil",))
        if path:
            row["path"] = path
            rows.append(row)
    return rows


def current_store() -> SnapshotStore:
    """Return the snapshot store for the library this process has open.

    Returns:
        A store next to ``library.MASTER``. One store is kept per path.
    """
    import library

    master = Path(library.MASTER).resolve()
    key = str(master)
    store = _stores.get(key)
    if store is None:
        store = SnapshotStore(master)
        _stores[key] = store
    return store


def remember_load() -> None:
    """Remember the current Serato file fingerprint as the loaded library.

    GET ``/api/library`` calls this so a later write can refuse when those
    files change on disk. A process that never loaded skips the compare.
    """
    store = current_store()
    _LOAD_FINGERPRINTS[str(store.master.resolve())] = store.fingerprint()


def rebase_load() -> None:
    """Treat the current files as the loaded library after our own write."""
    key = str(current_store().master.resolve())
    if key in _LOAD_FINGERPRINTS:
        _LOAD_FINGERPRINTS[key] = current_store().fingerprint()


@contextmanager
def allow_force(force: bool) -> Iterator[None]:
    """Allow one write past the load-fingerprint check.

    Args:
        force: True when the person confirmed writing over an outside change.

    Yields:
        None. The previous force flag is restored afterwards.
    """
    global _ALLOW_FORCE
    previous = _ALLOW_FORCE
    _ALLOW_FORCE = bool(force)
    try:
        yield
    finally:
        _ALLOW_FORCE = previous


def require_unchanged() -> None:
    """Refuse a write when the loaded fingerprint no longer matches.

    Raises:
        LibraryError: 409 ``library_changed`` when files hashed at load
            differ and the caller did not confirm. Skipped when nothing
            was loaded in this process for this library file.
    """
    import library

    if _ALLOW_FORCE:
        return
    store = current_store()
    saved = _LOAD_FINGERPRINTS.get(str(store.master.resolve()))
    if saved is None:
        return
    if store.fingerprint() != saved:
        raise library.LibraryError(LIBRARY_CHANGED, 409)


def record_touched(snapshot_id: str | None, files: Sequence[str]) -> None:
    """Store touched files on the before-write snapshot, if one is open.

    Args:
        snapshot_id: SnapshotStore id from ``take``, or None.
        files: Labels of files whose hash changed.
    """
    if not snapshot_id:
        return
    current_store().record_touched(snapshot_id, files)


def snapshot_before_write() -> None:
    """Save a snapshot before a library write.

    Raises:
        LibraryError: If the snapshot cannot be saved. Nothing in the
            library has been written yet.
    """
    import library

    try:
        info = current_store().take("before-write", "Before a library write.")
    except SnapshotError as exc:
        raise library.LibraryError(exc.message, exc.status) from exc
    import safe_write

    session = safe_write.current_session()
    if session is not None:
        session._content_id = info["id"]


@contextmanager
def own_writes() -> Iterator[SnapshotStore]:
    """Mark library changes as ours so the watcher does not treat them as outside.

    Yields:
        The current snapshot store. The watch fingerprint is refreshed when
        the outermost block ends.
    """
    store = current_store()
    store._depth += 1
    try:
        yield store
    finally:
        store._depth -= 1
        if store._depth == 0:
            try:
                store.rebase_fingerprint()
            except OSError:
                app_log.logger.exception("Snapshot watch could not refresh.")


class SnapshotStore:
    """Save, list, plan, and restore hash-checked snapshots for one library."""

    def __init__(self, master: Path, drives: Sequence[DriveSpec] | None = None, *, recover: bool = True):
        """Open the store beside a master database.

        Args:
            master: ``master.sqlite`` for this library.
            drives: Drives to snapshot. None discovers them, and a relocated
                library discovers none unless this list is passed.
            recover: Roll back an unfinished restore, and an unfinished
                library write from ``safe_write``, now. The read-only gig
                check passes False so opening the store cannot write.
        """
        self.master = Path(master)
        self.drives = None if drives is None else list(drives)
        self.root = self.master.resolve().parent / "Backups" / "snapshots"
        self.objects = self.root / "objects"
        self.manifests = self.root / "manifests"
        self.serato_running = serato_dj_running
        self.process_names: Callable[[], Sequence[str]] = default_process_names
        self.restore_fault: RestoreFault | None = None
        self._depth = 0
        if recover:
            self._recover_if_journal()
            self._recover_interrupted_write()

    def list_snapshots(self) -> list[SnapshotInfo]:
        """Return snapshots, newest first.

        Returns:
            Summary rows. A directory ``is_complete`` rejects is skipped,
            including a missing marker, a failed name, and a partial name.
            A manifest that is not JSON is skipped.
        """
        rows: list[SnapshotInfo] = []
        if not self.manifests.is_dir():
            return rows
        for path in self.manifests.iterdir():
            if not is_complete(path):
                continue
            try:
                manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError, UnicodeError):
                continue
            if isinstance(manifest, dict) and isinstance(manifest.get("id"), str) and _body_digest_matches(manifest, self._manifest_key()):
                rows.append(_info(manifest))
        rows.sort(key=lambda item: item["created"], reverse=True)
        return rows

    def record_touched(self, snapshot_id: str, files: Sequence[str]) -> None:
        """Store the files a write changed on an existing snapshot manifest.

        Rewrites ``sha256`` so ``list_snapshots`` still accepts the row.

        Args:
            snapshot_id: Manifest directory name.
            files: Labels of files whose hash changed, such as
                ``master.sqlite``.
        """
        folder = self._snapshot_dir(snapshot_id)
        path = folder / "manifest.json"
        if path.is_symlink() or not path.is_file():
            return
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeError):
            return
        if not isinstance(manifest, dict):
            return
        manifest["touched"] = list(files)
        manifest.pop("sha256", None)
        manifest["sha256"] = _body_digest(manifest, self._manifest_key())
        payload = json.dumps(manifest, indent=2, sort_keys=True) + "\n"
        temporary = folder / ".manifest.json.tmp"
        try:
            temporary.write_text(payload, encoding="utf-8")
            os.replace(temporary, path)
            write_complete_marker(folder)
        except OSError:
            if temporary.exists():
                temporary.unlink(missing_ok=True)

    def load(self, snapshot_id: str) -> SnapshotContents:
        """Return crates, cues, grids, and autotags for one snapshot.

        Args:
            snapshot_id: Id from ``list_snapshots``.

        Returns:
            The parsed snapshot. Hashes are checked before parsing.

        Raises:
            SnapshotError: If the id, a path, or a blob hash is not valid.
        """
        manifest = self._manifest(snapshot_id)
        self._verify(manifest)
        return _contents(manifest, self._read_blob)

    def database_bytes(self, snapshot_id: str) -> bytes | None:
        """Return the ``master.sqlite`` copy saved in one snapshot.

        Args:
            snapshot_id: Id from ``list_snapshots``.

        Returns:
            The database bytes after their hash is checked, or None when the
            snapshot holds no database copy.

        Raises:
            SnapshotError: If the id, the manifest, or the blob is not valid.
        """
        database = self._manifest(snapshot_id).get("database")
        master = database.get("master") if isinstance(database, dict) else None
        if not isinstance(master, dict) or not isinstance(master.get("sha256"), str):
            return None
        data = self._read_blob(master["sha256"])
        if data[:15] != b"SQLite format 3":
            raise SnapshotError("A database snapshot is not a SQLite file.")
        return data

    def track_overlap(self, snapshot_id: str) -> dict[str, object] | None:
        """Compare snapshot tracks with this library. Writes nothing.

        Args:
            snapshot_id: Snapshot whose Serato Library tracks are counted.

        Returns:
            Matched and total counts, the level, and the English note.
            None when the snapshot or the live database cannot be compared.
            A snapshot with no tracks is the same library, not a foreign one.
            A missing live file with snapshot tracks is a foreign library.

        Raises:
            SnapshotError: If the snapshot manifest or blob cannot be read,
                other than an incomplete folder, which returns None.
        """
        return self._track_overlap(snapshot_id, keep_unreadable=False)

    def _track_overlap(
        self,
        snapshot_id: str,
        *,
        keep_unreadable: bool,
    ) -> dict[str, object] | None:
        """Count portable ids shared by one snapshot and the live library.

        The snapshot bytes are read first. A database that is not a Serato
        library returns None before the live file is opened. A missing live
        file is an empty set. A shortcut, or a file that cannot be copied
        and read, is unknown.

        Args:
            snapshot_id: Snapshot to compare.
            keep_unreadable: When true, the live database already failed the
                keep read. Overlap stays unknown and does not read it again.

        Returns:
            The overlap body, or None when the comparison cannot be made.

        Raises:
            SnapshotError: If the snapshot cannot be read for a reason other
                than an incomplete folder.
        """
        if keep_unreadable:
            return None
        if self._manifest_if_complete(snapshot_id) is None:
            return None
        try:
            data = self.database_bytes(snapshot_id)
        except SnapshotError as exc:
            if exc.message == "That snapshot is incomplete.":
                return None
            raise
        if data is None:
            return _overlap_body(0, 0)
        found = _portable_counts_from_bytes(data)
        if found is None:
            return None
        snap_keys, blanks = found
        live = _live_portable_keys(self.master)
        if live is None:
            return None
        live_keys, _live_blanks = live
        matched = sum(1 for key in snap_keys if key in live_keys)
        total = len(snap_keys) + blanks
        return _overlap_body(matched, total)

    def take(
        self,
        trigger: str,
        reason: str,
        source: str | None = None,
        *,
        include_secrets: bool = False,
    ) -> SnapshotInfo:
        """Save a snapshot of the database, crates, and Serato frames.

        Args:
            trigger: Why this snapshot is being saved.
            reason: A short sentence stored with it.
            source: ``Lexicon`` when an outside change was inferred, else None.
            include_secrets: When true, copy saved keys into this snapshot.
                When false, the saved key is not read.

        Returns:
            The summary row. Version and build are ``unknown`` when the app
            bundle cannot be read.

        Raises:
            SnapshotError: If the trigger is unknown, a blob fails its hash,
                or a ticked saved key is not valid. The key text is not included.
        """
        if trigger not in TRIGGERS:
            raise SnapshotError("That snapshot trigger is not valid.")
        secret_values = _collect_secrets() if include_secrets else {}
        install = read_install()
        previous = self._latest_manifest()
        drive_records = self._capture_drives(previous)
        track_records = self._capture_tracks(previous, drive_records)
        database = self._capture_database()
        manifest: dict[str, object] = {
            "format": FORMAT,
            "id": _new_id(),
            "created": _now(),
            "trigger": trigger,
            "reason": reason[:500],
            "source": source,
            "serato_version": install.version,
            "serato_build": install.build,
            "database": database,
            "drives": drive_records,
            "tracks": track_records,
            "contains_secrets": False,
        }
        extra: dict[str, bytes] | None = None
        if include_secrets and secret_values:
            payload = _secret_bytes(secret_values)
            manifest["contains_secrets"] = True
            manifest["secrets_sha256"] = hashlib.sha256(payload).hexdigest()
            extra = {_SECRETS_NAME: payload}
        self._verify(manifest)
        self._write_manifest(manifest, extra)
        if not is_complete(self._snapshot_dir(str(manifest["id"]))):
            raise SnapshotError("The snapshot was not finished.")
        self._remember_version(install)
        return _info(manifest)

    def _save_existing_manifest(
        self,
        snapshot_id: str,
        mutate: Callable[[dict[str, object]], None],
    ) -> SnapshotInfo:
        """Rewrite one finished manifest and keep its id.

        The digest is recomputed the same way ``record_touched`` does, so
        ``list_snapshots`` still accepts the row. A new snapshot id is not
        assigned.

        Args:
            snapshot_id: Manifest directory name.
            mutate: Edits the loaded manifest in place.

        Returns:
            The public summary after the rewrite.

        Raises:
            SnapshotError: If the manifest cannot be read or replaced.
        """
        folder = self._snapshot_dir(snapshot_id)
        path = folder / "manifest.json"
        if path.is_symlink() or not path.is_file():
            raise SnapshotError("That snapshot could not be read.")
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeError) as exc:
            raise SnapshotError("That snapshot could not be read.") from exc
        if not isinstance(manifest, dict):
            raise SnapshotError("That snapshot could not be read.")
        mutate(manifest)
        manifest.pop("sha256", None)
        manifest["sha256"] = _body_digest(manifest, self._manifest_key())
        payload = json.dumps(manifest, indent=2, sort_keys=True) + "\n"
        temporary = folder / ".manifest.json.tmp"
        try:
            temporary.write_text(payload, encoding="utf-8")
            os.replace(temporary, path)
            write_complete_marker(folder)
        except OSError as exc:
            if temporary.exists():
                temporary.unlink(missing_ok=True)
            raise SnapshotError("That snapshot could not be saved.") from exc
        return _info(manifest)

    def set_label(self, snapshot_id: str, label: object) -> SnapshotInfo:
        """Store a short label on one snapshot, or clear it.

        A label is not destructive. An empty or whitespace value removes
        the label. A new line is refused and the manifest is left as it was.

        Args:
            snapshot_id: Manifest directory name.
            label: Text to store. Non-text is refused.

        Returns:
            The public summary after the rewrite.

        Raises:
            SnapshotError: If the label is not text or the snapshot
                cannot be read.
            library.LibraryError: If the label contains a new line.
                Code ``snapshot_label``.
        """
        import library

        if not isinstance(label, str):
            raise SnapshotError("A backup label must be text.")
        if "\n" in label or "\r" in label:
            raise library.LibraryError(
                SNAPSHOT_LABEL_NEWLINE, code="snapshot_label"
            )
        text = label.strip()[:_LABEL_LIMIT]

        def mutate(manifest: dict[str, object]) -> None:
            if text:
                manifest["label"] = text
            else:
                manifest.pop("label", None)

        return self._save_existing_manifest(snapshot_id, mutate)

    def set_held(
        self, snapshot_id: str, held: object, confirm: bool = False
    ) -> dict[str, object]:
        """Hold or release one snapshot.

        Confirm false previews and does not write the manifest. Serato
        may stay open. Releasing a hold still needs confirm.

        Args:
            snapshot_id: Manifest directory name.
            held: True holds the snapshot. Any other value releases it
                once confirm is true.
            confirm: True writes ``held``. False previews.

        Returns:
            A preview, or ``ok`` true and the updated summary.

        Raises:
            SnapshotError: If the snapshot directory is missing.
        """
        folder = self._snapshot_dir(snapshot_id)
        if not folder.is_dir():
            raise SnapshotError("That snapshot could not be read.")
        want = bool(held)
        if not confirm:
            return {
                "ok": True,
                "preview": True,
                "held": want,
                "id": snapshot_id,
            }

        def mutate(manifest: dict[str, object]) -> None:
            manifest["held"] = want

        info = self._save_existing_manifest(snapshot_id, mutate)
        return {"ok": True, "snapshot": info}

    def _is_held(self, snapshot_id: str) -> bool:
        """Return whether the manifest stores held as JSON true.

        Args:
            snapshot_id: Manifest directory name.

        Returns:
            True only when ``held`` is the boolean true. A missing or
            unreadable manifest is not held.
        """
        path = self._snapshot_dir(snapshot_id) / "manifest.json"
        if path.is_symlink() or not path.is_file():
            return False
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeError):
            return False
        if not isinstance(manifest, dict):
            return False
        return manifest.get("held") is True

    def compare(self, snapshot_id: str, other_id: str) -> dict[str, object]:
        """Diff two stored snapshots and write nothing.

        Args:
            snapshot_id: The earlier side of the diff.
            other_id: The later side. Must differ from ``snapshot_id``.

        Returns:
            The same crate and track diff as a restore plan. ``dry_run``
            is true and ``changed`` is false.

        Raises:
            SnapshotError: If either id is missing or the two ids match.
        """
        if not snapshot_id or not other_id or snapshot_id == other_id:
            raise SnapshotError("Pick two different backups.")
        left = self.load(snapshot_id)
        right = self.load(other_id)
        diff = _diff_contents(left, right, other_id)
        diff["base_id"] = snapshot_id
        diff["dry_run"] = True
        diff["changed"] = False
        return diff

    def prune(self, snapshot_id: str, confirm: bool = False) -> dict[str, object]:
        """Hold one snapshot directory when enough verified copies remain.

        A held snapshot is refused before the copy check, with code
        ``snapshot_held``. Live ``master.sqlite`` plus other complete
        snapshots must meet ``min_copies``. A hash-failed remaining
        snapshot does not count. Confirm false returns a preview and
        does not move the directory.
        Confirm moves that directory into the crateCraft trash for seven
        days. It does not write ``master.sqlite``. The move is not inside
        ``safe_write``, because that session always opens the database.
        Content-addressed objects stay in the snapshot store.

        Args:
            snapshot_id: Manifest directory name to hold.
            confirm: True holds the directory after the copy check.
                False previews.

        Returns:
            ``ok`` true and ``trash_id`` when the directory was held, or
            a preview dict when confirm is false. A refused preview has
            ``ok`` false and ``code``.

        Raises:
            SnapshotError: If the id is not a snapshot directory.
            SnapshotBlocked: If confirm is true and Serato DJ is running.
            library.LibraryError: If confirm is true and the snapshot is
                held, or remaining copies would drop below ``min_copies``.
        """
        import library
        import verified_copies

        folder = self._snapshot_dir(snapshot_id)
        if not folder.is_dir():
            raise SnapshotError("That snapshot could not be read.")
        if self._is_held(snapshot_id):
            if confirm:
                raise library.LibraryError(SNAPSHOT_HELD, code="snapshot_held")
            return {
                "ok": False,
                "preview": True,
                "error": SNAPSHOT_HELD,
                "code": "snapshot_held",
            }
        try:
            verified_copies.require_snapshot_prune(self, snapshot_id)
        except library.LibraryError as exc:
            if confirm:
                raise
            body: dict[str, object] = {
                "ok": False,
                "preview": True,
                "error": str(exc),
            }
            if exc.code:
                body["code"] = exc.code
                if exc.params:
                    body["params"] = dict(exc.params)
            return body
        if not confirm:
            return {"ok": True, "preview": True}
        if self.serato_running():
            raise SnapshotBlocked(SERATO_RUNNING_MESSAGE)
        import app_trash

        held = app_trash.hold_tree(
            folder,
            name=snapshot_id,
            library_dir=self.master.resolve().parent,
        )
        return {"ok": True, "trash_id": held["id"]}

    def plan(self, snapshot_id: str, include_analysis: bool = False) -> dict[str, object]:
        """Describe a restore and change nothing.

        Args:
            snapshot_id: Snapshot to compare with the library as it is now.
            include_analysis: When false, analysis-only Spotify rows are
                returned in ``analysis_hidden`` instead of the shown diff.
                A cue or a crate change on that same asset stays listed.

        Returns:
            Crate, track, crate membership, cue, and grid differences.
            ``dry_run`` is true.
            ``restore_blocked`` is the refusal text when a real restore
            would be refused, and None when it would be allowed.
            ``analysis`` and ``analysis_hidden`` are the BPM, key, beatgrid,
            and waveform rows. ``spotify_analysis_count`` stays set when
            those Spotify rows are included.

        Raises:
            SnapshotError: If the snapshot cannot be read. Nothing is written.
        """
        diff = self._diff(snapshot_id)
        keep = self._keep_report(snapshot_id, diff, strict=False)
        _attach_keep(diff, keep)
        _attach_overlap(
            diff,
            self._track_overlap(snapshot_id, keep_unreadable=keep.unreadable),
        )
        blocked = None
        if self.serato_running():
            blocked = SERATO_RUNNING_MESSAGE
        else:
            notice = write_block_notice()
            if notice is not None:
                blocked = notice.text
                if notice.code:
                    diff["restore_blocked_code"] = notice.code
                    diff["restore_blocked_params"] = dict(notice.params or {})
            else:
                status = _library_status()
                if status.get("open"):
                    blocked = str(status.get("message") or SERATO_RUNNING_MESSAGE)
        diff["dry_run"] = True
        diff["changed"] = False
        diff["restore_blocked"] = blocked
        self._attach_analysis(diff, snapshot_id, include_analysis)
        return diff

    def home(self) -> dict[str, object]:
        """Return the Backups home: status, change strip, and deleted crates.

        The newest complete snapshot supplies the status time. Each strip
        bar compares that snapshot's library crates with the previous one.
        A crate is recently deleted when a complete snapshot has it and the
        live library does not. An unplugged drive is not a deletion.

        Returns:
            ``safe_until``, ``empty``, ``files_restored`` (always false),
            ``strip`` oldest first, and ``deleted`` newest disappearance
            first. A missing library file is an empty home.

        This method does not write a snapshot, a crate, or a file.
        """
        if not self.master.is_file() or self.master.is_symlink():
            return empty_restore_home()
        loaded = self._loaded_library_crates()
        if not loaded:
            return empty_restore_home()
        try:
            live = _read_live_library_crates(self.master)
        except (OSError, sqlite3.Error):
            live = None
        deleted = [] if live is None else _recently_deleted(loaded, live)
        return {
            "safe_until": loaded[-1][0]["created"],
            "empty": False,
            "files_restored": False,
            "strip": _strip_bars(loaded),
            "deleted": deleted,
        }

    def restore_crate(self, snapshot_id: str, path: str, *, confirm: bool) -> dict[str, object]:
        """Restore one deleted library crate without replacing a live crate.

        Preview (``confirm`` false) returns the name and tracks and writes
        nothing. Confirm refuses while Serato is running, saves a snapshot
        first, then creates a new crate. A taken visible name becomes
        ``{name} (restored)``, then ``{name} (restored 2)``, and so on.
        The live crate's name, id, and membership stay as they are. Audio
        files and cues inside files are not restored.

        Args:
            snapshot_id: Complete snapshot that still contains the crate.
            path: Library identity ``container/{id}`` from that snapshot.
            confirm: True writes. Anything else is a preview.

        Returns:
            The plan. On confirm, ``snapshot_id`` is the preimage that undoes
            the new crate. ``files_restored`` is false.

        Raises:
            SnapshotBlocked: If confirm is asked while Serato is running or
                the version gate is closed. Nothing is written.
            SnapshotError: If the snapshot or the crate cannot be read, or
                the new crate does not match the backup after the write.
                A mismatch puts the preimage back through ``restore``.
        """
        if not self.master.is_file() or self.master.is_symlink():
            return _crate_plan(snapshot_id, path, "", "", [], [], empty=True)
        contents = self.load(snapshot_id)
        match = next(
            (crate for crate in _library_database_crates(contents["crates"]) if crate["path"] == path),
            None,
        )
        if match is None:
            raise SnapshotError(CRATE_NOT_IN_BACKUP, 404)
        live = _read_live_library_crates(self.master)
        if ("library", path) in {_crate_key(crate) for crate in live}:
            return _crate_plan(
                snapshot_id,
                path,
                match["name"],
                match["name"],
                [],
                [],
                empty=True,
            )
        restore_name = _restore_display_name(match["name"], [crate["name"] for crate in live])
        asset_ids, kept, skipped = _map_portable_ids(self.master, list(match["tracks"]))
        if not confirm:
            return _crate_plan(
                snapshot_id,
                path,
                match["name"],
                restore_name,
                kept,
                skipped,
                empty=False,
            )
        self._refuse_restore()
        pre = self.take("before-restore", f"Before restoring crate {match['name']}.")
        import library

        created = library.crate_action({
            "action": "create",
            "name": restore_name,
            "assets": asset_ids,
            "space": library.LIBRARY_SPACE,
        })
        crate_id = int(created["id"])
        read_name, read_tracks = _read_back_crate(self.master, crate_id)
        if read_name != restore_name or read_tracks != kept:
            self.restore(
                str(pre["id"]),
                exact=True,
                exact_confirm=True,
                overlap_confirm=True,
            )
            raise SnapshotError(CRATE_RESTORE_MISMATCH)
        return {
            "ok": True,
            "preview": False,
            "empty": False,
            "changed": True,
            "wrote": True,
            "snapshot_id": pre["id"],
            "source_id": snapshot_id,
            "crate_id": crate_id,
            "path": path,
            "name": read_name,
            "restore_name": read_name,
            "tracks": read_tracks,
            "skipped_tracks": skipped,
            "files_restored": False,
        }

    def _loaded_library_crates(self) -> list[tuple[SnapshotInfo, list[CrateView]]]:
        """Load library crates from each complete snapshot, oldest first.

        Returns:
            Pairs of summary and library database crates. A snapshot that
            cannot be read is skipped.
        """
        loaded: list[tuple[SnapshotInfo, list[CrateView]]] = []
        for info in reversed(self.list_snapshots()):
            try:
                contents = self.load(info["id"])
            except SnapshotError:
                continue
            loaded.append((info, _library_database_crates(contents["crates"])))
        return loaded

    def _refuse_restore(self) -> None:
        """Refuse a restore before any library file is changed.

        Raises:
            SnapshotBlocked: If Serato DJ is running, the version gate
                refuses the library, or Serato holds the database.
        """
        if self.serato_running():
            raise SnapshotBlocked(SERATO_RUNNING_MESSAGE)
        message = write_block_message()
        if message:
            raise SnapshotBlocked(message)
        status = _library_status()
        if status.get("open"):
            raise SnapshotBlocked(str(status.get("message") or SERATO_RUNNING_MESSAGE))

    def _refuse_if_running(self) -> None:
        """Refuse before the next restore phase when Serato DJ is running.

        Raises:
            SnapshotBlocked: If the process check says Serato DJ is running,
                or if that check errors or times out.
        """
        if self.serato_running():
            raise SnapshotBlocked(SERATO_RUNNING_MESSAGE)

    def _write_restore_journal(self, target_id: str, undo_id: str) -> None:
        """Record the pre-restore snapshot before the first file is replaced.

        Args:
            target_id: Snapshot that is about to be restored.
            undo_id: Snapshot that puts the library back.

        Raises:
            SnapshotError: If the journal cannot be written inside the store.
        """
        self.root.mkdir(parents=True, exist_ok=True)
        path = self.root / _JOURNAL_NAME
        if path.is_symlink() or not _contained(path, self.root):
            raise SnapshotError("The restore journal is not inside the snapshot store.")
        payload = json.dumps(
            {"version": 1, "target": target_id, "undo": undo_id},
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        _atomic_write(path, payload)

    def _clear_restore_journal(self) -> None:
        """Remove the restore journal after a finished restore or rollback.

        Raises:
            SnapshotError: If the journal is a shortcut or leaves the store.
        """
        path = self.root / _JOURNAL_NAME
        if not path.exists() and not path.is_symlink():
            return
        if path.is_symlink() or not _contained(path, self.root):
            raise SnapshotError("The restore journal is not inside the snapshot store.")
        path.unlink()

    def _rollback_restore(self, undo_id: str, exc: BaseException) -> None:
        """Put the pre-restore snapshot back, then raise.

        Serato DJ is checked again before any file is replaced. A
        ``KeyboardInterrupt`` or ``SystemExit`` is raised again after the
        library is put back.

        Args:
            undo_id: Snapshot saved before the restore.
            exc: Failure from the restore that was in progress.

        Raises:
            SnapshotBlocked: If Serato DJ is running. The journal stays.
            SnapshotError: If the library was put back, or if that also failed.
            KeyboardInterrupt: After a successful rollback, when that was the
                original failure.
            SystemExit: After a successful rollback, when that was the
                original failure.
        """
        if self.serato_running():
            raise SnapshotBlocked(SERATO_RUNNING_MESSAGE) from exc
        try:
            self._apply(undo_id)
            self._verify_applied(self._manifest(undo_id))
        except BaseException as rollback:
            raise SnapshotError(
                f"Restore failed and snapshot {undo_id} could not be put back either."
            ) from rollback
        self._clear_restore_journal()
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise exc
        raise SnapshotError(
            f"Restore failed. The library was put back using snapshot {undo_id}."
        ) from exc

    def recover_interrupted_restore(self) -> bool:
        """Roll an unfinished restore back to the snapshot from before it.

        Returns:
            True when a journal was found and the pre-restore snapshot was
            applied. False when there is no journal.

        Raises:
            SnapshotBlocked: If Serato DJ is running. The journal stays.
            SnapshotError: If the journal or the pre-restore snapshot is not
                valid. The journal stays.
        """
        path = self.root / _JOURNAL_NAME
        if path.is_symlink() or not _contained(path, self.root):
            raise SnapshotError("The restore journal is not inside the snapshot store.")
        if not path.is_file():
            return False
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise SnapshotError("The restore journal could not be read.") from exc
        undo = payload.get("undo") if isinstance(payload, dict) else None
        if not isinstance(undo, str):
            raise SnapshotError("The restore journal is not valid.")
        self._refuse_if_running()
        if not is_complete(self._snapshot_dir(undo)):
            raise SnapshotError("The pre-restore snapshot is incomplete.")
        self._verify(self._manifest(undo))
        try:
            self._apply(undo)
            self._verify_applied(self._manifest(undo))
        except BaseException:
            self._log_operation(
                "restore_recover",
                undo,
                undo,
                None,
                verified=False,
                rolled_back=False,
                result="rollback_failed",
                rollback="failed",
            )
            raise
        self._clear_restore_journal()
        self.rebase_fingerprint()
        self._log_operation(
            "restore_recover",
            undo,
            undo,
            undo,
            verified=True,
            rolled_back=True,
            result="rolled_back",
            rollback="verified",
        )
        return True

    def _recover_interrupted_write(self) -> None:
        """Roll back a library write that stopped after its journal was saved.

        A missing journal does nothing. Serato 5 and a running Serato DJ
        process leave the journal in place. A failure is logged.
        """
        try:
            import safe_write

            safe_write.recover_interrupted_write()
        except Exception:
            app_log.logger.exception("An unfinished library write could not be rolled back.")

    def _recover_if_journal(self) -> None:
        """Roll back an unfinished restore when this store is opened.

        A missing journal does nothing. A failure is logged and the journal
        is left in place so the next open can try again.
        """
        path = self.root / _JOURNAL_NAME
        try:
            if not path.is_file() or path.is_symlink():
                return
        except OSError:
            return
        try:
            self.recover_interrupted_restore()
        except SnapshotBlocked:
            app_log.logger.warning("An unfinished restore is waiting until Serato DJ quits.")
        except (OSError, SnapshotError, snapshot_frames.FrameRewriteError):
            app_log.logger.exception("An unfinished restore could not be rolled back.")

    def _manifest_key(self) -> bytes:
        """Return the key that signs manifest hashes for this library.

        The key is 32 random bytes in ``manifest.key`` beside the snapshot
        store, not inside a snapshot directory. Replacing a manifest without
        this key fails the check. Replacing the key file as well can still
        produce a matching hash; the file mode is ``0o600``.

        Returns:
            The key bytes.

        Raises:
            SnapshotError: If the key is missing, the wrong length, or not
                inside the store.
        """
        self.root.mkdir(parents=True, exist_ok=True)
        path = self.root / _KEY_NAME
        if path.is_symlink() or not _contained(path, self.root):
            raise SnapshotError("The manifest key is not inside the snapshot store.")
        if path.is_file():
            key = path.read_bytes()
            if len(key) != 32:
                raise SnapshotError("The manifest key is not valid.")
            return key
        key = secrets.token_bytes(32)
        try:
            # O_BINARY keeps a 0x0A byte as one byte. Without it, Windows
            # text mode turns that byte into CR LF and the key no longer
            # matches the 32 bytes that signed the manifest.
            fd = os.open(
                path,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0),
                0o600,
            )
        except FileExistsError:
            key = path.read_bytes()
            if len(key) != 32:
                raise SnapshotError("The manifest key is not valid.")
            return key
        try:
            os.write(fd, key)
            os.fsync(fd)
        finally:
            os.close(fd)
        return key

    def restore(
        self,
        snapshot_id: str,
        parts: object = None,
        *,
        exact: bool = False,
        exact_confirm: bool = False,
        overlap_confirm: bool = False,
    ) -> dict[str, object]:
        """Restore one snapshot after saving the current library.

        Missing ``parts`` restores the database, crates, and cue frames.
        The default keeps crates and tracks added after the snapshot.
        ``exact`` removes those later rows, and only when ``exact_confirm``
        is true. A snapshot with tracks and no shared portable id stops
        before the pre-restore snapshot until ``overlap_confirm`` is true.
        A saved key is restored only when ``secrets`` is named and
        that snapshot stored one. Secrets-only does not snapshot the library
        and does not refuse while Serato is open.

        Args:
            snapshot_id: Snapshot to put back.
            parts: Names to restore. None means the library parts.
            exact: When true, put the snapshot back without keeping later
                crates or tracks. The default keeps them.
            exact_confirm: Must be true when ``exact`` is true. Any other
                value writes nothing.
            overlap_confirm: Must be true when no snapshot track is in this
                library. Only boolean true counts. Any other value writes
                nothing. A low overlap does not need this flag.

        Returns:
            The id that was restored, the snapshot that can undo a library
            restore, the parts, and a receipt id when one was saved.

        Raises:
            SnapshotBlocked: If Serato DJ is running, the Serato 5 gate
                refuses the library, or Serato holds the database. A library
                restore checks this gate before the completeness check, so a
                missing snapshot still reports the block. Nothing is changed,
                and no snapshot is saved. A secrets-only restore does not use
                this gate.
            SnapshotError: If a hash or a path is not valid, a part name is
                not valid, or the snapshot directory is not complete. Exact
                rewind without ``exact_confirm`` true raises before any write,
                including while Serato is open. A backup with no matching
                tracks raises before the pre-restore snapshot, so nothing is
                saved. An unreadable live database raises before that
                snapshot too, so nothing is saved.
                A legacy folder is checked with ``verify_legacy_backup`` before
                the pre-restore snapshot. After the files are replaced, their
                hashes are compared with the target manifest. A mismatch puts
                the pre-restore snapshot back. The journal is removed only
                after that rollback's own hash check passes. A failure after
                the pre-restore snapshot tries to put that snapshot back.
        """
        selected = _parse_restore_parts(parts)
        if exact and exact_confirm is not True:
            raise SnapshotError(EXACT_REWIND_CONFIRM)
        library_parts = selected & _LIBRARY_PARTS
        directory = self._snapshot_dir(snapshot_id)
        # Secrets-only with no real secrets file writes nothing. A shortcut
        # is not read. This runs before the completeness gate so a replaced
        # secrets.json does not fail the request.
        if (
            "secrets" in selected
            and not library_parts
            and directory.is_dir()
            and not directory.is_symlink()
            and _secrets_file(directory) is None
        ):
            return _restore_result(
                snapshot_id,
                undo_snapshot=None,
                changes={},
                crates_skipped=[],
                parts=selected,
                ask=False,
                receipt_id=None,
            )
        # Library parts use the same gate as before this argument existed.
        # It runs before completeness so a missing id still reports the block.
        if library_parts:
            self._refuse_restore()
        # backup_status and is_complete are the only completeness gates.
        # A failed or partial name is rejected inside those functions.
        if backup_status(directory) == LEGACY_STATUS:
            try:
                verify_legacy_backup(directory)
            except CompletenessError as exc:
                raise SnapshotError(exc.message) from exc
        elif not is_complete(directory):
            raise SnapshotError("That snapshot is incomplete.", 404)
        secrets_path = _secrets_file(directory)
        if "secrets" in selected and not library_parts and secrets_path is None:
            return _restore_result(
                snapshot_id,
                undo_snapshot=None,
                changes={},
                crates_skipped=[],
                parts=selected,
                ask=False,
                receipt_id=None,
            )
        restored_secrets: dict[str, str] | None = None
        if "secrets" in selected and secrets_path is not None:
            restored_secrets = self._load_snapshot_secrets(snapshot_id)
        if not library_parts:
            if restored_secrets is None:
                return _restore_result(
                    snapshot_id,
                    undo_snapshot=None,
                    changes={},
                    crates_skipped=[],
                    parts=selected,
                    ask=False,
                    receipt_id=None,
                )
            self._apply_restored_secrets(restored_secrets)
            receipt_id = _new_id()
            _write_receipt(receipt_id, selected, True, snapshot_id)
            return _restore_result(
                snapshot_id,
                undo_snapshot=None,
                changes={},
                crates_skipped=[],
                parts=selected,
                ask=True,
                receipt_id=receipt_id,
            )
        diff = self._diff(snapshot_id)
        keep = self._keep_report(snapshot_id, diff, strict=True)
        _attach_keep(diff, keep)
        overlap = self._track_overlap(snapshot_id, keep_unreadable=keep.unreadable)
        _attach_overlap(diff, overlap)
        if (
            isinstance(overlap, dict)
            and overlap.get("overlap_level") == "none"
            and overlap_confirm is not True
        ):
            raise SnapshotError(OVERLAP_FOREIGN)
        chosen = None if exact or not keep.active_for(library_parts) else keep
        pre = self.take("before-restore", f"Before restoring snapshot {snapshot_id}.")
        pre_dir = self._snapshot_dir(pre["id"])
        if not is_complete(pre_dir):
            raise SnapshotError("The pre-restore snapshot is incomplete. Nothing was restored.")
        self._verify(self._manifest(pre["id"]))
        if self.serato_running():
            raise SnapshotBlocked(SERATO_RUNNING_MESSAGE)
        self._write_restore_journal(snapshot_id, pre["id"])
        try:
            self._apply(snapshot_id, library_parts, keep=chosen)
            fault = self.restore_fault
            if fault is not None and fault.after_apply is not None:
                fault.after_apply()
            manifest = self._manifest(snapshot_id)
            self._verify_applied(manifest, library_parts, keep=chosen)
            if restored_secrets is not None:
                self._apply_restored_secrets(restored_secrets)
        except BaseException as exc:
            self._fail_restore(snapshot_id, str(pre["id"]), exc)
        self._clear_restore_journal()
        self.rebase_fingerprint()
        self._log_operation(
            "restore",
            snapshot_id,
            str(pre["id"]),
            snapshot_id,
            verified=True,
            rolled_back=False,
            result="verified",
            rollback="not_needed",
        )
        skipped = diff.get("crates_skipped")
        receipt_id = pre["id"]
        _write_receipt(receipt_id, selected, True, snapshot_id)
        return _restore_result(
            snapshot_id,
            undo_snapshot=pre["id"],
            changes=diff,
            crates_skipped=skipped if isinstance(skipped, list) else [],
            parts=selected,
            ask=True,
            receipt_id=receipt_id,
        )

    def _fail_restore(self, snapshot_id: str, undo_id: str, exc: BaseException) -> None:
        """Put the pre-restore snapshot back and record the outcome.

        ``_rollback_restore`` always raises. A rollback that itself fails
        leaves the journal in place. The log entry is never ``verified``.

        Args:
            snapshot_id: Snapshot the restore was trying to put back.
            undo_id: Snapshot saved before the restore.
            exc: Failure from the restore that was in progress.

        Raises:
            SnapshotBlocked: If Serato DJ is running. The journal stays.
            SnapshotError: If the library was put back, or if that also failed.
            KeyboardInterrupt: After a successful rollback, when that was the
                original failure.
            SystemExit: After a successful rollback, when that was the
                original failure.
        """
        try:
            self._rollback_restore(undo_id, exc)
        except (KeyboardInterrupt, SystemExit):
            self._log_operation(
                "restore",
                snapshot_id,
                undo_id,
                undo_id,
                verified=False,
                rolled_back=True,
                result="rolled_back",
                rollback="verified",
            )
            raise
        except SnapshotBlocked:
            self._log_operation(
                "restore",
                snapshot_id,
                undo_id,
                None,
                verified=False,
                rolled_back=False,
                result="rollback_failed",
                rollback="refused",
            )
            raise
        except SnapshotError as rolled:
            failed = "could not be put back" in rolled.message
            self._log_operation(
                "restore",
                snapshot_id,
                undo_id,
                None if failed else undo_id,
                verified=False,
                rolled_back=not failed,
                result="rollback_failed" if failed else "rolled_back",
                rollback="failed" if failed else "verified",
            )
            raise
        except BaseException:
            self._log_operation(
                "restore",
                snapshot_id,
                undo_id,
                None,
                verified=False,
                rolled_back=False,
                result="rollback_failed",
                rollback="failed",
            )
            raise
        raise SnapshotError("The restore failed, and the library was not reported as restored.")

    def _log_operation(
        self,
        action: str,
        target: str,
        snapshot_before: str | None,
        snapshot_after: str | None,
        *,
        verified: bool,
        rolled_back: bool,
        result: str,
        rollback: str,
    ) -> None:
        """Append one restore record to the operation log.

        A failure to write the log is recorded in the local debug log. It
        does not change the library a second time.

        Args:
            action: ``restore`` or ``restore_recover``.
            target: Snapshot id. Not a file path.
            snapshot_before: Snapshot from before the restore.
            snapshot_after: Snapshot that matches the library afterwards.
            verified: True when the check after the restore passed.
            rolled_back: True when the pre-restore snapshot was put back.
            result: Record result.
            rollback: What the rollback step did.
        """
        import safe_write

        try:
            safe_write.append_entry(
                action,
                target,
                snapshot_before=snapshot_before,
                snapshot_after=snapshot_after,
                verified=verified,
                rolled_back=rolled_back,
                result=result,
                rollback=rollback,
            )
        except OSError:
            app_log.logger.exception("The operation log could not be written.")

    def undo_outside(self) -> dict[str, object]:
        """Restore the snapshot from before the last outside change.

        Returns:
            The restore result.

        Raises:
            SnapshotError: If there is no outside change waiting.
            SnapshotBlocked: If the restore is refused. Nothing is changed.
        """
        pending = self.pending_undo()
        if pending is None:
            raise SnapshotError("There is no outside change to undo.")
        result = self.restore(
            str(pending["restore_id"]),
            exact=True,
            exact_confirm=True,
            overlap_confirm=True,
        )
        state = self._load_state()
        state["pending_undo"] = None
        state["fingerprint"] = self.fingerprint()
        self._save_state(state)
        return result

    def pending_undo(self) -> dict[str, object] | None:
        """Return the outside change that can be undone, if there is one.

        Returns:
            The after-snapshot id, the snapshot undo would restore, and the
            source when it was inferred. None when nothing is waiting.
        """
        pending = self._load_state().get("pending_undo")
        if not isinstance(pending, dict) or not pending.get("restore_id"):
            return None
        return pending

    def _load_snapshot_secrets(self, snapshot_id: str) -> dict[str, str]:
        """Read and check ``secrets.json``. Settings are not written.

        Args:
            snapshot_id: Snapshot that stores the file.

        Returns:
            Secret names and the stored strings.

        Raises:
            SnapshotError: If the file cannot be read, its hash does not
                match, or the saved key is not valid. The key text is omitted.
        """
        import acoustid

        directory = self._snapshot_dir(snapshot_id)
        path = _secrets_file(directory)
        if path is None:
            raise SnapshotError("That snapshot could not be read.")
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise SnapshotError("That snapshot could not be read.") from exc
        recorded = self._manifest(snapshot_id).get("secrets_sha256")
        digest = hashlib.sha256(data).hexdigest()
        if (
            not isinstance(recorded, str)
            or len(recorded) != len(digest)
            or not hmac.compare_digest(recorded, digest)
        ):
            raise SnapshotError("That snapshot could not be read.")
        try:
            parsed = json.loads(data.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError) as exc:
            raise SnapshotError("That snapshot could not be read.") from exc
        if not isinstance(parsed, dict):
            raise SnapshotError("That snapshot could not be read.")
        values: dict[str, str] = {}
        for name, raw in parsed.items():
            if not isinstance(name, str) or not _is_secret_name(name):
                continue
            if not isinstance(raw, str) or not raw.strip():
                continue
            if name == "acoustid_user_key":
                try:
                    normalized = acoustid.normalize_user_key(raw)
                except ValueError:
                    raise SnapshotError("The saved key is not valid.") from None
                if normalized:
                    values[name] = normalized
                continue
            values[name] = raw
        return values

    def _apply_restored_secrets(self, values: Mapping[str, str]) -> None:
        """Replace saved keys. Put the previous set back if that fails.

        Args:
            values: Secret names and stored strings. They are not validated.

        Raises:
            SnapshotError: If the saved key could not be restored.
        """
        import app_config

        with app_config._settings_lock:
            previous = _raw_secrets_unlocked()
            try:
                _replace_secrets_unlocked(values)
            except BaseException:
                try:
                    _replace_secrets_unlocked(previous)
                except BaseException:
                    app_log.logger.exception("The previous saved key could not be put back.")
                raise

    def read_receipt(self, receipt_id: str) -> dict[str, object]:
        """Return one restore receipt. Secret values are not in the file.

        Args:
            receipt_id: Receipt id.

        Returns:
            The receipt object.

        Raises:
            SnapshotError: If the receipt cannot be read. Status is 404.
        """
        path = _receipt_path(receipt_id)
        if path is None or path.is_symlink() or not path.is_file():
            raise SnapshotError("That restore receipt could not be read.", 404)
        try:
            parsed = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeError) as exc:
            raise SnapshotError("That restore receipt could not be read.", 404) from exc
        if not isinstance(parsed, dict):
            raise SnapshotError("That restore receipt could not be read.", 404)
        return parsed

    def record_feedback(self, receipt_id: str, missing: object, note: object) -> dict[str, object]:
        """Append a local restore note. The note file is not uploaded.

        Args:
            receipt_id: Receipt that was shown.
            missing: True when something was missing.
            note: Optional text. A saved key in the text is replaced.

        Returns:
            ``ok`` and ``wrote`` true.

        Raises:
            SnapshotError: If the receipt is missing, the note is not valid,
                or the feedback file is a shortcut.
        """
        if not isinstance(missing, bool) or not isinstance(note, (str, type(None))):
            raise SnapshotError("That restore note is not valid.")
        receipt = self.read_receipt(receipt_id)
        text = _redact_text("" if note is None else note, self._note_needles(receipt))
        if len(text) > _NOTE_LIMIT:
            text = text[:_NOTE_LIMIT]
        import app_config

        path = app_config.config_dir() / _FEEDBACK_NAME
        if path.is_symlink():
            raise SnapshotError("That restore note is not valid.")
        rows: list[object] = []
        if path.is_file():
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError, UnicodeError):
                loaded = None
            if isinstance(loaded, list):
                rows = list(loaded)
        rows.append({"receipt_id": receipt_id, "missing": missing, "note": text})
        payload = (json.dumps(rows, indent=2, sort_keys=True) + "\n").encode("utf-8")
        try:
            _atomic_write(path, payload)
        except OSError as exc:
            raise SnapshotError("That restore note is not valid.") from exc
        return {"ok": True, "wrote": True}

    def _note_needles(self, receipt: Mapping[str, object]) -> list[str]:
        """Collect secret strings that a restore note must hide.

        Args:
            receipt: Receipt object. ``restored`` names the snapshot.

        Returns:
            Secret strings of length 4 or more. A snapshot that cannot be
            read adds nothing.
        """
        import app_config

        needles: list[str] = []
        with app_config._settings_lock:
            for value in _raw_secrets_unlocked().values():
                _remember_needle(needles, value)
        restored = receipt.get("restored")
        if not isinstance(restored, str):
            return needles
        try:
            directory = self._snapshot_dir(restored)
            path = _secrets_file(directory)
            if path is None:
                return needles
            parsed = json.loads(path.read_text(encoding="utf-8"))
        except (SnapshotError, OSError, json.JSONDecodeError, UnicodeError):
            return needles
        if isinstance(parsed, dict):
            for value in parsed.values():
                if isinstance(value, str):
                    _remember_needle(needles, value)
        return needles

    def check_version(self) -> SnapshotInfo | None:
        """Snapshot when the Serato version or build changes.

        The first time a version is seen, it is recorded and no snapshot is
        taken. A later change snapshots the library as it is now. That is
        not a copy from before Serato wrote.

        Returns:
            The new snapshot, or None when the version and build are unchanged.
        """
        install = read_install()
        state = self._load_state()
        seen_version = state.get("observed_version")
        seen_build = state.get("observed_build")
        if not isinstance(seen_version, str) or not isinstance(seen_build, str):
            state["observed_version"] = install.version
            state["observed_build"] = install.build
            self._save_state(state)
            return None
        if seen_version == install.version and seen_build == install.build:
            return None
        reason = (
            f"Serato changed from {seen_version} (build {seen_build}) "
            f"to {install.version} (build {install.build}). "
            "This snapshot is the library as it is now."
        )
        return self.take("version-change", reason)

    def check_app_upgrade(self, version: str) -> SnapshotInfo | None:
        """Snapshot before a new crateCraft version writes the library.

        ``cratecraft_version`` is separate from ``observed_version`` and
        ``observed_build``, which :meth:`check_version` uses for Serato.
        The first version seen is recorded and no snapshot is taken. A
        later different version snapshots first, and only when Serato DJ
        is not running. The new version is recorded only when that
        snapshot succeeds. A missing ``master.sqlite`` records the version
        and does not create the database.

        Args:
            version: crateCraft version now running, such as
                ``app_config.APP_VERSION``.

        Returns:
            The new snapshot, or None when this version was already
            recorded or the library file is absent.

        Raises:
            SnapshotError: If Serato DJ is running, or the snapshot cannot
                be saved. The previous version stays recorded, and library
                writes in this process are refused. Quit Serato and open
                crateCraft again to retry.
        """
        state = self._load_state()
        seen = state.get("cratecraft_version")
        if not isinstance(seen, str):
            state["cratecraft_version"] = version
            self._save_state(state)
            return None
        if seen == version:
            return None
        if not self.master.is_file():
            state["cratecraft_version"] = version
            self._save_state(state)
            return None
        try:
            if self.serato_running():
                raise SnapshotError(
                    "Quit Serato DJ Pro before this crateCraft update snapshot. "
                    "Serato DJ is still running, so the snapshot was not saved."
                )
            info = self.take("app-upgrade", f"before update to {version}")
        except Exception:
            block_library_writes(APP_UPGRADE_WRITE_BLOCK)
            raise
        state = self._load_state()
        state["cratecraft_version"] = version
        self._save_state(state)
        return info

    def check_write_format(
        self,
        write_format: int,
        upgrade: Callable[[], None] | None = None,
    ) -> SnapshotInfo | None:
        """Snapshot before a new crateCraft write format changes the library.

        ``write_format`` is separate from ``cratecraft_version`` and from
        the manifest ``format`` stamp. The first number seen is recorded
        and no snapshot is taken. A later different number snapshots first,
        then runs ``upgrade``, and records the new number only when that
        callback returns. A missing ``master.sqlite`` records the number
        and does not create the database. Production passes ``upgrade``
        as None until a real on-disk migration exists.

        Args:
            write_format: Shape of what this process writes. Bump
                :data:`WRITE_FORMAT` when that shape changes.
            upgrade: Optional migration. None records the number after
                the snapshot and writes nothing else.

        Returns:
            The new snapshot, or None when this number was already
            recorded or the library file is absent.

        Raises:
            SnapshotError: If Serato DJ is running, the snapshot cannot
                be saved, or ``upgrade`` raises. A failed snapshot leaves
                the stored number unchanged and refuses library writes. A
                failed upgrade keeps the snapshot, leaves the stored
                number unchanged, and names that snapshot in the refusal.
        """
        state = self._load_state()
        seen = state.get("write_format")
        if "write_format" not in state:
            state["write_format"] = write_format
            self._save_state(state)
            return None
        if isinstance(seen, int) and not isinstance(seen, bool) and seen == write_format:
            return None
        if not self.master.is_file():
            state["write_format"] = write_format
            self._save_state(state)
            return None
        try:
            if self.serato_running():
                raise SnapshotError(
                    "Quit Serato DJ Pro before this write-format snapshot. "
                    "Serato DJ is still running, so the snapshot was not saved."
                )
            info = self.take("format-upgrade", f"before write format {write_format}")
        except Exception:
            block_library_writes(APP_UPGRADE_WRITE_BLOCK)
            raise
        if upgrade is not None:
            try:
                upgrade()
            except Exception as exc:
                sentence = error_codes.render(
                    "format_upgrade_incomplete",
                    {"snapshot": info["id"]},
                )
                block_library_writes(
                    sentence,
                    code="format_upgrade_incomplete",
                    params={"snapshot": info["id"]},
                )
                raise SnapshotError(sentence) from exc
        state = self._load_state()
        state["write_format"] = write_format
        self._save_state(state)
        return info

    def poll(self) -> dict[str, object] | None:
        """Snapshot after an outside change to the Serato files.

        Our own writes are ignored. A change inside ``Lexicon`` or
        ``Export Backups`` is not a library change, because those folders
        are not read. The snapshot is taken after the other write.

        Returns:
            The undo record, or None when nothing outside changed.
        """
        self.check_version()
        if self._depth:
            return None
        current = self.fingerprint()
        state = self._load_state()
        previous = state.get("fingerprint")
        if not isinstance(previous, str):
            state["fingerprint"] = current
            self._save_state(state)
            return None
        if previous == current:
            return None
        source = "Lexicon" if self._lexicon_inferred() else None
        previous_id = self._latest_id()
        if source == "Lexicon":
            reason = (
                "Lexicon changed the Serato folder. This snapshot was taken after that write. "
                "A snapshot from before the write is not available."
            )
        else:
            reason = (
                "The Serato folder changed outside this app. This snapshot was taken after that change. "
                "A snapshot from before the change is not available."
            )
        info = self.take("external-change", reason, source=source)
        classified = self._classify_pending(previous_id, str(info["id"]))
        state = self._load_state()
        state["fingerprint"] = self.fingerprint()
        state["pending_undo"] = {
            "snapshot_id": info["id"],
            "restore_id": previous_id,
            "source": source,
            "kind": classified["kind"],
            "spotify_count": classified["spotify_count"],
        }
        self._save_state(state)
        if source == "Lexicon":
            message = (
                f"Lexicon changed the Serato folder. Snapshot {info['id']} was saved after that write. "
                f"Undo restores snapshot {previous_id}. "
                "This snapshot is from after Lexicon wrote; a copy from before that write is not available."
            )
        else:
            message = (
                f"The Serato folder changed outside this app. Snapshot {info['id']} was saved after the change. "
                f"Undo restores snapshot {previous_id}. "
                "This snapshot is from after the change; a copy from before the outside write is not available."
            )
        app_log.logger.info("%s", message)
        for handler in app_log.logger.handlers:
            handler.flush()
        return state["pending_undo"]

    def rebase_fingerprint(self) -> None:
        """Remember the current Serato files as unchanged."""
        state = self._load_state()
        state["fingerprint"] = self.fingerprint()
        self._save_state(state)

    def fingerprint(self) -> str:
        """Hash the names, sizes, and times of the watched Serato files.

        Returns:
            A digest. ``Lexicon`` and ``Export Backups`` are not included.
            The snapshot store itself is not included.
        """
        rows: list[str] = []
        library_dir = self.master.resolve().parent
        for name in ("master.sqlite", "master.sqlite-wal", "master.sqlite-shm", "root.sqlite"):
            path = library_dir / name
            rows.append(_stat_row(path, name))
        for spec in self._drive_specs():
            if not spec.present or spec.serato_root is None:
                rows.append(f"absent\0{spec.drive_id}")
                continue
            for rel, path in _iter_serato_files(spec.serato_root):
                rows.append(_stat_row(path, f"{spec.drive_id}/{rel}"))
        rows.sort()
        return hashlib.sha256("\n".join(rows).encode("utf-8")).hexdigest()

    def _diff(self, snapshot_id: str) -> dict[str, object]:
        """Compare the live library with one snapshot.

        Args:
            snapshot_id: Snapshot to treat as the restore target.

        Returns:
            Crate, track, cue, and grid differences.

        Raises:
            SnapshotError: If the snapshot cannot be read.
        """
        target = self.load(snapshot_id)
        current = self._live_contents()
        visible = {spec.drive_id for spec in self._drive_specs()}
        absent = {spec.drive_id for spec in self._drive_specs() if not spec.present}
        for crate in target["crates"]:
            drive_id = crate["drive_id"]
            if drive_id != "library" and (drive_id not in visible or drive_id in absent):
                crate["present"] = False
        for rows in (target["cues"], target["grids"], target["tags"]):
            for row in rows:
                drive_id = row["drive_id"]
                if drive_id not in visible or drive_id in absent:
                    row["present"] = False
        diff = _diff_contents(current, target, snapshot_id)
        skipped, readable = self._classify_crate_copies(snapshot_id)
        registered, notice = self._crates_to_register(snapshot_id, readable)
        diff["crates_registered"] = registered
        diff["crates_skipped"] = skipped
        diff["registration_warning"] = None if notice is None else notice.text
        diff["registration_warning_code"] = None if notice is None else notice.code
        return diff

    def _apply(
        self,
        snapshot_id: str,
        parts: frozenset[str] | None = None,
        *,
        keep: _KeepPlan | None = None,
    ) -> None:
        """Put one snapshot's files back.

        Args:
            snapshot_id: Snapshot whose hashes have been accepted.
            parts: Library parts to write. None writes the database, crates,
                and cue frames. A saved key is not written here.
            keep: Later crates and tracks to put back after the database
                replace. None is a full replace. Ignored for parts the plan
                does not cover.

        Raises:
            SnapshotError: If a path is not safe, a hash does not match, or
                a later row cannot be kept.
            FrameRewriteError: If an audio file cannot be restored.
            OSError: If a file cannot be replaced.
        """
        selected = _LIBRARY_PARTS if parts is None else parts
        manifest = self._manifest(snapshot_id)
        self._verify(manifest)
        fault = self.restore_fault
        if fault is not None and fault.before_apply is not None:
            fault.before_apply(snapshot_id)
        self._registered_crates = []
        self._refuse_if_running()
        if "database" in selected:
            self._apply_database(manifest)
            if keep is not None and keep.keeps_database():
                self._reinsert_kept(keep)
            self._refuse_if_running()
        if "drives" in selected:
            self._apply_drives(manifest, keep=keep)
            self._refuse_if_running()
        if "database" in selected and "drives" in selected:
            self._registered_crates = self._register_restored_crates(manifest)
            self._refuse_if_running()
        if "frames" in selected:
            self._apply_tracks(manifest)

    def _apply_database(self, manifest: Mapping[str, object]) -> None:
        """Replace the master and root databases.

        Args:
            manifest: Verified snapshot.
        """
        database = manifest.get("database")
        if not isinstance(database, dict):
            return
        library_dir = self.master.resolve().parent
        master = database.get("master")
        if isinstance(master, dict) and isinstance(master.get("sha256"), str):
            _replace_database(library_dir / "master.sqlite", self._read_blob(master["sha256"]), library_dir)
        root = database.get("root")
        if isinstance(root, dict) and isinstance(root.get("sha256"), str):
            _replace_database(library_dir / "root.sqlite", self._read_blob(root["sha256"]), library_dir)

    def _reinsert_kept(self, keep: _KeepPlan) -> None:
        """Put later rows back into the database this restore just wrote.

        Args:
            keep: Rows read from the library before the snapshot replaced it.

        Raises:
            SnapshotError: If the database is not the library file, or a
                later row collides with a row the snapshot already has.
        """
        if self.master.is_symlink():
            raise SnapshotError("Refusing to restore a database outside the library folder.")
        resolved = self.master.resolve()
        if not resolved.is_file() or resolved.is_symlink():
            raise SnapshotError("Refusing to restore a database outside the library folder.")
        library_dir = self.master.parent
        master = resolved.parent / "master.sqlite"
        if not _contained(master, library_dir):
            raise SnapshotError("Refusing to restore a database outside the library folder.")
        conn = sqlite3.connect(master)
        try:
            try:
                for table in _KEEP_TABLES:
                    rows = keep.rows.get(table) or []
                    if not rows:
                        continue
                    snap_cols = keep.snap_columns.get(table) or []
                    live_cols = keep.live_columns.get(table) or []
                    shared = [column for column in snap_cols if column in live_cols]
                    if "id" not in shared:
                        raise SnapshotError(KEEP_COLLISION)
                    live_index = {name: index for index, name in enumerate(live_cols)}
                    quoted = ", ".join(_ident(column) for column in shared)
                    placeholders = ", ".join("?" for _column in shared)
                    statement = (
                        f"INSERT OR ABORT INTO {_ident(table)} ({quoted}) VALUES ({placeholders})"
                    )
                    for row in rows:
                        conn.execute(statement, tuple(row[live_index[column]] for column in shared))
                conn.commit()
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except sqlite3.IntegrityError:
                conn.rollback()
                raise SnapshotError(KEEP_COLLISION) from None
            except BaseException:
                conn.rollback()
                raise
        finally:
            conn.close()
            _clear_sqlite_sidecars(master, library_dir)

    def _manifest_if_complete(self, snapshot_id: str) -> dict[str, object] | None:
        """Load one manifest, or None when that folder is not a complete snapshot.

        A legacy folder has no manifest. That is not a bad live database.
        A manifest that exists and cannot be read still raises.

        Args:
            snapshot_id: Snapshot id.

        Returns:
            The manifest, or None when the snapshot is incomplete.

        Raises:
            SnapshotError: If the manifest exists and cannot be read.
        """
        try:
            return self._manifest(snapshot_id)
        except SnapshotError as exc:
            if exc.message == "That snapshot is incomplete.":
                return None
            raise

    def _keep_report(self, snapshot_id: str, diff: Mapping[str, object], *, strict: bool) -> _KeepPlan:
        """Find crates and tracks added after one snapshot.

        The live database is copied and read. Nothing is written. A missing
        master file is an empty keep. A file that cannot be read is
        unreadable. A legacy folder has no manifest, so there is nothing to
        compare and the keep stays empty. ``strict`` raises before any drive
        is scanned.

        Args:
            snapshot_id: Snapshot to compare.
            diff: Diff whose ``cues`` list may name cue edits.
            strict: When true, an unreadable live database raises.

        Returns:
            The keep plan. Counts include a file-only later crate.

        Raises:
            SnapshotError: If ``strict`` is true and later crates cannot be read.
        """
        plan = _KeepPlan()
        cues = diff.get("cues")
        if isinstance(cues, list) and cues:
            plan.cues = CUE_NOT_KEPT
        manifest = self._manifest_if_complete(snapshot_id)
        created = None if manifest is None else _created_seconds(manifest.get("created"))
        self._fill_database_keep(plan, snapshot_id, created)
        if plan.unreadable and strict:
            raise SnapshotError(KEEP_UNREADABLE)
        if plan.unreadable:
            plan.undatable = True
        self._fill_drive_keep(plan, snapshot_id, created)
        return plan

    def _fill_database_keep(self, plan: _KeepPlan, snapshot_id: str, created: float | None) -> None:
        """Fill ``plan`` with later database rows.

        Args:
            plan: Plan to fill. An unreadable database sets ``unreadable``
                and does not copy rows.
            snapshot_id: Snapshot whose master bytes are the old rows.
            created: Snapshot time in seconds, or None when it cannot be read.
        """
        try:
            data = self.database_bytes(snapshot_id)
        except SnapshotError as exc:
            # A legacy folder has no manifest. That is not a bad live database.
            if exc.message == "That snapshot is incomplete.":
                return
            plan.unreadable = True
            return
        if data is None:
            return
        snap_tables = _read_keep_bytes(data)
        if snap_tables is None:
            plan.unreadable = True
            return
        names = _snap_container_names(snap_tables)
        master = self.master
        if master.is_symlink() or (master.exists() and not master.is_file()):
            plan.snap_names = names
            plan.unreadable = True
            return
        if not master.exists():
            plan.snap_names = names
            return
        live_tables = _read_keep_tables(master)
        if live_tables is None:
            plan.snap_names = names
            plan.unreadable = True
            return
        unreadable, snap_names, payload = _select_kept_rows(snap_tables, live_tables, created)
        plan.snap_names = snap_names
        if unreadable or payload is None:
            plan.unreadable = True
            return
        plan.crates += payload.crates
        plan.tracks += payload.tracks
        plan.undatable = plan.undatable or payload.undatable
        plan.container_ids = set(payload.container_ids)
        plan.asset_ids = set(payload.asset_ids)
        plan.membership_ids = set(payload.membership_ids)
        plan.rows = {table: list(rows) for table, rows in payload.rows.items()}
        plan.live_columns = dict(payload.live_columns)
        plan.snap_columns = dict(payload.snap_columns)
        plan.kept_names = set(payload.kept_names)

    def _fill_drive_keep(self, plan: _KeepPlan, snapshot_id: str, created: float | None) -> None:
        """Count later crate files on drives this restore would write.

        A file whose name is a snapshot crate is left for the replace to
        remove. A file whose name is a crate already counted from the
        database is kept and is not counted again.

        Args:
            plan: Plan to fill.
            snapshot_id: Snapshot whose crate list is the wanted set.
            created: Snapshot time in seconds, or None when it cannot be read.
        """
        manifest = self._manifest_if_complete(snapshot_id)
        if manifest is None:
            return
        for record in _drive_records(manifest):
            if not record.get("present"):
                continue
            root = _present_root(record, self._drive_specs())
            if root is None:
                continue
            wanted: set[str] = set()
            for item in record.get("files") or []:
                if not isinstance(item, dict):
                    continue
                raw = item.get("path")
                if not isinstance(raw, str):
                    continue
                try:
                    wanted.add(_safe_relative(raw))
                except SnapshotError:
                    continue
            kept: set[str] = set()
            for rel, path in _iter_serato_files(root):
                if rel in wanted:
                    continue
                name = Path(rel).name
                if not _is_crate_filename(name):
                    continue
                if _file_name_known(name, plan.snap_names):
                    continue
                if _file_name_known(name, plan.kept_names):
                    kept.add(rel)
                    continue
                try:
                    modified = path.stat().st_mtime
                except OSError:
                    kept.add(rel)
                    plan.crates += 1
                    plan.undatable = True
                    continue
                keep_file, undatable = _later_than(modified, created)
                if not keep_file:
                    continue
                kept.add(rel)
                plan.crates += 1
                if undatable:
                    plan.undatable = True
            if kept:
                drive_id = record.get("drive_id")
                key = "" if drive_id is None else str(drive_id)
                plan.drive_rels[key] = kept

    def _apply_drives(
        self,
        manifest: Mapping[str, object],
        *,
        keep: _KeepPlan | None = None,
    ) -> None:
        """Replace crate files on drives that are present.

        Args:
            manifest: Verified snapshot.
            keep: Later crate files to leave in place. None removes every
                file the snapshot does not list.

        Raises:
            SnapshotError: If a relative path is excluded or escapes the drive.
        """
        for record in _drive_records(manifest):
            if not record.get("present"):
                continue
            root = _present_root(record, self._drive_specs())
            if root is None:
                continue
            wanted: set[str] = set()
            for item in record.get("files") or []:
                if not isinstance(item, dict):
                    continue
                rel = _safe_relative(str(item.get("path") or ""))
                digest = item.get("sha256")
                name = Path(rel).name
                if not isinstance(digest, str):
                    if _is_crate_filename(name):
                        _warn_skipped_crate()
                        wanted.add(rel)
                        continue
                    raise SnapshotError("A snapshot file has no hash.")
                try:
                    data = self._read_blob(digest)
                except SnapshotError:
                    if _is_crate_filename(name):
                        _warn_skipped_crate()
                        wanted.add(rel)
                        continue
                    raise
                target = _join(root, rel)
                _atomic_write(target, data)
                wanted.add(rel)
            kept_rels = keep.rels_for(record.get("drive_id")) if keep is not None else set()
            for rel, path in _iter_serato_files(root):
                if rel in wanted or rel in kept_rels:
                    continue
                if path.is_symlink():
                    raise SnapshotError("Refusing to remove a shortcut in the Serato folder.")
                path.unlink()

    def _register_restored_crates(self, manifest: Mapping[str, object]) -> list[dict[str, object]]:
        """Write restored crate files into the database so Serato keeps them.

        Serato 4 and 5 rebuild the crate folder from ``master.sqlite`` on
        launch and delete a ``.crate`` or ``.scrate`` that database has
        never heard of. Files are read from the verified snapshot, including
        a drive that is not plugged in now, so the name is registered before
        that drive comes back. Serato is checked again here. The write uses
        ``begin_write(snapshot=False)`` so the restore journal stays put.
        ``restore`` calls this after ``_verify_applied``: the database it
        writes no longer matches the snapshot bytes, by design. A rollback
        does not call it, because the pre-restore library already agreed
        with its crate files.

        Args:
            manifest: Verified snapshot.

        Raises:
            SnapshotBlocked: If Serato DJ is running or holds the database.
            SnapshotError: If a crate cannot be stored. The restore rolls back.
        """
        import error_codes
        import library

        if not _snapshot_has_master(manifest):
            return []
        if not self.master.is_file() or self.master.is_symlink():
            return []
        if not library.can_register_crates(self.master):
            app_log.logger.warning("%s", error_codes.REGISTRATION_NO_SPACE)
            return []
        crates = _snapshot_crate_files(manifest, self._read_blob)
        if not crates:
            return []
        self._refuse_if_running()
        try:
            return library.register_restored_crates(crates)
        except library.SeratoOpen as exc:
            raise SnapshotBlocked(SERATO_RUNNING_MESSAGE) from exc
        except library.LibraryError as exc:
            raise SnapshotError(exc.message, exc.status) from exc

    def _classify_crate_copies(self, snapshot_id: str) -> tuple[list[dict[str, object]], set[str]]:
        """Split crate files into skipped copies and readable names.

        A crate with no hash, or a hash whose blob cannot be read, is
        skipped. The same basename on two drives is one row. A name that
        can be read from any drive is not skipped.

        Args:
            snapshot_id: Snapshot to read.

        Returns:
            Skipped rows (name, path, drive) and the casefolded basenames
            that have a readable copy. Nothing is written.
        """
        manifest = self._manifest(snapshot_id)
        first: dict[str, dict[str, object]] = {}
        readable: set[str] = set()
        for record in _drive_records(manifest):
            drive_id = str(record.get("drive_id") or "")
            label = str(record.get("label") or drive_id)
            for item in record.get("files") or []:
                if not isinstance(item, dict):
                    continue
                rel = str(item.get("path") or "")
                if _excluded_relative(rel):
                    continue
                name = Path(rel).name
                if not _is_crate_filename(name):
                    continue
                key = name.casefold()
                first.setdefault(key, {
                    "drive_id": drive_id,
                    "drive_label": label,
                    "name": Path(name).stem.replace("%%", " / "),
                    "path": rel,
                })
                digest = item.get("sha256")
                if not isinstance(digest, str):
                    continue
                try:
                    self._read_blob(digest)
                except SnapshotError:
                    continue
                readable.add(key)
        skipped = [row for key, row in first.items() if key not in readable]
        return skipped, readable

    def _crates_to_register(
        self,
        snapshot_id: str,
        readable: set[str] | None = None,
    ) -> tuple[list[dict[str, object]], CodedNotice | None]:
        """List crate files this restore would register, and any skip warning.

        A snapshot with no master database registers nothing, and those
        crate files are not listed. The same basename on two drives is one
        row. A database with no Serato Library root crate registers nothing
        and the warning explains that Serato may remove the files. A crate
        whose snapshot copy cannot be read is not listed here.

        Args:
            snapshot_id: Snapshot whose restore would register these crates.
            readable: Casefolded basenames that have a readable blob. None
                classifies the snapshot first.

        Returns:
            The rows, and the warning or None. Nothing is written.
        """
        import error_codes
        import library

        manifest = self._manifest(snapshot_id)
        if readable is None:
            _skipped, readable = self._classify_crate_copies(snapshot_id)
        if not _snapshot_has_master(manifest):
            return [], None
        with _manifest_master(manifest, self._read_blob) as master:
            if master is None or not library.can_register_crates(master):
                return [], CodedNotice(error_codes.REGISTRATION_NO_SPACE, "registration_no_space")
            known = library.crate_export_names(master)
        rows: list[dict[str, object]] = []
        seen: set[str] = set()
        for record in _drive_records(manifest):
            drive_id = str(record.get("drive_id") or "")
            label = str(record.get("label") or drive_id)
            for item in record.get("files") or []:
                if not isinstance(item, dict):
                    continue
                rel = str(item.get("path") or "")
                if _excluded_relative(rel):
                    continue
                name = Path(rel).name
                if not _is_crate_filename(name):
                    continue
                if not library.is_registerable_crate_name(name):
                    continue
                key = name.casefold()
                if key not in readable or key in seen or key in known:
                    continue
                seen.add(key)
                rows.append({
                    "drive_id": drive_id,
                    "drive_label": label,
                    "name": Path(name).stem.replace("%%", " / "),
                    "path": rel,
                })
        return rows, None

    def _apply_tracks(self, manifest: Mapping[str, object]) -> None:
        """Restore Serato frames in audio files on present drives.

        Args:
            manifest: Verified snapshot.
        """
        specs = {spec.drive_id: spec for spec in self._drive_specs()}
        for track in _track_records(manifest):
            if not track.get("present"):
                continue
            spec = specs.get(str(track.get("drive_id")))
            if spec is None or not spec.present or spec.music_root is None:
                continue
            raw_path = track.get("path")
            if not isinstance(raw_path, str):
                continue
            path = Path(raw_path)
            if not _contained(path, spec.music_root) or path.is_symlink() or not path.is_file():
                continue
            frames = track.get("frames")
            if not isinstance(frames, dict):
                continue
            restored: dict[str, bytes] = {}
            for kind in FRAME_KINDS:
                digest = frames.get(kind)
                if isinstance(digest, str):
                    restored[kind] = self._read_blob(digest)
            snapshot_frames.restore_stored_frames(path, restored)

    def _verify_applied(
        self,
        manifest: Mapping[str, object],
        parts: frozenset[str] | None = None,
        *,
        keep: _KeepPlan | None = None,
    ) -> None:
        """Re-hash the files this restore wrote and compare them with the manifest.

        The check reads the files. It does not open the live database, and
        it does not write. A mismatch raises so the caller can put the
        pre-restore snapshot back.

        Args:
            manifest: Manifest whose hashes were accepted before the write.
            parts: Library parts to check. None checks the database, crates,
                and cue frames.
            keep: Later rows and crate files that may differ from the snapshot.

        Raises:
            SnapshotError: If a restored database, crate file, or Serato
                frame does not match the manifest.
        """
        selected = _LIBRARY_PARTS if parts is None else parts
        if "database" in selected:
            self._verify_applied_database(manifest, keep=keep)
        if "drives" in selected:
            self._verify_applied_drives(manifest, keep=keep)
        if "frames" in selected:
            self._verify_applied_tracks(manifest)

    def _verify_applied_database(
        self,
        manifest: Mapping[str, object],
        *,
        keep: _KeepPlan | None = None,
    ) -> None:
        """Compare restored database rows with the snapshot plus registered crates.

        When no crate was registered, the file bytes must match the snapshot.
        When crates were registered, the rows must be the snapshot's rows
        plus exactly those crates. The live file is not opened.

        Args:
            manifest: Verified snapshot.
            keep: Later database rows that may remain. None expects the
                snapshot bytes unless crates were registered.

        Raises:
            SnapshotError: If a database file is missing, its bytes differ
                when nothing was registered, or its rows are not the snapshot
                plus the registered crates and the kept rows.
        """
        database = manifest.get("database")
        if not isinstance(database, dict):
            return
        library_dir = self.master.resolve().parent
        family: set[str] = set()
        for item in getattr(self, "_registered_crates", []) or []:
            if isinstance(item, dict) and isinstance(item.get("filename"), str):
                family |= _crate_family(item["filename"])
        keep_db = keep is not None and keep.keeps_database()
        names = {"master": "master.sqlite", "root": "root.sqlite"}
        for key, filename in names.items():
            record = database.get(key)
            if not isinstance(record, dict):
                continue
            digest = record.get("sha256")
            if not isinstance(digest, str):
                continue
            path = library_dir / filename
            if path.is_symlink() or not path.is_file():
                raise SnapshotError("The restored database does not match the snapshot.")
            use_rows = bool(family) or (key == "master" and keep_db)
            if not use_rows:
                if _sha256_file(path) != digest:
                    raise SnapshotError("The restored database does not match the snapshot.")
                continue
            kept_containers = keep.container_ids if keep_db and key == "master" and keep is not None else set()
            kept_assets = keep.asset_ids if keep_db and key == "master" and keep is not None else set()
            kept_memberships = keep.membership_ids if keep_db and key == "master" and keep is not None else set()
            if not _database_rows_match(
                self._read_blob(digest),
                path,
                family,
                kept_containers=kept_containers,
                kept_assets=kept_assets,
                kept_memberships=kept_memberships,
            ):
                raise SnapshotError("The restored database does not match the snapshot.")

    def _verify_applied_drives(
        self,
        manifest: Mapping[str, object],
        *,
        keep: _KeepPlan | None = None,
    ) -> None:
        """Compare restored crate files with the manifest hashes.

        A crate whose snapshot copy has no hash or cannot be read is left
        out of the comparison. Other files must still match.

        Args:
            manifest: Verified snapshot.
            keep: Later crate files that may remain beside the snapshot files.

        Raises:
            SnapshotError: If a crate file is missing, extra, or different.
        """
        for record in _drive_records(manifest):
            if not record.get("present"):
                continue
            root = _present_root(record, self._drive_specs())
            if root is None:
                continue
            wanted: dict[str, str] = {}
            skipped: set[str] = set()
            for item in record.get("files") or []:
                if not isinstance(item, dict):
                    continue
                rel = _safe_relative(str(item.get("path") or ""))
                digest = item.get("sha256")
                name = Path(rel).name
                if not isinstance(digest, str) or not _blob_readable(self, digest):
                    if _is_crate_filename(name):
                        skipped.add(rel)
                        continue
                    raise SnapshotError("A restored crate file does not match the snapshot.")
                wanted[rel] = digest
            for rel, digest in wanted.items():
                path = _join(root, rel)
                if path.is_symlink() or not path.is_file() or _sha256_file(path) != digest:
                    raise SnapshotError("A restored crate file does not match the snapshot.")
            kept_rels = keep.rels_for(record.get("drive_id")) if keep is not None else set()
            for rel, _path in _iter_serato_files(root):
                if rel not in wanted and rel not in skipped and rel not in kept_rels:
                    raise SnapshotError("A restored crate file does not match the snapshot.")

    def _blob_readable(self, digest: str) -> bool:
        """Return whether a snapshot blob can be read and matches its hash.

        Args:
            digest: Blob hash from the manifest.

        Returns:
            False when ``_read_blob`` refuses it, as ``_apply_drives`` does.
        """
        try:
            self._read_blob(digest)
        except SnapshotError:
            return False
        return True

    def _verify_applied_tracks(self, manifest: Mapping[str, object]) -> None:
        """Compare restored Serato frames with the manifest hashes.

        Args:
            manifest: Verified snapshot.

        Raises:
            SnapshotError: If a frame hash differs from the manifest.
        """
        specs = {spec.drive_id: spec for spec in self._drive_specs()}
        for track in _track_records(manifest):
            if not track.get("present"):
                continue
            spec = specs.get(str(track.get("drive_id")))
            if spec is None or not spec.present or spec.music_root is None:
                continue
            raw_path = track.get("path")
            if not isinstance(raw_path, str):
                continue
            path = Path(raw_path)
            if not _contained(path, spec.music_root) or path.is_symlink() or not path.is_file():
                continue
            frames = track.get("frames")
            if not isinstance(frames, dict):
                continue
            stored = snapshot_frames.read_stored_frames(path)
            for kind in FRAME_KINDS:
                digest = frames.get(kind)
                blob = stored.get(kind)
                if digest is None:
                    if blob is not None:
                        raise SnapshotError("A restored audio tag does not match the snapshot.")
                    continue
                if not isinstance(digest, str) or blob is None or hashlib.sha256(blob).hexdigest() != digest:
                    raise SnapshotError("A restored audio tag does not match the snapshot.")

    def _capture_database(self) -> dict[str, object]:
        """Snapshot the master database and root database.

        Returns:
            Hash, size, and integrity for each file that exists.
        """
        result: dict[str, object] = {"master": _sqlite_blob(self, self.master), "root": None}
        root = self.master.resolve().parent / "root.sqlite"
        if root.is_file() and not root.is_symlink():
            result["root"] = _sqlite_blob(self, root)
        return result

    def _capture_drives(self, previous: Mapping[str, object] | None) -> list[dict[str, object]]:
        """Snapshot crate files, carrying absent drives forward.

        Args:
            previous: The newest manifest, or None.

        Returns:
            Drive records. An absent drive keeps its earlier files and is
            marked not present. Those crates are not recorded as removed.
        """
        previous_drives = {str(item.get("drive_id")): item for item in _drive_records(previous)}
        seen: set[str] = set()
        records: list[dict[str, object]] = []
        for spec in self._drive_specs():
            seen.add(spec.drive_id)
            if spec.present and spec.serato_root is not None and spec.serato_root.is_dir():
                files = []
                for rel, path in _iter_serato_files(spec.serato_root):
                    data = path.read_bytes()
                    files.append({"path": rel, "sha256": self._put_blob(data), "size": len(data)})
                records.append({
                    "drive_id": spec.drive_id,
                    "label": spec.label,
                    "role": spec.role,
                    "present": True,
                    "root": str(spec.serato_root),
                    "music_root": None if spec.music_root is None else str(spec.music_root),
                    "files": files,
                })
            else:
                records.append(_carry_drive(previous_drives.get(spec.drive_id), spec))
        for drive_id, old in previous_drives.items():
            if drive_id not in seen:
                records.append(_carry_drive(old, None))
        return records

    def _capture_tracks(
        self,
        previous: Mapping[str, object] | None,
        drives: Sequence[Mapping[str, object]],
    ) -> list[dict[str, object]]:
        """Snapshot Serato frames, carrying tracks on absent drives forward.

        Args:
            previous: The newest manifest, or None.
            drives: Drive records just captured.

        Returns:
            Track records. A track on an absent drive stays in the list
            with ``present`` false. It is not recorded as removed.
        """
        absent = {str(item.get("drive_id")) for item in drives if not item.get("present")}
        records: list[dict[str, object]] = []
        seen: set[str] = set()
        for spec in self._drive_specs():
            if not spec.present or spec.music_root is None:
                continue
            for path in _audio_paths(self.master, spec, drives):
                key = str(path)
                if key in seen:
                    continue
                seen.add(key)
                stored = snapshot_frames.read_stored_frames(path)
                frames: dict[str, str | None] = {}
                for kind in FRAME_KINDS:
                    blob = stored.get(kind)
                    frames[kind] = None if blob is None else self._put_blob(blob)
                records.append({
                    "path": key,
                    "drive_id": spec.drive_id,
                    "present": True,
                    "frames": frames,
                    "overview_sha256": _overview_sha256(path),
                })
        for track in _track_records(previous):
            drive_id = str(track.get("drive_id") or "")
            path = track.get("path")
            if drive_id in absent and isinstance(path, str) and path not in seen:
                carried = dict(track)
                carried["present"] = False
                records.append(carried)
                seen.add(path)
        return records

    def _live_contents(self) -> SnapshotContents:
        """Read the library as it is now, without writing a snapshot.

        Returns:
            The same shape as ``load``, with an empty id.
        """
        drives = self._capture_drives_live()
        tracks = self._capture_tracks_live(drives)
        manifest = {
            "format": FORMAT,
            "id": "live",
            "created": _now(),
            "trigger": "manual",
            "reason": "The library as it is now.",
            "source": None,
            "serato_version": read_install().version,
            "serato_build": read_install().build,
            "database": {"master": None, "root": None},
            "drives": drives,
            "tracks": tracks,
        }
        reader = _live_reader(drives, tracks)
        contents = _contents(manifest, reader)
        contents["crates"].extend(_query_sqlite_crates(self.master))
        return contents

    def _capture_drives_live(self) -> list[dict[str, object]]:
        """Read crate files without storing blobs.

        Returns:
            Drive records whose file entries hold raw bytes under ``data``.
        """
        records = []
        for spec in self._drive_specs():
            if not spec.present or spec.serato_root is None or not spec.serato_root.is_dir():
                records.append({
                    "drive_id": spec.drive_id,
                    "label": spec.label,
                    "role": spec.role,
                    "present": False,
                    "root": None,
                    "music_root": None,
                    "files": [],
                })
                continue
            files = []
            for rel, path in _iter_serato_files(spec.serato_root):
                data = path.read_bytes()
                files.append({"path": rel, "sha256": hashlib.sha256(data).hexdigest(), "size": len(data), "data": data})
            records.append({
                "drive_id": spec.drive_id,
                "label": spec.label,
                "role": spec.role,
                "present": True,
                "root": str(spec.serato_root),
                "music_root": None if spec.music_root is None else str(spec.music_root),
                "files": files,
            })
        return records

    def _capture_tracks_live(self, drives: Sequence[Mapping[str, object]]) -> list[dict[str, object]]:
        """Read Serato frames without storing blobs.

        Args:
            drives: Live drive records.

        Returns:
            Track records. Frame values are hashes. The bytes are reread
            while the contents are built.
        """
        records = []
        for spec in self._drive_specs():
            if not spec.present or spec.music_root is None:
                continue
            for path in _audio_paths(self.master, spec, drives):
                stored = snapshot_frames.read_stored_frames(path)
                frames: dict[str, str | None] = {}
                for kind in FRAME_KINDS:
                    blob = stored.get(kind)
                    frames[kind] = None if blob is None else hashlib.sha256(blob).hexdigest()
                records.append({
                    "path": str(path),
                    "drive_id": spec.drive_id,
                    "present": True,
                    "frames": frames,
                    "stored": stored,
                    "overview_sha256": _overview_sha256(path),
                })
        return records

    def _drive_specs(self) -> list[DriveSpec]:
        """Return the drives configured for this store.

        Returns:
            The list passed to the store, or the discovered list.
        """
        if self.drives is not None:
            return list(self.drives)
        return discover_drives()

    def _classify_pending(self, previous_id: str | None, new_id: str) -> dict[str, object]:
        """Name an outside change by comparing two snapshot copies.

        Args:
            previous_id: Snapshot from before the outside write.
            new_id: Snapshot taken after that write.

        Returns:
            ``kind`` and ``spotify_count``. A missing previous snapshot is
            ``other`` with a count of zero.

        Raises:
            sqlite3.Error: If a snapshot copy cannot be read. The caller
                does not record the undo until this returns.
        """
        import spotify_outside

        if not previous_id:
            return {"kind": "other", "spotify_count": 0}
        before_manifest = self._manifest(previous_id)
        after_manifest = self._manifest(new_id)
        before_frames = spotify_outside.frame_index(before_manifest)
        after_frames = spotify_outside.frame_index(after_manifest)
        with _manifest_master(before_manifest, self._read_blob) as before_db, _manifest_master(
            after_manifest, self._read_blob
        ) as after_db:
            if before_db is None or after_db is None:
                return {"kind": "other", "spotify_count": 0}
            return spotify_outside.classify_databases(
                before_db, after_db, before_frames, after_frames
            )

    def _attach_analysis(self, diff: dict[str, object], snapshot_id: str, include_analysis: bool) -> None:
        """Add Spotify analysis rows to a restore plan.

        The live database is opened read-only. A missing snapshot database
        leaves the analysis lists empty.

        Args:
            diff: Plan dict from ``_diff``.
            snapshot_id: Snapshot being reviewed.
            include_analysis: When false, analysis-only Spotify rows are hidden.
        """
        import spotify_outside

        empty = {
            "analysis": [],
            "analysis_hidden": [],
            "include_analysis": bool(include_analysis),
            "spotify_analysis_count": 0,
        }
        if not self.master.is_file() or self.master.is_symlink():
            diff.update(empty)
            return
        manifest = self._manifest(snapshot_id)
        live_tracks = self._capture_tracks_live(self._capture_drives_live())
        live_frames = spotify_outside.frame_index({"tracks": live_tracks})
        snap_frames = spotify_outside.frame_index(manifest)
        with _manifest_master(manifest, self._read_blob) as snap_db:
            if snap_db is None:
                diff.update(empty)
                return
            try:
                spotify_outside.apply_restore_filter(
                    diff,
                    self.master,
                    snap_db,
                    live_frames,
                    snap_frames,
                    include_analysis,
                )
            except sqlite3.Error:
                diff.update(empty)

    def _lexicon_inferred(self) -> bool:
        """Return whether the outside change looks like Lexicon.

        A running Lexicon process counts. So does a ``Lexicon`` directory
        whose own timestamp is within a few seconds of the Serato files.
        The directory is stated, not listed, and nothing inside it is opened.

        Returns:
            True when the source can be named Lexicon.
        """
        try:
            names = self.process_names()
        except (OSError, subprocess.TimeoutExpired):
            names = []
        for name in names:
            if "lexicon" in Path(str(name)).name.lower():
                return True
        newest = 0.0
        for spec in self._drive_specs():
            if not spec.present or spec.serato_root is None:
                continue
            for _rel, path in _iter_serato_files(spec.serato_root):
                try:
                    newest = max(newest, path.stat().st_mtime)
                except OSError:
                    continue
            folder = spec.serato_root / "Lexicon"
            try:
                if not folder.is_dir() or folder.is_symlink():
                    continue
                modified = folder.stat().st_mtime
            except OSError:
                continue
            if newest and abs(modified - newest) <= _LEXICON_WINDOW:
                return True
        return False

    def _verify(self, manifest: Mapping[str, object]) -> None:
        """Check every path and every blob hash.

        Args:
            manifest: Snapshot manifest.

        Raises:
            SnapshotError: If a path is unsafe or a hash does not match.
        """
        for record in _drive_records(manifest):
            for item in record.get("files") or []:
                if not isinstance(item, dict):
                    continue
                rel = str(item.get("path") or "")
                _safe_relative(rel)
                digest = item.get("sha256")
                data = item.get("data")
                if isinstance(data, bytes):
                    if hashlib.sha256(data).hexdigest() != digest:
                        raise SnapshotError("A snapshot file does not match its hash.")
                elif isinstance(digest, str):
                    if _is_crate_filename(Path(rel).name):
                        try:
                            self._read_blob(digest)
                        except SnapshotError:
                            continue
                    else:
                        self._read_blob(digest)
        for track in _track_records(manifest):
            frames = track.get("frames")
            stored = track.get("stored")
            if not isinstance(frames, dict):
                continue
            for kind in FRAME_KINDS:
                digest = frames.get(kind)
                if not isinstance(digest, str):
                    continue
                if isinstance(stored, dict) and isinstance(stored.get(kind), bytes):
                    if hashlib.sha256(stored[kind]).hexdigest() != digest:
                        raise SnapshotError("A snapshot frame does not match its hash.")
                else:
                    self._read_blob(digest)
        database = manifest.get("database")
        if isinstance(database, dict):
            for name in ("master", "root"):
                item = database.get(name)
                if isinstance(item, dict) and isinstance(item.get("sha256"), str):
                    blob = self._read_blob(item["sha256"])
                    if blob[:15] != b"SQLite format 3":
                        raise SnapshotError("A database snapshot is not a SQLite file.")

    def _put_blob(self, data: bytes) -> str:
        """Store bytes by their hash.

        Args:
            data: Bytes to store.

        Returns:
            The SHA-256 hex digest.

        Raises:
            SnapshotError: If the bytes on disk do not match the hash.
        """
        digest = hashlib.sha256(data).hexdigest()
        path = self._blob_path(digest)
        if path.is_file() and not path.is_symlink():
            existing = path.read_bytes()
            if existing != data or hashlib.sha256(existing).hexdigest() != digest:
                raise SnapshotError("A stored snapshot blob does not match its hash.")
            return digest
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.parent / f".{digest}.{secrets.token_hex(4)}.tmp"
        try:
            with temporary.open("wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
        finally:
            if temporary.exists():
                temporary.unlink()
        written = path.read_bytes()
        if written != data or hashlib.sha256(written).hexdigest() != digest:
            raise SnapshotError("A snapshot blob failed its hash check.")
        return digest

    def _read_blob(self, digest: str) -> bytes:
        """Read one blob and check its hash.

        Args:
            digest: SHA-256 hex digest.

        Returns:
            The blob bytes.

        Raises:
            SnapshotError: If the blob is missing, a shortcut, or mismatched.
        """
        path = self._blob_path(digest)
        base = os.path.realpath(self.objects)
        resolved = os.path.realpath(path)
        prefix = base + os.sep
        if not resolved.startswith(prefix) or Path(base) not in Path(resolved).parents:
            raise SnapshotError("A snapshot blob escapes the store.")
        if os.path.islink(resolved) or not os.path.isfile(resolved):
            raise SnapshotError("A snapshot blob is missing.")
        data = Path(resolved).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise SnapshotError("A snapshot blob does not match its hash.")
        return data

    def _blob_path(self, digest: str) -> Path:
        """Return the path for one content hash.

        Args:
            digest: SHA-256 hex digest.

        Returns:
            A path inside the object store.

        Raises:
            SnapshotError: If the digest is not 64 hex characters or the
                path would leave the store.
        """
        if not _HEX_RE.fullmatch(digest):
            raise SnapshotError("A snapshot hash is not valid.")
        try:
            return _realpath_within(self.objects, digest[:2], digest)
        except OSError as exc:
            raise SnapshotError("A snapshot blob escapes the store.") from exc

    def _manifest(self, snapshot_id: str) -> dict[str, object]:
        """Load one manifest.

        Args:
            snapshot_id: Snapshot id.

        Returns:
            The manifest object.

        Raises:
            SnapshotError: If the id or the file is not valid.
        """
        folder = self._snapshot_dir(snapshot_id)
        if not is_complete(folder):
            raise SnapshotError("That snapshot is incomplete.", 404)
        base = os.path.realpath(folder)
        full = os.path.normpath(os.path.join(base, "manifest.json"))
        prefix = base + os.sep
        if not full.startswith(prefix):
            raise SnapshotError("That snapshot could not be read.")
        try:
            resolved = os.path.realpath(full)
            if not resolved.startswith(prefix) or Path(base) not in Path(resolved).parents:
                raise SnapshotError("That snapshot could not be read.")
            manifest = json.loads(Path(resolved).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeError) as exc:
            raise SnapshotError("That snapshot could not be read.") from exc
        if not isinstance(manifest, dict) or manifest.get("id") != snapshot_id:
            raise SnapshotError("That snapshot could not be read.")
        if not _body_digest_matches(manifest, self._manifest_key()):
            raise SnapshotError("That snapshot manifest does not match its hash.")
        return manifest

    def _snapshot_dir(self, snapshot_id: str) -> Path:
        """Return the directory for one snapshot id.

        Args:
            snapshot_id: Snapshot id.

        Returns:
            A path inside the manifest directory.

        Raises:
            SnapshotError: If the id is not valid or leaves the directory.
        """
        if not _ID_RE.fullmatch(snapshot_id):
            raise SnapshotError("That snapshot id is not valid.")
        try:
            return _realpath_within(self.manifests, snapshot_id)
        except OSError as exc:
            raise SnapshotError("That snapshot id is not valid.") from exc

    def _manifest_path(self, snapshot_id: str) -> Path:
        """Return the directory for one snapshot id.

        Args:
            snapshot_id: Snapshot id.

        Returns:
            The same path as ``_snapshot_dir``.
        """
        return self._snapshot_dir(snapshot_id)

    def _write_manifest(
        self,
        manifest: dict[str, object],
        extra: Mapping[str, bytes] | None = None,
    ) -> None:
        """Publish a manifest only after its blobs have been verified.

        The directory is written as ``id.partial``, ``COMPLETE`` is last, and
        the directory is renamed to ``id``. A failed attempt is not listed.

        Args:
            manifest: Manifest to write. Its id and sha256 change if the name
                exists.
            extra: More files published in the same directory. Names are one
                path component. Secret bytes do not include the snapshot id.

        Raises:
            SnapshotError: If a free id cannot be created.
        """
        self.manifests.mkdir(parents=True, exist_ok=True)
        for _attempt in range(5):
            snapshot_id = str(manifest["id"])
            folder = self._snapshot_dir(snapshot_id)
            if folder.exists():
                manifest["id"] = _new_id()
                manifest.pop("sha256", None)
                continue
            manifest.pop("sha256", None)
            manifest["sha256"] = _body_digest(manifest, self._manifest_key())
            payload = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode("utf-8")
            files: dict[str, bytes] = {"manifest.json": payload}
            if extra:
                files.update(extra)
            try:
                _publish_directory(folder, files)
            except FileExistsError:
                manifest["id"] = _new_id()
                manifest.pop("sha256", None)
                continue
            return
        raise SnapshotError("A snapshot id could not be saved.")

    def _latest_manifest(self) -> dict[str, object] | None:
        """Return the newest manifest, or None.

        Returns:
            The manifest, or None when the store is empty.
        """
        rows = self.list_snapshots()
        if not rows:
            return None
        return self._manifest(rows[0]["id"])

    def _latest_id(self) -> str | None:
        """Return the newest snapshot id.

        Returns:
            The id, or None when the store is empty.
        """
        rows = self.list_snapshots()
        if not rows:
            return None
        return rows[0]["id"]

    def _load_state(self) -> dict[str, object]:
        """Read the store state file.

        Returns:
            A dict. A missing or unreadable file returns an empty dict.
        """
        path = self.root / "state.json"
        if not path.is_file() or path.is_symlink():
            return {}
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeError):
            return {}
        return loaded if isinstance(loaded, dict) else {}

    def _save_state(self, state: Mapping[str, object]) -> None:
        """Replace the store state file.

        Args:
            state: JSON-ready state.
        """
        self.root.mkdir(parents=True, exist_ok=True)
        _atomic_write(self.root / "state.json", (json.dumps(state, indent=2, sort_keys=True) + "\n").encode("utf-8"))

    def _remember_version(self, install: SeratoInstall) -> None:
        """Record the version stored in the snapshot just saved.

        Args:
            install: Version and build that were written into the manifest.
        """
        state = self._load_state()
        state["observed_version"] = install.version
        state["observed_build"] = install.build
        self._save_state(state)


class FolderWatch:
    """Poll the Serato files and snapshot outside changes."""

    def __init__(self, interval: float = 5.0):
        """Store the poll interval.

        Args:
            interval: Seconds between polls.
        """
        self.interval = interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        """Start the poll thread if it is not already running."""
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="serato-snapshot-watch", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Stop the poll thread."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)

    def _loop(self) -> None:
        """Poll until stopped. A failed poll is logged and does not exit."""
        while not self._stop.wait(self.interval):
            try:
                current_store().poll()
            except Exception:
                app_log.logger.exception("Snapshot watch failed.")


def start_watch() -> None:
    """Start the folder watch unless it is switched off for a test."""
    global _watch
    if app_env.get("DISABLE_WATCH") == "1":
        return
    if _watch is None:
        _watch = FolderWatch()
    _watch.start()


def stop_watch() -> None:
    """Stop the folder watch."""
    if _watch is not None:
        _watch.stop()


def discover_drives() -> list[DriveSpec]:
    """Find ``_Serato_`` folders for the live library.

    Returns:
        An empty list when this process is using a relocated library.
        Otherwise the Music folder and mounted volumes that contain
        ``_Serato_``.
    """
    if not _using_live_library():
        return []
    found: list[DriveSpec] = []
    music = Path.home() / "Music"
    internal = music / "_Serato_"
    if internal.is_dir() and not internal.is_symlink():
        found.append(DriveSpec(
            drive_id=_volume_key(internal) or "internal-music",
            label="Music",
            serato_root=internal,
            music_root=music,
            role="internal",
            present=True,
        ))
    for root in _external_roots():
        found.append(DriveSpec(
            drive_id=_volume_key(root) or f"drive-{root.parent.name}",
            label=root.parent.name or root.name,
            serato_root=root,
            music_root=root.parent,
            role="external",
            present=True,
        ))
    return found


def drives_for_backup() -> list[DriveSpec]:
    """Return drives a plain backup should record.

    Present drives come from :func:`discover_drives`. A drive the newest
    snapshot already stored, and that is not mounted now, is included with
    ``present`` false so the backup can list it without treating it as a
    failure. A relocated library discovers no present drives. The newest
    snapshot is read from the store this process already has open. When
    none is open, the store is opened with recovery off. A backup that
    runs inside a restore must not roll that restore's journal back, and
    must not take the backup lock again.

    Returns:
        Drive specs. Nothing is written.
    """
    found = discover_drives()
    seen = {spec.drive_id for spec in found}
    previous = _manifest_for_backup()
    for record in _drive_records(previous):
        drive_id = str(record.get("drive_id") or "")
        if not drive_id or drive_id in seen:
            continue
        label = record.get("label")
        role = record.get("role")
        found.append(DriveSpec(
            drive_id=drive_id,
            label=label if isinstance(label, str) and label else drive_id,
            serato_root=None,
            music_root=None,
            role=role if role in {"internal", "external"} else "external",
            present=False,
        ))
    return found


def _manifest_for_backup() -> dict[str, object] | None:
    """Return the newest snapshot manifest without recovering a restore.

    Returns:
        The manifest, or None when the store cannot be read. An unfinished
        restore is left as it is.
    """
    import library

    master = Path(library.MASTER).resolve()
    store = _stores.get(str(master))
    if store is None:
        store = SnapshotStore(master, recover=False)
    try:
        return store._latest_manifest()
    except (OSError, SnapshotError):
        return None


def default_process_names() -> list[str]:
    """Return command names of running processes.

    Returns:
        Base names from ``ps`` or image names from ``tasklist``. An empty
        list when the command cannot be run.
    """
    try:
        if sys.platform == "win32":
            return [row[0] for row in csv.reader(io.StringIO(_run(detection_command("win32")))) if row]
        return [line.strip() for line in _run(detection_command(sys.platform)).splitlines() if line.strip()]
    except (OSError, subprocess.TimeoutExpired):
        return []


def _sqlite_blob(store: SnapshotStore, source: Path) -> dict[str, object]:
    """Back up one SQLite file into the content store.

    Args:
        store: Store that receives the blob.
        source: Database to copy.

    Returns:
        Hash, size, and integrity. The integrity text is ``ok`` or ``failed``.
    """
    fd, name = tempfile.mkstemp(prefix="serato-snapdb-", suffix=".sqlite")
    os.close(fd)
    dest = Path(name)
    try:
        dest.unlink()
        with closing(sqlite3.connect(f"file:{source}?mode=ro", uri=True)) as src:
            with closing(sqlite3.connect(dest)) as copied:
                src.backup(copied)
        integrity = "failed"
        try:
            with closing(sqlite3.connect(f"file:{dest}?mode=ro", uri=True)) as conn:
                row = conn.execute("PRAGMA integrity_check").fetchone()
            if row and row[0] == "ok":
                integrity = "ok"
        except sqlite3.Error:
            integrity = "failed"
        data = dest.read_bytes()
    finally:
        dest.unlink(missing_ok=True)
    return {"sha256": store._put_blob(data), "size": len(data), "integrity": integrity}


def _stored_label(value: object) -> str:
    """Return a manifest label capped at 80 characters.

    Args:
        value: Stored ``label`` field.

    Returns:
        Stripped text, or an empty string when the field is not text.
    """
    if not isinstance(value, str):
        return ""
    return value.strip()[:_LABEL_LIMIT]


def _info(manifest: Mapping[str, object]) -> SnapshotInfo:
    """Build the public summary for one manifest.

    Args:
        manifest: Stored manifest.

    Returns:
        The summary row.
    """
    unavailable = [
        str(item.get("label") or item.get("drive_id"))
        for item in _drive_records(manifest)
        if not item.get("present")
    ]
    database = manifest.get("database")
    integrity = "ok"
    if isinstance(database, dict):
        master = database.get("master")
        if isinstance(master, dict) and master.get("integrity") not in (None, "ok"):
            integrity = "failed"
    source = manifest.get("source")
    touched_raw = manifest.get("touched")
    return {
        "id": str(manifest.get("id") or ""),
        "created": str(manifest.get("created") or ""),
        "trigger": str(manifest.get("trigger") or ""),
        "reason": str(manifest.get("reason") or ""),
        "source": source if isinstance(source, str) else None,
        "serato_version": str(manifest.get("serato_version") or "unknown"),
        "serato_build": str(manifest.get("serato_build") or "unknown"),
        "unavailable_drives": unavailable,
        "integrity": integrity,
        "touched": (
            [str(item) for item in touched_raw]
            if isinstance(touched_raw, list)
            else []
        ),
        "label": _stored_label(manifest.get("label")),
        "held": manifest.get("held") is True,
        "contains_secrets": manifest.get("contains_secrets") is True,
    }


def _contents(manifest: Mapping[str, object], reader: Callable[[str], bytes]) -> SnapshotContents:
    """Parse crates, cues, grids, and autotags from a manifest.

    Args:
        manifest: Snapshot or live manifest.
        reader: Returns blob bytes for a hash. Live reads pass a reader that
            understands inline bytes.

    Returns:
        The loaded snapshot.
    """
    crates: list[CrateView] = []
    for record in _drive_records(manifest):
        present = bool(record.get("present"))
        drive_id = str(record.get("drive_id") or "")
        label = str(record.get("label") or drive_id)
        for item in record.get("files") or []:
            if not isinstance(item, dict):
                continue
            rel = str(item.get("path") or "")
            data = item.get("data")
            if not isinstance(data, bytes):
                digest = item.get("sha256")
                if not isinstance(digest, str):
                    continue
                try:
                    data = reader(digest)
                except SnapshotError:
                    if _is_crate_filename(Path(rel).name):
                        continue
                    raise
            crates.extend(_crates_from_file(drive_id, label, present, rel, data))
    crates.extend(_sqlite_crates(manifest, reader))
    cues: list[CueTrackView] = []
    grids: list[GridTrackView] = []
    tag_rows: list[TagView] = []
    for track in _track_records(manifest):
        frames = track.get("frames")
        stored = track.get("stored") if isinstance(track.get("stored"), dict) else {}
        if not isinstance(frames, dict):
            continue
        path = str(track.get("path") or "")
        drive_id = str(track.get("drive_id") or "")
        present = bool(track.get("present"))
        for kind in FRAME_KINDS:
            digest = frames.get(kind)
            blob = stored.get(kind) if isinstance(stored, dict) else None
            if not isinstance(blob, bytes):
                if not isinstance(digest, str):
                    continue
                blob = reader(digest)
            if not isinstance(digest, str):
                digest = hashlib.sha256(blob).hexdigest()
            if not isinstance(blob, bytes):
                continue
            payload = snapshot_frames.payload_from_stored(blob)
            if kind == "Markers2":
                parsed = snapshot_frames.parse_markers_payload(payload)
                cues.append({
                    "path": path,
                    "drive_id": drive_id,
                    "present": present,
                    "sha256": digest,
                    "cues": list(parsed["cues"]),
                    "loops": list(parsed["loops"]),
                    "flips": list(parsed["flips"]),
                })
            elif kind == "BeatGrid":
                grids.append({
                    "path": path,
                    "drive_id": drive_id,
                    "present": present,
                    "sha256": digest,
                    "markers": list(snapshot_frames.parse_beatgrid_payload(payload)),
                })
            else:
                tag_rows.append({
                    "path": path,
                    "drive_id": drive_id,
                    "present": present,
                    "kind": kind,
                    "sha256": digest,
                    "size": len(blob),
                })
    return {"info": _info(manifest), "crates": crates, "cues": cues, "grids": grids, "tags": tag_rows}


def _crates_from_file(drive_id: str, label: str, present: bool, rel: str, data: bytes) -> list[CrateView]:
    """Turn one Serato file into crate rows.

    Args:
        drive_id: Drive id.
        label: Drive label.
        present: Whether the drive is available.
        rel: Path relative to ``_Serato_``.
        data: File bytes.

    Returns:
        One row for a crate file or for database V2. Other files add nothing.
    """
    name = Path(rel).name
    suffix = Path(rel).suffix.lower()
    if name == "database V2":
        return [{
            "drive_id": drive_id,
            "drive_label": label,
            "present": present,
            "name": "database V2",
            "path": rel,
            "source": "database-v2",
            "tracks": parse_serato_bytes(data),
        }]
    if suffix not in {".crate", ".scrate"}:
        return []
    label_name = Path(rel).stem.replace("%%", " / ")
    return [{
        "drive_id": drive_id,
        "drive_label": label,
        "present": present,
        "name": label_name,
        "path": rel,
        "source": "smart-crate" if suffix == ".scrate" else "crate",
        "tracks": parse_serato_bytes(data),
    }]


def _sqlite_crates(manifest: Mapping[str, object], reader: Callable[[str], bytes]) -> list[CrateView]:
    """Read crate rows from the snapshotted master database.

    Args:
        manifest: Manifest with a master hash or no database snapshot.
        reader: Returns blob bytes for a hash.

    Returns:
        Crates from the ``container`` table. Type 0, the space root, is
        omitted. A database without that table returns nothing.
    """
    database = manifest.get("database")
    if not isinstance(database, dict):
        return []
    master = database.get("master")
    if not isinstance(master, dict) or not isinstance(master.get("sha256"), str):
        return []
    try:
        data = reader(master["sha256"])
    except SnapshotError:
        return []
    fd, name = tempfile.mkstemp(prefix="serato-snapread-", suffix=".sqlite")
    os.close(fd)
    path = Path(name)
    crates: list[CrateView] = []
    try:
        path.write_bytes(data)
        with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as conn:
            try:
                cursor = conn.execute(
                    "SELECT id, name, type FROM container WHERE type != 0 ORDER BY list_order, id"
                )
                rows = [tuple(row) for row in cursor]
                cursor.close()
            except sqlite3.Error:
                return []
            for row in rows:
                tracks: list[str] = []
                try:
                    found_cursor = conn.execute(
                        """
                        SELECT asset.portable_id FROM container_asset
                        JOIN asset ON asset.id = container_asset.asset_id
                        WHERE container_asset.container_id = ?
                        ORDER BY container_asset.list_order
                        """,
                        (row[0],),
                    )
                    found = [tuple(item) for item in found_cursor]
                    found_cursor.close()
                    tracks = [str(item[0]) for item in found if item[0]]
                except sqlite3.Error:
                    tracks = []
                raw_name = str(row[1] or "")
                crates.append({
                    "drive_id": "library",
                    "drive_label": "Library",
                    "present": True,
                    "name": raw_name.split("\U00105e8a", 1)[0],
                    "path": f"container/{row[0]}",
                    "source": "database",
                    "tracks": tracks,
                })
    finally:
        path.unlink(missing_ok=True)
    return crates


def _query_sqlite_crates(master: Path) -> list[CrateView]:
    """Read crate rows from the live master database.

    Args:
        master: Database file.

    Returns:
        Crates from the ``container`` table. A missing table returns nothing.
        The file is opened read-only.
    """
    if not master.is_file() or master.is_symlink():
        return []
    crates: list[CrateView] = []
    try:
        with closing(sqlite3.connect(f"file:{master}?mode=ro", uri=True)) as conn:
            cursor = conn.execute(
                "SELECT id, name, type FROM container WHERE type != 0 ORDER BY list_order, id"
            )
            rows = [tuple(row) for row in cursor]
            cursor.close()
            for row in rows:
                found_cursor = conn.execute(
                    """
                    SELECT asset.portable_id FROM container_asset
                    JOIN asset ON asset.id = container_asset.asset_id
                    WHERE container_asset.container_id = ?
                    ORDER BY container_asset.list_order
                    """,
                    (row[0],),
                )
                found = [tuple(item) for item in found_cursor]
                found_cursor.close()
                raw_name = str(row[1] or "")
                crates.append({
                    "drive_id": "library",
                    "drive_label": "Library",
                    "present": True,
                    "name": raw_name.split("\U00105e8a", 1)[0],
                    "path": f"container/{row[0]}",
                    "source": "database",
                    "tracks": [str(item[0]) for item in found if item[0]],
                })
    except sqlite3.Error:
        return crates
    return crates


def _diff_contents(
    current: SnapshotContents,
    target: SnapshotContents,
    snapshot_id: str,
) -> dict[str, object]:
    """Compare two loaded snapshots.

    Args:
        current: The library as it is now.
        target: The snapshot that would be restored.
        snapshot_id: Target id, reported on the result.

    Returns:
        Added, removed, and changed crates and tracks, plus per-file cue
        and grid differences. An unavailable drive is listed as unavailable
        and is not listed as removed.
    """
    unavailable = {
        crate["drive_id"]
        for crate in target["crates"]
        if not crate["present"]
    }
    unavailable.update(
        track["drive_id"] for track in target["cues"] if not track["present"]
    )
    unavailable.update(
        track["drive_id"] for track in target["tags"] if not track["present"]
    )
    current_crates = {_crate_key(crate): crate for crate in current["crates"] if crate["drive_id"] not in unavailable}
    target_crates = {_crate_key(crate): crate for crate in target["crates"] if crate["drive_id"] not in unavailable}
    added = [_public_crate(target_crates[key]) for key in target_crates if key not in current_crates]
    removed = [_public_crate(current_crates[key]) for key in current_crates if key not in target_crates]
    changed = []
    for key in current_crates.keys() & target_crates.keys():
        before = list(current_crates[key]["tracks"])
        after = list(target_crates[key]["tracks"])
        if before != after:
            changed.append({
                "drive_id": target_crates[key]["drive_id"],
                "name": target_crates[key]["name"],
                "path": target_crates[key]["path"],
                "tracks_added": [item for item in after if item not in before],
                "tracks_removed": [item for item in before if item not in after],
            })
    current_tracks = {_track_key(track): track for track in _track_views(current) if track["drive_id"] not in unavailable}
    target_tracks = {_track_key(track): track for track in _track_views(target) if track["drive_id"] not in unavailable}
    cue_diffs = []
    grid_diffs = []
    for key in sorted(set(current_tracks) | set(target_tracks)):
        before = current_tracks.get(key)
        after = target_tracks.get(key)
        before_cue = None if before is None else before.get("cue_sha")
        after_cue = None if after is None else after.get("cue_sha")
        if before_cue != after_cue:
            cue_diffs.append({
                "path": (after or before or {})["path"],
                "drive_id": (after or before or {})["drive_id"],
                "before": None if before is None else before.get("cues"),
                "after": None if after is None else after.get("cues"),
            })
        before_grid = None if before is None else before.get("grid_sha")
        after_grid = None if after is None else after.get("grid_sha")
        if before_grid != after_grid:
            grid_diffs.append({
                "path": (after or before or {})["path"],
                "drive_id": (after or before or {})["drive_id"],
                "before": None if before is None else before.get("grid"),
                "after": None if after is None else after.get("grid"),
            })
    track_added = [
        {"path": target_tracks[key]["path"], "drive_id": target_tracks[key]["drive_id"]}
        for key in target_tracks
        if key not in current_tracks
    ]
    track_removed = [
        {"path": current_tracks[key]["path"], "drive_id": current_tracks[key]["drive_id"]}
        for key in current_tracks
        if key not in target_tracks
    ]
    unavailable_crates = [_public_crate(crate) for crate in target["crates"] if not crate["present"]]
    unavailable_tracks = [
        {"path": track["path"], "drive_id": track["drive_id"]}
        for track in target["tags"]
        if not track["present"]
    ]
    return {
        "snapshot_id": snapshot_id,
        "crates": {
            "added": added,
            "removed": removed,
            "changed": changed,
            "unavailable": unavailable_crates,
        },
        "tracks": {
            "added": track_added,
            "removed": track_removed,
            "unavailable": unavailable_tracks,
        },
        "cues": cue_diffs,
        "grids": grid_diffs,
        "deleted": {
            "crates": removed,
            "tracks": track_removed,
            "cues": [item for item in cue_diffs if item.get("after") is None],
            "grids": [item for item in grid_diffs if item.get("after") is None],
        },
    }


def _track_views(contents: SnapshotContents) -> list[dict[str, object]]:
    """Index cue, grid, and tag rows by path.

    Args:
        contents: Loaded snapshot.

    Returns:
        One dict per path.
    """
    by_path: dict[str, dict[str, object]] = {}
    for cue in contents["cues"]:
        row = by_path.setdefault(cue["path"], {"path": cue["path"], "drive_id": cue["drive_id"]})
        row["cue_sha"] = cue["sha256"]
        row["cues"] = {"cues": cue["cues"], "loops": cue["loops"], "flips": cue["flips"]}
    for grid in contents["grids"]:
        row = by_path.setdefault(grid["path"], {"path": grid["path"], "drive_id": grid["drive_id"]})
        row["grid_sha"] = grid["sha256"]
        row["grid"] = grid["markers"]
    for tag in contents["tags"]:
        row = by_path.setdefault(tag["path"], {"path": tag["path"], "drive_id": tag["drive_id"]})
        row["tag_sha"] = tag["sha256"]
    return list(by_path.values())


def _public_crate(crate: CrateView) -> dict[str, object]:
    """Copy the crate fields a dry run shows.

    Args:
        crate: Crate row.

    Returns:
        Name, path, drive, and track list.
    """
    return {
        "drive_id": crate["drive_id"],
        "drive_label": crate["drive_label"],
        "name": crate["name"],
        "path": crate["path"],
        "tracks": list(crate["tracks"]),
    }


def _crate_key(crate: CrateView) -> tuple[str, str]:
    """Return the identity of a crate.

    Args:
        crate: Crate row.

    Returns:
        Drive id and relative path.
    """
    return (crate["drive_id"], crate["path"])


def empty_restore_home() -> dict[str, object]:
    """Return a Backups home with no snapshots.

    Returns:
        An empty status, strip, and deleted list. Nothing is written.
    """
    return {
        "safe_until": None,
        "empty": True,
        "files_restored": False,
        "strip": [],
        "deleted": [],
    }


def _library_database_crates(crates: Sequence[CrateView]) -> list[CrateView]:
    """Keep library crates that come from the master database.

    Args:
        crates: Crate rows from one snapshot or the live library.

    Returns:
        Rows whose drive is ``library``, source is ``database``, the drive
        is present, and the path is ``container/{id}``. Drive files and
        unplugged drives are left out.
    """
    kept: list[CrateView] = []
    for crate in crates:
        path = crate["path"]
        if (
            crate["drive_id"] == "library"
            and crate["source"] == "database"
            and crate["present"]
            and path.startswith("container/")
        ):
            kept.append(crate)
    return kept


def _library_only(crates: Sequence[CrateView], snapshot_id: str) -> SnapshotContents:
    """Wrap library crates so ``_diff_contents`` can compare them.

    Args:
        crates: Library database crates.
        snapshot_id: Id reported on the diff.

    Returns:
        Contents with those crates and no cue, grid, or tag rows.
    """
    info: SnapshotInfo = {
        "id": snapshot_id,
        "created": "",
        "trigger": "manual",
        "reason": "",
        "source": None,
        "serato_version": "",
        "serato_build": "",
        "unavailable_drives": [],
        "integrity": "",
        "touched": [],
        "label": "",
        "held": False,
        "contains_secrets": False,
    }
    return {
        "info": info,
        "crates": list(crates),
        "cues": [],
        "grids": [],
        "tags": [],
    }


def _change_size(diff: Mapping[str, object]) -> tuple[int, bool]:
    """Count crate adds, removals, and membership edits.

    Args:
        diff: Result of ``_diff_contents`` for library crates only.

    Returns:
        The change count, and whether any library crate was removed.
        An added crate counts once, not once per track.
    """
    crates = diff["crates"]
    if not isinstance(crates, dict):
        return 0, False
    added = crates.get("added")
    removed = crates.get("removed")
    changed = crates.get("changed")
    added_rows = added if isinstance(added, list) else []
    removed_rows = removed if isinstance(removed, list) else []
    membership = 0
    if isinstance(changed, list):
        for item in changed:
            if not isinstance(item, dict):
                continue
            tracks_added = item.get("tracks_added")
            tracks_removed = item.get("tracks_removed")
            if isinstance(tracks_added, list):
                membership += len(tracks_added)
            if isinstance(tracks_removed, list):
                membership += len(tracks_removed)
    return len(added_rows) + len(removed_rows) + membership, len(removed_rows) > 0


def _strip_bars(
    loaded: Sequence[tuple[SnapshotInfo, list[CrateView]]],
) -> list[dict[str, object]]:
    """Build one strip bar per snapshot, oldest first.

    Args:
        loaded: Complete snapshots, oldest first, with library crates.

    Returns:
        ``id``, ``created``, ``change``, ``deleted``, and ``crates``.
        The oldest bar's change is its own crate count and is not marked
        deleted.
    """
    bars: list[dict[str, object]] = []
    previous: list[CrateView] | None = None
    for info, crates in loaded:
        if previous is None:
            change = len(crates)
            deleted = False
        else:
            diff = _diff_contents(
                _library_only(previous, "previous"),
                _library_only(crates, info["id"]),
                info["id"],
            )
            change, deleted = _change_size(diff)
        bars.append({
            "id": info["id"],
            "created": info["created"],
            "change": change,
            "deleted": deleted,
            "crates": len(crates),
        })
        previous = crates
    return bars


def _restore_display_name(name: str, taken: Sequence[str]) -> str:
    """Pick a visible name that does not replace a live crate.

    Args:
        name: Name stored in the snapshot.
        taken: Visible names already in the live library.

    Returns:
        ``name`` when it is free. Otherwise ``{name} (restored)``, then
        ``{name} (restored 2)``, and so on.
    """
    used = set(taken)
    if name not in used:
        return name
    first = f"{name} (restored)"
    if first not in used:
        return first
    number = 2
    while f"{name} (restored {number})" in used:
        number += 1
    return f"{name} (restored {number})"


def _deleted_row(
    crate: CrateView,
    snapshot_id: str,
    disappeared: str | None,
    after_newest: bool,
    live_names: Sequence[str],
) -> dict[str, object]:
    """Describe one library crate that a later state no longer has.

    Args:
        crate: Crate from the snapshot that still contains it.
        snapshot_id: That snapshot's id.
        disappeared: Created time of the snapshot where it was gone, or
            None when the live library is the first place it is missing.
        after_newest: True when the newest snapshot still has the crate.
        live_names: Visible names still in the live library.

    Returns:
        The public deleted-crate row, including the name a restore would use.
    """
    return {
        "snapshot_id": snapshot_id,
        "disappeared": disappeared,
        "after_newest": after_newest,
        "name": crate["name"],
        "path": crate["path"],
        "drive_id": "library",
        "source": "database",
        "tracks": list(crate["tracks"]),
        "restore_name": _restore_display_name(crate["name"], live_names),
    }


def _recently_deleted(
    loaded: Sequence[tuple[SnapshotInfo, list[CrateView]]],
    live: Sequence[CrateView],
) -> list[dict[str, object]]:
    """List library crates a snapshot has and the live library does not.

    Args:
        loaded: Complete snapshots, oldest first.
        live: Library crates in the live database.

    Returns:
        Newest disappearance first. A crate that returns is not listed.
        Nothing is invented.
    """
    live_keys = {_crate_key(crate) for crate in live}
    live_names = [crate["name"] for crate in live]
    gone: dict[tuple[str, str], dict[str, object]] = {}
    previous: dict[tuple[str, str], CrateView] | None = None
    previous_id = ""
    for info, crates in loaded:
        current = {_crate_key(crate): crate for crate in crates}
        if previous is not None:
            for key, crate in previous.items():
                if key not in current:
                    gone[key] = _deleted_row(crate, previous_id, info["created"], False, live_names)
            for key in current:
                if key in previous:
                    gone.pop(key, None)
        previous = current
        previous_id = info["id"]
    if previous is not None:
        for key, crate in previous.items():
            if key not in live_keys:
                gone[key] = _deleted_row(crate, previous_id, None, True, live_names)
            else:
                gone.pop(key, None)
    rows = [row for key, row in gone.items() if key not in live_keys]
    rows.sort(
        key=lambda row: (bool(row["after_newest"]), str(row["disappeared"] or "")),
        reverse=True,
    )
    return rows


def _read_live_library_crates(master: Path) -> list[CrateView]:
    """Read library crates from a copy of the live database.

    Args:
        master: ``master.sqlite``. A shortcut is refused.

    Returns:
        The same rows a snapshot stores for the master database. Type 0
        space roots are omitted.

    Raises:
        LibraryError: If the file is missing or a shortcut.
        sqlite3.Error: If the copy cannot be queried.
    """
    import library

    crates: list[CrateView] = []
    with library.copied_read_conn(master) as conn:
        cursor = conn.execute(
            "SELECT id, name, type FROM container WHERE type != 0 ORDER BY list_order, id"
        )
        rows = [tuple(row) for row in cursor]
        cursor.close()
        for row in rows:
            found_cursor = conn.execute(
                """
                SELECT asset.portable_id FROM container_asset
                JOIN asset ON asset.id = container_asset.asset_id
                WHERE container_asset.container_id = ?
                ORDER BY container_asset.list_order, container_asset.id
                """,
                (row[0],),
            )
            found = [tuple(item) for item in found_cursor]
            found_cursor.close()
            raw_name = str(row[1] or "")
            crates.append({
                "drive_id": "library",
                "drive_label": "Library",
                "present": True,
                "name": raw_name.split("\U00105e8a", 1)[0],
                "path": f"container/{row[0]}",
                "source": "database",
                "tracks": [str(item[0]) for item in found if item[0]],
            })
    return crates


def _map_portable_ids(
    master: Path,
    tracks: Sequence[str],
) -> tuple[list[int], list[str], list[str]]:
    """Map snapshot portable ids onto live Serato Library assets.

    Args:
        master: Live ``master.sqlite``.
        tracks: Portable ids in snapshot order.

    Returns:
        Asset ids to add, the portable ids those ids keep, and portable ids
        that are not in the Serato Library space. A duplicate id is skipped.
        No asset row is created.
    """
    import library

    found: dict[str, int] = {}
    with library.copied_read_conn(master) as conn:
        rows = conn.execute(
            """
            SELECT asset.id, asset.portable_id
            FROM asset
            JOIN space_asset ON space_asset.asset_id = asset.id
            JOIN space ON space.id = space_asset.space_id
            WHERE space.name = ?
            ORDER BY asset.id
            """,
            (library.LIBRARY_SPACE,),
        ).fetchall()
    for asset_id, portable in rows:
        if portable and str(portable) not in found:
            found[str(portable)] = int(asset_id)
    ids: list[int] = []
    kept: list[str] = []
    skipped: list[str] = []
    seen: set[int] = set()
    for portable in tracks:
        asset_id = found.get(portable)
        if asset_id is None:
            skipped.append(portable)
            continue
        if asset_id in seen:
            continue
        seen.add(asset_id)
        ids.append(asset_id)
        kept.append(portable)
    return ids, kept, skipped


def _read_back_crate(master: Path, crate_id: int) -> tuple[str, list[str]]:
    """Read the visible name and tracks of one crate just created.

    Args:
        master: Live ``master.sqlite``.
        crate_id: New container id.

    Returns:
        Display name and portable ids in list order. Membership is read
        through ``location_container``, which is where a crate create writes.
    """
    import library

    with library.copied_read_conn(master) as conn:
        row = conn.execute("SELECT name FROM container WHERE id = ?", (crate_id,)).fetchone()
        if row is None:
            return "", []
        name = library.display_name(str(row[0] or ""))
        found = conn.execute(
            """
            SELECT asset.portable_id FROM container_asset AS ca
            JOIN location_container AS lc ON lc.id = ca.location_container_id
            JOIN asset ON asset.id = ca.asset_id
            WHERE lc.container_id = ?
            ORDER BY ca.list_order, ca.id
            """,
            (crate_id,),
        ).fetchall()
    return name, [str(item[0]) for item in found if item[0]]


def _crate_plan(
    snapshot_id: str,
    path: str,
    name: str,
    restore_name: str,
    tracks: Sequence[str],
    skipped: Sequence[str],
    *,
    empty: bool,
) -> dict[str, object]:
    """Return a restore preview that has not written.

    Args:
        snapshot_id: Snapshot the crate was read from.
        path: ``container/{id}``.
        name: Name in the snapshot.
        restore_name: Name a confirm would use.
        tracks: Portable ids that exist in the live library.
        skipped: Portable ids that would not be copied.
        empty: True when there is nothing to write.

    Returns:
        A preview body. ``wrote`` is false.
    """
    return {
        "ok": True,
        "preview": True,
        "empty": empty,
        "changed": False,
        "wrote": False,
        "snapshot_id": snapshot_id,
        "source_id": snapshot_id,
        "path": path,
        "name": name,
        "restore_name": restore_name,
        "tracks": list(tracks),
        "skipped_tracks": list(skipped),
        "files_restored": False,
    }


def _track_key(track: Mapping[str, object]) -> str:
    """Return the identity of a track row.

    Args:
        track: Track view.

    Returns:
        The path.
    """
    return str(track.get("path") or "")


def _live_reader(drives: Sequence[Mapping[str, object]], tracks: Sequence[Mapping[str, object]]) -> Callable[[str], bytes]:
    """Return a blob reader for a live manifest's inline bytes.

    Args:
        drives: Live drive records.
        tracks: Live track records.

    Returns:
        A function that finds inline bytes by hash.
    """
    found: dict[str, bytes] = {}
    for record in drives:
        for item in record.get("files") or []:
            if isinstance(item, dict) and isinstance(item.get("data"), bytes) and isinstance(item.get("sha256"), str):
                found[item["sha256"]] = item["data"]
    for track in tracks:
        stored = track.get("stored")
        frames = track.get("frames")
        if not isinstance(stored, dict) or not isinstance(frames, dict):
            continue
        for kind, blob in stored.items():
            digest = frames.get(kind)
            if isinstance(blob, bytes) and isinstance(digest, str):
                found[digest] = blob

    def read(digest: str) -> bytes:
        if digest not in found:
            raise SnapshotError("A snapshot blob is missing.")
        return found[digest]

    return read


def _audio_paths(master: Path, spec: DriveSpec, drives: Sequence[Mapping[str, object]]) -> list[Path]:
    """Return audio files a drive's crates and database V2 point at.

    Args:
        master: Library database whose tracks may point at this drive.
        spec: Drive being snapshotted.
        drives: Captured drive records, including file bytes for a live read.

    Returns:
        Existing regular files under the drive's music root. Paths inside
        ``Lexicon`` or ``Export Backups`` are not returned.
    """
    if spec.music_root is None:
        return []
    record = next((item for item in drives if item.get("drive_id") == spec.drive_id), None)
    paths: list[Path] = []
    seen: set[Path] = set()
    files = record.get("files") if isinstance(record, Mapping) else []
    for item in files or []:
        if not isinstance(item, dict):
            continue
        rel = str(item.get("path") or "")
        if _excluded_relative(rel):
            continue
        if not rel.endswith((".crate", ".scrate")) and not rel.endswith("database V2"):
            continue
        data = item.get("data")
        if not isinstance(data, bytes):
            if spec.serato_root is None:
                continue
            file_path = spec.serato_root / rel
            if not file_path.is_file() or file_path.is_symlink():
                continue
            try:
                data = file_path.read_bytes()
            except OSError:
                continue
        for track in parse_serato_bytes(data):
            resolved = _resolve_track(track, spec.music_root)
            if resolved is not None and resolved not in seen:
                seen.add(resolved)
                paths.append(resolved)
    for path in _sqlite_audio_paths(master, spec.music_root):
        if path not in seen:
            seen.add(path)
            paths.append(path)
    return paths


def _overview_sha256(path: Path) -> str | None:
    """Hash the Serato Overview tag without writing the audio file.

    Args:
        path: Audio file to read.

    Returns:
        The SHA-256 hex digest, or None when the tag is missing or unreadable.
        The hash is stored beside the frame map. It is not a snapshot blob.
    """
    import tags

    try:
        blob = tags.read_serato_overview(str(path))
    except (OSError, ValueError):
        return None
    if not isinstance(blob, bytes) or not blob:
        return None
    return hashlib.sha256(blob).hexdigest()


def _connect_read_only(path: Path) -> sqlite3.Connection:
    """Open a SQLite file in read-only URI mode.

    Windows needs ``file:///C:/...``. A backslash in ``file:C:\\...`` does
    not open. The plain ``file:`` form is tried after the RFC URI so a
    platform that already accepted it still opens.

    Args:
        path: Database file. It must be absolute.

    Returns:
        An open connection. The caller closes it.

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
            return sqlite3.connect(uri, uri=True)
        except sqlite3.Error as exc:
            last = exc
    if last is None:
        raise sqlite3.OperationalError("The database URI could not be opened.")
    raise last


def _sqlite_audio_paths(master: Path, music_root: Path) -> list[Path]:
    """Resolve library tracks that live under one drive's music root.

    Args:
        master: Library database to read.
        music_root: Drive folder the path must stay inside.

    Returns:
        Audio files from ``asset.portable_id``. A relocated test library
        does not resolve paths against the real home directory. Tracks that
        are missing or outside the root are skipped.
    """
    if not master.is_file() or master.is_symlink():
        return []
    found: list[Path] = []
    try:
        with closing(_connect_read_only(master)) as conn:
            rows = conn.execute("SELECT portable_id FROM asset").fetchall()
    except sqlite3.Error:
        return []
    for row in rows:
        portable = row[0]
        if isinstance(portable, str):
            resolved = _resolve_track(portable, music_root)
            if resolved is not None:
                found.append(resolved)
    return found


def _resolve_track(text: str, music_root: Path) -> Path | None:
    """Resolve a crate path against a drive's music root.

    An absolute path is the file itself. That includes a Windows drive
    letter (``C:/Music/track.mp3``) and a UNC path. It is kept only when
    the file stays inside ``music_root``. A relative path is joined onto
    that root. A colon in a relative component is refused: that is an
    alternate data stream or a drive-relative name, not a file to open.

    Args:
        text: Path stored in a crate, database V2, or ``portable_id``.
        music_root: Root the path must stay inside.

    Returns:
        The file, or None when it is missing, a shortcut, or outside the root.
    """
    if not text or "\x00" in text:
        return None
    direct = Path(text)
    try:
        absolute = direct.is_absolute()
    except ValueError:
        return None
    if absolute:
        return _file_inside(direct, music_root)
    raw = text.replace("\\", "/").lstrip("/")
    parts = [part for part in raw.split("/") if part != ""]
    if not raw or not parts or any(part in {".", ".."} for part in parts):
        return None
    if any(":" in part for part in parts):
        return None
    relatives = [raw]
    # Format fixtures record Music/track.mp3 and keep the clip in audio/.
    if len(parts) > 1 and _fold_component(parts[0]) == "music":
        relatives.append("/".join(["audio", *parts[1:]]))
    if parts[-1] not in relatives:
        relatives.append(parts[-1])
    root = music_root.resolve()
    for rel in relatives:
        candidate = (music_root / rel)
        if candidate.is_symlink():
            continue
        try:
            resolved = candidate.resolve()
        except OSError:
            continue
        if _contained(resolved, root) and resolved.is_file():
            return resolved
    return None


def _file_inside(candidate: Path, music_root: Path) -> Path | None:
    """Return a regular file when an absolute path stays inside a drive.

    Args:
        candidate: Absolute path from a crate or a portable id.
        music_root: Drive folder the file must stay inside.

    Returns:
        The resolved file, or None when it is a shortcut, missing,
        outside the root, or a later component names an alternate data
        stream.
    """
    if _stream_in_path(candidate):
        return None
    try:
        if candidate.is_symlink():
            return None
        resolved = candidate.resolve()
        root = music_root.resolve()
    except (OSError, ValueError):
        return None
    if _contained(resolved, root) and resolved.is_file():
        return resolved
    return None


def _stream_in_path(path: Path) -> bool:
    """Return whether a component after the drive contains a colon.

    Args:
        path: Absolute path.

    Returns:
        True when a component other than the drive anchor contains ``:``.
        ``C:\\`` is allowed to contain the drive colon. ``file:stream``
        later in the path is an alternate data stream and is not opened.
    """
    parts = path.parts
    if len(parts) <= 1:
        return False
    return any(":" in part for part in parts[1:])


def _iter_serato_files(root: Path) -> list[tuple[str, Path]]:
    """List Serato files that a snapshot is allowed to touch.

    Args:
        root: ``_Serato_`` directory.

    Returns:
        Relative POSIX path and file path. ``Export Backups`` and ``Lexicon``
        are not entered. Shortcuts are skipped.
    """
    found: list[tuple[str, Path]] = []
    if not root.is_dir() or root.is_symlink():
        return found
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        current = Path(dirpath)
        dirnames[:] = [
            name for name in dirnames
            if _fold_component(name) not in _EXCLUDED_FOLDED and not (current / name).is_symlink()
        ]
        for name in filenames:
            path = current / name
            if path.is_symlink() or not path.is_file():
                continue
            try:
                if path.stat().st_size > _MAX_FILE:
                    continue
            except OSError:
                continue
            rel = path.relative_to(root).as_posix()
            if _excluded_relative(rel) or _fold_component(name) in _EXCLUDED_FOLDED:
                continue
            found.append((rel, path))
    return found


def _is_crate_filename(name: str) -> bool:
    """Return whether a file name is a Serato crate or smart crate.

    ``pathlib`` treats ``.crate`` as a dotfile with no suffix. The name is
    still a crate file, so the check uses the file name rather than
    ``Path.suffix``. ``.scrate`` ends in ``.crate`` and is included.

    Args:
        name: A file name, not a directory path.

    Returns:
        True for names that end in ``.crate`` or ``.scrate``.
    """
    folded = name.casefold()
    return folded.endswith(".crate") or folded.endswith(".scrate")


def iter_crate_files(root: Path) -> list[Path]:
    """Return crate files under ``root`` that a snapshot would copy.

    The walk is the same one a backup uses. ``Export Backups`` and
    ``Lexicon`` are not entered. Shortcuts are skipped. The list is read
    now and is not cached. Nothing is written.

    Args:
        root: A ``_Serato_`` directory. A missing folder returns an empty list.

    Returns:
        ``.crate`` and ``.scrate`` files, in walk order.
    """
    found: list[Path] = []
    for _rel, path in _iter_serato_files(root):
        if _is_crate_filename(path.name):
            found.append(path)
    return found


def unknown_crate_files(master: Path, serato_root: Path) -> list[Path]:
    """Return crate files Serato 4/5 would delete on the next launch.

    The database is the source of truth. A ``.crate`` or ``.scrate`` whose
    basename the database has never heard of is removed when Serato starts.
    Shortcuts are left in place. ``Export Backups`` and ``Lexicon`` are not
    entered. This does not delete anything.

    Args:
        master: ``master.sqlite`` to read.
        serato_root: A drive's ``_Serato_`` directory.

    Returns:
        Crate files, sorted by name, that a launch would remove.
    """
    import library

    known = library.crate_export_names(master)
    found: list[Path] = []
    for rel, path in _iter_serato_files(serato_root):
        if not _is_crate_filename(path.name):
            continue
        if path.name.casefold() not in known:
            found.append(path)
    found.sort(key=lambda item: item.name.casefold())
    return found


def _snapshot_crate_files(
    manifest: Mapping[str, object],
    reader: Callable[[str], bytes],
) -> list[tuple[str, list[str]]]:
    """Collect crate files stored in one snapshot.

    Args:
        manifest: Verified snapshot.
        reader: Returns blob bytes for a hash.

    Returns:
        ``(basename, track paths)`` for each ``.crate`` and ``.scrate``.
        The same basename on two drives is one crate. Its tracks stay in
        file order. Excluded folders are skipped.
    """
    grouped: dict[str, tuple[str, list[str]]] = {}
    for record in _drive_records(manifest):
        for item in record.get("files") or []:
            if not isinstance(item, dict):
                continue
            rel = str(item.get("path") or "")
            if _excluded_relative(rel):
                continue
            name = Path(rel).name
            if not _is_crate_filename(name):
                continue
            digest = item.get("sha256")
            if not isinstance(digest, str):
                _warn_skipped_crate()
                continue
            try:
                data = reader(digest)
            except SnapshotError:
                _warn_skipped_crate()
                continue
            tracks = parse_serato_bytes(data)
            key = name.casefold()
            current = grouped.get(key)
            if current is None:
                grouped[key] = (name, list(tracks))
                continue
            existing = current[1]
            for track in tracks:
                if track not in existing:
                    existing.append(track)
    return list(grouped.values())


def _crate_family(filename: str) -> set[str]:
    """Return a crate file name and the parent crate file names above it.

    Args:
        filename: On-disk basename such as ``House%%Café.crate``.

    Returns:
        Casefolded names. Parents use ``.crate``. The leaf keeps its suffix.
    """
    base = filename.replace("\\", "/").split("/")[-1]
    folded = base.casefold()
    if folded.endswith(".scrate"):
        stem = base[:-7]
    elif folded.endswith(".crate"):
        stem = base[:-6]
    else:
        return set()
    parts = [part for part in stem.split("%%") if part]
    family = {base.casefold()}
    acc: list[str] = []
    for part in parts[:-1]:
        acc.append(part)
        family.add(("%%".join(acc) + ".crate").casefold())
    return family


def _blob_readable(store: SnapshotStore, digest: str) -> bool:
    """Return whether a snapshot blob can be read.

    Args:
        store: Store that holds the blob.
        digest: SHA-256 hex digest.

    Returns:
        False when the blob is missing or its hash does not match.
    """
    try:
        store._read_blob(digest)
    except SnapshotError:
        return False
    return True


def _ident(name: str) -> str:
    """Quote a SQLite identifier that is a plain table or column name.

    Args:
        name: Identifier from ``sqlite_master`` or ``PRAGMA table_info``.

    Returns:
        The quoted name.

    Raises:
        SnapshotError: If the name is not a plain identifier.
    """
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
        raise SnapshotError("The restored database does not match the snapshot.")
    return '"' + name + '"'


def _load_rows(path: Path) -> dict[str, tuple[list[str], Counter[tuple[object, ...]]]]:
    """Read every user table as a count of rows.

    The live file is not opened. :func:`library.copied_read_conn` copies
    the database and its WAL, then opens that copy with ``mode=ro`` and
    ``query_only``. The original database, ``-wal``, and ``-shm`` stay
    as they are.

    Args:
        path: SQLite database. A real ``-wal`` file is copied with it.

    Returns:
        Table name to ``(column names, row counts)``.
    """
    tables, _schema, _ok = _read_database(path)
    return tables


def _read_database(
    path: Path,
) -> tuple[
    dict[str, tuple[list[str], Counter[tuple[object, ...]]]],
    Counter[tuple[object, ...]],
    bool,
]:
    """Read row counts, schema objects, and the integrity result.

    Args:
        path: SQLite database. A real ``-wal`` file is copied with it.
            The original file is not opened as a database.

    Returns:
        User tables, counts of ``(type, name, tbl_name, sql)`` for
        indexes, triggers, and views, and whether ``PRAGMA integrity_check``
        returned a single ``ok``.
    """
    import library

    found: dict[str, tuple[list[str], Counter[tuple[object, ...]]]] = {}
    with library.copied_read_conn(path) as conn:
        tables = [
            str(row[0])
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            )
        ]
        for table in tables:
            info = list(conn.execute(f"PRAGMA table_info({_ident(table)})"))
            cols = [str(row[1]) for row in info]
            quoted = ", ".join(_ident(col) for col in cols)
            rows = conn.execute(f"SELECT {quoted} FROM {_ident(table)}").fetchall()
            found[table] = (cols, Counter(tuple(row) for row in rows))
        schema_rows = conn.execute(
            """
            SELECT type, name, tbl_name, sql FROM sqlite_master
            WHERE type IN ('index', 'trigger', 'view')
            """
        ).fetchall()
        checked = conn.execute("PRAGMA integrity_check").fetchall()
    schema = Counter(tuple(row) for row in schema_rows)
    return found, schema, len(checked) == 1 and checked[0][0] == "ok"


class _KeepPlan:
    """Later crates and tracks a default restore puts back.

    Counts are the sentence the plan shows before the write. Rows are the
    database lines to insert after the snapshot file is in place. Drive
    paths are crate files the replace must not delete.
    """

    def __init__(self) -> None:
        """Start an empty plan."""
        self.crates = 0
        self.tracks = 0
        self.undatable = False
        self.unreadable = False
        self.container_ids: set[int] = set()
        self.asset_ids: set[int] = set()
        self.membership_ids: set[int] = set()
        self.rows: dict[str, list[tuple[object, ...]]] = {}
        self.live_columns: dict[str, list[str]] = {}
        self.snap_columns: dict[str, list[str]] = {}
        self.drive_rels: dict[str, set[str]] = {}
        self.cues: str | None = None
        self.snap_names: set[str] = set()
        self.kept_names: set[str] = set()

    def keeps_database(self) -> bool:
        """Return whether any later database row should be written back.

        Returns:
            True when a container, asset, or membership row was kept.
        """
        return any(self.rows.get(table) for table in _KEEP_TABLES)

    def rels_for(self, drive_id: object) -> set[str]:
        """Return later crate paths for one drive.

        Args:
            drive_id: Drive id from the manifest. None is the empty key.

        Returns:
            A copy of the relative paths to leave in place.
        """
        key = "" if drive_id is None else str(drive_id)
        return set(self.drive_rels.get(key, ()))

    def active_for(self, parts: frozenset[str]) -> bool:
        """Return whether this plan changes one of the selected parts.

        Args:
            parts: Library parts the restore will write.

        Returns:
            True when a selected database or drive part has something to keep.
            Cue text does not count. Frames do not count.
        """
        if "database" in parts and self.keeps_database():
            return True
        if "drives" in parts and any(self.drive_rels.values()):
            return True
        return False


class _DbKeep:
    """Later rows from one pair of databases, before they are copied onto a plan."""

    def __init__(self) -> None:
        """Start an empty database keep."""
        self.crates = 0
        self.tracks = 0
        self.undatable = False
        self.container_ids: set[int] = set()
        self.asset_ids: set[int] = set()
        self.membership_ids: set[int] = set()
        self.rows: dict[str, list[tuple[object, ...]]] = {}
        self.live_columns: dict[str, list[str]] = {}
        self.snap_columns: dict[str, list[str]] = {}
        self.kept_names: set[str] = set()


def _created_seconds(value: object) -> float | None:
    """Parse a snapshot ``created`` timestamp.

    Args:
        value: Manifest timestamp. Anything that is not text is ignored.

    Returns:
        Seconds since the Unix epoch, or None when the text cannot be parsed.
    """
    if not isinstance(value, str):
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


def _epoch_seconds(value: object) -> float | None:
    """Read a Serato ``time_added`` value as Unix seconds.

    Args:
        value: Stored time. Booleans are rejected. A value above
            ``_UNIX_MILLIS`` is treated as milliseconds.

    Returns:
        Seconds, or None when the value is too small to be a real time.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if number > _UNIX_MILLIS:
        number = number / 1000.0
    if number < _UNIX_SECONDS:
        return None
    return number


def _later_than(epoch: float | None, created: float | None) -> tuple[bool, bool]:
    """Decide whether one time is after the snapshot.

    Args:
        epoch: Item time in seconds, or None when it cannot be read.
        created: Snapshot time in seconds, or None when it cannot be read.

    Returns:
        ``(keep, undatable)``. A missing time is kept because the age
        cannot be told. An equal time is not after the snapshot.
    """
    if epoch is None or created is None:
        return True, True
    if epoch > created:
        return True, False
    return False, False


def _as_id(value: object) -> int | None:
    """Return an integer id, rejecting booleans.

    Args:
        value: Column value.

    Returns:
        The int, or None when the value is not an int.
    """
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _remember_name(names: set[str], value: object) -> None:
    """Store one crate name in both slash and ``%%`` spellings.

    Args:
        names: Casefolded names already seen.
        value: Container name. Non-text is ignored.
    """
    if not isinstance(value, str) or not value:
        return
    folded = value.casefold()
    names.add(folded)
    names.add(folded.replace(" / ", "%%"))


def _file_name_known(filename: str, names: set[str]) -> bool:
    """Return whether a crate file name matches a stored container name.

    Args:
        filename: File name, not a directory.
        names: Casefolded container names, including the ``%%`` spelling.

    Returns:
        True when the stem matches either spelling.
    """
    stem = Path(filename).stem.casefold()
    if stem in names:
        return True
    return stem.replace("%%", " / ") in names


def _count_phrase(count: int, one: str, many: str) -> str:
    """Return ``1 crate`` or ``0 crates``.

    Args:
        count: How many.
        one: Singular noun.
        many: Plural noun.

    Returns:
        The count and the matching noun.
    """
    if count == 1:
        return f"1 {one}"
    return f"{count} {many}"


def _kept_sentence(crates: int, tracks: int) -> str:
    """Return the default-restore sentence.

    Args:
        crates: Later crates.
        tracks: Later tracks.

    Returns:
        The sentence, including zero.
    """
    return (
        f"Kept {_count_phrase(crates, 'crate', 'crates')} and "
        f"{_count_phrase(tracks, 'track', 'tracks')} you added after this backup"
    )


def _exact_sentence(crates: int, tracks: int) -> str:
    """Return the exact-rewind sentence.

    Args:
        crates: Crates the rewind removes.
        tracks: Tracks the rewind removes.

    Returns:
        The sentence, including zero. The counts match ``_kept_sentence``.
    """
    return (
        f"Exact rewind removes {_count_phrase(crates, 'crate', 'crates')} and "
        f"{_count_phrase(tracks, 'track', 'tracks')} added after this backup"
    )


def _attach_keep(diff: dict[str, object], plan: _KeepPlan) -> None:
    """Copy keep counts onto a diff.

    The page builds its own sentence from the counts. The English sentences
    stay on the diff for the API.

    Args:
        diff: Diff to update.
        plan: Keep plan for this snapshot.
    """
    diff["kept_crates"] = plan.crates
    diff["kept_tracks"] = plan.tracks
    diff["kept_note"] = _kept_sentence(plan.crates, plan.tracks)
    diff["exact_note"] = _exact_sentence(plan.crates, plan.tracks)
    diff["kept_undatable"] = plan.undatable
    diff["kept_cues"] = plan.cues


def overlap_level(matched: int, total: int) -> str:
    """Classify how many snapshot tracks are already in this library.

    Args:
        matched: Snapshot tracks whose portable id is in the live library.
        total: Snapshot tracks counted, including blank portable ids.

    Returns:
        ``same`` when there is nothing to compare, or at least one match in
        a hundred. ``low`` when the share is below that and not zero.
        ``none`` when the snapshot has tracks and none of them match.
    """
    if total <= 0:
        return "same"
    if matched <= 0:
        return "none"
    if matched / total < OVERLAP_LOW_RATIO:
        return "low"
    return "same"


def overlap_note(matched: int, total: int) -> str:
    """Return the English overlap sentence.

    Args:
        matched: Snapshot tracks found in this library.
        total: Snapshot tracks counted.

    Returns:
        The sentence. One track uses ``is``. Every other total uses ``are``,
        including zero.
    """
    if total == 1:
        return f"{matched} of 1 snapshot track is in this library"
    return f"{matched} of {total} snapshot tracks are in this library"


def _overlap_body(matched: int, total: int) -> dict[str, object]:
    """Build the overlap fields for a plan.

    Args:
        matched: Snapshot tracks found in this library.
        total: Snapshot tracks counted.

    Returns:
        Counts, level, and the English note.
    """
    return {
        "overlap_matched": matched,
        "overlap_total": total,
        "overlap_level": overlap_level(matched, total),
        "overlap_note": overlap_note(matched, total),
    }


def _attach_overlap(diff: dict[str, object], found: dict[str, object] | None) -> None:
    """Copy overlap fields onto a diff. Unknown overlap adds nothing.

    Args:
        diff: Diff to update.
        found: Overlap body, or None when the comparison cannot be made.
    """
    if not isinstance(found, dict):
        return
    for key in ("overlap_matched", "overlap_total", "overlap_level", "overlap_note"):
        if key in found:
            diff[key] = found[key]


def portable_key_counts(
    values: object,
    *,
    fold_case: bool | None = None,
) -> tuple[set[str], int]:
    """Group portable ids. Blank, NUL, and non-strings stay ungrouped.

    Args:
        values: Portable ids. A string, bytes, or None is refused so one
            path is not walked character by character.
        fold_case: Passed to ``form_key``. None follows the platform.

    Returns:
        Unique non-blank keys, and how many rows had no key.

    Raises:
        TypeError: If ``values`` is a string, bytes, or None.
    """
    import path_forms

    if values is None or isinstance(values, (str, bytes)):
        raise TypeError("portable ids are a sequence of values, not one string")
    if not isinstance(values, Iterable):
        raise TypeError("portable ids are a sequence of values, not one string")
    keys: set[str] = set()
    blanks = 0
    for value in values:
        key = path_forms.form_key(value, fold_case=fold_case)
        if not key:
            blanks += 1
            continue
        keys.add(key)
    return keys, blanks


def _query_portable(conn: sqlite3.Connection) -> tuple[set[str], int] | None:
    """Read Serato Library portable ids from an open database.

    Args:
        conn: Database connection. It is not closed.

    Returns:
        Unique keys and the blank-row count, or None when the Serato tables
        are not there. None is unknown, not zero tracks.
    """
    import library

    try:
        rows = conn.execute(_PORTABLE_SQL, (library.LIBRARY_SPACE,)).fetchall()
    except sqlite3.Error:
        return None
    return portable_key_counts(row[0] for row in rows)


def _portable_counts_from_bytes(data: bytes) -> tuple[set[str], int] | None:
    """Count Serato Library portable ids in snapshot database bytes.

    The bytes are loaded in memory. A temp file is used only when that load
    is unavailable, and that file is not written beside the library. A
    database that is not a Serato library is unknown and does not fall
    through to another read.

    Args:
        data: SQLite bytes from one snapshot.

    Returns:
        Unique keys and the blank-row count, or None when the tables cannot
        be queried.
    """
    conn = sqlite3.connect(":memory:", isolation_level=None)
    opened = True
    try:
        try:
            deserialize = getattr(conn, "deserialize", None)
            if not callable(deserialize):
                raise sqlite3.Error("deserialize unavailable")
            deserialize(data)
        except sqlite3.Error:
            conn.close()
            opened = False
            return _portable_counts_from_temp(data)
        return _query_portable(conn)
    finally:
        if opened:
            conn.close()


def _portable_counts_from_temp(data: bytes) -> tuple[set[str], int] | None:
    """Count portable ids from snapshot bytes in a system temp file.

    Args:
        data: SQLite bytes from one snapshot.

    Returns:
        Unique keys and the blank-row count, or None when the file cannot
        be queried. The temp file is removed either way.
    """
    handle = tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False)
    name = handle.name
    try:
        handle.write(data)
        handle.close()
        uri = Path(name).resolve().as_uri() + "?mode=ro"
        try:
            conn = sqlite3.connect(uri, uri=True, isolation_level=None)
        except sqlite3.Error:
            return None
        try:
            return _query_portable(conn)
        finally:
            conn.close()
    finally:
        for suffix in ("", "-wal", "-shm", "-journal"):
            try:
                os.unlink(name + suffix)
            except OSError:
                pass


def _live_portable_keys(master: Path) -> tuple[set[str], int] | None:
    """Return live Serato Library keys.

    A missing file is an empty set. A shortcut, or any other path that is
    not a regular file, is unknown. The original folder is not opened as a
    database.

    Args:
        master: ``master.sqlite`` path.

    Returns:
        Unique keys and the blank-row count, or None when the file cannot
        be read.
    """
    import library

    path = Path(master)
    if path.is_symlink():
        return None
    if not path.exists():
        return set(), 0
    if not path.is_file():
        return None
    try:
        with library.copied_read_conn(path) as conn:
            found = _query_portable(conn)
    except (OSError, sqlite3.Error, library.LibraryError):
        return None
    return found


def _snap_container_names(
    tables: Mapping[str, tuple[list[str], list[tuple[object, ...]]]],
) -> set[str]:
    """Return casefolded container names from a snapshot database.

    Args:
        tables: Keep tables read from the snapshot.

    Returns:
        Names in both slash and ``%%`` spellings. A missing table is empty.
    """
    names: set[str] = set()
    table = tables.get("container")
    if table is None or "name" not in table[0]:
        return names
    name_at = table[0].index("name")
    for row in table[1]:
        _remember_name(names, row[name_at])
    return names


def _read_keep_tables(
    path: Path,
) -> dict[str, tuple[list[str], list[tuple[object, ...]]]] | None:
    """Read the keep tables from a copy of one database.

    Args:
        path: Database file. A shortcut is not opened.

    Returns:
        Table name to ``(columns, rows)``, or None when the file cannot be
        read as SQLite. A database with none of the keep tables is an empty
        dict, not None. A bad identifier is not swallowed.

    Raises:
        SnapshotError: If a table or column name is not a plain identifier.
    """
    import library

    try:
        with library.copied_read_conn(path) as conn:
            try:
                conn.execute("SELECT name FROM sqlite_master LIMIT 1").fetchone()
            except sqlite3.Error:
                return None
            found: dict[str, tuple[list[str], list[tuple[object, ...]]]] = {}
            for table in _KEEP_TABLES:
                info = list(conn.execute(f"PRAGMA table_info({_ident(table)})"))
                if not info:
                    continue
                cols = [str(row[1]) for row in info]
                quoted = ", ".join(_ident(column) for column in cols)
                rows = conn.execute(f"SELECT {quoted} FROM {_ident(table)}").fetchall()
                found[table] = (cols, [tuple(row) for row in rows])
            return found
    except SnapshotError:
        raise
    except (library.LibraryError, OSError, sqlite3.Error):
        return None


def _read_keep_bytes(
    data: bytes,
) -> dict[str, tuple[list[str], list[tuple[object, ...]]]] | None:
    """Read keep tables from database bytes.

    Args:
        data: Snapshot ``master.sqlite`` bytes.

    Returns:
        The same mapping as ``_read_keep_tables``, or None when the bytes
        are not a readable database. The temporary file is removed.
    """
    fd, name = tempfile.mkstemp(prefix="serato-keep-", suffix=".sqlite")
    os.close(fd)
    path = Path(name)
    try:
        path.write_bytes(data)
        return _read_keep_tables(path)
    finally:
        path.unlink(missing_ok=True)
        for suffix in ("-wal", "-shm", "-journal"):
            Path(str(path) + suffix).unlink(missing_ok=True)


def _select_kept_rows(
    snap: Mapping[str, tuple[list[str], list[tuple[object, ...]]]],
    live: Mapping[str, tuple[list[str], list[tuple[object, ...]]]],
    created: float | None,
) -> tuple[bool, set[str], _DbKeep | None]:
    """Choose later rows from the live database.

    A table missing on either side is skipped. A non-integer id marks the
    whole database unreadable before any row is kept. Membership is kept
    only when its crate or its track is a later row.

    Args:
        snap: Keep tables from the snapshot.
        live: Keep tables from the library now.
        created: Snapshot time in seconds, or None.

    Returns:
        ``(unreadable, snapshot crate names, rows)``. ``rows`` is None when
        the database cannot be compared.
    """
    snap_names = _snap_container_names(snap)
    chosen: dict[str, list[tuple[object, ...]]] = {}
    columns: dict[str, tuple[list[str], list[str]]] = {}
    for table in _KEEP_TABLES:
        snap_table = snap.get(table)
        live_table = live.get(table)
        if snap_table is None or live_table is None:
            continue
        snap_cols, snap_rows = snap_table
        live_cols, live_rows = live_table
        if "id" not in snap_cols or "id" not in live_cols:
            return True, snap_names, None
        snap_at = snap_cols.index("id")
        live_at = live_cols.index("id")
        snap_ids: set[int] = set()
        for row in snap_rows:
            ident = _as_id(row[snap_at])
            if ident is None:
                return True, snap_names, None
            snap_ids.add(ident)
        later: list[tuple[object, ...]] = []
        for row in live_rows:
            ident = _as_id(row[live_at])
            if ident is None:
                return True, snap_names, None
            if ident not in snap_ids:
                later.append(row)
        chosen[table] = later
        columns[table] = (list(snap_cols), list(live_cols))
    payload = _DbKeep()
    if "container" in columns:
        snap_cols, live_cols = columns["container"]
        payload.snap_columns["container"] = snap_cols
        payload.live_columns["container"] = live_cols
        id_at = live_cols.index("id")
        time_at = live_cols.index("time_added") if "time_added" in live_cols else None
        name_at = live_cols.index("name") if "name" in live_cols else None
        for row in chosen["container"]:
            ident = _as_id(row[id_at])
            if ident is None:
                return True, snap_names, None
            epoch = _epoch_seconds(row[time_at]) if time_at is not None else None
            keep, undatable = _later_than(epoch, created)
            if not keep:
                continue
            payload.container_ids.add(ident)
            payload.rows.setdefault("container", []).append(row)
            payload.crates += 1
            if undatable:
                payload.undatable = True
            if name_at is not None:
                _remember_name(payload.kept_names, row[name_at])
    if "asset" in columns:
        snap_cols, live_cols = columns["asset"]
        payload.snap_columns["asset"] = snap_cols
        payload.live_columns["asset"] = live_cols
        id_at = live_cols.index("id")
        time_at = live_cols.index("time_added") if "time_added" in live_cols else None
        for row in chosen["asset"]:
            ident = _as_id(row[id_at])
            if ident is None:
                return True, snap_names, None
            epoch = _epoch_seconds(row[time_at]) if time_at is not None else None
            keep, undatable = _later_than(epoch, created)
            if not keep:
                continue
            payload.asset_ids.add(ident)
            payload.rows.setdefault("asset", []).append(row)
            payload.tracks += 1
            if undatable:
                payload.undatable = True
    if "container_asset" in columns:
        snap_cols, live_cols = columns["container_asset"]
        payload.snap_columns["container_asset"] = snap_cols
        payload.live_columns["container_asset"] = live_cols
        id_at = live_cols.index("id")
        container_at = live_cols.index("container_id") if "container_id" in live_cols else None
        asset_at = live_cols.index("asset_id") if "asset_id" in live_cols else None
        for row in chosen["container_asset"]:
            ident = _as_id(row[id_at])
            if ident is None:
                return True, snap_names, None
            linked = False
            if container_at is not None:
                crate_id = _as_id(row[container_at])
                if crate_id is not None and crate_id in payload.container_ids:
                    linked = True
            if asset_at is not None:
                asset_id = _as_id(row[asset_at])
                if asset_id is not None and asset_id in payload.asset_ids:
                    linked = True
            if not linked:
                continue
            payload.membership_ids.add(ident)
            payload.rows.setdefault("container_asset", []).append(row)
    return False, snap_names, payload


def _allowed_container_ids(
    snap: dict[str, tuple[list[str], Counter[tuple[object, ...]]]],
    live: dict[str, tuple[list[str], Counter[tuple[object, ...]]]],
    family: set[str],
    *,
    kept_containers: set[int] | None = None,
) -> set[int] | None:
    """Return container ids the registered crates may add or change.

    Args:
        snap: Rows from the snapshot database.
        live: Rows from the restored database.
        family: Casefolded crate file names that registration may write,
            including parent crates.
        kept_containers: Container ids added after the snapshot. They are
            allowed when this function reaches the new-id check. None is
            an empty set. A missing metadata table still returns the same
            value it did when nothing was kept.

    Returns:
        Those ids, or None when a new container is not one of those crates.
        An empty family allows no new containers.
    """
    kept = set(kept_containers or ())
    meta = live.get("dj_container_metadata")
    containers = live.get("container")
    if meta is None or containers is None:
        return set() if not family else None
    cols, rows = meta
    if "container_id" not in cols or "filename" not in cols:
        return set() if not family else None
    id_at = cols.index("container_id")
    name_at = cols.index("filename")
    allowed: set[int] = set(kept)
    for row in rows:
        filename = row[name_at]
        if isinstance(filename, str) and filename.casefold() in family:
            allowed.add(int(row[id_at]))
    snap_ids: set[int] = set()
    snap_containers = snap.get("container")
    if snap_containers is not None and "id" in snap_containers[0]:
        snap_ids = {int(row[snap_containers[0].index("id")]) for row in snap_containers[1]}
    live_ids = {int(row[containers[0].index("id")]) for row in containers[1]} if "id" in containers[0] else set()
    for new_id in live_ids - snap_ids:
        if new_id not in allowed:
            return None
    return allowed


def _row_belongs(
    table: str,
    cols: list[str],
    row: tuple[object, ...],
    allowed: set[int],
    locations: set[int],
    *,
    kept_containers: set[int] | None = None,
    kept_assets: set[int] | None = None,
    kept_memberships: set[int] | None = None,
) -> bool:
    """Return whether one changed row belongs to a registered crate.

    Args:
        table: Table name.
        cols: Column names in row order.
        row: One row.
        allowed: Container ids registration may change.
        locations: ``location_container`` ids for those containers.
        kept_containers: Container ids added after the snapshot.
        kept_assets: Asset ids added after the snapshot.
        kept_memberships: Membership ids added after the snapshot.

    Returns:
        True when the row is one of those crates or their membership, or
        a later row this restore kept. A ``serato`` row is not covered
        here. Only its revision may differ, and that comparison is done
        by the caller.
    """
    containers = set(kept_containers or ())
    assets = set(kept_assets or ())
    memberships = set(kept_memberships or ())
    if "id" in cols:
        ident = _as_id(row[cols.index("id")])
        if ident is not None:
            if table == "container" and ident in containers:
                return True
            if table == "asset" and ident in assets:
                return True
            if table == "container_asset" and ident in memberships:
                return True
    if table == "container" and "id" in cols:
        return int(row[cols.index("id")]) in allowed
    if "container_id" in cols and row[cols.index("container_id")] is not None:
        return int(row[cols.index("container_id")]) in allowed
    if "location_container_id" in cols and row[cols.index("location_container_id")] is not None:
        return int(row[cols.index("location_container_id")]) in locations
    return False


def _database_rows_match(
    snapshot: bytes,
    live: Path,
    family: set[str],
    *,
    kept_containers: set[int] | None = None,
    kept_assets: set[int] | None = None,
    kept_memberships: set[int] | None = None,
) -> bool:
    """Return whether the live database is the snapshot plus registered crates.

    Args:
        snapshot: Snapshot database bytes.
        live: Restored database, including its WAL.
        family: Casefolded crate filenames registration may have written.
        kept_containers: Container ids added after the snapshot. None means
            none were kept.
        kept_assets: Asset ids added after the snapshot.
        kept_memberships: Membership ids added after the snapshot.

    Returns:
        True when every snapshot row is still there, or was replaced only
        for a registered crate or a kept later row, and every extra row
        belongs to those crates. Counts must match, including a repeated
        row. Columns must match even when a table is empty. Indexes,
        triggers, and views must match, and ``PRAGMA integrity_check``
        must be ok. In ``serato``, only ``revision`` may differ.
    """
    fd, name = tempfile.mkstemp(prefix="serato-rowcheck-", suffix=".sqlite")
    os.close(fd)
    path = Path(name)
    try:
        path.write_bytes(snapshot)
        snap, snap_schema, snap_ok = _read_database(path)
    finally:
        path.unlink(missing_ok=True)
        for suffix in ("-wal", "-shm", "-journal"):
            Path(str(path) + suffix).unlink(missing_ok=True)
    current, live_schema, live_ok = _read_database(live)
    if not snap_ok or not live_ok or snap_schema != live_schema:
        return False
    allowed = _allowed_container_ids(snap, current, family, kept_containers=kept_containers)
    if allowed is None:
        return False
    locations: set[int] = set()
    located = current.get("location_container")
    if located is not None and "id" in located[0] and "container_id" in located[0]:
        id_at = located[0].index("id")
        crate_at = located[0].index("container_id")
        locations = {
            int(row[id_at])
            for row in located[1]
            if row[crate_at] is not None and int(row[crate_at]) in allowed
        }
    tables = set(snap) | set(current)
    for table in tables:
        snap_cols, snap_rows = snap.get(table, ([], Counter()))
        live_cols, live_rows = current.get(table, ([], Counter()))
        if snap_cols != live_cols:
            return False
        if table == "serato":
            snap_plain = Counter(_without_revision(snap_cols, row) for row in snap_rows.elements())
            live_plain = Counter(_without_revision(live_cols, row) for row in live_rows.elements())
            if snap_plain != live_plain:
                return False
            continue
        for row in set(snap_rows) | set(live_rows):
            if snap_rows[row] != live_rows[row] and not _row_belongs(
                table,
                snap_cols,
                row,
                allowed,
                locations,
                kept_containers=kept_containers,
                kept_assets=kept_assets,
                kept_memberships=kept_memberships,
            ):
                return False
    return True


def _without_revision(cols: list[str], row: tuple[object, ...]) -> tuple[object, ...]:
    """Drop the revision column from one row.

    Args:
        cols: Column names.
        row: Row values.

    Returns:
        The row without ``revision``, or the same row when that column is absent.
    """
    if "revision" not in cols:
        return row
    index = cols.index("revision")
    return tuple(value for at, value in enumerate(row) if at != index)


def _warn_skipped_crate() -> None:
    """Log that one crate file was left out of this restore."""
    app_log.logger.warning("A crate file was skipped because its snapshot copy could not be read.")


def _snapshot_has_master(manifest: Mapping[str, object]) -> bool:
    """Return whether a snapshot stored a master database.

    Args:
        manifest: Snapshot manifest.

    Returns:
        True when ``database.master`` names a blob hash.
    """
    database = manifest.get("database")
    if not isinstance(database, dict):
        return False
    master = database.get("master")
    return isinstance(master, dict) and isinstance(master.get("sha256"), str)


@contextmanager
def _manifest_master(
    manifest: Mapping[str, object],
    reader: Callable[[str], bytes],
) -> Iterator[Path | None]:
    """Yield a temporary copy of the snapshotted master database.

    Args:
        manifest: Snapshot manifest.
        reader: Returns blob bytes for a hash.

    Yields:
        The temporary file, or None when the snapshot has no master database.
        The file is removed when the block ends.
    """
    if not _snapshot_has_master(manifest):
        yield None
        return
    database = manifest.get("database")
    assert isinstance(database, dict)
    master = database.get("master")
    assert isinstance(master, dict)
    data = reader(str(master.get("sha256")))
    fd, name = tempfile.mkstemp(prefix="serato-snapnames-", suffix=".sqlite")
    os.close(fd)
    path = Path(name)
    try:
        path.write_bytes(data)
        yield path
    finally:
        path.unlink(missing_ok=True)




def _backup_skipped(part: str) -> bool:
    """Return whether a plain backup leaves this path component out.

    Args:
        part: One path component.

    Returns:
        True for ``Export Backups``, ``Lexicon``, ``Recording``, and
        ``DJ Sessions`` after the same folding as a snapshot exclusion.
        A sibling such as ``Recording-extra`` is false.
    """
    return _fold_component(part) in _BACKUP_SKIP_FOLDED


def iter_backup_files(root: Path) -> list[tuple[str, Path]]:
    """List ``_Serato_`` files a plain backup copies.

    ``Export Backups``, ``Lexicon``, ``Recording``, and ``DJ Sessions``
    are excluded with the same folding as a snapshot: letter case, a
    trailing dot, a trailing space, and an alternate data stream.
    ``Recording`` and ``DJ Sessions`` are audio, not library metadata.
    Shortcuts are not followed. There is no size cap. The caller checks
    free space before it copies, and refuses the backup when the disk
    cannot hold the files it will actually copy.

    Args:
        root: ``_Serato_`` directory.

    Returns:
        Relative POSIX path and file path.

    Raises:
        OSError: If a directory in the tree cannot be listed. ``EACCES``
            and ``EPERM`` are left for the caller to record as one drive.
            Any other listing error, including a drive that disappears,
            is a failed backup.
    """
    found: list[tuple[str, Path]] = []
    if not root.is_dir() or root.is_symlink():
        return found

    def onerror(error: OSError) -> None:
        raise error

    for dirpath, dirnames, filenames in os.walk(root, followlinks=False, onerror=onerror):
        current = Path(dirpath)
        dirnames[:] = [
            name for name in dirnames
            if not _backup_skipped(name) and not (current / name).is_symlink()
        ]
        for name in filenames:
            path = current / name
            if path.is_symlink() or not path.is_file():
                continue
            if _backup_skipped(name):
                continue
            rel = path.relative_to(root).as_posix()
            if any(_backup_skipped(part) for part in rel.split("/") if part):
                continue
            found.append((rel, path))
    return found


def _carry_drive(old: Mapping[str, object] | None, spec: DriveSpec | None) -> dict[str, object]:
    """Copy a drive record forward as unavailable.

    Args:
        old: Previous drive record, or None.
        spec: Current drive, or None when the drive was omitted.

    Returns:
        A record with ``present`` false. Files and the label are kept.
        Crates are not dropped.
    """
    if isinstance(old, Mapping):
        carried = {key: value for key, value in old.items() if key != "data"}
        files = []
        for item in old.get("files") or []:
            if isinstance(item, dict):
                files.append({key: value for key, value in item.items() if key != "data"})
        carried["files"] = files
        carried["present"] = False
        carried["root"] = None
        return carried
    return {
        "drive_id": "" if spec is None else spec.drive_id,
        "label": "" if spec is None else spec.label,
        "role": "external" if spec is None else spec.role,
        "present": False,
        "root": None,
        "music_root": None,
        "files": [],
    }


def _drive_records(manifest: Mapping[str, object] | None) -> list[dict[str, object]]:
    """Return the drive list from a manifest.

    Args:
        manifest: Manifest or None.

    Returns:
        Drive dicts. A missing list is empty.
    """
    if not isinstance(manifest, Mapping):
        return []
    drives = manifest.get("drives")
    if not isinstance(drives, list):
        return []
    return [item for item in drives if isinstance(item, dict)]


def _track_records(manifest: Mapping[str, object] | None) -> list[dict[str, object]]:
    """Return the track list from a manifest.

    Args:
        manifest: Manifest or None.

    Returns:
        Track dicts.
    """
    if not isinstance(manifest, Mapping):
        return []
    tracks = manifest.get("tracks")
    if not isinstance(tracks, list):
        return []
    return [item for item in tracks if isinstance(item, dict)]


def _present_root(record: Mapping[str, object], specs: Sequence[DriveSpec]) -> Path | None:
    """Find the current ``_Serato_`` directory for a present drive.

    Args:
        record: Drive record from the snapshot.
        specs: Drives visible now.

    Returns:
        The directory, or None when that drive is not plugged in.
    """
    for spec in specs:
        if spec.drive_id == record.get("drive_id") and spec.present and spec.serato_root is not None:
            if spec.serato_root.is_dir() and not spec.serato_root.is_symlink():
                return spec.serato_root
    return None


def _safe_relative(value: str) -> str:
    """Validate a path relative to a ``_Serato_`` directory.

    Args:
        value: Relative path from a manifest.

    Returns:
        The same path, using forward slashes.

    Raises:
        SnapshotError: If the path is absolute, climbs out, or names
            ``Export Backups`` or ``Lexicon``.
    """
    if not value or value.startswith(("/", "\\")):
        raise SnapshotError("A snapshot path is not valid.")
    text = value.replace("\\", "/")
    parts = text.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise SnapshotError("A snapshot path is not valid.")
    if _excluded_relative(text):
        raise SnapshotError("Export Backups and Lexicon are not restored.")
    if any(":" in part for part in parts):
        raise SnapshotError("A snapshot path is not valid.")
    return "/".join(parts)


def _fold_component(part: str) -> str:
    """Normalize one path component before an exclusion check.

    Trailing dots and spaces are removed first. Windows treats ``Lexicon.``
    and ``Lexicon `` as ``Lexicon``. Text after a colon is an alternate data
    stream, so ``Lexicon::$DATA`` is compared as ``Lexicon``.

    Args:
        part: One path component.

    Returns:
        The folded name.
    """
    return part.split(":", 1)[0].rstrip(" .").casefold()


def _excluded_relative(value: str) -> bool:
    """Return whether a relative path enters an excluded folder.

    Args:
        value: Relative path.

    Returns:
        True when any path part matches ``Export Backups`` or ``Lexicon``
        after trailing dots, spaces, and an alternate-data-stream suffix are
        removed. A sibling such as ``Export Backups-extra`` is not excluded.
    """
    parts = value.replace("\\", "/").split("/")
    return any(_fold_component(part) in _EXCLUDED_FOLDED for part in parts if part)


def _join(root: Path, rel: str) -> Path:
    """Join a relative Serato path onto a drive root.

    Args:
        root: ``_Serato_`` directory.
        rel: Validated relative path.

    Returns:
        The target file.

    Raises:
        SnapshotError: If the path leaves the root or a parent is a shortcut.
    """
    target = root / rel
    current = target
    while True:
        if current.is_symlink():
            raise SnapshotError("Refusing to follow a shortcut in the Serato folder.")
        if current == root:
            break
        if current == current.parent:
            raise SnapshotError("A snapshot path is not valid.")
        current = current.parent
    if not _contained(target, root):
        raise SnapshotError("A snapshot path is not valid.")
    return target


def _sha256_file(path: Path) -> str:
    """Return the SHA-256 hex digest of a file.

    Args:
        path: File to read. The caller has already rejected a shortcut.

    Returns:
        The lowercase hex digest.
    """
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            block = handle.read(1024 * 1024)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def _replace_database(path: Path, data: bytes, library_dir: Path) -> None:
    """Replace one database and remove its WAL files.

    Args:
        path: ``master.sqlite`` or ``root.sqlite``.
        data: Snapshot bytes.
        library_dir: Directory that must contain the file.

    Raises:
        SnapshotError: If the name or the location is not the library database.
    """
    if path.name not in {"master.sqlite", "root.sqlite"}:
        raise SnapshotError("Refusing to restore an unexpected database.")
    if path.is_symlink() or not _contained(path, library_dir):
        raise SnapshotError("Refusing to restore a database outside the library folder.")
    _clear_sqlite_sidecars(path, library_dir)
    _atomic_write(path, data)
    _clear_sqlite_sidecars(path, library_dir)


def _clear_sqlite_sidecars(path: Path, library_dir: Path) -> None:
    """Remove SQLite sidecars so they cannot replay over a restored database.

    Args:
        path: ``master.sqlite`` or ``root.sqlite``.
        library_dir: Directory that must contain the sidecars.

    Raises:
        SnapshotError: If a sidecar is a shortcut or leaves the library folder.
    """
    for suffix in ("-journal", "-wal", "-shm"):
        sidecar = Path(str(path) + suffix)
        if not sidecar.exists() and not sidecar.is_symlink():
            continue
        if sidecar.is_symlink() or not _contained(sidecar, library_dir):
            raise SnapshotError("Refusing to remove a database sidecar that is a shortcut.")
        sidecar.unlink()


def _body_digest(manifest: Mapping[str, object], key: bytes) -> str:
    """Hash a manifest without its own sha256 field.

    The digest is HMAC-SHA256 with the library's manifest key. A copied
    ``manifest.json`` does not verify on this machine unless that key is
    copied too. The key file is not inside the snapshot directory.

    Args:
        manifest: Manifest object.
        key: 32-byte key from ``manifest.key``.

    Returns:
        The HMAC-SHA256 hex digest of the canonical JSON.
    """
    body = {item: value for item, value in manifest.items() if item != "sha256"}
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hmac.new(key, canonical, hashlib.sha256).hexdigest()


def _body_digest_matches(manifest: Mapping[str, object], key: bytes) -> bool:
    """Return whether a manifest's sha256 matches its other fields.

    Args:
        manifest: Manifest that includes ``sha256``.
        key: 32-byte key from ``manifest.key``.

    Returns:
        True when the recorded HMAC matches.
    """
    recorded = manifest.get("sha256")
    if not isinstance(recorded, str):
        return False
    expected = _body_digest(manifest, key)
    return len(recorded) == len(expected) and hmac.compare_digest(recorded, expected)


def _is_secret_name(name: str) -> bool:
    """Return whether a settings key is a saved secret.

    Args:
        name: Settings key.

    Returns:
        True for the AcoustID key, ``token``, or a name ending in
        ``_token`` or ``_secret``.
    """
    return (
        name == "acoustid_user_key"
        or name == "token"
        or name.endswith("_token")
        or name.endswith("_secret")
    )


def _read_settings_object() -> dict[str, object]:
    """Read raw settings.json. Unknown keys stay.

    Returns:
        The object, or an empty object when the file is missing, a shortcut,
        or not JSON.
    """
    import app_config

    path = app_config.settings_path()
    if path.is_symlink() or not path.is_file():
        return {}
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeError):
        return {}
    if not isinstance(parsed, dict):
        return {}
    return {key: value for key, value in parsed.items() if isinstance(key, str)}


def _raw_secrets_unlocked() -> dict[str, str]:
    """Return non-blank secret strings from settings. The key is not checked.

    Returns:
        Secret names and the stored text.
    """
    found: dict[str, str] = {}
    for name, value in _read_settings_object().items():
        if not _is_secret_name(name) or not isinstance(value, str) or not value.strip():
            continue
        found[name] = value
    return found


def _collect_secrets() -> dict[str, str]:
    """Copy saved secrets. An invalid AcoustID key is refused.

    Returns:
        Secret names and stored text. A blank AcoustID key is omitted.

    Raises:
        SnapshotError: If the saved key is not valid. The key text is omitted.
    """
    import acoustid
    import app_config

    with app_config._settings_lock:
        values: dict[str, str] = {}
        for name, text in _raw_secrets_unlocked().items():
            if name == "acoustid_user_key":
                try:
                    normalized = acoustid.normalize_user_key(text)
                except ValueError:
                    raise SnapshotError("The saved key is not valid.") from None
                if normalized:
                    values[name] = normalized
            else:
                values[name] = text
        return values


def _secret_bytes(values: Mapping[str, str]) -> bytes:
    """Encode secret values the same way every time.

    Args:
        values: Secret names and stored text.

    Returns:
        Canonical JSON plus a newline, as UTF-8. The text is the values,
        not a log line.
    """
    return (json.dumps(dict(values), sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")


def _replace_secrets_unlocked(values: Mapping[str, str]) -> None:
    """Rewrite the secret keys in settings.json. The caller holds the lock.

    Args:
        values: Exact secret set to store. Blank values are omitted.

    Raises:
        SnapshotError: If the file is a shortcut, cannot be written, or the
            read-back does not match. The key text is omitted.
    """
    import app_config

    path = app_config.settings_path()
    if path.is_symlink():
        raise SnapshotError("The saved key could not be restored.")
    current = _read_settings_object()
    merged: dict[str, object] = {
        key: value for key, value in current.items() if not _is_secret_name(key)
    }
    expected: dict[str, str] = {}
    for name, text in values.items():
        if not isinstance(name, str) or not _is_secret_name(name):
            continue
        if not isinstance(text, str) or not text.strip():
            continue
        merged[name] = text
        expected[name] = text
    payload = (json.dumps(merged, indent=2, sort_keys=True) + "\n").encode("utf-8")
    try:
        _atomic_write(path, payload)
    except OSError as exc:
        raise SnapshotError("The saved key could not be restored.") from exc
    if _raw_secrets_unlocked() != expected:
        raise SnapshotError("The saved key could not be restored.")


def _secrets_file(directory: Path) -> Path | None:
    """Return secrets.json when it is a real file.

    Args:
        directory: Snapshot directory.

    Returns:
        The file, or None when it is missing or a shortcut.
    """
    path = directory / _SECRETS_NAME
    if path.is_symlink() or not path.is_file():
        return None
    return path


def _parse_restore_parts(parts: object) -> frozenset[str]:
    """Turn a restore request into part names.

    Args:
        parts: None, or a list of part names. A string is not a list.

    Returns:
        The selected names. None means the database, crates, and cue frames.

    Raises:
        SnapshotError: If a name is not valid, or the list is empty.
    """
    if parts is None:
        return frozenset(_LIBRARY_PARTS)
    if isinstance(parts, (str, bytes)) or not isinstance(parts, Sequence):
        raise SnapshotError("That restore part is not valid.")
    chosen: set[str] = set()
    for item in parts:
        if not isinstance(item, str) or item not in _RESTORE_PARTS:
            raise SnapshotError("That restore part is not valid.")
        chosen.add(item)
    if not chosen:
        raise SnapshotError("Choose at least one part.")
    return frozenset(chosen)


def _restore_result(
    snapshot_id: str,
    *,
    undo_snapshot: str | None,
    changes: object,
    crates_skipped: object,
    parts: frozenset[str],
    ask: bool,
    receipt_id: str | None,
) -> dict[str, object]:
    """Build the public restore response. Secret values are omitted.

    Args:
        snapshot_id: Snapshot that was requested.
        undo_snapshot: Snapshot that can undo a library restore.
        changes: Diff for a library restore, or an empty object.
        crates_skipped: Skipped crate rows.
        parts: Parts that were requested.
        ask: True when a receipt was saved.
        receipt_id: Receipt id, or None.

    Returns:
        The response object.
    """
    return {
        "ok": True,
        "dry_run": False,
        "restored": snapshot_id,
        "undo_snapshot": undo_snapshot,
        "changes": changes,
        "crates_skipped": crates_skipped if isinstance(crates_skipped, list) else [],
        "parts": sorted(parts),
        "feedback": {"ask": ask},
        "receipt_id": receipt_id,
    }


def _receipt_path(receipt_id: str) -> Path | None:
    """Return a receipt path inside the config receipts directory.

    Args:
        receipt_id: Receipt id.

    Returns:
        The path, or None when the id is not valid, the file is a shortcut,
        or the path leaves the receipts directory.
    """
    if not isinstance(receipt_id, str) or not _ID_RE.fullmatch(receipt_id):
        return None
    import app_config

    folder = app_config.config_dir() / _RECEIPTS_NAME
    candidate = folder / f"{receipt_id}.json"
    if candidate.is_symlink():
        return None
    try:
        if candidate.resolve().parent != folder.resolve():
            return None
    except OSError:
        return None
    return candidate


def _write_receipt(
    receipt_id: str,
    parts: frozenset[str],
    read_back: bool,
    restored: str,
) -> None:
    """Save one restore receipt beside settings.

    Args:
        receipt_id: Receipt id.
        parts: Parts that were requested.
        read_back: True when the restore read back matched.
        restored: Snapshot id. Not a secret.

    Raises:
        SnapshotError: If the receipt cannot be saved.
    """
    path = _receipt_path(receipt_id)
    if path is None:
        raise SnapshotError("That restore receipt could not be saved.")
    body = {
        "id": receipt_id,
        "parts": sorted(parts),
        "read_back": read_back,
        "restored": restored,
    }
    payload = (json.dumps(body, indent=2, sort_keys=True) + "\n").encode("utf-8")
    try:
        _atomic_write(path, payload)
    except OSError as exc:
        raise SnapshotError("That restore receipt could not be saved.") from exc


def _remember_needle(needles: list[str], value: str) -> None:
    """Remember a secret string, and its stripped form when that differs.

    Args:
        needles: Strings collected so far.
        value: One stored secret.
    """
    if len(value) >= 4 and value not in needles:
        needles.append(value)
    stripped = value.strip()
    if stripped != value and len(stripped) >= 4 and stripped not in needles:
        needles.append(stripped)


def _redact_text(note: str, needles: Sequence[str]) -> str:
    """Replace known secret strings with ``[redacted]``.

    Args:
        note: Text the person typed.
        needles: Secret strings. Longer ones are replaced first.

    Returns:
        The note with those strings replaced.
    """
    redacted = note
    for needle in sorted(needles, key=len, reverse=True):
        if needle:
            redacted = redacted.replace(needle, "[redacted]")
    return redacted


def _publish_directory(final: Path, files: Mapping[str, bytes]) -> None:
    """Write files, then the shared COMPLETE marker, then rename into place.

    Args:
        final: Destination directory. It must not already exist.
        files: File names and bytes. Each name is one path component.
            ``write_complete_marker`` writes ``COMPLETE`` after these.

    Raises:
        FileExistsError: If ``final`` already exists.
        OSError: If a file cannot be written. A leftover ``.partial``
            directory is removed.
    """
    if final.exists():
        raise FileExistsError(final)
    partial = final.with_name(final.name + ".partial")
    if partial.exists() or partial.is_symlink():
        _remove_partial(partial)
    partial.mkdir(parents=True)
    try:
        for name, data in files.items():
            if not _single_component(name) or name in {"COMPLETE", "INCOMPLETE"}:
                raise OSError("A published file name is not a single path component.")
            written = _realpath_within(partial, name)
            _atomic_write(written, data)
            if name == _SECRETS_NAME:
                try:
                    os.chmod(written, 0o600)
                except OSError:
                    if os.name != "nt":
                        raise
        write_complete_marker(partial)
        os.replace(partial, final)
    except Exception:
        try:
            if partial.exists() or partial.is_symlink():
                _remove_partial(partial)
        except OSError:
            app_log.logger.exception("A partial snapshot directory could not be removed.")
        raise


def _single_component(name: str) -> bool:
    """Return whether a published name is one path component.

    Args:
        name: File name from the publisher.

    Returns:
        True when the name has no separator, dot-dot, or colon.
    """
    if not isinstance(name, str) or not name or name in {".", ".."}:
        return False
    if "/" in name or "\\" in name or ":" in name:
        return False
    return Path(name).name == name


def _remove_partial(path: Path) -> None:
    """Remove a ``.partial`` directory this process created.

    A shortcut is unlinked and its target is left in place. A real
    directory is removed only when every child stays inside it.

    Args:
        path: Directory whose name ends in ``.partial``.

    Raises:
        OSError: If the path is not a partial directory, or a child leaves it.
    """
    if path.is_symlink():
        path.unlink()
        return
    if not path.is_dir():
        if path.exists():
            path.unlink()
        return
    root = Path(os.path.realpath(path))
    if not root.name.lower().endswith(".partial"):
        raise OSError("Refusing to remove a directory that is not a partial snapshot.")
    for child in sorted(root.rglob("*"), reverse=True):
        parent = Path(os.path.realpath(child.parent))
        if parent != root and root not in parent.parents:
            raise OSError("Refusing to remove a file outside the partial directory.")
        if child.is_symlink() or child.is_file():
            child.unlink()
        elif child.is_dir():
            child.rmdir()
    root.rmdir()


def _atomic_write(path: Path, data: bytes) -> None:
    """Replace one file by writing a temporary file beside it.

    Args:
        path: Destination.
        data: Bytes to store.

    Raises:
        OSError: If the file cannot be written.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.parent / f".{path.name}.{secrets.token_hex(4)}.tmp"
    try:
        with temporary.open("wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def _realpath_within(root: Path, *parts: str) -> Path:
    """Resolve a child of a directory and refuse a path that leaves it.

    The path is normalized, then checked with a prefix that ends in a
    separator, then checked again as a parent. A shortcut that points
    outside the directory fails the second check.

    Args:
        root: Directory the result must stay inside.
        parts: Path components under ``root``.

    Returns:
        The resolved path.

    Raises:
        OSError: If the path leaves ``root``.
    """
    base = os.path.realpath(root)
    prefix = base if base.endswith(os.sep) else base + os.sep
    full = os.path.normpath(os.path.join(base, *parts))
    if full != base and not full.startswith(prefix):
        raise OSError("That path leaves the directory.")
    resolved = os.path.realpath(full)
    if resolved != base and not resolved.startswith(prefix):
        raise OSError("That path leaves the directory.")
    base_path = Path(base)
    resolved_path = Path(resolved)
    if resolved_path != base_path and base_path not in resolved_path.parents:
        raise OSError("That path leaves the directory.")
    return resolved_path


def _strip_extended_prefix(path: str) -> str:
    """Drop a Windows ``\\\\?\\`` prefix so two spellings of one file compare.

    Args:
        path: A path from ``realpath`` or from a stored id.

    Returns:
        The path without the extended prefix. UNC keeps its ``\\\\server``
        form. Other platforms return the text unchanged.
    """
    if os.name != "nt":
        return path
    text = path.replace("/", "\\")
    upper = text.upper()
    if upper.startswith("\\\\?\\UNC\\"):
        return "\\\\" + text[8:]
    if upper.startswith("\\\\?\\"):
        return text[4:]
    return text


def _contained(path: Path, root: Path) -> bool:
    """Return whether a path stays inside a directory.

    Args:
        path: Candidate path.
        root: Directory that must contain it.

    Returns:
        True when the resolved path is the directory or a child of it.
        On Windows the check ignores case and an extended ``\\\\?\\`` prefix,
        because that filesystem treats those spellings as the same file.
    """
    try:
        base = _strip_extended_prefix(os.path.realpath(root))
        resolved = _strip_extended_prefix(os.path.realpath(path))
    except OSError:
        return False
    base_cmp = os.path.normcase(base)
    resolved_cmp = os.path.normcase(resolved)
    prefix = base_cmp if base_cmp.endswith(os.sep) else base_cmp + os.sep
    if resolved_cmp != base_cmp and not resolved_cmp.startswith(prefix):
        return False
    base_path = Path(base)
    resolved_path = Path(resolved)
    if resolved_path == base_path or base_path in resolved_path.parents:
        return True
    # Path.parents is case-sensitive. The prefix check already applied
    # Windows' own case folding.
    return os.name == "nt"


def parse_chunks(data: bytes) -> tuple[list[tuple[str, bytes]], str | None]:
    """Split a Serato chunk file and name a cut-off header or body.

    Complete records before the cut are kept. This is the production
    companion of ``tests.serato_spec.parse_chunks``.

    Args:
        data: Concatenated records. Each record is a 4-byte ASCII tag, a
            big-endian length, and that many bytes.

    Returns:
        Tag and payload pairs, and ``truncated-header`` or
        ``truncated-body`` when a record is cut off.
    """
    chunks: list[tuple[str, bytes]] = []
    pos = 0
    error: str | None = None
    while pos < len(data):
        if pos + 8 > len(data):
            error = "truncated-header"
            break
        tag = data[pos:pos + 4]
        if not tag.isascii() or not tag.isalnum():
            break
        length = int.from_bytes(data[pos + 4:pos + 8], "big")
        if pos + 8 + length > len(data):
            error = "truncated-body"
            break
        chunks.append((tag.decode("ascii"), data[pos + 8:pos + 8 + length]))
        pos += 8 + length
    return chunks, error


def _chunks(data: bytes) -> list[tuple[str, bytes]]:
    """Split a Serato chunk file.

    Args:
        data: File bytes.

    Returns:
        Tag and payload pairs. Parsing stops at a truncated chunk.
    """
    records, _error = parse_chunks(data)
    return records


def half_written_crates(master: Path, serato_root: Path) -> list[dict[str, str]]:
    """Report crate files that are cut off or unknown to the database.

    Scans ``Subcrates`` and ``SmartCrates``. A database crate with no
    export file is not reported: Serato 4/5 writes that file later.

    Args:
        master: ``master.sqlite``.
        serato_root: A drive's ``_Serato_`` folder.

    Returns:
        Rows with ``name`` (basename) and ``issue`` (``truncated-header``,
        ``truncated-body``, or ``unknown``).
    """
    import library

    known = library.crate_export_names(master)
    reports: list[dict[str, str]] = []
    for folder_name in ("Subcrates", "SmartCrates"):
        folder = serato_root / folder_name
        if not folder.is_dir() or folder.is_symlink():
            continue
        try:
            names = list(folder.iterdir())
        except OSError:
            continue
        for path in names:
            if path.suffix.lower() not in {".crate", ".scrate"}:
                continue
            if path.is_symlink() or not path.is_file():
                continue
            try:
                data = path.read_bytes()
            except OSError:
                continue
            _records, error = parse_chunks(data)
            issue = error
            if issue is None and path.name.casefold() not in known:
                issue = "unknown"
            if issue:
                reports.append({"name": path.name, "issue": issue})
    return reports


def _utf16be(data: bytes) -> str:
    """Decode a Serato UTF-16-BE string.

    Args:
        data: Path bytes, with an optional byte-order mark and trailing NUL.

    Returns:
        The text. A short odd length drops the last byte.
    """
    if data.startswith(b"\xfe\xff"):
        data = data[2:]
    if len(data) % 2:
        data = data[:-1]
    return data.decode("utf-16-be", "replace").rstrip("\x00")


def _stat_row(path: Path, label: str) -> str:
    """Describe one watched file for the fingerprint.

    Args:
        path: File to stat.
        label: Stable label stored in the fingerprint.

    Returns:
        Label, size, and modified time, or a missing marker.
    """
    try:
        if not path.is_file() or path.is_symlink():
            return f"missing\0{label}"
        stat = path.stat()
    except OSError:
        return f"missing\0{label}"
    return f"file\0{label}\0{stat.st_size}\0{stat.st_mtime_ns}"


def _new_id() -> str:
    """Return a snapshot id that is unique inside one second.

    Returns:
        A UTC timestamp plus a random suffix. The name has no colon, so it
        is a valid file name on Windows.
    """
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    return f"{stamp}-{secrets.token_hex(4)}"


def _now() -> str:
    """Return the current UTC time as text.

    Returns:
        An ISO-8601 timestamp with a ``Z`` suffix.
    """
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _run(command: list[str]) -> str:
    """Run a short process-list command.

    Args:
        command: Argv.

    Returns:
        Standard output.

    Raises:
        OSError: If the command cannot start or exits non-zero. A non-zero
            exit is not a process list, so the caller treats it as unread.
        subprocess.TimeoutExpired: If it runs longer than two seconds.
    """
    result = subprocess.run(command, capture_output=True, text=True, timeout=2, check=False)
    if result.returncode != 0:
        raise OSError(result.returncode, result.stderr.strip() or "process list failed")
    return result.stdout


def _read_version() -> tuple[str, str]:
    """Read the installed Serato version and build.

    Returns:
        Version and build. Either value is ``unknown`` when it cannot be read.
        Windows reads the Serato DJ executable under Program Files, then the
        registry. It does not look for a relative ``.app`` bundle.
    """
    override = app_env.get("APP_INFO")
    if override:
        return _version_from_plist(Path(override))
    if not _using_live_library():
        return ("unknown", "unknown")
    found = detect_install(sys.platform)
    return found.version, found.build


def detect_install(
    platform: str,
    *,
    info_plist: Path | None = None,
    program_files: Path | None = None,
    registry: Callable[[], tuple[str, str] | None] | None = None,
    exe_reader: Callable[[Path], tuple[str, str] | None] | None = None,
) -> SeratoInstall:
    """Read Serato's version for one operating system.

    Args:
        platform: ``darwin`` or ``win32``. Any other value is unknown.
        info_plist: macOS Info.plist. None uses the absolute app-bundle path.
        program_files: Windows Program Files root. None uses the usual roots.
        registry: Replacement for the Windows registry read.
        exe_reader: Replacement for the executable version read.

    Returns:
        Version and build. Protect Library is left unknown; ``read_install``
        fills it in.
    """
    if platform == "win32":
        version, build = _windows_version(program_files, registry, exe_reader)
    elif platform == "darwin":
        version, build = _version_from_plist(info_plist or _mac_info_plist())
    else:
        version, build = ("unknown", "unknown")
    return SeratoInstall(version, build, "unknown")


def _mac_info_plist() -> Path:
    """Return the absolute Serato DJ Pro Info.plist on macOS.

    Returns:
        ``/Applications/Serato DJ Pro.app/Contents/Info.plist``.
    """
    return Path("/Applications/Serato DJ Pro.app/Contents/Info.plist")


def _windows_version(
    program_files: Path | None,
    registry: Callable[[], tuple[str, str] | None] | None,
    exe_reader: Callable[[Path], tuple[str, str] | None] | None,
) -> tuple[str, str]:
    """Read the Windows Serato DJ version from the exe, then the registry.

    Args:
        program_files: Program Files directory to search.
        registry: Registry reader. None uses ``winreg`` on Windows.
        exe_reader: Executable reader. None uses the version resource.

    Returns:
        Version and build, or unknown when neither source can be read.
    """
    reader = exe_reader if exe_reader is not None else _exe_file_version
    for path in _windows_exe_candidates(program_files):
        try:
            found = reader(path)
        except OSError:
            found = None
        if found is not None:
            return found
    lookup = registry if registry is not None else _registry_version
    try:
        found = lookup()
    except OSError:
        found = None
    if found is not None:
        return found
    return ("unknown", "unknown")


def _windows_exe_candidates(program_files: Path | None) -> list[Path]:
    """Return Serato DJ executables that exist under Program Files.

    Args:
        program_files: One Program Files root, or None for the usual roots.

    Returns:
        Existing ``Serato DJ Pro.exe`` or ``Serato DJ.exe`` paths.
    """
    roots: list[Path] = []
    if program_files is not None:
        roots.append(program_files)
    else:
        for key in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)"):
            value = os.environ.get(key)
            if value:
                roots.append(Path(value))
        roots.extend((Path("C:/Program Files"), Path("C:/Program Files (x86)")))
    relatives = (
        Path("Serato") / "Serato DJ Pro" / "Serato DJ Pro.exe",
        Path("Serato") / "Serato DJ Pro" / "Serato DJ.exe",
        Path("Serato") / "Serato DJ" / "Serato DJ.exe",
    )
    found: list[Path] = []
    seen: set[str] = set()
    for root in roots:
        for relative in relatives:
            candidate = root / relative
            key = str(candidate).casefold()
            if key in seen:
                continue
            seen.add(key)
            try:
                if candidate.is_file() and not candidate.is_symlink():
                    found.append(candidate)
            except OSError:
                continue
    return found


def _exe_file_version(path: Path) -> tuple[str, str] | None:
    """Read FileVersion and ProductVersion from a Windows executable.

    Args:
        path: ``Serato DJ Pro.exe`` or ``Serato DJ.exe``.

    Returns:
        Version and build, or None when the resource cannot be read. This
        returns None off Windows.
    """
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    version_dll = ctypes.windll.version
    size = version_dll.GetFileVersionInfoSizeW(str(path), None)
    if not size:
        return None
    buffer = ctypes.create_string_buffer(size)
    if not version_dll.GetFileVersionInfoW(str(path), 0, size, buffer):
        return None
    pointer = ctypes.c_void_p()
    length = wintypes.UINT()
    if not version_dll.VerQueryValueW(
        buffer, "\\VarFileInfo\\Translation", ctypes.byref(pointer), ctypes.byref(length)
    ):
        return _fixed_file_version(version_dll, buffer)
    if not pointer.value:
        return _fixed_file_version(version_dll, buffer)
    lang, codepage = struct.unpack("<HH", ctypes.string_at(pointer.value, 4))

    def query(field: str) -> str | None:
        block = f"\\StringFileInfo\\{lang:04x}{codepage:04x}\\{field}"
        if not version_dll.VerQueryValueW(buffer, block, ctypes.byref(pointer), ctypes.byref(length)):
            return None
        if not pointer.value or length.value == 0:
            return None
        text = ctypes.wstring_at(pointer.value, length.value).rstrip("\x00").strip()
        return text or None

    file_version = query("FileVersion")
    product = query("ProductVersion")
    if not file_version and not product:
        return _fixed_file_version(version_dll, buffer)
    return _split_file_version(file_version or product or "", product)


def _fixed_file_version(version_dll: object, buffer: object) -> tuple[str, str] | None:
    """Read the fixed numeric version from a version-info block.

    Args:
        version_dll: ``ctypes.windll.version``.
        buffer: Buffer filled by ``GetFileVersionInfoW``.

    Returns:
        Version and build, or None.
    """
    import ctypes
    from ctypes import wintypes

    pointer = ctypes.c_void_p()
    length = wintypes.UINT()
    if not version_dll.VerQueryValueW(buffer, "\\", ctypes.byref(pointer), ctypes.byref(length)):
        return None
    if not pointer.value or length.value < 16:
        return None
    raw = ctypes.string_at(pointer.value, length.value)
    if len(raw) < 16:
        return None
    ms = int.from_bytes(raw[8:12], "little")
    ls = int.from_bytes(raw[12:16], "little")
    numbers = (ms >> 16, ms & 0xFFFF, ls >> 16, ls & 0xFFFF)
    build = ".".join(str(part) for part in numbers)
    return ".".join(str(part) for part in numbers[:3]), build


def _split_file_version(file_version: str, product: str | None) -> tuple[str, str]:
    """Split a Windows file version into a short version and a build.

    Args:
        file_version: FileVersion string, often four numbers.
        product: ProductVersion string, often three numbers.

    Returns:
        Version and build. Empty input is unknown.
    """
    build = file_version.strip() or "unknown"
    version = (product or "").strip()
    if not version:
        parts = [part for part in build.split(".") if part]
        version = ".".join(parts[:3]) if parts else "unknown"
    return version or "unknown", build


def _registry_version() -> tuple[str, str] | None:
    """Read a Serato DJ version from the Windows registry.

    Returns:
        Version and build, or None when the keys are absent. None off Windows.
    """
    if sys.platform != "win32":
        return None
    import winreg

    keys = (
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Serato\Serato DJ Pro"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Serato\Serato DJ Pro"),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Serato\Serato DJ Pro"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Serato\Serato DJ"),
    )
    for hive, name in keys:
        try:
            with winreg.OpenKey(hive, name) as key:
                version = _reg_text(key, "DisplayVersion") or _reg_text(key, "Version")
                build = _reg_text(key, "Build") or _reg_text(key, "FileVersion") or version
                if version:
                    return _split_file_version(build or version, version)
        except OSError:
            continue
    return None


def _reg_text(key: object, name: str) -> str | None:
    """Read one string value from an open registry key.

    Args:
        key: Open ``winreg`` key.
        name: Value name.

    Returns:
        The text, or None.
    """
    import winreg

    try:
        value, _kind = winreg.QueryValueEx(key, name)
    except OSError:
        return None
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _read_protect() -> str:
    """Read ``library_protect``.

    Returns:
        ``on``, ``off``, or ``unknown``. Unknown covers a missing file, a
        missing key, and a file that is not a plist. The database is not
        checked for a lock.
    """
    override = app_env.get("PREFERENCES")
    if override:
        return _protect_from_plist(Path(override))
    if not _using_live_library():
        return "unknown"
    return _protect_from_plist(Path.home() / "Library" / "Preferences" / "com.serato.seratodj.plist")


def _version_from_plist(path: Path) -> tuple[str, str]:
    """Read version keys from an Info.plist.

    Args:
        path: Plist file.

    Returns:
        Version and build, using ``unknown`` for anything unreadable.
    """
    data = _load_plist(path)
    if not isinstance(data, dict):
        return ("unknown", "unknown")
    version = data.get("CFBundleShortVersionString")
    build = data.get("CFBundleVersion")
    return (
        version if isinstance(version, str) and version else "unknown",
        build if isinstance(build, str) and build else "unknown",
    )


def _protect_from_plist(path: Path) -> str:
    """Read Protect Library from a preferences plist.

    Args:
        path: ``com.serato.seratodj.plist``.

    Returns:
        ``on`` for 1, ``off`` for 0, and ``unknown`` otherwise.
    """
    data = _load_plist(path)
    if not isinstance(data, dict) or "library_protect" not in data:
        return "unknown"
    value = data.get("library_protect")
    if value == 1:
        return "on"
    if value == 0:
        return "off"
    return "unknown"


def _load_plist(path: Path) -> object | None:
    """Load a plist, or return None when it cannot be read.

    Args:
        path: Plist file.

    Returns:
        The parsed object, or None.
    """
    try:
        with path.open("rb") as handle:
            return plistlib.load(handle)
    except (OSError, plistlib.InvalidFileException, ValueError, TypeError):
        return None


# 4.x is probed as a family. 5.0.0 was probed on a live install (issue #40).
# 5.1.0 was probed from a copied master.sqlite, user_version 203 (issue #471).
# 5.2.0 was probed from a copied master.sqlite on 2026-12-13, user_version
# 203 (issue #548). Touched columns match the 5.1.0 dump. database V2 and
# crate chunks round-trip. schema_version is a session cookie and is not gated.
PROBED_SERATO_5_VERSIONS: frozenset[str] = frozenset({"5.0.0", "5.1.0", "5.2.0"})
# A dotted version listed here is known and stays read-only until its schema
# probe is recorded. Empty until the next Serato release.
KNOWN_UNPROBED_VERSIONS: frozenset[str] = frozenset()


def _write_gate_kind(version: str) -> str:
    """Classify a version for the write gate.

    Args:
        version: CFBundleShortVersionString, or ``unknown``.

    Returns:
        ``probed`` when writes may proceed (Serato 4, or 5.0.0, 5.1.0, or
        5.2.0 with Protect Library and ``user_version`` checked later),
        ``unprobed`` when the version is listed but its schema has not been
        probed, or ``unknown``.
    """
    parsed = _parsed_version(version)
    if parsed is None:
        return "unknown"
    if version in KNOWN_UNPROBED_VERSIONS:
        return "unprobed"
    if parsed[0] == 4:
        return "probed"
    if version in PROBED_SERATO_5_VERSIONS:
        return "probed"
    return "unknown"


def _parsed_version(version: str) -> tuple[int, ...] | None:
    """Parse a Serato version that is only decimal numbers.

    Args:
        version: A version string such as ``4.1.0`` or ``5.0.0``.

    Returns:
        The numeric components, or None when the text is not a dotted
        number. ``v5.0`` and ``unknown`` are None.
    """
    if not _VERSION_RE.fullmatch(version):
        return None
    return tuple(int(part) for part in version.split("."))


def _is_serato_5(version: str) -> bool:
    """Return whether a version string is Serato 5 or newer.

    Args:
        version: CFBundleShortVersionString, or ``unknown``.

    Returns:
        True when the version is a dotted number and the first component
        is 5 or more. Display and Protect Library reading use this.
        The write allow list is :func:`_write_gate_kind`.
    """
    parsed = _parsed_version(version)
    return parsed is not None and parsed[0] >= 5


def _using_live_library() -> bool:
    """Return whether this process is pointed at the real Serato library.

    Returns:
        True when ``library.MASTER`` is the live path.
    """
    import library

    return Path(library.MASTER).resolve() == Path(library.LIVE_MASTER).resolve()


def _library_status() -> dict[str, object]:
    """Return the library lock status.

    Returns:
        The status dict. A missing library reports that it is not open so a
        snapshot of a partial fixture can still be planned.
    """
    import library

    try:
        return library.status()
    except library.LibraryError:
        return {"open": False, "writable": True, "message": ""}
    except sqlite3.DatabaseError:
        # A file that is not a database has no lock row. The keep report
        # names that case. Do not treat it as Serato holding the file.
        return {"open": False, "writable": True, "message": ""}


def _external_roots() -> list[Path]:
    """Find ``_Serato_`` folders on mounted volumes.

    Returns:
        Directories. The internal Music folder is not included.
    """
    roots: list[Path] = []
    candidates: list[Path] = []
    if sys.platform == "darwin":
        volumes = Path("/Volumes")
        if volumes.is_dir():
            candidates.extend(path / "_Serato_" for path in volumes.iterdir() if path.is_dir())
    elif sys.platform == "win32":
        for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
            candidates.append(Path(f"{letter}:/") / "_Serato_")
    else:
        for base in (Path("/media"), Path("/mnt"), Path("/run/media")):
            if base.is_dir():
                for owner in base.iterdir():
                    if owner.is_dir():
                        candidates.extend(path / "_Serato_" for path in owner.iterdir() if path.is_dir())
                    candidates.append(owner / "_Serato_")
    music = (Path.home() / "Music" / "_Serato_").resolve()
    for path in candidates:
        try:
            if path.is_dir() and not path.is_symlink() and path.resolve() != music:
                roots.append(path)
        except OSError:
            continue
    return roots


def _volume_key(path: Path) -> str | None:
    """Return a stable volume id when the platform exposes one.

    Args:
        path: A directory on the volume.

    Returns:
        An id, or None when it cannot be read. The snapshot still has the
        drive path for this session.
    """
    try:
        stat = path.stat()
    except OSError:
        return None
    return f"dev-{stat.st_dev}"
