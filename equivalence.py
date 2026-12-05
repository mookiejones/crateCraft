"""Serato-equivalence gate per write type (#525).

Each library write type that this gate covers has a fixture: the library
before, the edit, and what Serato shows after the same edit, field by field.
``tests/test_equivalence.py`` runs crateCraft's own writer on that fixture
and compares the result. :data:`MANIFEST` is the reviewed outcome of that
comparison. The suite fails when the manifest and the comparison disagree,
so turning a write type on is an explicit, reviewed change.

At run time :func:`require` reads only the manifest. A write type that
passed runs. A write type with no fixture, or one whose fields differ, is
refused in the app and the CLI, and the error names the reason.

This gate sits in front of ``safe_write``. It does not replace the
verify-and-rollback after a write (#89) or the pre-write snapshot (#35).

Fixture status: every fixture so far is ``spec-derived, unverified``. It is
written from the published Serato notes and the Serato 4 crate layout in
``tests/fixtures``, not captured from Serato DJ itself. A captured fixture
replaces it and keeps the same file name.
"""

from __future__ import annotations

import sqlite3
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

Status = Literal["pass", "mismatch", "no_fixture"]

WRITE_TYPES: dict[str, str] = {
    "crate_add": "Adding a track to a crate",
    "crate_rename": "Renaming a crate",
    "crate_reorder": "Reordering tracks in a crate",
    "crate_delete": "Deleting a crate",
}
"""Write type to the plain name the error uses."""

ACTION_TYPES: dict[str, str] = {
    "add": "crate_add",
    "rename": "crate_rename",
    "delete": "crate_delete",
}
"""``crate_action`` action to the write type it is gated as.

crateCraft has no reorder action yet; ``crate_reorder`` is listed so a
future writer starts blocked until it has a fixture.
"""


@dataclass(frozen=True, slots=True)
class Entry:
    """The reviewed result for one write type.

    Attributes:
        status: ``pass``, ``mismatch``, or ``no_fixture``.
        fixture: Fixture file under ``tests/equivalence_fixtures``, or "".
        source: ``spec-derived, unverified`` or ``serato-captured``.
        fields: For a mismatch, the fields that differ.
    """

    status: Status
    fixture: str = ""
    source: str = ""
    fields: tuple[str, ...] = ()


MANIFEST: dict[str, Entry] = {
    "crate_add": Entry("pass", "crate_add.json", "spec-derived, unverified"),
    "crate_rename": Entry("pass", "crate_rename.json", "spec-derived, unverified"),
    "crate_reorder": Entry("no_fixture"),
    "crate_delete": Entry("pass", "crate_delete.json", "spec-derived, unverified"),
}
"""Reviewed comparison results. ``tests/test_equivalence.py`` keeps it honest."""

NO_FIXTURE = "write_type_no_fixture"
MISMATCH = "write_type_mismatch"


def require(action: object) -> None:
    """Refuse a gated write type that has not passed its fixture.

    Args:
        action: The ``crate_action`` action. Actions this gate does not
            cover return without a check.

    Raises:
        library.LibraryError: 409 with code ``write_type_no_fixture`` or
            ``write_type_mismatch`` and the write type's name.
    """
    write_type = ACTION_TYPES.get(action) if isinstance(action, str) else None
    if write_type is None:
        return
    check(write_type)


def check(write_type: str) -> None:
    """Refuse one write type unless its manifest entry passed.

    Args:
        write_type: A key of :data:`WRITE_TYPES`.

    Raises:
        library.LibraryError: When the entry is missing, has no fixture, or
            did not match.
    """
    import error_codes
    import library

    entry = MANIFEST.get(write_type, Entry("no_fixture"))
    if entry.status == "pass":
        return
    name = WRITE_TYPES.get(write_type, write_type)
    if entry.status == "mismatch":
        params = {"action": name, "write_type": write_type, "fields": ", ".join(entry.fields) or "unknown"}
        raise library.LibraryError(error_codes.render(MISMATCH, params), 409, code=MISMATCH, params=params)
    params = {"action": name, "write_type": write_type}
    raise library.LibraryError(error_codes.render(NO_FIXTURE, params), 409, code=NO_FIXTURE, params=params)


def snapshot(conn: sqlite3.Connection, space: str) -> dict[str, object]:
    """Describe a space's crates the way a DJ sees them in Serato.

    Args:
        conn: Open library connection.
        space: Space name.

    Returns:
        ``{"crates": {path: {"type": n, "members": [file names]}}}``. A
        crate path joins names from the space root with ``/``. Members are
        file names in crate order.
    """
    rows = conn.execute(
        """
        SELECT c.id, c.parent_id, c.name, c.type FROM container c
        JOIN space s ON s.id = c.space_id
        WHERE s.name = ?
        """,
        (space,),
    ).fetchall()
    by_id = {int(row[0]): row for row in rows}
    paths: dict[int, str] = {}

    def path_of(crate_id: int) -> str:
        if crate_id in paths:
            return paths[crate_id]
        row = by_id[crate_id]
        if int(row[3]) == 0:
            paths[crate_id] = ""
            return ""
        parent = row[1]
        prefix = path_of(int(parent)) if parent is not None and int(parent) in by_id else ""
        name = str(row[2] or "")
        paths[crate_id] = f"{prefix}/{name}" if prefix else name
        return paths[crate_id]

    crates: dict[str, object] = {}
    for crate_id, row in by_id.items():
        if int(row[3]) == 0:
            continue
        members = [
            str(item[0] or "")
            for item in conn.execute(
                """
                SELECT a.file_name FROM container_asset ca
                JOIN location_container lc ON lc.id = ca.location_container_id
                JOIN asset a ON a.id = ca.asset_id
                WHERE lc.container_id = ?
                ORDER BY ca.list_order, ca.id
                """,
                (crate_id,),
            )
        ]
        crates[path_of(crate_id)] = {"type": int(row[3]), "members": members}
    return {"crates": crates}


def compare(expected: Mapping[str, object], actual: Mapping[str, object]) -> list[str]:
    """List the fields that differ between two snapshots.

    Args:
        expected: The fixture's ``after``.
        actual: :func:`snapshot` after crateCraft's write.

    Returns:
        Field names such as ``crates.House.members`` or ``crates.Deep``
        (present on one side only), sorted. Empty when they match.
    """
    want = expected.get("crates")
    have = actual.get("crates")
    want = want if isinstance(want, Mapping) else {}
    have = have if isinstance(have, Mapping) else {}
    fields: list[str] = []
    for path in sorted(set(want) | set(have)):
        if path not in want or path not in have:
            fields.append(f"crates.{path}")
            continue
        left = want[path]
        right = have[path]
        if not isinstance(left, Mapping) or not isinstance(right, Mapping):
            fields.append(f"crates.{path}")
            continue
        for name in sorted(set(left) | set(right)):
            if left.get(name) != right.get(name):
                fields.append(f"crates.{path}.{name}")
    return fields


def status_for(fields: Sequence[str]) -> Status:
    """Turn a comparison into a status.

    Args:
        fields: From :func:`compare`.

    Returns:
        ``pass`` when nothing differs, else ``mismatch``.
    """
    return "mismatch" if fields else "pass"


def main() -> int:
    """Print each write type and whether it is on.

    Returns:
        0.
    """
    for write_type, name in WRITE_TYPES.items():
        entry = MANIFEST.get(write_type, Entry("no_fixture"))
        state = "on" if entry.status == "pass" else "off"
        detail = entry.source or "no fixture"
        if entry.status == "mismatch":
            detail = f"differs: {', '.join(entry.fields)}"
        print(f"{name}: {state} ({detail})", file=sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
