#!/usr/bin/env python3
"""Timed stick-health check: sample read, read-back, and drive facts.

The check is read-only. It times a sample of audio files on a gig drive,
reads those same bytes again, and compares them. A slow read or a read
error is a dying-stick warning. Partition map (MBR or GUID), filesystem,
and free space are reported with that sample.

export.pdb, OneLibrary, and ``_Serato_`` each get a coverage line.
An item that was not checked is never marked passed. CDJ-3000X, XDJ-AZ,
OPUS-QUAD, CDJ-1500X, XDJ-AN, and OMNIS-DUO are named as needing
OneLibrary. This module does not build that stick.

Nothing here writes the stick, the Serato library, or a format of the
drive. A drive that holds a Time Machine backup or a ``_Serato_`` folder
is called out, and formatting is still not offered. Bytes captured for
the read-back comparison are written only under the system temp directory
and deleted before the function returns. A short summary is saved as
``stick-health.json`` beside settings so the gig checklist can read it
later without timing the stick again.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

import app_config
import drive_check


CHOOSE_FOLDER = "Choose a drive folder."
DYING_WARNING = (
    "This stick is slow or returned read errors. It may be dying. Nothing was changed."
)

SAMPLE_LIMIT = 8
CANDIDATE_LIMIT = 64
MAX_DIRS = 400
SAMPLE_BYTES = 256 * 1024
SLOW_BYTES_PER_SECOND = 1_000_000
MIN_SLOW_BYTES = 32 * 1024
SLOW_SECONDS = 2.0
TEMP_PREFIX = "cratecraft-stick-readback-"

AUDIO_SUFFIXES = frozenset({
    ".mp3",
    ".aiff",
    ".aif",
    ".wav",
    ".flac",
    ".m4a",
    ".aac",
    ".ogg",
    ".alac",
    ".mp4",
})
SKIP_DIRS = frozenset({
    "$recycle.bin",
    "system volume information",
    ".trashes",
    ".spotlight-v100",
    ".fseventsd",
    "backups.backupdb",
})
REMOVABLE_FS = frozenset({
    "vfat",
    "exfat",
    "ntfs",
    "ntfs3",
    "msdos",
    "fat",
    "fat32",
    "fuseblk",
})
VOLUME_ROOTS = (
    PurePosixPath("/Volumes"),
    PurePosixPath("/media"),
    PurePosixPath("/mnt"),
    PurePosixPath("/run/media"),
)
SKIP_MOUNTS = frozenset({
    "/",
    "/boot",
    "/boot/efi",
    "/home",
    "/run",
    "/run/media",
    "/media",
    "/mnt",
    "/Volumes",
})
# Players named in docs/onelibrary.md. crateCraft has not confirmed this
# list on a captured stick, so callers mark it unverified.
ONELIBRARY_PLAYERS = (
    "CDJ-3000X",
    "CDJ-1500X",
    "XDJ-AZ",
    "XDJ-AN",
    "OPUS-QUAD",
    "OMNIS-DUO",
)
COVERAGE_IDS = ("export_pdb", "onelibrary", "serato")
HEALTH_NAME = "stick-health.json"
HEALTH_CAP = 40

ReadFn = Callable[[Path, int, int], bytes]
Clock = Callable[[], float]

_MOUNT_ESCAPE = re.compile(r"\\([0-7]{3})")


@dataclass(frozen=True, slots=True)
class CoverageItem:
    """One artifact on the coverage line.

    Attributes:
        id: ``export_pdb``, ``onelibrary``, or ``serato``.
        state: ``checked`` when this run looked, otherwise ``unchecked``.
        present: Whether the artifact was found. None when unchecked.
        passed: True only after a check that this run actually completed.
            Never true when ``state`` is ``unchecked``.
        detail: ``present``, ``absent``, ``unreadable``, or ``unchecked``.
    """

    id: str
    state: str
    present: bool | None
    passed: bool
    detail: str

    def to_dict(self) -> dict[str, object]:
        """Return the JSON object. Unchecked is never passed.

        Returns:
            The coverage fields. ``passed`` is forced false when unchecked.
        """
        passed = self.passed if self.state == "checked" else False
        return {
            "id": self.id,
            "state": self.state,
            "present": self.present,
            "passed": passed,
            "detail": self.detail if self.state == "checked" else "unchecked",
        }


@dataclass(frozen=True, slots=True)
class SampleRow:
    """One timed read and its read-back.

    Attributes:
        name: File name only. The directory is not repeated.
        bytes_read: Bytes returned by the first read.
        seconds: Time the first read took.
        read_back: True when the second read matched the first.
        error: ``read`` or ``mismatch``, or an empty string.
        slow: True when this read missed the speed bar.
    """

    name: str
    bytes_read: int
    seconds: float
    read_back: bool
    error: str
    slow: bool

    def to_dict(self) -> dict[str, object]:
        """Return the JSON object for this sample.

        Returns:
            Name, size, time, and the read-back result.
        """
        return {
            "name": self.name,
            "bytes": self.bytes_read,
            "seconds": round(self.seconds, 3),
            "read_back": self.read_back,
            "error": self.error,
            "slow": self.slow,
        }


@dataclass(frozen=True, slots=True)
class StickReport:
    """The stick-health report. It describes a read. It does not change the drive.

    Attributes:
        drive: Path that was asked for.
        name: Folder name.
        missing_drive: True when that path is not a directory.
        status: ``ok``, ``dying``, ``no_sample``, or ``unavailable``.
        dying: True when the sample was slow or a read failed.
        passed: True only for ``ok``.
        slow: True when the speed bar was missed.
        read_errors: Sample rows that failed read-back.
        warning: Dying-stick sentence, or empty.
        partition_map: ``mbr``, ``guid``, or ``unknown``.
        filesystem: Detected or supplied name, or None.
        free_bytes: Free space, or None when it could not be read.
        total_bytes: Capacity, or None.
        format_offered: Always false.
        format_blocked: ``time_machine``, ``serato``, or ``never``.
        time_machine: True when a Time Machine backup is on the drive.
        samples: Timed rows.
        coverage: export.pdb, OneLibrary, and ``_Serato_``.
        onelibrary_players: Players that need OneLibrary.
        temp_cleaned: True when every read-back temp file was removed.
        writes: Always false.
    """

    drive: str
    name: str
    missing_drive: bool
    status: str
    dying: bool
    passed: bool
    slow: bool
    read_errors: int
    warning: str
    partition_map: str
    filesystem: str | None
    free_bytes: int | None
    total_bytes: int | None
    format_offered: bool
    format_blocked: str
    time_machine: bool
    samples: tuple[SampleRow, ...]
    coverage: tuple[CoverageItem, ...]
    onelibrary_players: tuple[str, ...]
    temp_cleaned: bool
    writes: bool

    def to_dict(self) -> dict[str, object]:
        """Return the JSON object for this report.

        Returns:
            The fields the page and the command print.
        """
        seconds = sum(row.seconds for row in self.samples)
        read = sum(row.bytes_read for row in self.samples)
        return {
            "drive": self.drive,
            "name": self.name,
            "missing_drive": self.missing_drive,
            "status": self.status,
            "dying": self.dying,
            "passed": self.passed,
            "slow": self.slow,
            "read_errors": self.read_errors,
            "warning": self.warning,
            "partition_map": self.partition_map,
            "filesystem": self.filesystem,
            "free_bytes": self.free_bytes,
            "total_bytes": self.total_bytes,
            "format_offered": self.format_offered,
            "format_blocked": self.format_blocked,
            "time_machine": self.time_machine,
            "samples": [row.to_dict() for row in self.samples],
            "sample_count": len(self.samples),
            "bytes_read": read,
            "seconds": round(seconds, 3),
            "coverage": [item.to_dict() for item in self.coverage],
            "onelibrary_players": list(self.onelibrary_players),
            "temp_cleaned": self.temp_cleaned,
            "writes": self.writes,
        }


def classify_partition(blob: bytes) -> str:
    """Return ``mbr``, ``guid``, or ``unknown`` from the start of a disk.

    Args:
        blob: The first 512 or 1024 bytes. Shorter input is unknown.

    Returns:
        ``guid`` when a protective type ``0xEE`` or an ``EFI PART`` header
        is present. ``mbr`` when the boot signature is present without that.
        ``unknown`` otherwise.
    """
    if len(blob) < 512 or blob[510:512] != b"\x55\xaa":
        if len(blob) >= 520 and blob[512:520] == b"EFI PART":
            return "guid"
        return "unknown"
    if len(blob) >= 520 and blob[512:520] == b"EFI PART":
        return "guid"
    for index in range(4):
        kind = blob[450 + (index * 16)]
        if kind == 0xEE:
            return "guid"
    return "mbr"


def _unescape_mount(value: str) -> str:
    """Decode octal escapes in a ``/proc/mounts`` path.

    Args:
        value: Mount point field.

    Returns:
        The path with escapes replaced.
    """
    return _MOUNT_ESCAPE.sub(lambda match: chr(int(match.group(1), 8)), value)


def drives_from_mounts(mounts: str) -> list[dict[str, object]]:
    """List stick-like mounts from ``/proc/mounts`` text.

    Args:
        mounts: Mount table text. A blank string lists nothing.

    Returns:
        ``path``, ``label``, and ``filesystem`` for each candidate.
        The system root is left out.
    """
    found: list[dict[str, object]] = []
    seen: set[str] = set()
    for line in mounts.splitlines():
        fields = line.split()
        if len(fields) < 3:
            continue
        mount = PurePosixPath(_unescape_mount(fields[1]))
        text = str(mount)
        if text in SKIP_MOUNTS or text in seen:
            continue
        fstype = fields[2]
        under_volume = any(mount == root or root in mount.parents for root in VOLUME_ROOTS)
        if not under_volume and fstype.casefold() not in REMOVABLE_FS:
            continue
        seen.add(text)
        found.append({
            "path": text,
            "label": mount.name or text,
            "filesystem": fstype,
        })
    return found


def list_drives(
    *,
    mounts: str | None = None,
    volumes: Sequence[str] | None = None,
) -> list[dict[str, object]]:
    """List drives a Stick check can time.

    Args:
        mounts: ``/proc/mounts`` text. None reads the live table on Linux.
        volumes: Explicit paths. When set, mounts are not read.

    Returns:
        Drive rows. This does not open a Serato library and does not write.
    """
    if volumes is not None:
        rows: list[dict[str, object]] = []
        for raw in volumes:
            path = Path(raw)
            rows.append({
                "path": str(path),
                "label": path.name or str(path),
                "filesystem": None,
            })
        return rows
    if mounts is not None:
        return drives_from_mounts(mounts)
    if sys.platform == "darwin":
        return _scan_volume_dir(Path("/Volumes"))
    if os.name == "nt":
        return _windows_drives()
    try:
        text = Path("/proc/mounts").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    return drives_from_mounts(text)


def _scan_volume_dir(root: Path) -> list[dict[str, object]]:
    """List real directories under a volume root.

    Args:
        root: ``/Volumes`` on macOS.

    Returns:
        One row per directory. Hidden names and shortcuts are skipped.
    """
    if root.is_symlink() or not root.is_dir():
        return []
    rows: list[dict[str, object]] = []
    try:
        children = sorted(root.iterdir(), key=lambda item: item.name.casefold())
    except OSError:
        return []
    for child in children:
        if child.name.startswith(".") or child.is_symlink() or not child.is_dir():
            continue
        rows.append({"path": str(child), "label": child.name, "filesystem": None})
    return rows


def _windows_drives() -> list[dict[str, object]]:
    """List Windows drive letters other than the home drive.

    Returns:
        Existing drive roots. A failure to ask Windows returns an empty list.
    """
    try:
        import ctypes

        mask = int(ctypes.windll.kernel32.GetLogicalDrives())
    except (AttributeError, OSError):
        return []
    home = Path.home().drive
    rows: list[dict[str, object]] = []
    for index in range(26):
        if mask & (1 << index) == 0:
            continue
        letter = chr(ord("A") + index)
        root = Path(f"{letter}:\\")
        if home and os.path.normcase(f"{letter}:") == os.path.normcase(home):
            continue
        if not root.is_dir():
            continue
        rows.append({"path": str(root), "label": f"{letter}:", "filesystem": None})
    return rows


def normalized_drive(drive: Path | str) -> str | None:
    """Resolve a drive path and keep it only when it stays under a filesystem root.

    ``os.path.realpath`` and ``os.path.normpath`` collapse ``..`` and
    shortcuts. The result is used only when it starts with that filesystem
    root (``/`` on Unix, the drive prefix on Windows). A null byte is refused.

    Args:
        drive: A path from the command line or from ``drive=``.

    Returns:
        The normalized path, or None when it cannot be used.
    """
    text = os.fspath(drive)
    if "\x00" in text or not text.strip():
        return None
    try:
        path = os.path.normpath(os.path.realpath(text))
    except (OSError, ValueError):
        return None
    if os.name == "nt":
        base = os.path.splitdrive(path)[0] + "\\"
    else:
        base = os.path.abspath(os.sep)
    if not base or not path.startswith(base):
        return None
    return path


def accepted_drive(drive: Path | str) -> Path | None:
    """Return the real directory a stick check may read.

    A path whose last part is ``_Serato_`` uses the folder above it.
    The result is a directory. A file and a missing path return None.

    Args:
        drive: A path from the command line or from ``drive=``.

    Returns:
        The directory to read, or None.
    """
    path = normalized_drive(drive)
    if path is None:
        return None
    root = Path(path)
    if root.name.casefold() == "_serato_" and root.parent != root:
        parent = normalized_drive(root.parent)
        if parent is None:
            return None
        root = Path(parent)
    if not root.is_dir():
        return None
    return root


def drive_kind(drive: Path | str) -> str:
    """Classify a requested drive path without trusting it as a file name.

    Args:
        drive: A path from the command line or from ``drive=``.

    Returns:
        ``ok`` for a directory, ``file`` when the path is a file, and
        ``missing`` otherwise.
    """
    path = normalized_drive(drive)
    if path is None:
        return "missing"
    if os.path.isfile(path):
        return "file"
    if accepted_drive(drive) is None:
        return "missing"
    return "ok"


def _default_read(path: Path, _attempt: int, size: int) -> bytes:
    """Read up to ``size`` bytes from the start of a file.

    Args:
        path: File to read. Opened read-only.
        _attempt: Ignored. The first and second reads use the same call.
        size: Maximum bytes.

    Returns:
        The bytes read. A short file returns what it holds.

    Raises:
        OSError: The file could not be read.
    """
    fd = os.open(path, os.O_RDONLY)
    try:
        return os.read(fd, size)
    finally:
        os.close(fd)


def _temp_readback(data: bytes) -> bool:
    """Write ``data`` under the temp directory, read it back, and delete it.

    Args:
        data: Bytes captured from the stick. They are not written on the stick.

    Returns:
        True when the temp file was removed. False when it could not be.

    Raises:
        OSError: The temp read did not match. The file is still removed.
    """
    fd, name = tempfile.mkstemp(prefix=TEMP_PREFIX)
    cleaned = False
    try:
        os.write(fd, data)
        os.lseek(fd, 0, os.SEEK_SET)
        back = os.read(fd, len(data) + 1)
        if back != data:
            raise OSError("temp read-back mismatch")
    finally:
        os.close(fd)
        try:
            os.unlink(name)
            cleaned = not os.path.exists(name)
        except OSError:
            cleaned = False
    return cleaned


def _is_slow(nbytes: int, seconds: float, *, slow_bps: float, slow_seconds: float) -> bool:
    """Return whether one read missed the speed bar.

    Args:
        nbytes: Bytes in the timed read.
        seconds: Elapsed time.
        slow_bps: Bytes per second below which a large read is slow.
        slow_seconds: A read at least this long is slow when it returned bytes.

    Returns:
        True for a slow read. An empty read is not slow.
    """
    if nbytes <= 0:
        return False
    if seconds >= slow_seconds:
        return True
    if nbytes >= MIN_SLOW_BYTES and seconds > 0 and (nbytes / seconds) < slow_bps:
        return True
    return False


def _child_named(root: Path, parts: Sequence[str]) -> Path | None:
    """Find a nested child by case-insensitive name.

    Args:
        root: Directory to start from.
        parts: Path components, in order.

    Returns:
        The matching path, or None when a component is missing or unreadable.
    """
    current = root
    for part in parts:
        if not current.is_dir():
            return None
        match: Path | None = None
        try:
            for child in current.iterdir():
                if child.name.casefold() == part.casefold():
                    match = child
                    break
        except OSError:
            return None
        if match is None:
            return None
        current = match
    return current


def _time_machine(root: Path) -> bool:
    """Return whether the drive root holds a Time Machine backup.

    Args:
        root: Drive directory.

    Returns:
        True for ``Backups.backupdb`` or a ``.backupbundle`` at the root.
    """
    try:
        children = list(root.iterdir())
    except OSError:
        return False
    for child in children:
        folded = child.name.casefold()
        if folded == "backups.backupdb" and child.is_dir():
            return True
        if folded.endswith(".backupbundle"):
            return True
    return False


def _collect_audio(root: Path) -> list[Path]:
    """Collect a bounded set of audio files under ``root``.

    Args:
        root: Drive directory. Shortcuts are not followed.

    Returns:
        File paths, at most ``CANDIDATE_LIMIT``. Files outside ``root``
        after resolution are skipped.
    """
    try:
        base = root.resolve()
    except OSError:
        return []
    found: list[Path] = []
    seen_dirs = 0
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        seen_dirs += 1
        if seen_dirs > MAX_DIRS:
            break
        dirnames[:] = [
            name
            for name in dirnames
            if name.casefold() not in SKIP_DIRS and not name.startswith(".")
        ]
        for name in filenames:
            if name.startswith("."):
                continue
            if Path(name).suffix.casefold() not in AUDIO_SUFFIXES:
                continue
            path = Path(dirpath) / name
            if path.is_symlink():
                continue
            try:
                path.resolve().relative_to(base)
            except (OSError, ValueError):
                continue
            found.append(path)
            if len(found) >= CANDIDATE_LIMIT:
                return found
    return found


def _pick_sample(candidates: Sequence[Path], limit: int) -> list[Path]:
    """Spread ``limit`` paths across the candidate list.

    Args:
        candidates: Audio files in walk order.
        limit: Maximum sample size.

    Returns:
        Every candidate when there are few. Otherwise evenly spaced paths.
    """
    if limit <= 0 or not candidates:
        return []
    if len(candidates) <= limit:
        return list(candidates)
    chosen: list[Path] = []
    for index in range(limit):
        at = round(index * (len(candidates) - 1) / (limit - 1))
        path = candidates[at]
        if path not in chosen:
            chosen.append(path)
    return chosen


def _sample_file(
    path: Path,
    reader: ReadFn,
    clock: Clock,
    *,
    slow_bps: float,
    slow_seconds: float,
) -> tuple[SampleRow, bool]:
    """Time one file, read it back, and round-trip a temp copy.

    Args:
        path: Audio file on the stick.
        reader: Read-only reader. Attempt 1 is timed. Attempt 2 is the
            stick read-back.
        clock: Monotonic clock.
        slow_bps: Speed bar.
        slow_seconds: Time bar.

    Returns:
        The sample row, and whether the temp file was removed. A read
        that fails before any bytes are captured does not create a temp file.
    """
    start = clock()
    try:
        first = reader(path, 1, SAMPLE_BYTES)
    except OSError:
        elapsed = max(0.0, clock() - start)
        return SampleRow(path.name, 0, elapsed, False, "read", False), True
    elapsed = max(0.0, clock() - start)
    error = ""
    matched = False
    try:
        second = reader(path, 2, SAMPLE_BYTES)
        matched = second == first
        if not matched:
            error = "mismatch"
    except OSError:
        error = "read"
    cleaned = True
    if first:
        try:
            cleaned = _temp_readback(first)
        except OSError:
            cleaned = not _temp_left()
    slow = _is_slow(len(first), elapsed, slow_bps=slow_bps, slow_seconds=slow_seconds)
    return (
        SampleRow(path.name, len(first), elapsed, matched, error, slow),
        cleaned,
    )


def _temp_left() -> bool:
    """Return whether a read-back temp file is still in the temp directory.

    Returns:
        True when a ``cratecraft-stick-readback-`` file remains.
    """
    root = Path(tempfile.gettempdir())
    try:
        for child in root.iterdir():
            if child.name.startswith(TEMP_PREFIX):
                return True
    except OSError:
        return True
    return False


def _unchecked(item_id: str) -> CoverageItem:
    """Return a coverage item that was not looked at.

    Args:
        item_id: Coverage id.

    Returns:
        An unchecked item that is not passed.
    """
    return CoverageItem(item_id, "unchecked", None, False, "unchecked")


def _coverage_file(root: Path, item_id: str, parts: Sequence[str], reader: ReadFn) -> CoverageItem:
    """Look for one file and try to read it.

    Args:
        root: Drive directory.
        item_id: Coverage id.
        parts: Case-insensitive path under the drive.
        reader: Read-only reader.

    Returns:
        Checked, and passed only when a read and its read-back match.
        Missing is checked and not passed.
    """
    found = _child_named(root, parts)
    if found is None or not found.is_file() or found.is_symlink():
        return CoverageItem(item_id, "checked", False, False, "absent")
    try:
        first = reader(found, 1, SAMPLE_BYTES)
        second = reader(found, 2, SAMPLE_BYTES)
    except OSError:
        return CoverageItem(item_id, "checked", True, False, "unreadable")
    if first != second:
        return CoverageItem(item_id, "checked", True, False, "unreadable")
    try:
        if first:
            _temp_readback(first)
    except OSError:
        pass
    return CoverageItem(item_id, "checked", True, True, "present")


def _coverage_serato(root: Path) -> CoverageItem:
    """Look for ``_Serato_`` and try to list it.

    Args:
        root: Drive directory.

    Returns:
        Passed only when the directory can be listed. A missing folder is
        checked and not passed.
    """
    found = _child_named(root, ("_Serato_",))
    if found is None or not found.is_dir():
        return CoverageItem("serato", "checked", False, False, "absent")
    try:
        next(found.iterdir(), None)
    except OSError:
        return CoverageItem("serato", "checked", True, False, "unreadable")
    return CoverageItem("serato", "checked", True, True, "present")


def _coverage(root: Path, reader: ReadFn) -> tuple[CoverageItem, ...]:
    """Build the three coverage lines for a drive that exists.

    Args:
        root: Drive directory.
        reader: Read-only reader used for export.pdb and OneLibrary.

    Returns:
        export.pdb, OneLibrary, then ``_Serato_``.
    """
    export = _coverage_file(root, "export_pdb", ("PIONEER", "rekordbox", "export.pdb"), reader)
    library = _coverage_file(
        root,
        "onelibrary",
        ("PIONEER", "rekordbox", "exportLibrary.db"),
        reader,
    )
    if not library.present:
        folder = _child_named(root, ("OneLibrary",))
        if folder is not None and folder.is_dir():
            try:
                next(folder.iterdir(), None)
            except OSError:
                library = CoverageItem("onelibrary", "checked", True, False, "unreadable")
            else:
                library = CoverageItem("onelibrary", "checked", True, False, "present")
    return (export, library, _coverage_serato(root))


def _partition_map(
    root: Path,
    *,
    partition_map: str | None,
    partition_blob: bytes | None,
    probe: bool,
    mounts: str | None,
) -> str:
    """Resolve the partition map without writing.

    Args:
        root: Drive directory.
        partition_map: Caller override. ``mbr``, ``guid``, or ``unknown``.
        partition_blob: Raw boot bytes. Used when ``partition_map`` is None.
        probe: When true and no blob was given, try the block device.
        mounts: Mount table for the probe. None reads ``/proc/mounts``.

    Returns:
        ``mbr``, ``guid``, or ``unknown``.
    """
    if partition_map in {"mbr", "guid", "unknown"}:
        return partition_map
    blob = partition_blob
    host = _host_os()
    if blob is None and probe and host == "linux":
        blob = _probe_partition(root, mounts)
    if blob:
        return classify_partition(blob)
    if probe and partition_blob is None and mounts is None:
        if host == "darwin":
            return _darwin_partition_map(root)
        if host == "windows":
            return _windows_partition_map(root)
    return "unknown"


def _host_os() -> str:
    """Return ``windows``, ``darwin``, or ``linux`` for a volume probe.

    Tests patch this function so a Darwin or Windows case does not follow
    the runner's own ``os.name`` or ``sys.platform``.

    Returns:
        The host kind used to choose the probe.
    """
    if sys.platform == "darwin":
        return "darwin"
    if os.name == "nt":
        return "windows"
    return "linux"


def partition_map_of(root: Path) -> str:
    """Return ``mbr``, ``guid``, or ``unknown`` for the disk that holds ``root``.

    Linux classifies the boot sector. macOS asks ``diskutil``. Windows asks
    the volume for its partition style. Nothing is written.

    Args:
        root: Directory on the volume.

    Returns:
        The partition map name. A probe that cannot run is ``unknown``.
    """
    return _partition_map(
        root,
        partition_map=None,
        partition_blob=None,
        probe=True,
        mounts=None,
    )


def volume_readonly(root: Path) -> bool:
    """Return whether the volume that holds ``root`` is mounted read-only.

    Linux reads ``/proc/mounts``. macOS asks ``diskutil``. Windows reads the
    volume flags. A probe that cannot run is not treated as read-only.

    Args:
        root: Directory on the volume.

    Returns:
        True only when the operating system reports a read-only mount.
    """
    try:
        host = _host_os()
        if host == "windows":
            return _windows_readonly(root)
        if host == "darwin":
            return _darwin_readonly(root)
        text = Path("/proc/mounts").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return _linux_readonly(root, text)


def _linux_readonly(root: Path, mounts: str) -> bool:
    """Return whether the longest matching mount is read-only."""
    try:
        target = PurePosixPath(root.resolve())
    except OSError:
        return False
    best = -1
    readonly = False
    for line in mounts.splitlines():
        fields = line.split()
        if len(fields) < 4:
            continue
        mount = PurePosixPath(_unescape_mount(fields[1]))
        if target != mount and mount not in target.parents:
            continue
        depth = len(mount.parts)
        if depth > best:
            best = depth
            options = {part.strip() for part in fields[3].split(",")}
            readonly = "ro" in options
    return readonly


def _darwin_diskutil(path: Path) -> str:
    """Return ``diskutil info`` text, or blank when the ask fails."""
    try:
        completed = subprocess.run(
            ["diskutil", "info", os.fspath(path)],
            check=False,
            capture_output=True,
            text=True,
            timeout=4,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    if completed.returncode != 0:
        return ""
    return completed.stdout


def _darwin_field(text: str, label: str) -> str:
    """Return one ``diskutil info`` field, or blank."""
    prefix = label.casefold()
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.casefold().startswith(prefix):
            return stripped.split(":", 1)[-1].strip()
    return ""


def _darwin_readonly(root: Path) -> bool:
    """Return whether macOS reports the volume as read-only."""
    text = _darwin_diskutil(root)
    saw_no = False
    for label in ("Read-Only Volume", "Volume Read-Only", "Read-Only Media", "Media Read-Only"):
        value = _darwin_field(text, label).casefold()
        if value in {"yes", "true"}:
            return True
        if value in {"no", "false"}:
            saw_no = True
    return False if saw_no else False


def _darwin_partition_map(root: Path) -> str:
    """Return the macOS partition map from ``diskutil info``."""
    text = _darwin_diskutil(root)
    whole = _darwin_field(text, "Part of Whole")
    if whole:
        text = _darwin_diskutil(Path("/dev") / whole) or text
    blob = text.casefold()
    if "guid_partition_scheme" in blob or "gpt" in blob:
        return "guid"
    if "fdisk_partition_scheme" in blob or "mbr" in blob:
        return "mbr"
    return "unknown"


def _windows_root(path: Path) -> str:
    """Return a Windows volume root such as ``E:\\``."""
    text = os.fspath(path)
    if len(text) >= 2 and text[1] == ":":
        return text[0] + ":\\"
    anchor = path.anchor
    return anchor if anchor else text


def _windows_readonly(root: Path) -> bool:
    """Return whether Windows reports the volume as read-only."""
    flags = ctypes.c_uint32(0)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetVolumeInformationW.argtypes = [
        ctypes.c_wchar_p,
        ctypes.c_wchar_p,
        ctypes.c_uint32,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_uint32),
        ctypes.c_wchar_p,
        ctypes.c_uint32,
    ]
    kernel32.GetVolumeInformationW.restype = ctypes.c_int
    ok = kernel32.GetVolumeInformationW(
        _windows_root(root), None, 0, None, None, ctypes.byref(flags), None, 0
    )
    if not ok:
        return False
    return bool(flags.value & 0x00080000)


def _windows_partition_map(root: Path) -> str:
    """Return ``mbr`` or ``guid`` from the Windows partition style."""
    drive = _windows_root(root).rstrip("\\")
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateFileW.argtypes = [
            ctypes.c_wchar_p,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.c_void_p,
        ]
        kernel32.CreateFileW.restype = ctypes.c_void_p
        kernel32.DeviceIoControl.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_uint32),
            ctypes.c_void_p,
        ]
        kernel32.DeviceIoControl.restype = ctypes.c_int
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = ctypes.c_int
        # Access 0 is enough for IOCTL_DISK_GET_PARTITION_INFO_EX and does
        # not require Administrator. GENERIC_READ on \\.\X: does.
        handle = kernel32.CreateFileW(
            "\\\\.\\" + drive,
            0,
            0x00000001 | 0x00000002,
            None,
            3,
            0,
            None,
        )
        invalid = ctypes.c_void_p(-1).value
        if handle in (None, 0, invalid):
            return "unknown"
        try:
            # PARTITION_INFORMATION_EX is 144 bytes on 64-bit Windows.
            buf = ctypes.create_string_buffer(144)
            returned = ctypes.c_uint32(0)
            ok = kernel32.DeviceIoControl(
                handle,
                0x00070048,
                None,
                0,
                buf,
                144,
                ctypes.byref(returned),
                None,
            )
            if not ok:
                return "unknown"
            style = int.from_bytes(buf.raw[0:4], "little")
        finally:
            kernel32.CloseHandle(handle)
    except (OSError, AttributeError, ValueError, OverflowError):
        return "unknown"
    if style == 1:
        return "guid"
    if style == 0:
        return "mbr"
    return "unknown"


def _probe_partition(root: Path, mounts: str | None) -> bytes | None:
    """Read the first 1024 bytes of the disk that holds ``root``.

    Args:
        root: Directory on the disk.
        mounts: Mount table. None reads ``/proc/mounts`` on Linux.

    Returns:
        Boot bytes, or None when the disk cannot be read. Nothing is written.
        macOS and Windows do not return boot bytes; callers that need the
        map on those systems use :func:`partition_map_of`.
    """
    if mounts is None and sys.platform != "linux":
        return None
    if mounts is None:
        try:
            mounts = Path("/proc/mounts").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
    try:
        resolved = root.resolve()
    except OSError:
        return None
    device: str | None = None
    best = -1
    target = PurePosixPath(resolved)
    for line in mounts.splitlines():
        fields = line.split()
        if len(fields) < 2 or not fields[0].startswith("/dev/"):
            continue
        mount = PurePosixPath(_unescape_mount(fields[1]))
        if target != mount and mount not in target.parents:
            continue
        depth = len(mount.parts)
        if depth > best:
            best = depth
            device = fields[0]
    if device is None:
        return None
    disk = _whole_disk(device)
    try:
        fd = os.open(disk, os.O_RDONLY)
    except OSError:
        return None
    try:
        return os.read(fd, 1024)
    finally:
        os.close(fd)


def _whole_disk(device: str) -> str:
    """Return the whole-disk path for a partition device.

    Args:
        device: A ``/dev`` path such as ``/dev/sdb1`` or ``/dev/nvme0n1p1``.

    Returns:
        The disk path. A path that is already a whole disk is unchanged.
    """
    name = device.removeprefix("/dev/")
    if name.startswith(("nvme", "mmcblk")) and "p" in name:
        name = name.rsplit("p", 1)[0]
    else:
        name = name.rstrip("0123456789")
    return "/dev/" + name


def _usage(root: Path, usage: tuple[int, int] | None) -> tuple[int | None, int | None]:
    """Return free and total bytes.

    Args:
        root: Directory to measure when ``usage`` is None.
        usage: Injected ``(free, total)``. None asks the operating system.

    Returns:
        Free and total, or a pair of None when the ask fails.
    """
    if usage is not None:
        return usage
    try:
        measured = shutil.disk_usage(root)
    except OSError:
        return None, None
    return measured.free, measured.total


def check_stick(
    drive: Path | str,
    *,
    reader: ReadFn | None = None,
    clock: Clock | None = None,
    filesystem: str | None = None,
    usage: tuple[int, int] | None = None,
    partition_map: str | None = None,
    partition_blob: bytes | None = None,
    probe_partition: bool = True,
    mounts: str | None = None,
    sample_limit: int = SAMPLE_LIMIT,
    slow_bytes_per_second: float = SLOW_BYTES_PER_SECOND,
    slow_seconds: float = SLOW_SECONDS,
) -> StickReport:
    """Time a sample on one drive and read those bytes back.

    Args:
        drive: Drive root, or a ``_Serato_`` directory on that drive.
        reader: Stand-in for the read-only file read. None uses ``os.open``
            with ``O_RDONLY``. Attempt 1 is timed. Attempt 2 is the read-back.
        clock: Monotonic clock. None uses ``time.monotonic``.
        filesystem: Name to report instead of detection. None detects.
            ``""`` means unknown and does not detect.
        usage: Injected free and total bytes.
        partition_map: ``mbr``, ``guid``, or ``unknown``. None classifies
            ``partition_blob`` or probes the disk.
        partition_blob: Boot sector bytes for the classifier.
        probe_partition: When false, skip the block-device read.
        mounts: Mount table for that probe.
        sample_limit: How many audio files to time. The whole tree is not read.
        slow_bytes_per_second: Throughput below this is slow for a large read.
        slow_seconds: A read at least this long is slow.

    Returns:
        The report. The stick and the Serato library are not written.
        Read-back copies live in the temp directory and are deleted.
    """
    shown = normalized_drive(drive) or os.fspath(drive)
    root = accepted_drive(drive)
    players = ONELIBRARY_PLAYERS
    if root is None:
        name = shown
        if "\x00" not in shown:
            name = Path(shown).name or shown
        report = StickReport(
            drive=shown,
            name=name,
            missing_drive=True,
            status="unavailable",
            dying=False,
            passed=False,
            slow=False,
            read_errors=0,
            warning="",
            partition_map="unknown",
            filesystem=None,
            free_bytes=None,
            total_bytes=None,
            format_offered=False,
            format_blocked="never",
            time_machine=False,
            samples=(),
            coverage=tuple(_unchecked(item) for item in COVERAGE_IDS),
            onelibrary_players=players,
            temp_cleaned=True,
            writes=False,
        )
        _remember(report, os.fspath(drive))
        return report
    read = reader or _default_read
    now = clock or time.monotonic
    text = str(root)
    name = root.name or text
    if filesystem is None:
        filesystem = drive_check.detect_filesystem(root)
    elif filesystem == "":
        filesystem = None
    free, total = _usage(root, usage)
    part = _partition_map(
        root,
        partition_map=partition_map,
        partition_blob=partition_blob,
        probe=probe_partition,
        mounts=mounts,
    )
    backup = _time_machine(root)
    has_serato = _child_named(root, ("_Serato_",)) is not None
    if backup:
        blocked = "time_machine"
    elif has_serato:
        blocked = "serato"
    else:
        blocked = "never"
    coverage = _coverage(root, read)
    chosen = _pick_sample(_collect_audio(root), sample_limit)
    rows: list[SampleRow] = []
    cleaned = True
    for path in chosen:
        row, ok = _sample_file(
            path,
            read,
            now,
            slow_bps=slow_bytes_per_second,
            slow_seconds=slow_seconds,
        )
        rows.append(row)
        cleaned = cleaned and ok
    if _temp_left():
        cleaned = False
    errors = sum(1 for row in rows if row.error)
    errors += sum(1 for item in coverage if item.detail == "unreadable")
    slow = any(row.slow for row in rows)
    if errors or slow:
        status = "dying"
        dying = True
        passed = False
        warning = DYING_WARNING
    elif not rows:
        status = "no_sample"
        dying = False
        passed = False
        warning = ""
    else:
        status = "ok"
        dying = False
        passed = True
        warning = ""
    report = StickReport(
        drive=text,
        name=name,
        missing_drive=False,
        status=status,
        dying=dying,
        passed=passed,
        slow=slow,
        read_errors=errors,
        warning=warning,
        partition_map=part,
        filesystem=filesystem,
        free_bytes=free,
        total_bytes=total,
        format_offered=False,
        format_blocked=blocked,
        time_machine=backup,
        samples=tuple(rows),
        coverage=coverage,
        onelibrary_players=players,
        temp_cleaned=cleaned,
        writes=False,
    )
    _remember(report, os.fspath(drive))
    return report


def _remember(report: StickReport, asked: str) -> None:
    """Save a short summary beside settings.

    Args:
        report: The check that just finished, including a missing drive.
        asked: The path the caller passed, before this module resolves it.
            The checklist matches that spelling without opening the path.

    The stick is not written. A failure to save the summary does not
    change the report the caller already has. ``read_back`` is true only
    when every sample matched. An empty sample is not a pass.
    """
    read_back = bool(report.samples) and all(row.read_back for row in report.samples)
    row = {
        "checked_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "drive": report.drive,
        "asked": asked,
        "status": report.status,
        "passed": report.passed is True,
        "read_errors": report.read_errors,
        "sample_count": len(report.samples),
        "read_back": read_back,
        "missing_drive": report.missing_drive,
    }
    try:
        directory = app_config.config_dir()
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / HEALTH_NAME
        reports = [row, *_load_health(path)][:HEALTH_CAP]
        payload = json.dumps({"reports": reports}, indent=2) + "\n"
        temporary = path.with_suffix(".json.tmp")
        temporary.write_text(payload, encoding="utf-8")
        os.replace(temporary, path)
    except OSError:
        return


def _load_health(path: Path) -> list[dict[str, object]]:
    """Read saved stick-health summaries.

    Args:
        path: ``stick-health.json``.

    Returns:
        Summary objects. Empty when the file is missing or not that shape.
    """
    if not path.is_file():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeError):
        return []
    if not isinstance(payload, dict):
        return []
    reports = payload.get("reports")
    if not isinstance(reports, list):
        return []
    return [item for item in reports if isinstance(item, dict)]


def main(argv: Sequence[str] | None = None) -> int:
    """Print one stick-health report as JSON.

    Args:
        argv: Drive path. None uses the process arguments.

    Returns:
        0 when the report was printed for a directory. 2 when the path
        is missing or not a directory. The drive is not written.
    """
    parser = argparse.ArgumentParser(description="Time a sample read on a gig drive.")
    parser.add_argument("drive", help="Drive folder to read")
    args = parser.parse_args(list(argv) if argv is not None else None)
    report = check_stick(args.drive)
    json.dump(report.to_dict(), sys.stdout, indent=2)
    sys.stdout.write("\n")
    if report.missing_drive:
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
