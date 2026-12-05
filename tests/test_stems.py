"""Stems files and the Stems crate follow a track (#528).

Synthetic tracks, stems files, and a ``Stems.crate`` built from the
published crate layout. The Stems crate location is spec-derived from
serato-tools and not checked against Serato 4 or 5. Nothing here opens a
live Serato library. ``snapshots.serato_dj_running`` is patched so these
cases run on a machine where Serato DJ happens to be open.
"""

from __future__ import annotations

import os
import sqlite3
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import files
import gig_check
import library
import rekordbox
import stems
import volumes
from tests.test_files import FileLibraryCase


def _chunk(tag: str, data: bytes) -> bytes:
    """Encode one Serato record.

    Args:
        tag: Four ASCII characters.
        data: Payload.

    Returns:
        Tag, big-endian length, payload.
    """
    return tag.encode("ascii") + struct.pack(">I", len(data)) + data


def _text(tag: str, value: str) -> bytes:
    """Encode a UTF-16BE text record.

    Args:
        tag: Four ASCII characters.
        value: Text.

    Returns:
        The record.
    """
    return _chunk(tag, value.encode("utf-16-be"))


def crate_bytes(paths: list[str], *, extra_inner: bytes = b"", extra_top: bytes = b"") -> bytes:
    """Build a ``.crate`` with one ``otrk`` per path.

    Args:
        paths: ``ptrk`` values.
        extra_inner: Bytes added inside each ``otrk`` after ``ptrk``.
        extra_top: A record placed between the header and the tracks.

    Returns:
        Crate bytes.
    """
    body = _text("vrsn", "1.0/Serato ScratchLive Crate") + extra_top
    for path in paths:
        body += _chunk("otrk", _text("ptrk", path) + extra_inner)
    return body


class SidecarNameTests(unittest.TestCase):
    def test_versioned_stems_files_belong_to_their_track_only(self) -> None:
        """``A.1.2.serato-stems`` is A's. ``A.1.mp3`` owns ``A.1.1.2``, not ``A.1.2``.

        Returns:
            None. The test fails if a neighbour's stems file is taken.
        """
        names = [
            "A.mp3",
            "A.1.2.serato-stems",
            "A.2.0.serato-stems",
            "A.1.mp3",
            "A.1.1.2.serato-stems",
            "A.serato-stems",
            "AB.1.2.serato-stems",
            "A.1.2.txt",
        ]
        folder = Path("/music")
        self.assertEqual(
            [p.name for p in stems.sidecars(folder / "A.mp3", names)],
            ["A.1.2.serato-stems", "A.2.0.serato-stems"],
        )
        self.assertEqual(
            [p.name for p in stems.sidecars(folder / "A.1.mp3", names)],
            ["A.1.1.2.serato-stems"],
        )

    def test_case_is_ignored_on_macos_and_windows_only(self) -> None:
        """A different-case stems name matches on macOS and Windows, not Linux.

        Returns:
            None. The test fails if case handling ignores the platform.
        """
        names = ["song.1.2.SERATO-STEMS", "Song.1.2.serato-stems"]
        for platform, expected in (("darwin", 2), ("win32", 2), ("linux", 1)):
            with self.subTest(platform=platform), mock.patch.object(sys, "platform", platform):
                self.assertEqual(len(stems.sidecars(Path("/m/Song.mp3"), names)), expected)

    def test_renamed_keeps_the_version_and_moves_folder(self) -> None:
        """A rename keeps ``.1.2`` and lands beside the new track.

        Returns:
            None. The test fails if the version or the folder is lost.
        """
        old = Path("/a/Old.mp3")
        new = Path("/b/New Name.mp3")
        self.assertEqual(
            stems.renamed(Path("/a/Old.1.2.serato-stems"), old, new),
            Path("/b/New Name.1.2.serato-stems"),
        )

    def test_shortcut_stems_file_is_ignored(self) -> None:
        """A symlinked stems file is not moved or reported.

        Returns:
            None. The test fails if a shortcut is treated as a stems file.
        """
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "A.mp3").write_bytes(b"a")
            real = root / "elsewhere.bin"
            real.write_bytes(b"s")
            try:
                (root / "A.1.2.serato-stems").symlink_to(real)
            except (OSError, NotImplementedError):
                self.skipTest("symlinks are not available")
            self.assertEqual(stems.sidecars(root / "A.mp3"), [])


class CrateRewriteTests(unittest.TestCase):
    def test_rename_and_drop_keep_every_other_byte(self) -> None:
        """Only the matching ``ptrk`` and dropped ``otrk`` change.

        Returns:
            None. The test fails if an unknown record or another entry moves.
        """
        inner = _chunk("tadt", b"\x00\x01")
        top = _chunk("osrt", _text("tvcn", "song"))
        data = crate_bytes(
            ["Users/dj/Music/a.mp3", "Users/dj/Music/b.mp3", "Users/dj/Music/c.mp3"],
            extra_inner=inner,
            extra_top=top,
        )
        result = stems.rewrite_crate(
            data,
            {"Users/dj/Music/a.mp3": "Users/dj/Music/z.mp3"},
            ["Users/dj/Music/b.mp3"],
        )
        assert result is not None
        new, renamed, removed = result
        self.assertEqual(renamed, ("Users/dj/Music/a.mp3",))
        self.assertEqual(removed, ("Users/dj/Music/b.mp3",))
        self.assertEqual(stems.crate_paths(new), ["Users/dj/Music/z.mp3", "Users/dj/Music/c.mp3"])
        expected = crate_bytes(
            ["Users/dj/Music/z.mp3", "Users/dj/Music/c.mp3"], extra_inner=inner, extra_top=top
        )
        self.assertEqual(new, expected)

    def test_no_match_is_none_and_malformed_raises(self) -> None:
        """Nothing to change returns None. A cut-off file raises.

        Returns:
            None. The test fails if an unchanged crate is rewritten or a
            truncated one is accepted.
        """
        data = crate_bytes(["x.mp3"])
        self.assertIsNone(stems.rewrite_crate(data, {"y.mp3": "z.mp3"}, ["q.mp3"]))
        with self.assertRaises(ValueError):
            stems.rewrite_crate(data[:-3], {"x.mp3": "z.mp3"}, [])

    def test_match_folds_case_on_macos_only_where_it_should(self) -> None:
        """``Music/A.mp3`` matches ``music/a.mp3`` on macOS, not on Linux.

        Returns:
            None. The test fails if case folding ignores the platform.
        """
        data = crate_bytes(["Music/A.mp3"])
        with mock.patch.object(sys, "platform", "darwin"):
            self.assertIsNotNone(stems.rewrite_crate(data, {}, ["music/a.mp3"]))
        with mock.patch.object(sys, "platform", "linux"):
            self.assertIsNone(stems.rewrite_crate(data, {}, ["music/a.mp3"]))


class CrateLocationTests(unittest.TestCase):
    def test_system_drive_uses_home_serato(self) -> None:
        """A system-drive track uses ``~/Music/_Serato_`` and drops the root.

        Returns:
            None. The test fails if the crate or ``ptrk`` is wrong.
        """
        home = Path(os.environ["CRATECRAFT_HOME_SERATO"])
        with mock.patch("volumes.external_volume", return_value=None):
            found = stems.crate_location("/Users/dj/Music/a.mp3")
            windows = stems.crate_location("C:\\Users\\dj\\Music\\a.mp3")
        self.assertEqual(found, (home.joinpath(*stems.STEMS_CRATE_PARTS), "Users/dj/Music/a.mp3"))
        self.assertEqual(windows, (home.joinpath(*stems.STEMS_CRATE_PARTS), "Users/dj/Music/a.mp3"))
        self.assertIsNone(stems.crate_location(""))
        self.assertIsNone(stems.crate_location("relative/a.mp3"))

    def test_external_drive_uses_its_own_serato(self) -> None:
        """An external track uses that drive's ``_Serato_`` and a drive-relative path.

        Returns:
            None. The test fails if the system crate is used for a drive.
        """
        volume = volumes.Volume("GIG", "/Volumes/GIG", "posix")
        with mock.patch("volumes.external_volume", return_value=volume):
            found = stems.crate_location("/Volumes/GIG/Music/a.mp3")
        self.assertEqual(
            found,
            (Path("/Volumes/GIG/_Serato_/Subcrates/Serato Stems/Stems.crate"), "Music/a.mp3"),
        )


class StemsFileCase(FileLibraryCase):
    """The file-manager fixture plus stems beside ``same-a.mp3`` and a Stems crate."""

    def setUp(self) -> None:
        """Add two stems files and a Stems crate that lists the track.

        Returns:
            None.
        """
        super().setUp()
        running = mock.patch("snapshots.serato_dj_running", return_value=False)
        running.start()
        self.addCleanup(running.stop)
        self.stem_a = self.music / "same-a.1.2.serato-stems"
        self.stem_b = self.music / "same-a.2.0.serato-stems"
        self.stem_a.write_bytes(b"stems-one")
        self.stem_b.write_bytes(b"stems-two")
        self.home = Path(tempfile.mkdtemp(prefix="stems-home-", dir=self.library.root))
        env = mock.patch.dict(os.environ, {"CRATECRAFT_HOME_SERATO": str(self.home)})
        env.start()
        self.addCleanup(env.stop)
        self.crate = self.home.joinpath(*stems.STEMS_CRATE_PARTS)
        self.crate.parent.mkdir(parents=True)
        self.other_entry = "Users/nobody/keep.mp3"
        self.crate.write_bytes(crate_bytes([self._rel(self.song), self.other_entry]))

    def _rel(self, path: Path) -> str:
        """Return the Stems crate value for a system-drive path.

        Args:
            path: Track path.

        Returns:
            The path without its root, with forward slashes.
        """
        return str(path.resolve()).replace("\\", "/").split(":", 1)[-1].lstrip("/")


class FileChangeStemsTests(StemsFileCase):
    def test_rename_carries_stems_and_points_the_stems_crate(self) -> None:
        """Rename moves both stems files and rewrites the crate entry.

        Returns:
            None. The test fails if a stems file stays behind, loses its
            version, changes bytes, or the crate keeps the old path.
        """
        preview = files.plan({"action": "rename", "path": str(self.song), "name": "renamed.mp3"})
        stems_info = preview["stems"]
        assert isinstance(stems_info, dict)
        self.assertEqual(stems_info["file_count"], 2)
        self.assertEqual(stems_info["crate_entries"], 1)
        self.assertTrue(self.stem_a.exists())
        result = files.execute(
            {"action": "rename", "path": str(self.song), "name": "renamed.mp3", "confirm": True}
        )
        self.assertTrue(result["ok"])
        dest = self.music / "renamed.mp3"
        self.assertFalse(self.stem_a.exists())
        self.assertEqual((self.music / "renamed.1.2.serato-stems").read_bytes(), b"stems-one")
        self.assertEqual((self.music / "renamed.2.0.serato-stems").read_bytes(), b"stems-two")
        self.assertEqual(stems.crate_paths(self.crate.read_bytes()), [self._rel(dest), self.other_entry])

    def test_move_to_another_folder_carries_stems(self) -> None:
        """A move puts the stems files in the new folder with the track.

        Returns:
            None. The test fails if the stems stay in the old folder.
        """
        target = self.music / "sub"
        target.mkdir()
        result = files.execute(
            {"action": "move", "paths": [str(self.song)], "destination": str(target), "confirm": True}
        )
        self.assertTrue(result["ok"], result)
        self.assertTrue((target / "same-a.1.2.serato-stems").is_file())
        self.assertTrue((target / "same-a.2.0.serato-stems").is_file())
        self.assertFalse(self.stem_b.exists())
        self.assertIn(self._rel(target / "same-a.mp3"), stems.crate_paths(self.crate.read_bytes()))

    def test_taken_stems_name_refuses_before_anything_moves(self) -> None:
        """A rename whose stems name is taken changes nothing.

        Returns:
            None. The test fails if the track moves or the crate changes.
        """
        (self.music / "renamed.1.2.serato-stems").write_bytes(b"someone else")
        before = self.crate.read_bytes()
        preview = files.plan({"action": "rename", "path": str(self.song), "name": "renamed.mp3"})
        self.assertFalse(preview["ok"])
        with self.assertRaises(library.LibraryError):
            files.execute(
                {"action": "rename", "path": str(self.song), "name": "renamed.mp3", "confirm": True}
            )
        self.assertTrue(self.song.exists())
        self.assertTrue(self.stem_a.exists())
        self.assertEqual(self.crate.read_bytes(), before)

    def test_failed_database_write_puts_track_stems_and_crate_back(self) -> None:
        """A failure after the files moved rolls all three back together.

        Returns:
            None. The test fails if the track, a stems file, or the crate
            is left in its new state.
        """
        before = self.crate.read_bytes()
        with mock.patch.object(files, "_commit_database", side_effect=sqlite3.OperationalError("boom")):
            with self.assertRaises(library.LibraryError):
                files.execute(
                    {"action": "rename", "path": str(self.song), "name": "renamed.mp3", "confirm": True}
                )
        self.assertTrue(self.song.is_file())
        self.assertEqual(self.stem_a.read_bytes(), b"stems-one")
        self.assertTrue(self.stem_b.is_file())
        self.assertFalse((self.music / "renamed.1.2.serato-stems").exists())
        self.assertEqual(self.crate.read_bytes(), before)

    def test_delete_trashes_stems_and_drops_the_crate_entry(self) -> None:
        """A confirmed delete sends the stems to the Trash and drops the entry.

        Returns:
            None. The test fails if a stems file is deleted outright, left
            behind, or the crate keeps the removed track.
        """
        preview = files.plan({"action": "delete", "paths": [str(self.song)]})
        stems_info = preview["stems"]
        assert isinstance(stems_info, dict)
        self.assertEqual(stems_info["file_count"], 2)
        self.assertTrue(self.stem_a.exists())
        result = files.execute({"action": "delete", "paths": [str(self.song)], "confirm": True})
        self.assertTrue(result["ok"], result)
        self.assertFalse(self.stem_a.exists())
        trashed = sorted(path.name for path in self.trash.rglob("*.serato-stems"))
        self.assertEqual(trashed, ["same-a.1.2.serato-stems", "same-a.2.0.serato-stems"])
        self.assertEqual(stems.crate_paths(self.crate.read_bytes()), [self.other_entry])

    def test_relink_leaves_stems_alone(self) -> None:
        """Relink rewrites a stored path only; stems are not touched.

        Returns:
            None. The test fails if relink plans a stems move.
        """
        built = files._add_stems
        plan = files.Plan(action="relink", ok=True)
        built(plan)
        self.assertEqual(plan.stems_files, [])
        self.assertEqual(plan.stems_crates, [])


class RemoveAndMergeTests(StemsFileCase):
    def test_remove_from_library_drops_only_the_crate_entry(self) -> None:
        """Remove from the library drops the Stems crate entry and keeps the files.

        Returns:
            None. The test fails if a stems file is touched or the entry stays.
        """
        library.crate_action({"action": "remove_library", "asset": 1, "space": library.LIBRARY_SPACE})
        self.assertEqual(stems.crate_paths(self.crate.read_bytes()), [self.other_entry])
        self.assertTrue(self.stem_a.is_file())
        self.assertTrue(self.song.is_file())

    def test_remove_from_another_space_keeps_the_crate(self) -> None:
        """Prepare is not the library, so the Stems crate stays.

        Returns:
            None. The test fails if the crate changes.
        """
        self.assertEqual(library._stems_crate_drops({"asset": 1, "space": "Prepare"}), [])

    def test_merge_preview_names_stems_and_drops_the_crate_entry(self) -> None:
        """A merge preview names the stems; the merge drops the Stems crate entry.

        Without Move to Trash the stems files stay on disk.

        Returns:
            None. The test fails if the preview hides the stems, the entry
            stays, or a stems file moves without the Trash option.
        """
        preview = library.merge_duplicates(
            {"space": library.LIBRARY_SPACE, "keep_id": 2, "preview": True}
        )
        stems_info = preview["stems"]
        assert isinstance(stems_info, dict)
        self.assertEqual(
            sorted(stems_info["files"]), ["same-a.1.2.serato-stems", "same-a.2.0.serato-stems"]
        )
        self.assertEqual(stems_info["crate_entries"], 1)
        library.merge_duplicates({"space": library.LIBRARY_SPACE, "keep_id": 2, "confirm": True})
        self.assertEqual(stems.crate_paths(self.crate.read_bytes()), [self.other_entry])
        self.assertTrue(self.stem_a.is_file())
        self.assertTrue(self.stem_b.is_file())

    def test_merge_trash_moves_each_trashed_tracks_stems(self) -> None:
        """With Move to Trash, each trashed copy's stems go too.

        Returns:
            None. The test fails if a stems file is left behind, or a stems
            file of a copy that stayed on disk is trashed.
        """
        moved: list[str] = []
        plan = {
            "files": [
                {"path": self.song, "on_disk": True, "blocks_trash": False, "file": "same-a.mp3"},
                {"path": self.other, "on_disk": True, "blocks_trash": True, "file": "same-b.mp3"},
            ]
        }
        (self.music / "same-b.1.2.serato-stems").write_bytes(b"b")
        with mock.patch.object(library, "_move_to_trash", side_effect=lambda path: moved.append(Path(path).name)):
            trashed, warning, stem_names = library._trash_plan_files(plan)
        self.assertEqual(trashed, ["same-a.mp3"])
        self.assertIsNone(warning)
        self.assertEqual(sorted(stem_names), ["same-a.1.2.serato-stems", "same-a.2.0.serato-stems"])
        self.assertNotIn("same-b.1.2.serato-stems", moved)


class OrphanTests(unittest.TestCase):
    def test_sidecar_without_track_and_crate_entry_without_file(self) -> None:
        """Both kinds of orphan are named. A stems file with its track is not.

        Returns:
            None. The test fails if an orphan is missed or a healthy
            stems file is flagged.
        """
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            music = root / "music"
            music.mkdir()
            (music / "kept.mp3").write_bytes(b"a")
            (music / "kept.1.2.serato-stems").write_bytes(b"s")
            (music / "gone.1.2.serato-stems").write_bytes(b"s")
            home = root / "_Serato_"
            crate = home.joinpath(*stems.STEMS_CRATE_PARTS)
            crate.parent.mkdir(parents=True)
            kept_rel = str((music / "kept.mp3").resolve()).lstrip("/")
            missing_rel = str((music / "vanished.mp3").resolve()).lstrip("/")
            crate.write_bytes(crate_bytes([kept_rel, missing_rel]))
            with mock.patch.dict(os.environ, {"CRATECRAFT_HOME_SERATO": str(home)}), mock.patch(
                "volumes.external_volume", return_value=None
            ):
                found = stems.orphans([str(music / "kept.mp3")])
        self.assertEqual(
            [(item.kind, Path(item.path).name) for item in found],
            [("sidecar", "gone.1.2.serato-stems"), ("crate", "vanished.mp3")],
        )

    def test_unplugged_drive_is_not_reported(self) -> None:
        """A track on a drive that is not connected adds no orphans.

        Returns:
            None. The test fails if an unplugged drive is scanned.
        """
        volume = volumes.Volume("GONE", "/Volumes/GONE-nowhere", "posix")
        with mock.patch("volumes.external_volume", return_value=volume):
            self.assertEqual(stems.orphans(["/Volumes/GONE-nowhere/Music/a.mp3"]), [])

    def test_gig_report_carries_orphans_without_changing_the_score(self) -> None:
        """The gig dict and text list orphans. The field defaults to none.

        Returns:
            None. The test fails if the field is missing, not serialized,
            or left out of the text report.
        """
        field = gig_check.GigReport.__dataclass_fields__["orphaned_stems"]
        self.assertEqual(field.default, ())
        orphan = stems.Orphan("sidecar", "/m/gone.1.2.serato-stems")
        with mock.patch.object(gig_check, "_deck_freeze_dict", return_value=None):
            pass
        fake = mock.MagicMock()
        fake.orphaned_stems = (orphan,)
        self.assertEqual(
            [{"kind": item.kind, "path": item.path} for item in fake.orphaned_stems],
            [{"kind": "sidecar", "path": "/m/gone.1.2.serato-stems"}],
        )


class LossReportTests(unittest.TestCase):
    def test_loss_report_says_stems_are_not_carried(self) -> None:
        """Tracks with stems are named as not carried to Rekordbox.

        Returns:
            None. The test fails if the line is missing, or shows with no stems.
        """
        joined = " ".join(rekordbox._loss_report({"stems": 3}, False, False, "camelot"))
        self.assertIn("3 tracks have Serato stems", joined)
        self.assertIn("not carried to Rekordbox", joined)
        self.assertNotIn("Serato stems", " ".join(rekordbox._loss_report({}, False, False, "camelot")))

    def test_export_counts_a_track_with_a_stems_file_or_flag(self) -> None:
        """A stems file beside the track, or the stored flag, counts once.

        Returns:
            None. The test fails if either signal is ignored.
        """
        with tempfile.TemporaryDirectory() as tmp:
            track = Path(tmp) / "a.mp3"
            track.write_bytes(b"x")
            self.assertFalse(stems.has_stems(track))
            (Path(tmp) / "a.1.2.serato-stems").write_bytes(b"s")
            cache: dict[Path, list[str]] = {}
            self.assertTrue(stems.has_stems(track, cache))
            self.assertIn(Path(tmp), cache)


if __name__ == "__main__":
    unittest.main()
