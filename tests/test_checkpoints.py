"""Checkpoint before another DJ tool, and put crates back afterwards."""

from __future__ import annotations

import os
import unittest
from pathlib import Path

import checkpoints
import drive_crates
import snapshots
from snapshots import DriveSpec, SnapshotBlocked, SnapshotError, SnapshotStore
from tests.fixture import TempLibrary


def _quiet(store: SnapshotStore) -> SnapshotStore:
    """Point process checks at a closed Serato and no other DJ tool.

    Args:
        store: Store under test.

    Returns:
        The same store.
    """
    store.serato_running = lambda: False
    store.process_names = lambda: []
    return store


def _drive(root: Path, master: Path) -> tuple[Path, SnapshotStore]:
    """Create one external ``_Serato_`` drive and a quiet store.

    Args:
        root: Temporary directory.
        master: ``master.sqlite``.

    Returns:
        The ``_Serato_`` directory and the store.
    """
    serato = root / "music" / "_Serato_"
    serato.mkdir(parents=True)
    store = _quiet(SnapshotStore(master, [DriveSpec(
        drive_id="tour",
        label="Tour",
        serato_root=serato,
        music_root=serato.parent,
        role="external",
        present=True,
    )]))
    return serato, store


def _crate(serato: Path, name: str, tracks: list[str]) -> Path:
    """Write one crate file.

    Args:
        serato: ``_Serato_`` directory.
        name: File name, such as ``House.crate``.
        tracks: ``ptrk`` paths.

    Returns:
        The crate file.
    """
    path = serato / "Subcrates" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(drive_crates._crate_bytes(tracks))
    return path


class CheckpointTests(unittest.TestCase):
    """Manual checkpoint, the read-only changes list, and put-back."""

    def test_checkpoint_labels_the_tool_and_ignores_processes(self) -> None:
        """A checkpoint is a manual snapshot labelled with the tool.

        Returns:
            None. The test fails if the label, the reason, or the trigger
            is wrong, or if taking the checkpoint reads the process list.
        """
        with TempLibrary() as temp:
            serato, store = _drive(temp.root, temp.db)
            _crate(serato, "House.crate", ["a.mp3"])

            def boom() -> list[str]:
                raise AssertionError("process list")

            store.process_names = boom
            store.serato_running = boom  # type: ignore[assignment]
            info = checkpoints.take_checkpoint(store, "Lexicon")
            self.assertFalse(checkpoints.AUTOMATIC_CHECKPOINT)
            self.assertEqual(info["trigger"], "manual")
            self.assertEqual(info["label"], "Lexicon")
            self.assertEqual(info["reason"], "Checkpoint before Lexicon.")

    def test_unknown_tool_writes_nothing(self) -> None:
        """An unknown tool does not save a snapshot.

        Returns:
            None. The test fails if a snapshot appears.
        """
        with TempLibrary() as temp:
            _serato, store = _drive(temp.root, temp.db)
            with self.assertRaises(SnapshotError) as caught:
                checkpoints.take_checkpoint(store, "Traktor")
            self.assertEqual(str(caught.exception), checkpoints.UNKNOWN_TOOL)
            self.assertEqual(store.list_snapshots(), [])

    def test_renamed_crate_is_listed_and_nothing_is_written(self) -> None:
        """A unique rename is listed. The crate bytes stay put.

        Returns:
            None. The test fails if the rename is missed or a file changes.
        """
        with TempLibrary() as temp:
            serato, store = _drive(temp.root, temp.db)
            house = _crate(serato, "House.crate", ["a.mp3"])
            info = checkpoints.take_checkpoint(store, "rekordbox")
            techno = house.with_name("Techno.crate")
            house.rename(techno)
            before = techno.read_bytes()
            count = len(store.list_snapshots())
            report = checkpoints.changes_since(store, info["id"])
            self.assertEqual(report["wrote"], False)
            self.assertEqual(report["renamed"], [{
                "drive_id": "tour",
                "from_path": "Subcrates/House.crate",
                "from_name": "House",
                "to_path": "Subcrates/Techno.crate",
                "to_name": "Techno",
            }])
            self.assertEqual(report["added"], [])
            self.assertEqual(techno.read_bytes(), before)
            self.assertEqual(len(store.list_snapshots()), count)

    def test_shared_track_list_is_not_guessed_as_a_rename(self) -> None:
        """Two new crates with the same tracks are added, not renamed.

        Returns:
            None. The test fails if a rename is invented.
        """
        with TempLibrary() as temp:
            serato, store = _drive(temp.root, temp.db)
            house = _crate(serato, "House.crate", ["a.mp3"])
            techno = _crate(serato, "Techno.crate", ["a.mp3"])
            info = checkpoints.take_checkpoint(store, "Engine DJ")
            house.rename(serato / "Subcrates" / "Deep.crate")
            techno.rename(serato / "Subcrates" / "Peak.crate")
            report = checkpoints.changes_since(store, info["id"])
            self.assertEqual(report["renamed"], [])
            self.assertEqual(
                sorted(item["name"] for item in report["added"]),
                ["Deep", "Peak"],
            )

    def test_emptied_crate(self) -> None:
        """A crate that lost every track is emptied.

        Returns:
            None. The test fails if the empty crate is called a rename.
        """
        with TempLibrary() as temp:
            serato, store = _drive(temp.root, temp.db)
            _crate(serato, "House.crate", ["a.mp3"])
            info = checkpoints.take_checkpoint(store, "Lexicon")
            _crate(serato, "House.crate", [])
            report = checkpoints.changes_since(store, info["id"])
            self.assertEqual(report["emptied"], [{
                "drive_id": "tour",
                "path": "Subcrates/House.crate",
                "name": "House",
            }])
            self.assertEqual(report["renamed"], [])
            self.assertEqual(report["moved"], [])

    def test_moved_track(self) -> None:
        """A track that left one crate for one other crate is moved.

        Returns:
            None. The test fails if the move is missed.
        """
        with TempLibrary() as temp:
            serato, store = _drive(temp.root, temp.db)
            _crate(serato, "House.crate", ["a.mp3", "b.mp3"])
            _crate(serato, "Techno.crate", ["c.mp3"])
            info = checkpoints.take_checkpoint(store, "Lexicon")
            _crate(serato, "House.crate", ["b.mp3"])
            _crate(serato, "Techno.crate", ["c.mp3", "a.mp3"])
            report = checkpoints.changes_since(store, info["id"])
            self.assertEqual(report["moved"], [{
                "drive_id": "tour",
                "track": "a.mp3",
                "from_path": "Subcrates/House.crate",
                "from_name": "House",
                "to_path": "Subcrates/Techno.crate",
                "to_name": "Techno",
            }])

    def test_put_back_one_crate_keeps_a_later_track(self) -> None:
        """Put-back unions the checkpoint tracks with tracks added later.

        Returns:
            None. The test fails if the later track is dropped or no
            before-restore snapshot is saved.
        """
        with TempLibrary() as temp:
            serato, store = _drive(temp.root, temp.db)
            house = _crate(serato, "House.crate", ["a.mp3"])
            info = checkpoints.take_checkpoint(store, "Lexicon")
            house.write_bytes(drive_crates._crate_bytes(["b.mp3"]))
            result = checkpoints.put_back(store, info["id"], "Subcrates/House.crate")
            self.assertEqual(result["tracks"], ["a.mp3", "b.mp3"])
            self.assertEqual(
                snapshots.parse_serato_bytes(house.read_bytes()),
                ["a.mp3", "b.mp3"],
            )
            pre = store.load(str(result["snapshot_id"]))
            self.assertEqual(pre["info"]["trigger"], "before-restore")

    def test_put_back_does_not_create_a_missing_crate(self) -> None:
        """A renamed crate file is not recreated by a one-crate put-back.

        Returns:
            None. The test fails if the old path comes back or a snapshot
            is saved after the checkpoint.
        """
        with TempLibrary() as temp:
            serato, store = _drive(temp.root, temp.db)
            house = _crate(serato, "House.crate", ["a.mp3"])
            info = checkpoints.take_checkpoint(store, "Lexicon")
            house.rename(serato / "Subcrates" / "Techno.crate")
            count = len(store.list_snapshots())
            with self.assertRaises(SnapshotError) as caught:
                checkpoints.put_back(store, info["id"], "Subcrates/House.crate")
            self.assertEqual(str(caught.exception), checkpoints.CRATE_MISSING)
            self.assertFalse((serato / "Subcrates" / "House.crate").exists())
            self.assertEqual(len(store.list_snapshots()), count)

    def test_put_back_refuses_while_the_other_tool_is_open(self) -> None:
        """An open tool blocks put-back and does not save a snapshot.

        Returns:
            None. The test fails if the crate changes or a snapshot is added.
        """
        with TempLibrary() as temp:
            serato, store = _drive(temp.root, temp.db)
            house = _crate(serato, "House.crate", ["a.mp3"])
            info = checkpoints.take_checkpoint(store, "Lexicon")
            original = house.read_bytes()
            house.write_bytes(drive_crates._crate_bytes(["b.mp3"]))
            count = len(store.list_snapshots())
            store.process_names = lambda: ["Lexicon"]
            with self.assertRaises(SnapshotBlocked) as caught:
                checkpoints.put_back(store, info["id"], "Subcrates/House.crate")
            self.assertIn("Lexicon", str(caught.exception))
            self.assertEqual(house.read_bytes(), drive_crates._crate_bytes(["b.mp3"]))
            self.assertNotEqual(house.read_bytes(), original)
            self.assertEqual(len(store.list_snapshots()), count)
            store.process_names = lambda: ["Engine DJ.exe"]
            with self.assertRaises(SnapshotBlocked):
                checkpoints.put_back(store, info["id"])
            store.process_names = lambda: ["rekordbox"]
            checkpoints.put_back(store, info["id"], "Subcrates/House.crate")
            self.assertEqual(
                snapshots.parse_serato_bytes(house.read_bytes()),
                ["a.mp3", "b.mp3"],
            )

    def test_put_back_refuses_while_serato_is_open(self) -> None:
        """Serato open blocks put-back before a snapshot is saved.

        Returns:
            None. The test fails if a snapshot is added.
        """
        with TempLibrary() as temp:
            serato, store = _drive(temp.root, temp.db)
            _crate(serato, "House.crate", ["a.mp3"])
            info = checkpoints.take_checkpoint(store, "Engine DJ")
            count = len(store.list_snapshots())
            store.serato_running = lambda: True
            with self.assertRaises(SnapshotBlocked) as caught:
                checkpoints.put_back(store, info["id"])
            self.assertEqual(str(caught.exception), snapshots.SERATO_RUNNING_MESSAGE)
            self.assertEqual(len(store.list_snapshots()), count)

    def test_put_back_refuses_when_the_process_list_fails(self) -> None:
        """A process-list error blocks put-back and does not save a snapshot.

        Returns:
            None. The test fails if the crate is rewritten.
        """
        with TempLibrary() as temp:
            serato, store = _drive(temp.root, temp.db)
            house = _crate(serato, "House.crate", ["a.mp3"])
            info = checkpoints.take_checkpoint(store, "rekordbox")
            before = house.read_bytes()
            count = len(store.list_snapshots())

            def broken() -> list[str]:
                raise OSError("ps failed")

            store.process_names = broken
            with self.assertRaises(SnapshotBlocked) as caught:
                checkpoints.put_back(store, info["id"])
            self.assertEqual(str(caught.exception), checkpoints.PROCESS_LIST_UNREADABLE)
            self.assertEqual(house.read_bytes(), before)
            self.assertEqual(len(store.list_snapshots()), count)

    def test_engine_dj_basename_matches(self) -> None:
        """Engine DJ matches a spaced name and a joined executable name.

        Returns:
            None. The test fails if either name is treated as closed.
        """
        with TempLibrary() as temp:
            serato, store = _drive(temp.root, temp.db)
            _crate(serato, "House.crate", ["a.mp3"])
            info = checkpoints.take_checkpoint(store, "Engine DJ")
            for names in (["Engine DJ"], ["enginedj.exe"], ["/Applications/Engine DJ.app/Contents/MacOS/Engine DJ"]):
                store.process_names = lambda names=names: names
                with self.assertRaises(SnapshotBlocked):
                    checkpoints.put_back(store, info["id"])

    def test_put_back_all_keeps_a_crate_added_later(self) -> None:
        """Put-back all uses keep-later restore and leaves a new crate file.

        Returns:
            None. The test fails if the new crate disappears or the old
            crate is not put back.
        """
        with TempLibrary() as temp:
            serato, store = _drive(temp.root, temp.db)
            house = _crate(serato, "House.crate", ["a.mp3"])
            info = checkpoints.take_checkpoint(store, "Lexicon")
            house.write_bytes(drive_crates._crate_bytes(["other.mp3"]))
            added = _crate(serato, "New.crate", ["z.mp3"])
            # Keep-later uses mtime > snapshot time. A same-tick write can
            # land a few milliseconds early, so stamp the later crate ahead.
            later = added.stat().st_mtime + 2
            os.utime(added, (later, later))
            checkpoints.put_back(store, info["id"])
            self.assertEqual(snapshots.parse_serato_bytes(house.read_bytes()), ["a.mp3"])
            self.assertTrue(added.is_file())
            self.assertEqual(snapshots.parse_serato_bytes(added.read_bytes()), ["z.mp3"])

    def test_confirm_false_writes_nothing(self) -> None:
        """A put-back without confirm true returns the changes and writes nothing.

        Returns:
            None. The test fails if the crate changes or a snapshot is added.
        """
        with TempLibrary() as temp:
            serato, store = _drive(temp.root, temp.db)
            house = _crate(serato, "House.crate", ["a.mp3"])
            info = checkpoints.handle_post(store, {"action": "checkpoint", "tool": "Lexicon"})
            snapshot_id = info["snapshot"]["id"]
            self.assertFalse(info["automatic"])
            house.write_bytes(drive_crates._crate_bytes([]))
            changed = house.read_bytes()
            count = len(store.list_snapshots())
            preview = checkpoints.handle_post(store, {
                "action": "checkpoint-put",
                "id": snapshot_id,
                "confirm": False,
                "path": "Subcrates/House.crate",
            })
            self.assertTrue(preview["preview"])
            self.assertFalse(preview["wrote"])
            self.assertEqual(preview["emptied"][0]["name"], "House")
            self.assertEqual(house.read_bytes(), changed)
            self.assertEqual(len(store.list_snapshots()), count)

    def test_symlink_crate_is_not_rewritten(self) -> None:
        """A shortcut left in place of a crate is not rewritten.

        Returns:
            None. The test fails if the link target changes or a snapshot
            is saved after the checkpoint.
        """
        with TempLibrary() as temp:
            serato, store = _drive(temp.root, temp.db)
            house = _crate(serato, "House.crate", ["a.mp3"])
            info = checkpoints.take_checkpoint(store, "Lexicon")
            target = temp.root / "elsewhere.crate"
            target.write_bytes(drive_crates._crate_bytes(["later.mp3"]))
            house.unlink()
            try:
                os.symlink(target, house)
            except OSError as exc:
                self.skipTest(str(exc))
            count = len(store.list_snapshots())
            with self.assertRaises(SnapshotError) as caught:
                checkpoints.put_back(store, info["id"], "Subcrates/House.crate")
            self.assertEqual(str(caught.exception), checkpoints.CRATE_MISSING)
            self.assertEqual(target.read_bytes(), drive_crates._crate_bytes(["later.mp3"]))
            self.assertTrue(house.is_symlink())
            self.assertEqual(len(store.list_snapshots()), count)


if __name__ == "__main__":
    unittest.main()
