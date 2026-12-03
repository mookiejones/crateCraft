"""Shared reasons a track did not land on a stick or in an export.

The rekordbox loss report and the stale-stick check use this set.
``export_codes`` only emits a code for a situation the loss report
already turns into a sentence. Stale-stick reasons that are not in
that report (``source_offline``, ``added_after_export``, ``not_on_stick``)
are constants here so both callers spell them the same way.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import drive_check


CODES = (
    "source_offline",
    "file_missing",
    "added_after_export",
    "format_unsupported",
    "not_on_stick",
)

SOURCE_OFFLINE = "source_offline"
FILE_MISSING = "file_missing"
ADDED_AFTER_EXPORT = "added_after_export"
FORMAT_UNSUPPORTED = "format_unsupported"
NOT_ON_STICK = "not_on_stick"

_ILLEGAL = '\\/:*?"<>|'
_LETTER = re.compile(r"^[A-Za-z]:$")


def export_codes(
    *,
    missing_file: int = 0,
    unicode_names: Sequence[str] = (),
    unreadable_names: Sequence[str] = (),
    invalid_names: Sequence[str] = (),
) -> list[str]:
    """Map loss-report situations onto the shared codes.

    Args:
        missing_file: Count of tracks the loss report calls "not on disk".
        unicode_names: Paths that could not be encoded.
        unreadable_names: Files that were on disk but could not be opened.
        invalid_names: Paths that contain a null character.

    Returns:
        Codes in ``CODES`` order. Empty when none of those situations happened.
        ``source_offline``, ``added_after_export``, and ``not_on_stick`` are
        not loss-report sentences, so this function never emits them.
    """
    found: list[str] = []
    if missing_file or unreadable_names:
        found.append(FILE_MISSING)
    if unicode_names or invalid_names:
        found.append(FORMAT_UNSUPPORTED)
    return found


def name_unsupported(stored: str) -> bool:
    """Return whether a stored path has a name a stick cannot hold.

    Args:
        stored: Crate path. Slashes may point either way.

    Returns:
        True when a component contains ``\\ / : * ? " < > |`` or ends
        with a space or a period. A drive letter and ``..`` are not names.
    """
    text = stored.replace("\\", "/")
    parts = [part for part in text.split("/") if part not in ("", ".")]
    if parts and _LETTER.fullmatch(parts[0]):
        parts = parts[1:]
    for part in parts:
        if part == "..":
            continue
        if any(char in part for char in _ILLEGAL):
            return True
        if part.endswith(" ") or part.endswith("."):
            return True
    return False


def size_unsupported(size: int | None, filesystem: str | None) -> bool:
    """Return whether this file is too large for the stick's filesystem.

    Args:
        size: File size in bytes, or None when the library has no size.
        filesystem: Detected or caller-supplied filesystem name.

    Returns:
        True only when the filesystem is FAT and the size is over
        ``drive_check.FAT32_MAX_BYTES``. exFAT and an unknown filesystem
        are false. None size is false.
    """
    if size is None:
        return False
    if not drive_check.is_fat_filesystem(filesystem):
        return False
    return size > drive_check.FAT32_MAX_BYTES
