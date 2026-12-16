"""Find subcrate files whose parent crate file is missing.

Serato stores a subcrate as ``Parent%%Child.crate`` inside ``Subcrates``.
A missing parent file hides the child. This module only reads names. It
does not write, and it does not follow a shortcut. Whether ``master.sqlite``
hides the child the same way is unverified.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path, PurePosixPath

SQLITE_HIDING = "unverified"
PARENT_EXISTS = "That parent crate already exists, so it was not replaced."
READBACK = "A parent crate did not read back, so the change was undone."


def empty() -> dict[str, object]:
    """Return a scan that found nothing and wrote nothing.

    Returns:
        ``orphans`` and ``stubs`` empty, ``wrote`` false, and
        ``sqlite_hiding`` ``unverified``.
    """
    return {
        "orphans": [],
        "stubs": [],
        "wrote": False,
        "sqlite_hiding": SQLITE_HIDING,
    }


def ancestor_rels(rel: str) -> list[str]:
    """Return missing-parent candidates for one crate path.

    Args:
        rel: Path relative to a ``_Serato_`` folder, using ``/``.

    Returns:
        Parent crate paths, parent first. A file that is not a
        ``Subcrates`` ``.crate`` file returns an empty list. Empty pieces
        in ``%%`` are skipped, so ``A%%%%C`` only names ``A.crate``.
        ``.scrate`` files are not included.
    """
    text = rel.replace("\\", "/")
    path = PurePosixPath(text)
    if path.is_absolute() or ".." in path.parts or len(path.parts) != 2:
        return []
    if path.parts[0].casefold() != "subcrates":
        return []
    name = path.name
    folded = name.casefold()
    if not folded.endswith(".crate") or folded.endswith(".scrate"):
        return []
    pieces = [piece for piece in name[: -len(".crate")].split("%%") if piece]
    if len(pieces) < 2:
        return []
    folder = path.parts[0]
    return [f"{folder}/{'%%'.join(pieces[:index])}.crate" for index in range(1, len(pieces))]


def missing_stub_rels(existing_casefold: set[str], incoming: Iterable[str]) -> list[str]:
    """Return empty parent paths that are not already present.

    Args:
        existing_casefold: Crate paths already on disk, compared without case.
        incoming: Crate paths that will exist after the write, plus any
            paths already on disk. Ancestors are taken from this list.

    Returns:
        Relative parent paths, parent first, with duplicates removed. A
        path in ``existing_casefold`` or in ``incoming`` is not returned.
    """
    accounted = {item.casefold() for item in incoming}
    accounted.update(existing_casefold)
    chosen: dict[str, str] = {}
    for rel in incoming:
        for ancestor in ancestor_rels(rel):
            folded = ancestor.casefold()
            if folded in accounted or folded in chosen:
                continue
            chosen[folded] = ancestor
    return sorted(chosen.values(), key=lambda item: (item.count("%%"), item.casefold()))


def scan(serato: Path) -> dict[str, object]:
    """List subcrates whose parent crate file is missing.

    Args:
        serato: A ``_Serato_`` folder. Only the top of ``Subcrates`` is read.

    Returns:
        ``orphans``, ``stubs``, ``wrote`` false, and ``sqlite_hiding``
        ``unverified``. A shortcut file is not a parent and is not a child.
        ``Export Backups`` and ``Lexicon`` are not entered, because the
        scan does not walk past ``Subcrates``.
    """
    folder = serato / "Subcrates"
    try:
        if folder.is_symlink() or not folder.is_dir():
            return empty()
        entries = list(folder.iterdir())
    except OSError:
        return empty()
    present: list[str] = []
    for entry in entries:
        name = entry.name
        folded = name.casefold()
        if not folded.endswith(".crate") or folded.endswith(".scrate"):
            continue
        try:
            if entry.is_symlink() or not entry.is_file():
                continue
        except OSError:
            continue
        present.append(f"Subcrates/{name}")
    folded_present = {rel.casefold() for rel in present}
    stubs = missing_stub_rels(folded_present, present)
    orphans: list[dict[str, object]] = []
    for rel in present:
        missing = [item for item in ancestor_rels(rel) if item.casefold() not in folded_present]
        if not missing:
            continue
        orphans.append({
            "path": rel,
            "name": Path(rel).name[: -len(".crate")].split("%%")[-1],
            "missing": missing,
        })
    return {
        "orphans": orphans,
        "stubs": stubs,
        "wrote": False,
        "sqlite_hiding": SQLITE_HIDING,
    }
