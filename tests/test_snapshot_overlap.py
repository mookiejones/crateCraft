"""Restore refuses a snapshot that shares no tracks with this library.

The cases use a temporary library. They do not open a live Serato database.
"""

from __future__ import annotations

import unittest
from typing import cast

import snapshots
from snapshots import SnapshotContents
from pathlib import Path

from tests.fixture import TempLibrary
from tests.test_snapshots import _audio_file, _crate, _drive


def _cue(path: str, *, present: bool = True, drive: str = "tour") -> dict[str, object]:
    """Return one cue row for a synthetic diff."""
    return {
        "path": path,
        "drive_id": drive,
        "present": present,
        "sha256": "abc",
        "cues": [],
        "loops": [],
        "flips": [],
    }


def _list_tracks(serato: Path, names: list[str]) -> None:
    """Point one crate at the given file names so a snapshot can see them.

    Args:
        serato: Drive ``_Serato_`` directory.
        names: File names under the music root.
    """
    crate = serato / "Subcrates" / "House.crate"
    crate.parent.mkdir(parents=True, exist_ok=True)
    crate.write_bytes(_crate(names))


def _contents(paths: list[str], *, present: bool = True) -> SnapshotContents:
    """Return snapshot contents whose tracks are the given paths."""
    return cast(SnapshotContents, {
        "info": {},
        "crates": [],
        "cues": [_cue(path, present=present) for path in paths],
        "grids": [],
        "tags": [],
    })


class OverlapLevelTests(unittest.TestCase):
    """The share thresholds, including an empty snapshot."""

    def test_thresholds(self) -> None:
        """Empty is normal. Zero overlap is none. Under one percent is low.

        Returns:
            None. A one-percent share counted as low fails this test.
        """
        self.assertEqual(snapshots.overlap_level(0, 0), "normal")
        self.assertEqual(snapshots.overlap_level(10, 0), "none")
        self.assertEqual(snapshots.overlap_level(4810, 2), "low")
        self.assertEqual(snapshots.overlap_level(100, 1), "normal")
        self.assertEqual(snapshots.overlap_level(101, 1), "low")

    def test_absent_drive_is_left_out_of_the_count(self) -> None:
        """A track on a drive that is not present is not a mismatch.

        Returns:
            None. Counting that track fails this test.
        """
        current = _contents(["/music/here.mp3"])
        target = _contents(["/music/gone.mp3"], present=False)
        diff = snapshots._diff_contents(current, target, "snap")
        overlap = diff["overlap"]
        self.assertEqual(overlap["snapshot_tracks"], 0)
        self.assertEqual(overlap["in_library"], 0)
        self.assertEqual(overlap["level"], "normal")


class OverlapRestoreTests(unittest.TestCase):
    """Plan and restore for none, low, and the same library."""

    def test_zero_overlap_writes_nothing_until_the_second_confirm(self) -> None:
        """No shared track blocks restore before any snapshot is saved.

        Returns:
            None. A new snapshot, a changed database, or a restore that
            still raises the same sentence after the second confirm fails
            this test.
        """
        with TempLibrary() as temp:
            music, serato, store = _drive(temp.root, temp.db)
            _audio_file(music / "old.mp3")
            _list_tracks(serato, ["old.mp3"])
            saved = store.take("manual", "Other library.")
            (music / "old.mp3").unlink()
            fresh = music / "new.mp3"
            _audio_file(fresh)
            fresh_bytes = fresh.read_bytes()
            fresh_mtime = fresh.stat().st_mtime_ns
            master_bytes = temp.db.read_bytes()
            master_mtime = temp.db.stat().st_mtime_ns
            ids = [item["id"] for item in store.list_snapshots()]
            plan = store.plan(saved["id"])
            overlap = plan["overlap"]
            self.assertEqual(overlap["level"], "none")
            self.assertEqual(overlap["in_library"], 0)
            self.assertGreater(overlap["snapshot_tracks"], 0)
            self.assertEqual([item["id"] for item in store.list_snapshots()], ids)
            self.assertEqual(temp.db.read_bytes(), master_bytes)
            with self.assertRaises(snapshots.SnapshotError) as caught:
                store.restore(saved["id"])
            self.assertEqual(str(caught.exception), snapshots.DIFFERENT_LIBRARY)
            self.assertEqual([item["id"] for item in store.list_snapshots()], ids)
            self.assertEqual(temp.db.read_bytes(), master_bytes)
            self.assertEqual(temp.db.stat().st_mtime_ns, master_mtime)
            self.assertEqual(fresh.read_bytes(), fresh_bytes)
            self.assertEqual(fresh.stat().st_mtime_ns, fresh_mtime)
            result = store.restore(saved["id"], confirm_different_library=True)
            self.assertEqual(result["restored"], saved["id"])
            self.assertNotEqual(result["undo_snapshot"], saved["id"])

    def test_low_overlap_warns_and_still_restores(self) -> None:
        """Under one percent is a count, not a block.

        Returns:
            None. A blocked restore, or a count other than 1 of 101, fails
            this test.
        """
        with TempLibrary() as temp:
            music, serato, store = _drive(temp.root, temp.db)
            names = [f"t{index:03d}.mp3" for index in range(101)]
            for name in names:
                _audio_file(music / name)
            _list_tracks(serato, names)
            saved = store.take("manual", "Mostly another library.")
            for index in range(1, 101):
                (music / f"t{index:03d}.mp3").unlink()
            plan = store.plan(saved["id"])
            overlap = plan["overlap"]
            self.assertEqual(overlap["snapshot_tracks"], 101)
            self.assertEqual(overlap["in_library"], 1)
            self.assertEqual(overlap["level"], "low")
            self.assertIsNone(plan["restore_blocked"])
            result = store.restore(saved["id"])
            self.assertEqual(result["restored"], saved["id"])

    def test_same_library_restore_is_normal(self) -> None:
        """A backup of this library restores with no second confirm.

        Returns:
            None. A none or low level, or a refused restore, fails this test.
        """
        with TempLibrary() as temp:
            music, serato, store = _drive(temp.root, temp.db)
            _audio_file(music / "track.mp3")
            _list_tracks(serato, ["track.mp3"])
            saved = store.take("manual", "This library.")
            plan = store.plan(saved["id"])
            overlap = plan["overlap"]
            self.assertEqual(overlap["level"], "normal")
            self.assertEqual(overlap["in_library"], overlap["snapshot_tracks"])
            self.assertGreater(overlap["snapshot_tracks"], 0)
            result = store.restore(saved["id"])
            self.assertEqual(result["restored"], saved["id"])

    def test_empty_snapshot_is_normal(self) -> None:
        """A backup with no tracks is not treated as a different library.

        Returns:
            None. A none level fails this test.
        """
        with TempLibrary() as temp:
            _music, _serato, store = _drive(temp.root, temp.db)
            saved = store.take("manual", "No tracks.")
            overlap = store.plan(saved["id"])["overlap"]
            self.assertEqual(overlap["snapshot_tracks"], 0)
            self.assertEqual(overlap["level"], "normal")
            result = store.restore(saved["id"])
            self.assertEqual(result["restored"], saved["id"])
