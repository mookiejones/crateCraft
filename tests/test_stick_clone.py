"""Clone a gig USB to a second USB, or copy selected crates (#644)."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import stick_clone
from library import LibraryError
from tests.test_untrusted_input import _crate, _database_v2
from tests.test_usb_playlist_drift import build_pdb


def _tree_stamp(root: Path) -> list[tuple[str, int, int]]:
    """Relative path, size, and mtime for every regular file under ``root``."""
    rows: list[tuple[str, int, int]] = []
    for dirpath, dirnames, filenames in os.walk(root):
        kept: list[str] = []
        for name in dirnames:
            child = os.path.join(dirpath, name)
            if not os.path.islink(child):
                kept.append(name)
        dirnames[:] = kept
        for name in filenames:
            path = Path(dirpath) / name
            if path.is_symlink() or not path.is_file():
                continue
            stat = path.stat()
            rows.append((path.relative_to(root).as_posix(), stat.st_size, stat.st_mtime_ns))
    return sorted(rows)


def _serato_stick(root: Path, *, crate: str = "Gig", track: str = "Music/track.mp3") -> Path:
    """Synthetic Serato stick with one crate, database V2, and a track."""
    serato = root / "_Serato_"
    crates = serato / "Subcrates"
    crates.mkdir(parents=True)
    (crates / f"{crate}.crate").write_bytes(_crate([track]))
    (serato / "database V2").write_bytes(_database_v2([track]))
    music = root / "Music"
    music.mkdir()
    (root / track).write_bytes(b"ID3audio-cues-stay")
    return root


def _rekordbox_stick(root: Path) -> Path:
    """Synthetic rekordbox stick with one playlist and one track."""
    rekordbox = root / "PIONEER" / "rekordbox"
    rekordbox.mkdir(parents=True)
    contents = root / "Contents"
    contents.mkdir()
    (contents / "track.mp3").write_bytes(b"ID3rbx")
    (rekordbox / "export.pdb").write_bytes(
        build_pdb([("Openers", ["/Contents/track.mp3"])])
    )
    anlz = root / "PIONEER" / "USBANLZ"
    anlz.mkdir(parents=True)
    (anlz / "ANLZ0000.DAT").write_bytes(b"grid")
    return root


class StickCloneTests(unittest.TestCase):
    """Clone, selective copy, refusals, verify rollback, and undo."""

    def setUp(self) -> None:
        self._config = tempfile.TemporaryDirectory()
        self.addCleanup(self._config.cleanup)
        self._config_patch = mock.patch(
            "app_config.config_dir", return_value=Path(self._config.name)
        )
        self._config_patch.start()
        self.addCleanup(self._config_patch.stop)
        self._apps = mock.patch("stick_clone._require_apps")
        self._apps.start()
        self.addCleanup(self._apps.stop)

    def _previewed_apply(
        self,
        source: Path,
        dest: Path,
        *,
        mode: str = "clone",
        crates: list[str] | None = None,
        playlists: list[str] | None = None,
        confirm_different: bool = False,
    ) -> dict[str, object]:
        preview = stick_clone.preview(
            str(source),
            str(dest),
            mode=mode,
            crates=crates,
            playlists=playlists,
        )
        return stick_clone.apply(
            str(source),
            str(dest),
            mode=mode,
            crates=crates,
            playlists=playlists,
            confirm=True,
            fingerprint=preview["fingerprint"],
            confirm_different=confirm_different or preview.get("different_library") is True,
        )

    def _separate_disks(self) -> mock.MagicMock:
        """Treat source and dest as different disks inside one temp tree."""

        def _dev(path: Path) -> int:
            text = str(path)
            if "source" in text:
                return 1
            return 2

        return mock.patch("stick_clone._device_id", side_effect=_dev)

    def test_full_clone_verifies_and_leaves_source_alone(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            source = _serato_stick(Path(raw) / "source")
            dest = Path(raw) / "dest"
            dest.mkdir()
            before = _tree_stamp(source)
            with self._separate_disks():
                preview = stick_clone.preview(str(source), str(dest), mode="clone")
                self.assertTrue(preview["preview"])
                self.assertFalse((dest / "Music" / "track.mp3").exists())
                report = self._previewed_apply(source, dest, mode="clone")
            self.assertTrue(report["written"])
            self.assertTrue(report["verified"])
            self.assertGreater(int(report["copied"]), 0)
            self.assertEqual(
                (dest / "Music" / "track.mp3").read_bytes(), b"ID3audio-cues-stay"
            )
            self.assertTrue((dest / "_Serato_" / "database V2").is_file())
            self.assertEqual(_tree_stamp(source), before)
            self.assertTrue(report["snapshot_id"])

    def test_selective_copy_keeps_crate_and_track(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            source = Path(raw) / "source"
            _serato_stick(source, crate="Gig", track="Music/keep.mp3")
            other = source / "_Serato_" / "Subcrates" / "Other.crate"
            other.write_bytes(_crate(["Music/skip.mp3"]))
            (source / "Music" / "skip.mp3").write_bytes(b"skip-me")
            dest = Path(raw) / "dest"
            dest.mkdir()
            before = _tree_stamp(source)
            with self._separate_disks():
                report = self._previewed_apply(
                    source, dest, mode="copy", crates=["Gig"]
                )
            self.assertTrue(report["verified"])
            self.assertTrue((dest / "Music" / "keep.mp3").is_file())
            self.assertFalse((dest / "Music" / "skip.mp3").exists())
            self.assertTrue((dest / "_Serato_" / "Subcrates" / "Gig.crate").is_file())
            self.assertFalse((dest / "_Serato_" / "Subcrates" / "Other.crate").exists())
            self.assertEqual(_tree_stamp(source), before)

    def test_selective_playlist_copy_from_rekordbox_stick(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            source = _rekordbox_stick(Path(raw) / "source")
            dest = Path(raw) / "dest"
            dest.mkdir()
            before = _tree_stamp(source)
            with self._separate_disks():
                listed = stick_clone.listing(str(source))
                names = [row["name"] for row in listed["playlists"]]
                self.assertIn("Openers", names)
                report = self._previewed_apply(
                    source, dest, mode="copy", playlists=["Openers"]
                )
            self.assertTrue(report["verified"])
            self.assertEqual((dest / "Contents" / "track.mp3").read_bytes(), b"ID3rbx")
            self.assertTrue((dest / "PIONEER" / "USBANLZ" / "ANLZ0000.DAT").is_file())
            self.assertTrue((dest / "PIONEER" / "rekordbox" / "export.pdb").is_file())
            self.assertEqual(_tree_stamp(source), before)

    def test_casefolded_playlist_path_copies_the_real_file(self) -> None:
        """macOS opens Contents/track.mp3 as contents/track.mp3; keep the disk spelling."""
        with tempfile.TemporaryDirectory() as raw:
            source = _rekordbox_stick(Path(raw) / "source")
            dest = Path(raw) / "dest"
            dest.mkdir()
            real_is_file = stick_clone._is_file

            def case_insensitive(path: Path) -> bool:
                if real_is_file(path):
                    return True
                try:
                    rel = path.relative_to(source)
                except ValueError:
                    return False
                current = source
                for part in rel.parts:
                    try:
                        names = os.listdir(current)
                    except OSError:
                        return False
                    match = next(
                        (name for name in names if name.casefold() == part.casefold()),
                        None,
                    )
                    if match is None:
                        return False
                    current = current / match
                return real_is_file(current)

            with mock.patch.object(stick_clone, "_is_file", side_effect=case_insensitive):
                resolved = stick_clone._rel_on_stick(source, "/contents/track.mp3")
                self.assertEqual(resolved, "Contents/track.mp3")
                with self._separate_disks():
                    report = self._previewed_apply(
                        source, dest, mode="copy", playlists=["Openers"]
                    )
            self.assertTrue(report["verified"])
            self.assertEqual((dest / "Contents" / "track.mp3").read_bytes(), b"ID3rbx")

    def test_different_library_needs_confirm_and_snapshots(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            source = _serato_stick(Path(raw) / "source", crate="Gig")
            dest = _serato_stick(Path(raw) / "dest", crate="Other", track="Music/other.mp3")
            marker = dest / "keep-me.txt"
            marker.write_text("previous", encoding="utf-8")
            with self._separate_disks():
                preview = stick_clone.preview(str(source), str(dest), mode="clone")
                self.assertTrue(preview["different_library"])
                self.assertTrue(preview["needs_confirm"])
                refused = stick_clone.apply(
                    str(source), str(dest), mode="clone", confirm=False
                )
                self.assertTrue(refused["preview"])
                self.assertEqual(marker.read_text(encoding="utf-8"), "previous")
                with self.assertRaisesRegex(LibraryError, "different library"):
                    stick_clone.apply(
                        str(source),
                        str(dest),
                        mode="clone",
                        confirm=True,
                        fingerprint=preview["fingerprint"],
                    )
                self.assertEqual(marker.read_text(encoding="utf-8"), "previous")
                report = self._previewed_apply(
                    source, dest, mode="clone", confirm_different=True
                )
            self.assertTrue(report["verified"])
            snap = Path(self._config.name) / "stick-clone-snapshots" / str(report["snapshot_id"])
            self.assertTrue((snap / "files" / "keep-me.txt").is_file())

    def test_not_enough_free_space_writes_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            source = _serato_stick(Path(raw) / "source")
            dest = Path(raw) / "dest"
            dest.mkdir()
            with self._separate_disks(), mock.patch(
                "stick_clone.shutil.disk_usage", return_value=mock.Mock(free=0)
            ):
                preview = stick_clone.preview(str(source), str(dest), mode="clone")
                self.assertTrue(preview.get("free_bytes") == 0)
                with self.assertRaisesRegex(LibraryError, "free space"):
                    stick_clone.apply(
                        str(source),
                        str(dest),
                        mode="clone",
                        confirm=True,
                        fingerprint=preview["fingerprint"],
                    )
            self.assertFalse((dest / "Music" / "track.mp3").exists())

    def test_failed_verify_puts_previous_target_back(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            source = _serato_stick(Path(raw) / "source")
            dest = Path(raw) / "dest"
            dest.mkdir()
            previous = dest / "old.txt"
            previous.write_text("keep", encoding="utf-8")
            before = _tree_stamp(dest)

            def _fail(*_args: object, **_kwargs: object) -> str:
                return "failed"

            with self._separate_disks(), mock.patch(
                "stick_clone._publish_one", side_effect=_fail
            ):
                with self.assertRaisesRegex(LibraryError, "put back"):
                    self._previewed_apply(source, dest, mode="clone")
            self.assertEqual(previous.read_text(encoding="utf-8"), "keep")
            self.assertFalse((dest / "Music" / "track.mp3").exists())
            self.assertEqual(_tree_stamp(dest), before)

    def test_source_and_archive_and_same_stick_are_refused(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            source = _serato_stick(Path(raw) / "source")
            dest = Path(raw) / "dest"
            dest.mkdir()
            with self._separate_disks():
                with self.assertRaisesRegex(LibraryError, "source stick"):
                    stick_clone.preview(str(source), str(source), mode="clone")
            with mock.patch("stick_clone._role_for", return_value="archive"):
                with self._separate_disks():
                    with self.assertRaisesRegex(LibraryError, "archive"):
                        stick_clone.preview(str(source), str(dest), mode="clone")
            self.assertFalse((dest / "Music").exists())

    def test_undo_restores_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            source = _serato_stick(Path(raw) / "source")
            dest = Path(raw) / "dest"
            dest.mkdir()
            marker = dest / "old.txt"
            marker.write_text("before", encoding="utf-8")
            with self._separate_disks():
                report = self._previewed_apply(source, dest, mode="clone")
                self.assertTrue((dest / "Music" / "track.mp3").is_file())
                undone = stick_clone.undo(
                    str(dest), report["snapshot_id"], confirm=True
                )
            self.assertTrue(undone["verified"])
            self.assertEqual(marker.read_text(encoding="utf-8"), "before")
            self.assertFalse((dest / "Music" / "track.mp3").exists())

    def test_rewrite_replaces_source_prefix(self) -> None:
        source = Path("/Volumes/SOURCE")
        dest = Path("/Volumes/DEST")
        data = "file /Volumes/SOURCE/Music/a.mp3".encode("utf-8")
        rewritten = stick_clone.rewrite_paths(data, source, dest)
        self.assertIn(b"/Volumes/DEST/Music/a.mp3", rewritten)
        self.assertNotIn(b"/Volumes/SOURCE/", rewritten)

    def test_laptop_library_stamp_is_checked(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            source = _serato_stick(Path(raw) / "source")
            dest = Path(raw) / "dest"
            dest.mkdir()
            library_dir = Path(raw) / "library"
            library_dir.mkdir()
            master = library_dir / "master.sqlite"
            master.write_bytes(b"library")
            with self._separate_disks(), mock.patch(
                "library.MASTER", master
            ):
                before = master.read_bytes()
                self._previewed_apply(source, dest, mode="clone")
                self.assertEqual(master.read_bytes(), before)


class StickCloneApiTests(unittest.TestCase):
    """HTTP contract for stick clone."""

    from tests.test_server import ApiTests as _ServerApiTests

    setUp = _ServerApiTests.setUp
    tearDown = _ServerApiTests.tearDown
    request = _ServerApiTests.request

    def test_get_and_post_preview(self) -> None:
        import urllib.parse

        source = _serato_stick(self.library.root / "source")
        dest_dir = tempfile.TemporaryDirectory()
        self.addCleanup(dest_dir.cleanup)
        dest = Path(dest_dir.name) / "dest"
        dest.mkdir()
        source_q = urllib.parse.quote(str(source), safe="")
        dest_q = urllib.parse.quote(str(dest), safe="")

        def _dev(path: Path) -> int:
            return 1 if "source" in str(path) else 2

        with mock.patch("stick_clone._device_id", side_effect=_dev), mock.patch(
            "app_config.config_dir", return_value=self.library.root / "cfg"
        ):
            (self.library.root / "cfg").mkdir(exist_ok=True)
            status, body = self.request(f"/api/stick-clone?source={source_q}")
            self.assertEqual(status, 200)
            assert isinstance(body, dict)
            self.assertTrue(body["preview"])
            status, body = self.request(
                "/api/stick-clone",
                {
                    "action": "preview",
                    "source": str(source),
                    "dest": str(dest),
                    "mode": "clone",
                },
            )
        self.assertEqual(status, 200)
        assert isinstance(body, dict)
        self.assertTrue(body["preview"])
        self.assertFalse(body["written"])
        self.assertFalse((dest / "Music" / "track.mp3").exists())

    def test_docs_name_the_route(self) -> None:
        root = Path(__file__).resolve().parents[1]
        architecture = (root / "docs" / "architecture.md").read_text(encoding="utf-8")
        agents = (root / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("`/api/stick-clone`", architecture)
        self.assertIn("`/api/stick-clone`", agents)
        self.assertIn("stick_clone.py", agents)


class StickCloneSafetyTests(StickCloneTests):
    """Symlinks, preview confirm, and undo extras."""

    def test_symlinked_target_folder_does_not_write_outside(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            source = _serato_stick(Path(raw) / "source")
            dest = Path(raw) / "dest"
            dest.mkdir()
            outside = Path(raw) / "outside"
            outside.mkdir()
            (dest / "Music").symlink_to(outside)
            with self._separate_disks():
                with self.assertRaisesRegex(LibraryError, "shortcut"):
                    self._previewed_apply(source, dest, mode="clone")
            self.assertFalse((outside / "track.mp3").exists())
            self.assertTrue((dest / "Music").is_symlink())

    def test_broken_partial_symlink_does_not_write_outside(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            source = _serato_stick(Path(raw) / "source")
            dest = Path(raw) / "dest"
            music = dest / "Music"
            music.mkdir(parents=True)
            outside = Path(raw) / "outside-track.mp3"
            partial = music / "track.mp3.cratecraft-partial"
            partial.symlink_to(outside)
            with self._separate_disks():
                with self.assertRaisesRegex(LibraryError, "shortcut"):
                    self._previewed_apply(source, dest, mode="clone")
            self.assertFalse(outside.exists())
            self.assertTrue(partial.is_symlink())

    def test_write_without_preview_fingerprint_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            source = _serato_stick(Path(raw) / "source")
            dest = Path(raw) / "dest"
            dest.mkdir()
            with self._separate_disks():
                with self.assertRaisesRegex(LibraryError, "Confirm"):
                    stick_clone.apply(
                        str(source), str(dest), mode="clone", confirm=True
                    )
            self.assertFalse((dest / "Music" / "track.mp3").exists())

    def test_undo_keeps_a_file_added_after_the_clone(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            source = _serato_stick(Path(raw) / "source")
            dest = Path(raw) / "dest"
            dest.mkdir()
            with self._separate_disks():
                report = self._previewed_apply(source, dest, mode="clone")
                notes = dest / "Notes.txt"
                notes.write_text("later", encoding="utf-8")
                preview = stick_clone.undo(
                    str(dest), report["snapshot_id"], confirm=False
                )
                self.assertIn("Notes.txt", preview["extra_files"])
                with self.assertRaisesRegex(LibraryError, "added after"):
                    stick_clone.undo(
                        str(dest), report["snapshot_id"], confirm=True
                    )
                self.assertEqual(notes.read_text(encoding="utf-8"), "later")
                undone = stick_clone.undo(
                    str(dest),
                    report["snapshot_id"],
                    confirm=True,
                    confirm_extra=True,
                )
            self.assertTrue(undone["verified"])
            self.assertEqual(notes.read_text(encoding="utf-8"), "later")
            self.assertFalse((dest / "Music" / "track.mp3").exists())

    def test_undo_refuses_archive_and_laptop_library(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            source = _serato_stick(Path(raw) / "source")
            dest = Path(raw) / "dest"
            dest.mkdir()
            with self._separate_disks():
                report = self._previewed_apply(source, dest, mode="clone")
            with mock.patch("stick_clone._role_for", return_value="archive"):
                with self.assertRaisesRegex(LibraryError, "archive"):
                    stick_clone.undo(
                        str(dest), report["snapshot_id"], confirm=True
                    )
            self.assertTrue((dest / "Music" / "track.mp3").is_file())

    def test_partial_playlist_copy_leaves_the_source_playlist_database(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            source = _rekordbox_stick(Path(raw) / "source")
            pdb = source / "PIONEER" / "rekordbox" / "export.pdb"
            pdb.write_bytes(
                build_pdb(
                    [
                        ("Openers", ["/Contents/track.mp3"]),
                        ("Closers", ["/Contents/other.mp3"]),
                    ]
                )
            )
            (source / "Contents" / "other.mp3").write_bytes(b"other")
            dest = Path(raw) / "dest"
            dest.mkdir()
            with self._separate_disks():
                report = self._previewed_apply(
                    source, dest, mode="copy", playlists=["Openers"]
                )
            self.assertTrue(report["verified"])
            self.assertTrue((dest / "Contents" / "track.mp3").is_file())
            self.assertFalse((dest / "Contents" / "other.mp3").exists())
            self.assertFalse((dest / "PIONEER" / "rekordbox" / "export.pdb").exists())

    def test_clone_reuses_an_existing_case_spelling(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            source = _serato_stick(Path(raw) / "source")
            dest = Path(raw) / "dest"
            music = dest / "music"
            music.mkdir(parents=True)
            (music / "TRACK.MP3").write_bytes(b"old")
            with self._separate_disks():
                self._previewed_apply(source, dest, mode="clone")
            names = sorted(path.name for path in dest.iterdir())
            self.assertEqual(names.count("Music") + names.count("music"), 1)

    def test_failed_readback_removes_the_published_file(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            source = _serato_stick(Path(raw) / "source")
            dest = Path(raw) / "dest"
            dest.mkdir()
            real_publish = stick_clone._publish_one

            def publish_then_corrupt(
                source_file: Path,
                dest_file: Path,
                **kwargs: object,
            ) -> str:
                result = real_publish(source_file, dest_file, **kwargs)
                if dest_file.name == "Gig.crate" and dest_file.is_file():
                    dest_file.write_bytes(b"corrupted")
                    return "failed"
                return result

            with self._separate_disks(), mock.patch(
                "stick_clone._publish_one", side_effect=publish_then_corrupt
            ):
                with self.assertRaisesRegex(LibraryError, "put back"):
                    self._previewed_apply(source, dest, mode="clone")
            self.assertFalse((dest / "_Serato_" / "Subcrates" / "Gig.crate").exists())
            self.assertFalse((dest / "Music" / "track.mp3").exists())

    def test_undo_removes_clone_when_target_folder_case_differs(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            source = _serato_stick(Path(raw) / "source")
            dest = Path(raw) / "dest"
            (dest / "music").mkdir(parents=True)
            (dest / "_serato_").mkdir()
            with self._separate_disks():
                report = self._previewed_apply(source, dest, mode="clone")
                preview = stick_clone.undo(
                    str(dest), report["snapshot_id"], confirm=False
                )
                extras = [str(item) for item in preview.get("extra_files") or []]
                self.assertFalse(any(item.casefold().endswith("track.mp3") for item in extras))
                undone = stick_clone.undo(
                    str(dest), report["snapshot_id"], confirm=True
                )
            self.assertTrue(undone["verified"])
            leftover = [
                path
                for path in dest.rglob("*")
                if path.is_file() and path.name.casefold() in {"track.mp3", "gig.crate", "database v2"}
            ]
            self.assertEqual(leftover, [])

    def test_undo_keeps_a_later_file_that_differs_only_by_case(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            source = _serato_stick(Path(raw) / "source")
            dest = Path(raw) / "dest"
            dest.mkdir()
            with self._separate_disks():
                report = self._previewed_apply(source, dest, mode="clone")
                cloned = dest / "Music" / "track.mp3"
                later = dest / "Music" / "TRACK.MP3"
                if later.exists() and cloned.exists() and later.samefile(cloned):
                    self.skipTest("case-insensitive disk")
                later.write_bytes(b"dj-later")
                crate = dest / "_Serato_" / "Subcrates" / "gig.crate"
                crate.write_bytes(b"dj-crate")
                preview = stick_clone.undo(
                    str(dest), report["snapshot_id"], confirm=False
                )
                extras = [str(item) for item in preview.get("extra_files") or []]
                self.assertIn("Music/TRACK.MP3", extras)
                self.assertIn("_Serato_/Subcrates/gig.crate", extras)
                with self.assertRaisesRegex(LibraryError, "added after"):
                    stick_clone.undo(
                        str(dest), report["snapshot_id"], confirm=True
                    )
            self.assertEqual(later.read_bytes(), b"dj-later")
            self.assertEqual(crate.read_bytes(), b"dj-crate")

    def test_undo_keeps_a_later_file_that_differs_only_by_unicode_form(self) -> None:
        import unicodedata

        with tempfile.TemporaryDirectory() as raw:
            nfc = unicodedata.normalize("NFC", "café.mp3")
            nfd = unicodedata.normalize("NFD", "café.mp3")
            source = _serato_stick(Path(raw) / "source", track=f"Music/{nfc}")
            dest = Path(raw) / "dest"
            dest.mkdir()
            with self._separate_disks():
                report = self._previewed_apply(source, dest, mode="clone")
                cloned = dest / "Music" / nfc
                later = dest / "Music" / nfd
                if later.exists() and cloned.exists() and later.samefile(cloned):
                    self.skipTest("normalization-insensitive disk")
                later.write_bytes(b"dj-nfd")
                preview = stick_clone.undo(
                    str(dest), report["snapshot_id"], confirm=False
                )
                extras = [str(item) for item in preview.get("extra_files") or []]
                self.assertIn(f"Music/{nfd}", extras)
                with self.assertRaisesRegex(LibraryError, "added after"):
                    stick_clone.undo(
                        str(dest), report["snapshot_id"], confirm=True
                    )
            self.assertEqual(later.read_bytes(), b"dj-nfd")

    def test_undo_keeps_an_empty_folder_made_after_the_clone(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            source = _serato_stick(Path(raw) / "source")
            dest = Path(raw) / "dest"
            dest.mkdir()
            with self._separate_disks():
                report = self._previewed_apply(source, dest, mode="clone")
                later = dest / "DJ empty folder"
                later.mkdir()
                stick_clone.undo(
                    str(dest),
                    report["snapshot_id"],
                    confirm=True,
                )
            self.assertTrue(later.is_dir())


if __name__ == "__main__":
    unittest.main()
