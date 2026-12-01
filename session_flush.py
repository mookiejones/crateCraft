"""Notice when a backup, export, or readiness read runs while Serato is open.

Serato writes new crates and deletions into ``_Serato_`` when it quits.
A backup, an M3U or Rekordbox export, or a gig check taken while Serato
is still open can therefore miss today's crates and still list crates
deleted in that session.

:func:`read_now` lists the crate files on disk at the moment of the call.
It does not invent a crate that exists only in Serato's memory, and it
does not write the library or ``_Serato_``. The notice is advisory: the
read still runs. Writes stay on the existing safe-write path.
"""

from __future__ import annotations

import sys
from collections.abc import Sequence
from pathlib import Path
from typing import TextIO

import legacy_library
import snapshots

QUIT_FIRST = "Quit Serato first so today's crates are included."
MAY_MISS = "This result may be missing today's crates."
CODE = "quit_serato_crates"
PENDING_HEADER = "X-CrateCraft-Crates-Pending"


def notice(*, running: bool | None = None) -> dict[str, object]:
    """Describe whether today's crates may still be unflushed.

    Args:
        running: When set, use this instead of the process check. None
            asks :func:`snapshots.serato_dj_running`.

    Returns:
        ``serato_open`` and ``crates_pending_flush``. Both are false when
        Serato DJ is not running. When it is running, ``message`` is
        :data:`QUIT_FIRST` and ``may_miss`` is :data:`MAY_MISS`.
    """
    open_now = snapshots.serato_dj_running() if running is None else running
    if not open_now:
        return {"serato_open": False, "crates_pending_flush": False}
    return {
        "serato_open": True,
        "crates_pending_flush": True,
        "code": CODE,
        "message": QUIT_FIRST,
        "may_miss": MAY_MISS,
    }


def crate_label(file_name: str) -> str:
    """Turn a crate file name into the name a DJ sees.

    Args:
        file_name: A ``.crate`` or ``.scrate`` file name, such as
            ``House%%Café.crate``. Not a directory path.

    Returns:
        The leaf name, with parents joined by `` / ``. ``House%%Café.crate``
        is ``House / Café``.
    """
    name = file_name
    if name.casefold().endswith(".scrate"):
        name = name[: -len(".scrate")] + ".crate"
    leaf, parents = legacy_library.crate_name(name)
    if parents:
        return " / ".join([*parents, leaf])
    return leaf


def crate_names(root: Path) -> list[str]:
    """List crate names under one ``_Serato_`` folder, read now.

    Args:
        root: A ``_Serato_`` directory. A missing folder, a shortcut, or a
            folder with no crate files returns an empty list.

    Returns:
        Display names, sorted without regard to case. ``Export Backups``
        and ``Lexicon`` are not entered. Nothing is cached or written.
    """
    labels = [crate_label(path.name) for path in snapshots.iter_crate_files(root)]
    labels.sort(key=str.casefold)
    return labels


def serato_roots() -> list[Path]:
    """Return the live ``_Serato_`` folders a backup would read.

    Returns:
        Present roots from :func:`snapshots.discover_drives`. A relocated
        library, which that function does not scan, returns an empty list.
    """
    roots: list[Path] = []
    for spec in snapshots.discover_drives():
        if spec.present and spec.serato_root is not None:
            roots.append(spec.serato_root)
    return roots


def read_now(
    roots: Sequence[Path] | None = None,
    *,
    running: bool | None = None,
) -> dict[str, object]:
    """Re-read ``_Serato_`` crate names and the quit-first notice.

    Args:
        roots: Folders to read. None uses :func:`serato_roots`.
        running: Passed to :func:`notice`.

    Returns:
        The notice plus ``crates``, the names on disk now. A name that is
        not a crate file is not included. The same name on two drives is
        listed once. Nothing is written.
    """
    chosen = list(serato_roots() if roots is None else roots)
    names: list[str] = []
    seen: set[str] = set()
    for root in chosen:
        for name in crate_names(root):
            key = name.casefold()
            if key in seen:
                continue
            seen.add(key)
            names.append(name)
    body = notice(running=running)
    body["crates"] = names
    return body


def warn(stream: TextIO | None = None) -> dict[str, object]:
    """Re-read ``_Serato_`` and print the quit-first lines when Serato is open.

    Args:
        stream: Where the two sentences go. None uses stderr, so a report
            on stdout stays unchanged.

    Returns:
        The same dict as :func:`read_now`. Nothing is written to disk.
    """
    flush = read_now()
    if flush.get("crates_pending_flush"):
        out = sys.stderr if stream is None else stream
        print(flush["message"], file=out)
        print(flush["may_miss"], file=out)
    return flush
