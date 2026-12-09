"""Serato stems sidecars and the Stems crate follow a track (issue #528).

Serato keeps a track's separated stems beside the track as
``<track name>.<major>.<minor>.serato-stems``. A stems file holds no track
name or path, so Serato finds it by name only. A track renamed without its
stems is separated again, and the old stems file is an orphan.

Serato also lists separated tracks in a Stems crate. This module reads and
writes it at ``_Serato_/Subcrates/Serato Stems/Stems.crate`` in the
``_Serato_`` folder of the drive the track lives on: ``~/Music/_Serato_``
for the system drive, ``<drive>/_Serato_`` for an external one. Its
``ptrk`` paths are relative to that drive's root, as in any ``.crate``.
Serato adds back to the library any path that crate still holds, so a
renamed or removed track has to be updated there too.

That location and layout come from serato-tools (MIT, Copyright (c) 2025
bvandrc), which checked them against Serato DJ Pro with ``database V2``.
They have not been checked against a Serato 4 or 5 ``master.sqlite``
library. This module is a reimplementation; no code was copied.

Only names, the crate file's ``ptrk`` values, and whole ``otrk`` entries
change. A stems file's bytes are never written; it is only renamed, moved,
or moved to the Trash with the track. Every other byte of the crate file
is kept.
"""

from __future__ import annotations

import os
import re
import struct
import sys
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

import xattr_publish

STEMS_SUFFIX = ".serato-stems"
STEMS_CRATE_PARTS = ("Subcrates", "Serato Stems", "Stems.crate")
# Two numbers before the suffix, so ``A.1.mp3`` owns ``A.1.1.2.serato-stems``
# and ``A.mp3`` does not.
_OWNED = re.compile(r"(?P<track>.+)\.\d+\.\d+", re.DOTALL)
_AUDIO = frozenset(
    {".mp3", ".m4a", ".mp4", ".aac", ".alac", ".flac", ".wav", ".aif", ".aiff", ".ogg", ".opus", ".wma"}
)


@dataclass(frozen=True)
class CrateEdit:
    """New bytes for one Stems crate file.

    Attributes:
        path: The ``Stems.crate`` file.
        data: Full new contents.
        renamed: ``ptrk`` values that were pointed at a new path.
        removed: ``ptrk`` values whose entry was dropped.
    """

    path: Path
    data: bytes
    renamed: tuple[str, ...] = ()
    removed: tuple[str, ...] = ()


@dataclass(frozen=True)
class Orphan:
    """A stems file or Stems crate entry that no longer has its track.

    Attributes:
        kind: ``sidecar`` for a stems file with no track beside it, or
            ``crate`` for a Stems crate entry whose file is gone.
        path: The stems file, or the track path the crate entry names.
    """

    kind: str
    path: str


def _fold(text: str) -> str:
    """Fold case where the usual file systems ignore it.

    Args:
        text: A name or path.

    Returns:
        Case-folded on macOS and Windows, unchanged elsewhere.
    """
    return text.casefold() if sys.platform in ("darwin", "win32") else text


def _owner_stem(name: str) -> str | None:
    """Return the track name a stems file belongs to.

    Args:
        name: File name such as ``A.1.2.serato-stems``.

    Returns:
        ``A``, or None when the name is not a versioned stems file. The
        last two dot-numbers are the version, so ``A.1.1.2`` is ``A.1``'s.
    """
    if not name.casefold().endswith(STEMS_SUFFIX):
        return None
    match = _OWNED.fullmatch(name[: -len(STEMS_SUFFIX)])
    return None if match is None else match.group("track")


def sidecars(track: Path, listing: Iterable[str] | None = None) -> list[Path]:
    """Return the stems files Serato keeps beside ``track``.

    Args:
        track: Track file. It does not have to exist.
        listing: Names in the track's folder. None lists the folder.

    Returns:
        Sorted stems paths. An unreadable folder has none. A shortcut is
        not a stems file.
    """
    folder = track.parent
    if listing is None:
        try:
            listing = os.listdir(folder)
        except OSError:
            return []
    want = _fold(track.stem)
    found: list[Path] = []
    for name in listing:
        owner = _owner_stem(name)
        if owner is None or _fold(owner) != want:
            continue
        candidate = folder / name
        if candidate.is_symlink():
            continue
        found.append(candidate)
    return sorted(found)


def renamed(sidecar: Path, old_track: Path, new_track: Path) -> Path:
    """Return where a stems file goes when its track is renamed or moved.

    Args:
        sidecar: Stems file beside ``old_track``.
        old_track: Track before the change.
        new_track: Track after the change.

    Returns:
        The same version suffix after the new track name, in the new folder:
        ``A.1.2.serato-stems`` becomes ``B.1.2.serato-stems``.
    """
    suffix = sidecar.name[len(old_track.stem) :]
    return new_track.parent / (new_track.stem + suffix)


def _home_serato() -> Path:
    """Return the system drive's ``_Serato_`` folder.

    Returns:
        ``legacy_library.home_serato_folder()``, which honours
        ``CRATECRAFT_HOME_SERATO``.
    """
    import legacy_library

    return legacy_library.home_serato_folder()


def crate_location(track_path: str) -> tuple[Path, str] | None:
    """Return the Stems crate file and ``ptrk`` value for one track.

    Args:
        track_path: Absolute stored track path.

    Returns:
        ``(Stems.crate, ptrk)``. An external drive uses its own
        ``_Serato_``. The system drive uses ``~/Music/_Serato_`` and the
        path without its root. None for a relative or blank path.
    """
    import drive_crates
    import volumes

    if not track_path:
        return None
    volume = volumes.external_volume(track_path)
    if volume is not None:
        relative = drive_crates._relative(track_path, volume)
        if not relative:
            return None
        return Path(volume.root).joinpath("_Serato_", *STEMS_CRATE_PARTS), relative
    text = track_path.replace("\\", "/")
    if len(text) >= 2 and text[1] == ":":
        text = text[2:]
    if not text.startswith("/"):
        return None
    return _home_serato().joinpath(*STEMS_CRATE_PARTS), text.lstrip("/")


def _chunks(data: bytes, start: int = 0, end: int | None = None) -> list[tuple[bytes, int, int]]:
    """Split Serato records.

    Args:
        data: File or record bytes.
        start: First byte.
        end: One past the last byte. None is the end of ``data``.

    Returns:
        ``(tag, payload start, payload end)`` per record.

    Raises:
        ValueError: If a record runs past ``end``.
    """
    stop = len(data) if end is None else end
    found: list[tuple[bytes, int, int]] = []
    pos = start
    while pos < stop:
        if pos + 8 > stop:
            raise ValueError("truncated record header")
        tag = data[pos : pos + 4]
        length = struct.unpack(">I", data[pos + 4 : pos + 8])[0]
        body = pos + 8
        if body + length > stop:
            raise ValueError("truncated record")
        found.append((tag, body, body + length))
        pos = body + length
    return found


def crate_paths(data: bytes) -> list[str]:
    """Return every ``ptrk`` value in a crate file, in order.

    Args:
        data: ``.crate`` bytes.

    Returns:
        Track paths. A malformed file raises.

    Raises:
        ValueError: If the bytes are not Serato records.
    """
    paths: list[str] = []
    for tag, start, end in _chunks(data):
        if tag != b"otrk":
            continue
        for inner, body, stop in _chunks(data, start, end):
            if inner == b"ptrk":
                paths.append(data[body:stop].decode("utf-16-be"))
    return paths


def rewrite_crate(
    data: bytes,
    renames: Mapping[str, str],
    removals: Iterable[str],
) -> tuple[bytes, tuple[str, ...], tuple[str, ...]] | None:
    """Point or drop Stems crate entries, keeping every other byte.

    Args:
        data: ``Stems.crate`` bytes.
        renames: Old ``ptrk`` to new ``ptrk``. Case is folded on macOS and
            Windows.
        removals: ``ptrk`` values whose ``otrk`` entry is dropped.

    Returns:
        ``(new bytes, renamed, removed)``, or None when nothing matched.

    Raises:
        ValueError: If the file is not Serato records.
    """
    rename_map = {_fold(old): new for old, new in renames.items()}
    drop = {_fold(item) for item in removals}
    out = bytearray()
    done_rename: list[str] = []
    done_remove: list[str] = []
    pos = 0
    for tag, start, end in _chunks(data):
        header = start - 8
        if tag != b"otrk":
            out += data[header:end]
            pos = end
            continue
        inner = _chunks(data, start, end)
        ptrk = next(((body, stop) for name, body, stop in inner if name == b"ptrk"), None)
        value = data[ptrk[0] : ptrk[1]].decode("utf-16-be") if ptrk else None
        if value is not None and _fold(value) in drop:
            done_remove.append(value)
            pos = end
            continue
        if value is not None and ptrk is not None and _fold(value) in rename_map:
            new_value = rename_map[_fold(value)].encode("utf-16-be")
            body = (
                data[start : ptrk[0] - 8]
                + b"ptrk"
                + struct.pack(">I", len(new_value))
                + new_value
                + data[ptrk[1] : end]
            )
            out += b"otrk" + struct.pack(">I", len(body)) + body
            done_rename.append(value)
            pos = end
            continue
        out += data[header:end]
        pos = end
    del pos
    if not done_rename and not done_remove:
        return None
    return bytes(out), tuple(done_rename), tuple(done_remove)


def plan_crate_edits(
    renames: Iterable[tuple[str, str]],
    removals: Iterable[str],
) -> list[CrateEdit]:
    """Work out the Stems crate files a file change has to update.

    A rename across drives drops the entry from the old drive's crate; the
    new drive's crate is not given one, because Serato adds it when it
    separates the track there.

    Args:
        renames: ``(old track path, new track path)`` pairs.
        removals: Track paths taken out of the library.

    Returns:
        One edit per crate file that changes. A missing, shortcut, or
        unreadable crate file is skipped.
    """
    by_crate: dict[Path, tuple[dict[str, str], list[str]]] = {}
    for old, new in renames:
        before = crate_location(old)
        after = crate_location(new)
        if before is None:
            continue
        crate, old_rel = before
        slot = by_crate.setdefault(crate, ({}, []))
        if after is not None and after[0] == crate:
            slot[0][old_rel] = after[1]
        else:
            slot[1].append(old_rel)
    for path in removals:
        found = crate_location(path)
        if found is None:
            continue
        by_crate.setdefault(found[0], ({}, []))[1].append(found[1])
    edits: list[CrateEdit] = []
    for crate, (rename_map, drops) in by_crate.items():
        if crate.is_symlink() or not crate.is_file():
            continue
        try:
            result = rewrite_crate(crate.read_bytes(), rename_map, drops)
        except (OSError, ValueError, UnicodeDecodeError):
            continue
        if result is None:
            continue
        data, done_rename, done_remove = result
        edits.append(CrateEdit(crate, data, done_rename, done_remove))
    return edits


def write_crate(edit: CrateEdit) -> None:
    """Replace one Stems crate file without leaving a partial file.

    On macOS the destination's extended attributes are copied onto the
    temporary file before replace. A failed copy names each attribute and
    leaves the crate unchanged.

    Args:
        edit: Planned bytes.

    Raises:
        LibraryError: An extended attribute could not be copied.
        OSError: The file could not be replaced for another reason.
    """
    temporary = edit.path.with_name(edit.path.name + ".cratecraft-tmp")
    temporary.write_bytes(edit.data)
    try:
        xattr_publish.replace_keeping_xattrs(temporary, edit.path)
    except xattr_publish.XattrCopyError as exc:
        temporary.unlink(missing_ok=True)
        import library

        raise library.LibraryError(xattr_publish.failure_sentence(exc)) from exc
    except OSError:
        temporary.unlink(missing_ok=True)
        raise


def _track_present(folder: Path, owner: str, listing: Iterable[str]) -> bool:
    """Return whether a folder holds an audio file named ``owner``.

    Args:
        folder: Folder that holds the stems file.
        owner: Track name without its extension.
        listing: Names in that folder.

    Returns:
        True when an audio file with that stem is there.
    """
    want = _fold(owner)
    for name in listing:
        path = Path(name)
        if path.suffix.casefold() in _AUDIO and _fold(path.stem) == want:
            return True
    del folder
    return False


def orphans(track_paths: Iterable[str], *, limit: int = 200) -> list[Orphan]:
    """Find stems files and Stems crate entries that lost their track.

    Only the folders of ``track_paths`` and the Stems crates of their
    drives are read. A drive that is not connected is skipped, so an
    unplugged drive is not reported as orphans.

    Args:
        track_paths: Stored paths of the tracks being checked.
        limit: Most rows to return.

    Returns:
        Sidecar orphans first, then crate entries, each sorted.
    """
    import volumes

    folders: set[Path] = set()
    crates: dict[Path, Path] = {}
    for raw in track_paths:
        if not raw:
            continue
        path = Path(raw)
        volume = volumes.external_volume(raw)
        if volume is not None and not Path(volume.root).is_dir():
            continue
        folders.add(path.parent)
        found = crate_location(raw)
        if found is not None:
            # ``ptrk`` is relative to the drive root: the external drive,
            # or the system drive's root for ``~/Music/_Serato_``.
            crates[found[0]] = Path(volume.root) if volume is not None else Path(path.anchor or "/")
    side: list[Orphan] = []
    for folder in sorted(folders):
        try:
            listing = os.listdir(folder)
        except OSError:
            continue
        for name in listing:
            owner = _owner_stem(name)
            if owner is None or (folder / name).is_symlink():
                continue
            if not _track_present(folder, owner, listing):
                side.append(Orphan("sidecar", str(folder / name)))
    entries: list[Orphan] = []
    for crate in sorted(crates):
        if crate.is_symlink() or not crate.is_file():
            continue
        try:
            listed = crate_paths(crate.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError):
            continue
        root = crates[crate]
        for relative in listed:
            target = root / relative
            if not target.exists():
                entries.append(Orphan("crate", str(target)))
    found_all = sorted(side, key=lambda item: item.path) + sorted(entries, key=lambda item: item.path)
    return found_all[:limit]


def has_stems(track: Path, cache: dict[Path, list[str]] | None = None) -> bool:
    """Return whether a track has a stems file beside it.

    Args:
        track: Track file.
        cache: Folder listings, filled as folders are read.

    Returns:
        True when at least one stems file matches the track.
    """
    folder = track.parent
    if cache is not None and folder in cache:
        listing = cache[folder]
    else:
        try:
            listing = os.listdir(folder)
        except OSError:
            listing = []
        if cache is not None:
            cache[folder] = listing
    return bool(sidecars(track, listing))
