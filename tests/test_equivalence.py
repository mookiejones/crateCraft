"""Serato-equivalence gate (#525).

Each fixture under ``tests/equivalence_fixtures`` is run through
crateCraft's own crate writer in a temporary library and compared field by
field with what Serato shows. ``equivalence.MANIFEST`` must agree with that
comparison, so turning a write type on is a reviewed change. The gate is
then checked in the app path for a passing type, a failing type, and a
type with no fixture. Fixtures are synthetic and spec-derived.
"""

from __future__ import annotations

import json
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from typing import cast
from unittest import mock

import equivalence
import library
from tests.fixture import TempLibrary, open_database

FIXTURES = Path(__file__).resolve().parent / "equivalence_fixtures"


def _load(name: str) -> dict[str, object]:
    """Read one fixture.

    Args:
        name: File name.

    Returns:
        The fixture JSON.
    """
    return cast(dict[str, object], json.loads((FIXTURES / name).read_text(encoding="utf-8")))


def _paths(db: Path) -> set[str]:
    """Return the crate paths already in the base temporary library.

    Args:
        db: Temporary master database.

    Returns:
        Paths from :func:`equivalence.snapshot`.
    """
    with closing(sqlite3.connect(db)) as conn:
        crates = equivalence.snapshot(conn, library.LIBRARY_SPACE)["crates"]
    assert isinstance(crates, dict)
    return set(crates)


def _setup(temp: TempLibrary, before: dict[str, object]) -> tuple[dict[str, int], dict[str, int]]:
    """Build the fixture's ``before`` library.

    Args:
        temp: Open temporary library.
        before: ``tracks`` (file names) and ``crates`` (path to members).

    Returns:
        Track file name to asset id, and crate path to container id.
    """
    tracks = cast(list[str], before["tracks"])
    ids: dict[str, int] = {}
    with open_database(temp.db) as conn:
        for offset, name in enumerate(tracks):
            asset_id = 900 + offset
            path = temp.root / "music" / name
            conn.execute(
                """
                INSERT INTO asset (id, name, artist, file_name, portable_id, location_id, is_missing)
                VALUES (?, ?, 'Artist', ?, ?, 1, 0)
                """,
                (asset_id, Path(name).stem, name, str(path)),
            )
            conn.execute("INSERT INTO space_asset (asset_id, space_id) VALUES (?, 1)", (asset_id,))
            ids[name] = asset_id
    crates: dict[str, int] = {}
    with mock.patch("equivalence.require"):
        for path, members in cast(dict[str, list[str]], before["crates"]).items():
            parent, _, name = path.rpartition("/")
            payload: dict[str, object] = {"action": "create", "name": name}
            if parent:
                payload["parent"] = crates[parent]
            crates[path] = cast(int, library.crate_action(payload)["id"])
            for member in members:
                library.crate_action({"action": "add", "id": crates[path], "asset": ids[member]})
    return ids, crates


def run_fixture(fixture: dict[str, object]) -> list[str]:
    """Run crateCraft's writer on one fixture and compare with Serato's result.

    Args:
        fixture: Loaded fixture.

    Returns:
        Fields that differ. Empty when crateCraft matches.
    """
    edit = cast(dict[str, str], fixture["edit"])
    with TempLibrary() as temp, mock.patch("snapshots.serato_dj_running", return_value=False):
        base = _paths(temp.db)
        ids, crates = _setup(temp, cast(dict[str, object], fixture["before"]))
        payload: dict[str, object] = {"action": edit["action"], "id": crates[edit["crate"]]}
        if "track" in edit:
            payload["asset"] = ids[edit["track"]]
        if "name" in edit:
            payload["name"] = edit["name"]
        with mock.patch("equivalence.require"):
            library.crate_action(payload)
        with closing(sqlite3.connect(temp.db)) as conn:
            actual = equivalence.snapshot(conn, library.LIBRARY_SPACE)
    crates_now = cast(dict[str, object], actual["crates"])
    actual = {"crates": {path: value for path, value in crates_now.items() if path not in base}}
    return equivalence.compare(cast(dict[str, object], fixture["after"]), actual)


class ManifestTests(unittest.TestCase):
    def test_manifest_matches_each_fixture(self) -> None:
        """Every write type's reviewed status is what its fixture shows today.

        Returns:
            None. The test fails when a writer drifts from its fixture, or
            when a manifest entry is changed without the comparison.
        """
        self.assertEqual(set(equivalence.MANIFEST), set(equivalence.WRITE_TYPES))
        for write_type, entry in equivalence.MANIFEST.items():
            with self.subTest(write_type=write_type):
                if entry.status == "no_fixture":
                    self.assertEqual(entry.fixture, "")
                    self.assertFalse((FIXTURES / f"{write_type}.json").exists())
                    continue
                fixture = _load(entry.fixture)
                self.assertEqual(fixture["write_type"], write_type)
                self.assertEqual(fixture["source"], entry.source)
                fields = run_fixture(fixture)
                self.assertEqual(equivalence.status_for(fields), entry.status, fields)
                self.assertEqual(tuple(fields), entry.fields)

    def test_every_fixture_file_is_in_the_manifest(self) -> None:
        """A fixture nobody wired in fails, so it cannot sit unreviewed.

        Returns:
            None. The test fails on an orphan fixture file.
        """
        named = {entry.fixture for entry in equivalence.MANIFEST.values() if entry.fixture}
        self.assertEqual({path.name for path in FIXTURES.glob("*.json")}, named)


class CompareTests(unittest.TestCase):
    def test_a_changed_fixture_fails_and_names_the_fields(self) -> None:
        """A fixture that expects prepend instead of append, and an extra crate, fails.

        Returns:
            None. The test fails if the comparison misses a differing field.
        """
        fixture = _load("crate_add.json")
        after = cast(dict[str, dict[str, dict[str, object]]], fixture["after"])
        after["crates"]["House"]["members"] = ["c.mp3", "a.mp3", "b.mp3"]
        after["crates"]["Ghost"] = {"type": 1, "members": []}
        fields = run_fixture(fixture)
        self.assertEqual(fields, ["crates.Ghost", "crates.House.members"])
        self.assertEqual(equivalence.status_for(fields), "mismatch")

    def test_type_and_missing_crate_are_fields(self) -> None:
        """A different crate type and a crate on one side only are named.

        Returns:
            None. The test fails if either is ignored.
        """
        expected = {"crates": {"A": {"type": 1, "members": []}, "B": {"type": 1, "members": []}}}
        actual = {"crates": {"A": {"type": 2, "members": []}, "C": {"type": 1, "members": []}}}
        self.assertEqual(equivalence.compare(expected, actual), ["crates.A.type", "crates.B", "crates.C"])
        self.assertEqual(equivalence.compare(expected, expected), [])


class GateTests(unittest.TestCase):
    def test_passing_type_runs(self) -> None:
        """Add, rename, and delete pass, so the gate lets them through.

        Returns:
            None. The test fails if a passing type is refused.
        """
        for action in ("add", "rename", "delete"):
            equivalence.require(action)
        equivalence.require("color")
        equivalence.require(None)

    def test_type_without_a_fixture_is_refused_and_named(self) -> None:
        """Reorder has no fixture; the gate refuses it with a coded reason.

        Returns:
            None. The test fails if it runs or the reason is not named.
        """
        with self.assertRaises(library.LibraryError) as caught:
            equivalence.check("crate_reorder")
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(caught.exception.code, equivalence.NO_FIXTURE)
        self.assertIn("Reordering tracks in a crate", caught.exception.message)
        self.assertIn("fixture", caught.exception.message)

    def test_failing_type_is_refused_in_the_app_and_names_fields(self) -> None:
        """A mismatched add is refused before any write, with the fields named.

        Returns:
            None. The test fails if the crate changes or the fields are missing.
        """
        failing = equivalence.Entry("mismatch", "crate_add.json", "spec-derived, unverified", ("crates.House.members",))
        with TempLibrary() as temp, mock.patch("snapshots.serato_dj_running", return_value=False):
            with mock.patch("equivalence.require"):
                crate_id = cast(int, library.crate_action({"action": "create", "name": "Gate"})["id"])
            before = temp.db.read_bytes()
            with mock.patch.dict(equivalence.MANIFEST, {"crate_add": failing}):
                with self.assertRaises(library.LibraryError) as caught:
                    library.crate_action({"action": "add", "id": crate_id, "asset": 1})
            self.assertEqual(temp.db.read_bytes(), before)
        self.assertEqual(caught.exception.code, equivalence.MISMATCH)
        self.assertEqual(caught.exception.params, {"action": "Adding a track to a crate", "write_type": "crate_add", "fields": "crates.House.members"})
        self.assertIn("crates.House.members", caught.exception.message)

    def test_cli_prints_each_type(self) -> None:
        """``python3 equivalence.py`` lists each type as on or off.

        Returns:
            None. The test fails if a type is missing.
        """
        with mock.patch("sys.stdout") as out:
            self.assertEqual(equivalence.main(), 0)
        printed = "".join(str(call.args[0]) for call in out.write.call_args_list)
        self.assertIn("Reordering tracks in a crate: off (no fixture)", printed)
        self.assertIn("Adding a track to a crate: on (spec-derived, unverified)", printed)


if __name__ == "__main__":
    unittest.main()
