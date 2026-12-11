"""A bulk rename or merge writes five items, then waits for the receipt.

Left-alone crates and folders stay listed and are not written. The
temporary library is synthetic. These tests do not open a live Serato
library.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import app_config
import files
import library
import sample_run
from tests.fixture import TempLibrary, open_database
from tests.test_files import FileLibraryCase


def _asset_ids(path: Path) -> set[int]:
    """Return every asset id in a fixture database.

    Args:
        path: ``master.sqlite`` for this test.

    Returns:
        The ids that are still stored.
    """
    with open_database(path) as conn:
        rows = conn.execute("SELECT id FROM asset").fetchall()
    return {int(row[0]) for row in rows}


class _ConfigCase(unittest.TestCase):
    """Point settings at a temporary folder and treat Serato as quit."""

    def setUp(self) -> None:
        """Start the isolated config directory.

        Returns:
            None.
        """
        self._dir = tempfile.TemporaryDirectory()
        config = Path(self._dir.name) / "config"
        config.mkdir()
        self._env = mock.patch.dict(os.environ, {app_config.CONFIG_ENV: str(config)})
        self._env.start()
        self._running = mock.patch("snapshots.serato_dj_running", return_value=False)
        self._running.start()

    def tearDown(self) -> None:
        """Drop the Serato patch and the temporary config.

        Returns:
            None.
        """
        self._running.stop()
        self._env.stop()
        self._dir.cleanup()


class SampleFileTests(_ConfigCase, FileLibraryCase):
    """Rename-from-tags sample, cancel, accept, restore, and a left-alone folder."""

    def setUp(self) -> None:
        """Open the file fixture after the config directory exists.

        Returns:
            None.
        """
        _ConfigCase.setUp(self)
        FileLibraryCase.setUp(self)

    def tearDown(self) -> None:
        """Close the fixture while the config directory is still set.

        Returns:
            None.
        """
        self._running.stop()
        FileLibraryCase.tearDown(self)
        self._env.stop()
        self._dir.cleanup()

    def _add(self, asset_id: int, title: str, path: Path) -> str:
        """Insert one library file with an absolute stored path.

        Args:
            asset_id: New asset id. Must not already exist.
            title: Library title. The artist is ``DJ``.
            path: Audio file to create.

        Returns:
            The resolved path stored on the row.
        """
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"audio-" + str(asset_id).encode("ascii"))
        stored = str(path.resolve())
        with open_database(self.library.db) as conn:
            conn.execute(
                """
                INSERT INTO asset
                    (id, name, artist, length_ms, file_name, portable_id, is_missing)
                VALUES (?, ?, 'DJ', 200000, ?, ?, 0)
                """,
                (asset_id, title, path.name, stored),
            )
            conn.execute(
                "INSERT INTO space_asset (id, asset_id, space_id) VALUES (?, ?, 1)",
                (100 + asset_id, asset_id),
            )
        return stored

    def test_rename_sample_stays_until_accept(self) -> None:
        """Seven files write five, a second confirm writes nothing, then accept finishes.

        Returns:
            None. The test fails if the last two files move before accept,
            or if accept leaves any original name in place.
        """
        titles = (
            "Track One",
            "Track Two",
            "Track Three",
            "Track Four",
            "Track Five",
            "Track Six",
            "Track Seven",
        )
        paths = [self.music / f"song-{index}.mp3" for index in range(7)]
        for index, title in enumerate(titles):
            self._add(10 + index, title, paths[index])
        payload = {
            "action": "rename_from_tags",
            "paths": [str(path) for path in paths],
            "confirm": True,
        }
        first = files.execute(payload)
        self.assertIs(first["sample"], True)
        self.assertIs(first["full_locked"], True)
        self.assertEqual(first["remaining_count"], 2)
        self.assertIsInstance(first["sample_id"], str)
        for index, title in enumerate(titles[:5]):
            dest = self.music / f"DJ - {title}.mp3"
            self.assertTrue(dest.is_file(), title)
            self.assertFalse(paths[index].exists(), title)
        for index, title in enumerate(titles[5:], start=5):
            dest = self.music / f"DJ - {title}.mp3"
            self.assertTrue(paths[index].is_file(), title)
            self.assertFalse(dest.exists(), title)
        held = files.execute(payload)
        self.assertIs(held["wrote"], False)
        self.assertIs(held["sample"], True)
        self.assertEqual(held["sample_id"], first["sample_id"])
        self.assertTrue(paths[5].is_file())
        self.assertTrue(paths[6].is_file())
        accepted = files.execute({**payload, "accept": True, "sample_id": first["sample_id"]})
        self.assertIs(accepted["sample"], False)
        self.assertIs(accepted["full_locked"], False)
        self.assertEqual(accepted["remaining_count"], 0)
        for title in titles:
            self.assertTrue((self.music / f"DJ - {title}.mp3").is_file(), title)
        for path in paths:
            self.assertFalse(path.exists())
        finished = files.execute(payload)
        self.assertIs(finished["wrote"], False)
        self.assertEqual(finished["summary"], sample_run.FINISHED)
        self.assertIs(finished["sample"], False)

    def test_restore_puts_the_renamed_sample_back(self) -> None:
        """Restore after the five-file sample puts those files on their old paths.

        Returns:
            None. The test fails if a renamed file stays at the new name
            or the stored path still points there.
        """
        titles = ("Alpha", "Bravo", "Charlie", "Delta", "Echo", "Foxtrot", "Golf")
        paths = [self.music / f"restore-{index}.mp3" for index in range(7)]
        stored = [self._add(20 + index, title, paths[index]) for index, title in enumerate(titles)]
        payload = {
            "action": "rename_from_tags",
            "paths": [str(path) for path in paths],
            "confirm": True,
        }
        first = files.execute(payload)
        sample_id = first["sample_id"]
        self.assertIsInstance(sample_id, str)
        restored = sample_run.restore({"sample_id": sample_id, "confirm": True})
        self.assertIs(restored["restored"], True)
        for index, path in enumerate(paths):
            dest = self.music / f"DJ - {titles[index]}.mp3"
            self.assertTrue(path.is_file(), path.name)
            self.assertFalse(dest.exists(), dest.name)
            row = self._master("SELECT portable_id FROM asset WHERE id = ?", (20 + index,))
            self.assertEqual(files.resolve_stored(str(row["portable_id"])), Path(stored[index]))

    def test_left_alone_folder_is_listed_and_not_renamed(self) -> None:
        """A folder marked left alone stays put even when the batch is smaller than five.

        Returns:
            None. The test fails if the quiet file is renamed or the receipt
            omits the left-alone reason.
        """
        quiet = self.music / "quiet"
        held = quiet / "held.mp3"
        free = self.music / "free.mp3"
        self._add(30, "Held Song", held)
        self._add(31, "Free Song", free)
        sample_run.update({"action": "leave-folder", "path": str(quiet)})
        result = files.execute(
            {
                "action": "rename_from_tags",
                "paths": [str(held), str(free)],
                "confirm": True,
            }
        )
        self.assertNotEqual(result.get("sample"), True)
        self.assertTrue(held.is_file())
        self.assertFalse((quiet / "DJ - Held Song.mp3").exists())
        self.assertTrue((self.music / "DJ - Free Song.mp3").is_file())
        self.assertFalse(free.exists())
        left = result.get("left_alone")
        self.assertIsInstance(left, list)
        assert isinstance(left, list)
        self.assertEqual(len(left), 1)
        self.assertEqual(left[0]["reason"], "Left alone.")
        self.assertEqual(files.resolve_stored(str(left[0]["from"])), held.resolve())

    def test_unrelated_left_alone_rule_still_moves_an_empty_folder(self) -> None:
        """A folder with no library tracks still moves when another folder is left alone.

        Returns:
            None. The test fails if the empty folder stays put or its marker
            file is dropped.
        """
        album = self.music / "empty-album"
        album.mkdir()
        marker = album / "note.txt"
        marker.write_bytes(b"keep")
        elsewhere = self.music / "elsewhere"
        elsewhere.mkdir()
        sample_run.update({"action": "leave-folder", "path": str(elsewhere)})
        dest_parent = self.music / "dest"
        dest_parent.mkdir()
        files.execute(
            {
                "action": "move_folder",
                "path": str(album),
                "destination": str(dest_parent),
                "confirm": True,
            }
        )
        moved = dest_parent / "empty-album" / "note.txt"
        self.assertFalse(album.exists())
        self.assertEqual(moved.read_bytes(), b"keep")

    def test_left_alone_empty_subfolder_stays_and_is_listed(self) -> None:
        """A left-alone subfolder with no library tracks stays put and is listed.

        Returns:
            None. The test fails if the quiet folder moves with the parent
            or the receipt omits it.
        """
        parent = self.music / "parent"
        quiet = parent / "quiet"
        quiet.mkdir(parents=True)
        (quiet / "secret.txt").write_bytes(b"stay")
        self._add(40, "One", parent / "one.mp3")
        self._add(41, "Two", parent / "two.mp3")
        sample_run.update({"action": "leave-folder", "path": str(quiet)})
        dest = self.music / "out"
        dest.mkdir()
        result = files.execute(
            {
                "action": "move_folder",
                "path": str(parent),
                "destination": str(dest),
                "confirm": True,
            }
        )
        self.assertTrue(quiet.is_dir())
        self.assertEqual((quiet / "secret.txt").read_bytes(), b"stay")
        self.assertFalse((dest / "parent" / "quiet").exists())
        self.assertTrue((dest / "parent" / "one.mp3").is_file())
        self.assertTrue((dest / "parent" / "two.mp3").is_file())
        left = result.get("left_alone")
        self.assertIsInstance(left, list)
        assert isinstance(left, list)
        listed = [
            item
            for item in left
            if item.get("reason") == "Left alone."
            and files.resolve_stored(str(item.get("from"))) == quiet.resolve()
        ]
        self.assertEqual(len(listed), 1)

    def test_left_alone_source_folder_is_listed_and_not_moved(self) -> None:
        """The folder being moved stays put when that folder itself is left alone.

        Returns:
            None. The test fails if the folder moves or the receipt is empty.
        """
        album = self.music / "held-album"
        album.mkdir()
        (album / "inside.txt").write_bytes(b"stay")
        sample_run.update({"action": "leave-folder", "path": str(album)})
        dest_parent = self.music / "dest-held"
        dest_parent.mkdir()
        result = files.execute(
            {
                "action": "move_folder",
                "path": str(album),
                "destination": str(dest_parent),
                "confirm": True,
            }
        )
        self.assertIs(result.get("wrote"), False)
        self.assertTrue(album.is_dir())
        self.assertEqual((album / "inside.txt").read_bytes(), b"stay")
        self.assertFalse((dest_parent / "held-album").exists())
        left = result.get("left_alone")
        self.assertIsInstance(left, list)
        assert isinstance(left, list)
        self.assertEqual(len(left), 1)
        self.assertEqual(left[0]["reason"], "Left alone.")
        self.assertEqual(files.resolve_stored(str(left[0]["from"])), album.resolve())

    def test_left_alone_smart_crate_file_is_listed_and_not_renamed(self) -> None:
        """A stored member of a left-alone smart crate stays put and is listed.

        Returns:
            None. The test fails if the smart-crate file is renamed or the
            receipt omits it.
        """
        held = self.music / "smart-held.mp3"
        free = self.music / "smart-free.mp3"
        self._add(70, "Smart Held", held)
        self._add(71, "Smart Free", free)
        with open_database(self.library.db) as conn:
            conn.execute(
                """
                INSERT INTO container
                    (id, parent_id, name, type, list_order, space_id, time_added, expanded, portable_id)
                VALUES (30, 1, 'Smart Quiet', 2, 1, 1, 1, 0, '')
                """
            )
            conn.execute(
                """
                INSERT INTO location_container (id, container_id, location_id, external_container_id)
                VALUES (30, 30, 1, NULL)
                """
            )
            conn.execute(
                """
                INSERT INTO container_asset
                    (id, asset_id, location_container_id, container_id, space_asset_id, list_order, time_added)
                VALUES (90, 70, 30, 30, 170, 0, 1)
                """
            )
        sample_run.update({"action": "leave-crate", "crate_id": 30})
        result = files.execute(
            {
                "action": "rename_from_tags",
                "paths": [str(held), str(free)],
                "confirm": True,
            }
        )
        self.assertTrue(held.is_file())
        self.assertFalse((self.music / "DJ - Smart Held.mp3").exists())
        self.assertTrue((self.music / "DJ - Smart Free.mp3").is_file())
        self.assertFalse(free.exists())
        left = result.get("left_alone")
        self.assertIsInstance(left, list)
        assert isinstance(left, list)
        self.assertEqual(len(left), 1)
        self.assertEqual(left[0]["reason"], "Left alone.")
        self.assertEqual(files.resolve_stored(str(left[0]["from"])), held.resolve())

    def test_crate_rename_runs_again_after_accept(self) -> None:
        """A later crate rename still writes after the first full run is finished.

        The same explicit path list stays finished. A new member of the
        same crate does not.

        Returns:
            None. The test fails if the new file keeps its old name.
        """
        paths = [self.music / f"crate-{index}.mp3" for index in range(6)]
        titles = [f"Crate {index}" for index in range(6)]
        for index, title in enumerate(titles):
            self._add(50 + index, title, paths[index])
        with open_database(self.library.db) as conn:
            conn.execute(
                """
                INSERT INTO container
                    (id, parent_id, name, type, list_order, space_id, time_added, expanded, portable_id)
                VALUES (20, 1, 'Batch', 1, 1, 1, 1, 0, '')
                """
            )
            conn.execute(
                """
                INSERT INTO location_container (id, container_id, location_id, external_container_id)
                VALUES (20, 20, 1, NULL)
                """
            )
            for index in range(6):
                conn.execute(
                    """
                    INSERT INTO container_asset
                        (id, asset_id, location_container_id, container_id, space_asset_id, list_order, time_added)
                    VALUES (?, ?, 20, 20, ?, 0, 1)
                    """,
                    (101 + index, 50 + index, 150 + index),
                )
        payload = {
            "action": "rename_from_tags",
            "crate": 20,
            "space": "Serato Library",
            "confirm": True,
        }
        first = files.execute(payload)
        self.assertIs(first["sample"], True)
        accepted = files.execute({**payload, "accept": True, "sample_id": first["sample_id"]})
        self.assertIs(accepted["sample"], False)
        for title in titles:
            self.assertTrue((self.music / f"DJ - {title}.mp3").is_file(), title)
        fresh = self.music / "crate-new.mp3"
        self._add(56, "New Song", fresh)
        with open_database(self.library.db) as conn:
            conn.execute(
                """
                INSERT INTO container_asset
                    (id, asset_id, location_container_id, container_id, space_asset_id, list_order, time_added)
                VALUES (107, 56, 20, 20, 156, 0, 1)
                """
            )
        again = files.execute(payload)
        self.assertNotEqual(again.get("summary"), sample_run.FINISHED)
        self.assertTrue((self.music / "DJ - New Song.mp3").is_file())
        self.assertFalse(fresh.exists())


class SampleMergeTests(_ConfigCase):
    """Merge sample, cancel, accept, and a left-alone crate."""

    def setUp(self) -> None:
        """Open a fixture library with one verified copy required.

        Returns:
            None.
        """
        super().setUp()
        self._min_copies = mock.patch("verified_copies.min_copies", return_value=1)
        self._min_copies.start()
        self.library = TempLibrary()
        self.library.__enter__()

    def tearDown(self) -> None:
        """Close the fixture before the config directory disappears.

        Returns:
            None.
        """
        self._running.stop()
        self._min_copies.stop()
        self.library.__exit__(None, None, None)
        self._env.stop()
        self._dir.cleanup()

    def _add_duplicate(self, asset_id: int, length_ms: int) -> None:
        """Insert one more Same / Artist row in Serato Library.

        Args:
            asset_id: New asset id.
            length_ms: Length within four seconds of the fixture pair.

        Returns:
            None.
        """
        with open_database(self.library.db) as conn:
            conn.execute(
                """
                INSERT INTO asset
                    (id, name, artist, length_ms, file_name, portable_id, is_missing, location_id)
                VALUES (?, 'Same', 'Artist', ?, ?, ?, 0, 1)
                """,
                (asset_id, length_ms, f"same-{asset_id}.mp3", f"Music/same-{asset_id}.mp3"),
            )
            conn.execute(
                "INSERT INTO space_asset (id, asset_id, space_id) VALUES (?, ?, 1)",
                (100 + asset_id, asset_id),
            )

    def test_merge_sample_stays_until_accept(self) -> None:
        """Six duplicates write five, a second confirm writes nothing, then accept removes the last.

        Returns:
            None. The test fails if asset 7 disappears before accept
            or remains after it.
        """
        for asset_id, length_ms in ((3, 180100), (4, 180200), (5, 180300), (6, 180400), (7, 180600)):
            self._add_duplicate(asset_id, length_ms)
        payload = {"keep_id": 1, "space": "Serato Library", "confirm": True}
        first = library.merge_duplicates(payload)
        self.assertIs(first["sample"], True)
        self.assertIs(first["full_locked"], True)
        self.assertEqual(first["remaining_count"], 1)
        self.assertEqual(set(first["remove_ids"]), {2, 3, 4, 5, 6})
        self.assertEqual(_asset_ids(self.library.db), {1, 7})
        held = library.merge_duplicates(payload)
        self.assertIs(held["wrote"], False)
        self.assertIs(held["sample"], True)
        self.assertEqual(held["sample_id"], first["sample_id"])
        self.assertEqual(_asset_ids(self.library.db), {1, 7})
        accepted = library.merge_duplicates({**payload, "accept": True, "sample_id": first["sample_id"]})
        self.assertIs(accepted["sample"], False)
        self.assertIs(accepted["full_locked"], False)
        self.assertEqual(accepted["remaining_count"], 0)
        self.assertEqual(_asset_ids(self.library.db), {1})

    def test_left_alone_crate_is_listed_and_not_removed(self) -> None:
        """One duplicate in a left-alone crate stays, and the other duplicate is removed.

        The group has three tracks, so this is not the five-item lock.
        Membership uses ``location_container_id`` because that is how the
        fixture schema lists crates.

        Returns:
            None. The test fails if asset 3 is removed or the receipt
            does not name it as left alone.
        """
        self._add_duplicate(3, 180200)
        with open_database(self.library.db) as conn:
            conn.execute(
                """
                INSERT INTO container
                    (id, parent_id, name, type, list_order, space_id, time_added, expanded, portable_id)
                VALUES (10, 1, 'Quiet', 1, 1, 1, 1, 0, '')
                """
            )
            conn.execute(
                """
                INSERT INTO location_container (id, container_id, location_id, external_container_id)
                VALUES (10, 10, 1, NULL)
                """
            )
            conn.execute(
                """
                INSERT INTO container_asset
                    (id, asset_id, location_container_id, space_asset_id, list_order, time_added)
                VALUES (1, 3, 10, 103, 0, 1)
                """
            )
        sample_run.update({"action": "leave-crate", "crate_id": 10})
        result = library.merge_duplicates({"keep_id": 1, "space": "Serato Library", "confirm": True})
        self.assertNotEqual(result.get("sample"), True)
        self.assertNotEqual(result.get("full_locked"), True)
        self.assertEqual(_asset_ids(self.library.db), {1, 3})
        left = result.get("left_alone")
        self.assertIsInstance(left, list)
        assert isinstance(left, list)
        self.assertEqual(left, [{"id": 3, "file": "same-3.mp3", "reason": "Left alone."}])

    def test_left_alone_folder_keeps_a_relative_duplicate(self) -> None:
        """A home-relative duplicate inside a left-alone folder stays and is listed.

        Returns:
            None. The test fails if that copy is removed or the receipt
            omits it.
        """
        self._add_duplicate(3, 180200)
        home = Path(self._dir.name) / "home"
        quiet = home / "quiet"
        quiet.mkdir(parents=True)
        track = quiet / "same-3.mp3"
        track.write_bytes(b"dup-3")
        with open_database(self.library.db) as conn:
            conn.execute(
                "UPDATE asset SET portable_id = ? WHERE id = 3",
                ("quiet/same-3.mp3",),
            )
        sample_run.update({"action": "leave-folder", "path": str(quiet)})
        with mock.patch("library.Path.home", return_value=home):
            result = library.merge_duplicates(
                {"keep_id": 1, "space": "Serato Library", "confirm": True}
            )
        self.assertEqual(_asset_ids(self.library.db), {1, 3})
        self.assertEqual(
            result.get("left_alone"),
            [{"id": 3, "file": "same-3.mp3", "reason": "Left alone."}],
        )
        self.assertEqual(track.read_bytes(), b"dup-3")

    def test_left_alone_smart_crate_is_listed_and_not_removed(self) -> None:
        """A stored member of a left-alone smart crate stays and is listed.

        Returns:
            None. The test fails if asset 3 is removed or the receipt
            does not name it as left alone.
        """
        self._add_duplicate(3, 180200)
        with open_database(self.library.db) as conn:
            conn.execute(
                """
                INSERT INTO container
                    (id, parent_id, name, type, list_order, space_id, time_added, expanded, portable_id)
                VALUES (10, 1, 'Smart Quiet', 2, 1, 1, 1, 0, '')
                """
            )
            conn.execute(
                """
                INSERT INTO location_container (id, container_id, location_id, external_container_id)
                VALUES (10, 10, 1, NULL)
                """
            )
            conn.execute(
                """
                INSERT INTO container_asset
                    (id, asset_id, location_container_id, container_id, space_asset_id, list_order, time_added)
                VALUES (1, 3, 10, 10, 103, 0, 1)
                """
            )
        sample_run.update({"action": "leave-crate", "crate_id": 10})
        result = library.merge_duplicates({"keep_id": 1, "space": "Serato Library", "confirm": True})
        self.assertEqual(_asset_ids(self.library.db), {1, 3})
        self.assertEqual(
            result.get("left_alone"),
            [{"id": 3, "file": "same-3.mp3", "reason": "Left alone."}],
        )

    def test_space_root_left_alone_does_not_hold(self) -> None:
        """The space root does not keep a duplicate or block a rename.

        Returns:
            None. The test fails if asset 3 stays, or if a file that sits
            only in the space root keeps its old name.
        """
        self._add_duplicate(3, 180200)
        audio = Path(self._dir.name) / "root-audio"
        audio.mkdir()
        track = audio / "root-song.mp3"
        track.write_bytes(b"root")
        stored = str(track.resolve())
        with open_database(self.library.db) as conn:
            conn.execute(
                """
                INSERT INTO location_container (id, container_id, location_id, external_container_id)
                VALUES (1, 1, 1, NULL)
                """
            )
            conn.execute(
                """
                INSERT INTO asset
                    (id, name, artist, length_ms, file_name, portable_id, is_missing)
                VALUES (40, 'Root Song', 'DJ', 200000, 'root-song.mp3', ?, 0)
                """,
                (stored,),
            )
            conn.execute(
                "INSERT INTO space_asset (id, asset_id, space_id) VALUES (140, 40, 1)"
            )
            conn.execute(
                """
                INSERT INTO container_asset
                    (id, asset_id, location_container_id, container_id, space_asset_id, list_order, time_added)
                VALUES (1, 3, 1, 1, 103, 0, 1)
                """
            )
            conn.execute(
                """
                INSERT INTO container_asset
                    (id, asset_id, location_container_id, container_id, space_asset_id, list_order, time_added)
                VALUES (2, 40, 1, 1, 140, 0, 1)
                """
            )
        sample_run.update({"action": "leave-crate", "crate_id": 1})
        library.merge_duplicates({"keep_id": 1, "space": "Serato Library", "confirm": True})
        self.assertEqual(_asset_ids(self.library.db), {1, 40})
        files.execute(
            {
                "action": "rename_from_tags",
                "paths": [stored],
                "confirm": True,
            }
        )
        self.assertTrue((audio / "DJ - Root Song.mp3").is_file())
        self.assertFalse(track.exists())

    def test_restore_puts_trashed_merge_audio_back(self) -> None:
        """Restore after a sample that trashed audio puts those files back.

        The audio lives outside the library folder so the trash is allowed.

        Returns:
            None. The test fails if a removed file is still gone after
            restore, or if a row stays missing.
        """
        audio = Path(self._dir.name) / "audio"
        audio.mkdir()
        paths = {
            1: audio / "same-a.mp3",
            2: audio / "same-b.mp3",
        }
        for asset_id, length_ms in ((3, 180100), (4, 180200), (5, 180300), (6, 180400), (7, 180600)):
            self._add_duplicate(asset_id, length_ms)
            paths[asset_id] = audio / f"same-{asset_id}.mp3"
        with open_database(self.library.db) as conn:
            for asset_id, path in paths.items():
                path.write_bytes(f"audio-{asset_id}".encode("ascii"))
                conn.execute(
                    "UPDATE asset SET portable_id = ?, file_name = ? WHERE id = ?",
                    (str(path.resolve()), path.name, asset_id),
                )
        first = library.merge_duplicates(
            {
                "keep_id": 1,
                "space": "Serato Library",
                "confirm": True,
                "delete_files": True,
                "confirm_delete_files": True,
            }
        )
        self.assertIs(first["sample"], True)
        self.assertEqual(_asset_ids(self.library.db), {1, 7})
        for asset_id in (2, 3, 4, 5, 6):
            self.assertFalse(paths[asset_id].exists(), asset_id)
        self.assertTrue(paths[1].is_file())
        self.assertTrue(paths[7].is_file())
        restored = sample_run.restore({"sample_id": first["sample_id"], "confirm": True})
        self.assertIs(restored["restored"], True)
        self.assertEqual(_asset_ids(self.library.db), {1, 2, 3, 4, 5, 6, 7})
        for asset_id, path in paths.items():
            self.assertTrue(path.is_file(), asset_id)
            self.assertEqual(path.read_bytes(), f"audio-{asset_id}".encode("ascii"), asset_id)
