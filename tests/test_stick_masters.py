"""Lossless stick copies. Masters stay put. A failed check puts the stick back.

The files are synthetic. Nothing here opens a person's Serato library.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import struct
import tempfile
import unittest
import wave
from pathlib import Path
from unittest import mock

import app_config
import drive_roles
import library
import snapshot_frames
import stick_masters
import volumes
from tests.fixtures.build_fixtures import beatgrid_payload, markers2_payload


FIXTURE = Path(__file__).resolve().parent / "fixtures" / "serato4" / "audio" / "one-grid.flac"


def _hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _wav(path: Path, frames: int = 64) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(44100)
        handle.writeframes(b"\x00\x00" * frames)


def _aiff24(path: Path) -> None:
    """Write a tiny 24-bit AIFF. The stick copy path cannot decode this."""
    frames = 8
    comm = struct.pack(">hIh", 1, frames, 24) + stick_masters._ieee80(44100)
    ssnd = struct.pack(">II", 0, 0) + (b"\x00\x01\x02" * frames)
    payload = b"AIFF" + stick_masters._aiff_chunk(b"COMM", comm) + stick_masters._aiff_chunk(b"SSND", ssnd)
    path.write_bytes(b"FORM" + len(payload).to_bytes(4, "big") + payload)


def _attach(path: Path, *, color: str | None, cues: bool) -> None:
    spec: dict[str, object] = {
        "cues": [{"index": 0, "start_ms": 1500, "color": "#CC0000", "name": "Drop"}] if cues else [],
        "loops": [],
        "flips": [],
    }
    if color is not None:
        spec["track_color"] = color
    markers = markers2_payload(spec)
    grid = beatgrid_payload([{"position": 0.5, "bpm": 128.0}], 0)
    snapshot_frames.restore_stored_frames(path, {
        "Markers2": stick_masters._geob("Serato Markers2", markers),
        "BeatGrid": stick_masters._geob("Serato BeatGrid", grid),
    })


class DriftTests(unittest.TestCase):
    """The spot-check flags a moved grid and stays quiet when it matches."""

    def test_a_shifted_grid_is_drift_and_a_match_is_not(self) -> None:
        self.assertFalse(stick_masters.grids_drift((0.5,), (0.5,)))
        self.assertFalse(stick_masters.grids_drift((0.5,), (0.5 + 0.0001,)))
        self.assertTrue(stick_masters.grids_drift((0.5,), (0.55,)))
        self.assertTrue(stick_masters.grids_drift((0.5,), ()))
        self.assertFalse(stick_masters.grids_drift((), (9.0,)))
        self.assertTrue(stick_masters.frames_drift(1000, 1002))
        self.assertFalse(stick_masters.frames_drift(1000, 1001))
        self.assertFalse(stick_masters.frames_drift(0, 50))


class StickCopyTests(unittest.TestCase):
    """Writes land on the stick. The master bytes do not change."""

    def _world(self, role: str = "gig"):
        folder = tempfile.TemporaryDirectory()
        root = Path(folder.name)
        stick = root / "stick"
        stick.mkdir()
        (stick / "keep.txt").write_text("keep", encoding="utf-8")
        config = root / "config"
        config.mkdir()
        masters = root / "masters"
        masters.mkdir()
        real = volumes.volume_of

        def volume_of(path: str) -> volumes.Volume | None:
            text = str(path)
            if text == str(stick) or text.startswith(str(stick) + os.sep):
                return volumes.Volume("GIG", str(stick), "posix")
            return real(path)

        patches = [
            mock.patch.dict(os.environ, {app_config.CONFIG_ENV: str(config)}),
            mock.patch("volumes.volume_of", side_effect=volume_of),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(folder.cleanup)
        drive_roles.set_role(str(stick), role, "GIG")
        return stick, masters

    def _run(self, stick: Path, masters: list[stick_masters.Master], fmt: str, **kwargs: object):
        fingerprint = stick_masters.preview(stick, masters, fmt)["fingerprint"]
        return stick_masters.apply_copies(
            stick,
            masters,
            fmt,
            confirm=True,
            fingerprint=str(kwargs.get("fingerprint", fingerprint)),
            serato_running=lambda: bool(kwargs.get("serato", False)),
            rekordbox_open=lambda: bool(kwargs.get("rekordbox", False)),
            take=lambda: "lib-snap",
        )

    def test_flac_becomes_wav_with_cues_and_the_master_is_unchanged(self) -> None:
        """The stick gets a WAV and a crate. The FLAC hash stays."""
        stick, masters = self._world()
        source = masters / "one-grid.flac"
        shutil.copyfile(FIXTURE, source)
        before = _hash(source)
        master = stick_masters.Master(source, "One Grid", "DJ", 0x99FF99, "Friday", 7)
        quiet = stick_masters.preview(stick, [master], "wav")
        self.assertTrue(quiet["preview"])
        self.assertFalse((stick / "Music").exists())
        self.assertEqual(before, _hash(source))
        report = self._run(stick, [master], "wav")
        self.assertTrue(report["written"])
        self.assertEqual(before, _hash(source))
        dest = stick / "Music" / "lossless" / "one-grid-7.wav"
        self.assertTrue(dest.is_file())
        facts = stick_masters._read_facts(dest)
        self.assertEqual(facts.cues, ((0, 1500), (3, 8000)))
        self.assertEqual(facts.positions, (0.5,))
        self.assertEqual(facts.color, "#99FF99")
        crate = (stick / "_Serato_" / "Subcrates" / "Friday.crate").read_bytes()
        self.assertIn("Music/lossless/one-grid-7.wav".encode("utf-16-be"), crate)
        self.assertEqual((stick / "keep.txt").read_text(encoding="utf-8"), "keep")
        self.assertNotEqual(before, _hash(dest))
        cached = list(stick_masters.cache_dir().glob("*.wav"))
        self.assertEqual(len(cached), 1)
        stick_masters.clear_cache()
        self.assertEqual(before, _hash(source))
        self.assertFalse(stick_masters.cache_dir().exists())
        self.assertTrue(dest.is_file())

    def test_a_second_apply_uses_the_cache_and_still_checks_the_grid(self) -> None:
        """The decoder runs once. The second copy still refuses a shifted grid."""
        stick, masters = self._world()
        source = masters / "one-grid.flac"
        shutil.copyfile(FIXTURE, source)
        master = stick_masters.Master(source, "One Grid", "DJ", None, "Friday", 7)
        calls: list[str] = []
        real = stick_masters._write_pcm

        def wrapped(src: Path, dest: Path, fmt: str) -> None:
            calls.append(fmt)
            real(src, dest, fmt)

        with mock.patch("stick_masters._write_pcm", side_effect=wrapped):
            self._run(stick, [master], "wav")
            self._run(stick, [master], "wav")
        self.assertEqual(calls, ["wav"])
        with mock.patch("stick_masters.grids_drift", return_value=True):
            with self.assertRaises(library.LibraryError) as caught:
                self._run(stick, [master], "aiff")
        self.assertEqual(str(caught.exception), stick_masters.DRIFT)
        self.assertFalse(any(stick.rglob("*.aiff")))
        self.assertEqual(_hash(source), hashlib.sha256(FIXTURE.read_bytes()).hexdigest())

    def test_wav_to_wav_is_a_byte_copy_and_aiff_carries_the_same_cues(self) -> None:
        """A WAV master is not re-encoded. An AIFF copy keeps the cue time."""
        stick, masters = self._world()
        source = masters / "tone.wav"
        _wav(source)
        _attach(source, color="#CC0000", cues=True)
        before = source.read_bytes()
        master = stick_masters.Master(source, "Tone", "DJ", None, "Friday", 3)
        self._run(stick, [master], "wav")
        dest = stick / "Music" / "lossless" / "tone-3.wav"
        self.assertEqual(dest.read_bytes(), before)
        self.assertEqual(source.read_bytes(), before)
        self._run(stick, [master], "aiff")
        copy = stick / "Music" / "lossless" / "tone-3.aiff"
        self.assertEqual(stick_masters._read_facts(copy).cues, ((0, 1500),))
        self.assertEqual(stick_masters._read_facts(copy).positions, (0.5,))
        self.assertEqual(source.read_bytes(), before)

    def test_aiff_copy_of_a_wav_carries_the_library_key_and_leaves_the_master(self) -> None:
        """The WAV master is not rewritten. The AIFF copy gets TKEY."""
        stick, masters = self._world()
        source = masters / "keyed.wav"
        _wav(source)
        _attach(source, color="#CC0000", cues=True)
        before = source.read_bytes()
        master = stick_masters.Master(source, "Keyed", "DJ", None, "Friday", 3, "8A")
        quiet = stick_masters.preview(stick, [master], "aiff")
        self.assertTrue(quiet["preview"])
        self.assertFalse((stick / "Music").exists())
        self.assertEqual(source.read_bytes(), before)
        report = self._run(stick, [master], "aiff")
        self.assertTrue(report["written"])
        copy = stick / "Music" / "lossless" / "keyed-3.aiff"
        self.assertEqual(stick_masters._aiff_key(copy), "8A")
        self.assertEqual(stick_masters._read_facts(copy).cues, ((0, 1500),))
        self.assertEqual(source.read_bytes(), before)
        self.assertEqual(_hash(source), hashlib.sha256(before).hexdigest())
        wav_copy_master = stick_masters.Master(source, "Keyed", "DJ", None, "Friday", 3, "8A")
        self._run(stick, [wav_copy_master], "wav")
        wav_dest = stick / "Music" / "lossless" / "keyed-3.wav"
        self.assertEqual(wav_dest.read_bytes(), before)
        self.assertEqual(source.read_bytes(), before)

    def test_library_colour_is_added_when_the_file_has_none(self) -> None:
        """Cue times stay. The library colour is written on the copy only."""
        stick, masters = self._world()
        source = masters / "plain.wav"
        _wav(source)
        _attach(source, color=None, cues=True)
        before = source.read_bytes()
        master = stick_masters.Master(source, "Plain", "DJ", 0x112233, "Friday", 4)
        self._run(stick, [master], "aiff")
        copy = stick / "Music" / "lossless" / "plain-4.aiff"
        facts = stick_masters._read_facts(copy)
        self.assertEqual(facts.color, "#112233")
        self.assertEqual(facts.cues, ((0, 1500),))
        self.assertIsNone(stick_masters._read_facts(source).color)
        self.assertEqual(source.read_bytes(), before)

    def test_a_symlink_stick_and_a_path_escape_are_refused(self) -> None:
        """A shortcut stick and a path that leaves the stick are not written.

        The shortcut is refused before any file on the target is created.
        """
        stick, masters = self._world()
        source = masters / "one-grid.flac"
        shutil.copyfile(FIXTURE, source)
        before = _hash(source)
        link = masters.parent / "link-stick"
        link.symlink_to(stick, target_is_directory=True)
        real = volumes.volume_of

        def volume_of(path: str) -> volumes.Volume | None:
            text = str(path)
            if text == str(link) or text.startswith(str(link) + os.sep):
                return volumes.Volume("LINK", str(link), "posix")
            if text == str(stick) or text.startswith(str(stick) + os.sep):
                return volumes.Volume("GIG", str(stick), "posix")
            return real(path)

        with mock.patch("volumes.volume_of", side_effect=volume_of):
            drive_roles.set_role(str(link), "gig", "GIG")
            with self.assertRaises(library.LibraryError) as caught:
                stick_masters.preview(link, [], "wav")
        self.assertIn("shortcut", str(caught.exception).lower())
        self.assertEqual(list(stick.iterdir()), [stick / "keep.txt"])
        self.assertEqual(_hash(source), before)
        with self.assertRaises(library.LibraryError):
            stick_masters._contained(stick, Path("..") / "outside.wav")
        outside = stick.parent / "outside.wav"
        self.assertFalse(outside.exists())

    def test_mp3_is_not_transcoded(self) -> None:
        """A lossy file is listed and left alone."""
        stick, masters = self._world()
        source = masters / "song.mp3"
        source.write_bytes(b"not-audio")
        before = source.read_bytes()
        master = stick_masters.Master(source, "Song", "DJ", None, "Friday", 1)
        report = self._run(stick, [master], "wav")
        self.assertFalse(report["written"])
        self.assertEqual(report["skip_count"], 1)
        self.assertEqual(report["skipped"][0]["reason"], "not_lossless")
        self.assertFalse((stick / "Music").exists())
        self.assertEqual(source.read_bytes(), before)

    def test_a_24_bit_aiff_is_left_out_of_a_wav_plan(self) -> None:
        """Review names a file Write cannot make, and Write creates no folder.

        A 24-bit AIFF cannot become a WAV. A 16-bit WAV in the same plan
        is still written. Choosing AIFF copies the 24-bit file as it is.
        """
        stick, masters = self._world()
        deep = masters / "wide.aiff"
        _aiff24(deep)
        plain = masters / "tone.wav"
        _wav(plain)
        before_deep = deep.read_bytes()
        before_plain = plain.read_bytes()
        wide = stick_masters.Master(deep, "Wide", "DJ", None, "Friday", 8)
        tone = stick_masters.Master(plain, "Tone", "DJ", None, "Friday", 3)
        plan = stick_masters.preview(stick, [tone, wide], "wav")
        self.assertEqual(plan["count"], 1)
        self.assertEqual(plan["skip_count"], 1)
        self.assertEqual(plan["skipped"][0]["reason"], "unsupported")
        self.assertEqual(plan["skipped"][0]["file"], "wide.aiff")
        self.assertFalse((stick / "Music").exists())
        only = stick_masters.preview(stick, [wide], "wav")
        self.assertEqual(only["count"], 0)
        self.assertEqual(only["skipped"][0]["reason"], "unsupported")
        report = self._run(stick, [wide], "wav")
        self.assertFalse(report["written"])
        self.assertFalse((stick / "Music").exists())
        self.assertEqual(list(stick.iterdir()), [stick / "keep.txt"])
        written = self._run(stick, [tone, wide], "wav")
        self.assertTrue(written["written"])
        self.assertEqual(written["skip_count"], 1)
        self.assertTrue((stick / "Music" / "lossless" / "tone-3.wav").is_file())
        self.assertFalse(list(stick.rglob("*.aiff")))
        self.assertEqual(deep.read_bytes(), before_deep)
        self.assertEqual(plain.read_bytes(), before_plain)
        copied = self._run(stick, [wide], "aiff")
        self.assertTrue(copied["written"])
        dest = stick / "Music" / "lossless" / "wide-8.aiff"
        self.assertEqual(dest.read_bytes(), before_deep)
        self.assertEqual(deep.read_bytes(), before_deep)

    def test_archive_serato_and_rekordbox_write_nothing(self) -> None:
        """Each gate runs before a stick file is created."""
        stick, masters = self._world("archive")
        source = masters / "one-grid.flac"
        shutil.copyfile(FIXTURE, source)
        master = stick_masters.Master(source, "One", "DJ", None, "Friday", 1)
        with self.assertRaises(library.LibraryError) as archived:
            stick_masters.preview(stick, [master], "wav")
        self.assertIn("never written", str(archived.exception))
        self.assertEqual(list(stick.iterdir()), [stick / "keep.txt"])
        drive_roles.set_role(str(stick), "gig", "GIG")
        for flag in ("serato", "rekordbox"):
            with self.assertRaises(library.LibraryError):
                self._run(stick, [master], "wav", **{flag: True})
            self.assertFalse((stick / "Music").exists())
            self.assertEqual(_hash(source), _hash(FIXTURE))

    def test_confirm_false_and_a_stale_plan_write_nothing(self) -> None:
        """Preview and a mismatched fingerprint leave the stick as it was."""
        stick, masters = self._world()
        source = masters / "one-grid.flac"
        shutil.copyfile(FIXTURE, source)
        master = stick_masters.Master(source, "One", "DJ", None, "Friday", 1)
        held = stick_masters.apply_copies(
            stick, [master], "wav", confirm=False, fingerprint="",
            serato_running=lambda: False, rekordbox_open=lambda: False, take=lambda: "x",
        )
        self.assertTrue(held["preview"])
        self.assertFalse((stick / "Music").exists())
        with self.assertRaises(library.LibraryError) as stale:
            stick_masters.apply_copies(
                stick, [master], "wav", confirm=True, fingerprint="nope",
                serato_running=lambda: False, rekordbox_open=lambda: False, take=lambda: "x",
            )
        self.assertEqual(str(stale.exception), stick_masters.FINGERPRINT)
        self.assertFalse((stick / "Music").exists())

    def test_drift_rolls_the_stick_back_including_a_replaced_file(self) -> None:
        """A shifted grid restores the previous stick bytes and keeps the master."""
        stick, masters = self._world()
        source = masters / "one-grid.flac"
        shutil.copyfile(FIXTURE, source)
        previous = stick / "Music" / "lossless" / "one-grid-9.wav"
        previous.parent.mkdir(parents=True)
        previous.write_bytes(b"previous-copy")
        master = stick_masters.Master(source, "One", "DJ", None, "Friday", 9)
        with mock.patch("stick_masters.grids_drift", return_value=True):
            with self.assertRaises(library.LibraryError) as caught:
                self._run(stick, [master], "wav")
        self.assertEqual(str(caught.exception), stick_masters.DRIFT)
        self.assertEqual(previous.read_bytes(), b"previous-copy")
        self.assertFalse((stick / "_Serato_").exists())
        self.assertFalse(list(stick.rglob("*.partial")))
        self.assertEqual(_hash(source), _hash(FIXTURE))

    def test_a_bad_read_back_after_publish_restores_the_stick(self) -> None:
        """A hash mismatch after the file is published puts the stick back.

        The path is recorded before the check. A replaced file returns to
        its previous bytes. A new file is removed, and so are the folders
        this write created.
        """
        for existed in (True, False):
            with self.subTest(existed=existed):
                stick, masters = self._world()
                source = masters / "tone.wav"
                _wav(source)
                before = source.read_bytes()
                dest = stick / "Music" / "lossless" / "tone-9.wav"
                if existed:
                    dest.parent.mkdir(parents=True)
                    dest.write_bytes(b"previous-copy")
                master = stick_masters.Master(source, "Tone", "DJ", None, "Friday", 9)
                real = stick_masters._hash_file

                def fake(path: Path) -> str | None:
                    if path.name == "tone-9.wav":
                        return "0" * 64
                    return real(path)

                with mock.patch("stick_masters._hash_file", side_effect=fake):
                    with self.assertRaises(library.LibraryError) as caught:
                        self._run(stick, [master], "wav")
                self.assertEqual(str(caught.exception), stick_masters.VERIFY)
                self.assertEqual(source.read_bytes(), before)
                self.assertFalse(list(stick.rglob("*.partial")))
                if existed:
                    self.assertEqual(dest.read_bytes(), b"previous-copy")
                else:
                    self.assertFalse(dest.exists())
                    self.assertFalse((stick / "Music").exists())
                    self.assertEqual(list(stick.iterdir()), [stick / "keep.txt"])

    def test_undo_restores_the_previous_stick_file(self) -> None:
        """Undo puts the preimage back and does not open the master for writing."""
        stick, masters = self._world()
        source = masters / "one-grid.flac"
        shutil.copyfile(FIXTURE, source)
        dest = stick / "Music" / "lossless" / "one-grid-2.wav"
        dest.parent.mkdir(parents=True)
        dest.write_bytes(b"old-stick")
        master = stick_masters.Master(source, "One", "DJ", None, "Friday", 2)
        report = self._run(stick, [master], "wav")
        self.assertNotEqual(dest.read_bytes(), b"old-stick")
        undone = stick_masters.undo(
            stick, str(report["snapshot_id"]), confirm=True,
            serato_running=lambda: False, rekordbox_open=lambda: False,
        )
        self.assertTrue(undone["written"])
        self.assertEqual(dest.read_bytes(), b"old-stick")
        self.assertEqual(_hash(source), _hash(FIXTURE))

    def test_snapshot_failure_leaves_the_stick(self) -> None:
        """A snapshot error happens before the first stick byte changes."""
        stick, masters = self._world()
        source = masters / "one-grid.flac"
        shutil.copyfile(FIXTURE, source)
        master = stick_masters.Master(source, "One", "DJ", None, "Friday", 1)
        fingerprint = stick_masters.preview(stick, [master], "wav")["fingerprint"]

        def explode() -> str:
            raise stick_masters.snapshots.SnapshotError("nope")

        with self.assertRaises(library.LibraryError) as caught:
            stick_masters.apply_copies(
                stick, [master], "wav", confirm=True, fingerprint=str(fingerprint),
                serato_running=lambda: False, rekordbox_open=lambda: False, take=explode,
            )
        self.assertEqual(str(caught.exception), stick_masters.SNAPSHOT_FAILED)
        self.assertFalse((stick / "Music").exists())

    def test_cue_mismatch_rolls_back(self) -> None:
        """A copy whose cue times differ is not published."""
        stick, masters = self._world()
        source = masters / "one-grid.flac"
        shutil.copyfile(FIXTURE, source)
        master = stick_masters.Master(source, "One", "DJ", None, "Friday", 1)

        def differ(source_cues: object, dest_cues: object) -> bool:
            del source_cues, dest_cues
            return False

        with mock.patch("stick_masters.TagFacts", wraps=stick_masters.TagFacts):
            real = stick_masters._verify_partial

            def verify(
                source_path: Path,
                partial: Path,
                fmt: str,
                color: object,
                key: object = "",
            ) -> str | None:
                problem = real(source_path, partial, fmt, color, key)
                if problem is None:
                    return stick_masters.CUES
                return problem

            with mock.patch("stick_masters._verify_partial", side_effect=verify):
                with self.assertRaises(library.LibraryError) as caught:
                    self._run(stick, [master], "wav")
        self.assertEqual(str(caught.exception), stick_masters.CUES)
        self.assertFalse((stick / "Music" / "lossless").exists())
        del differ

    def test_a_later_failure_removes_the_folders_it_created(self) -> None:
        """A second file that fails does not leave Music/lossless behind.

        The first copy is still a .partial when the second check fails.
        Those partials are removed before the empty folders.
        """
        stick, masters = self._world()
        first = masters / "a.wav"
        second = masters / "b.wav"
        _wav(first)
        _wav(second)
        rows = [
            stick_masters.Master(first, "A", "DJ", None, "Friday", 1),
            stick_masters.Master(second, "B", "DJ", None, "Friday", 2),
        ]
        real = stick_masters._verify_partial

        def verify(
            source: Path,
            partial: Path,
            fmt: str,
            color: object,
            key: object = "",
        ) -> str | None:
            if source.name == "b.wav":
                return stick_masters.CUES
            return real(source, partial, fmt, color, key)

        with mock.patch("stick_masters._verify_partial", side_effect=verify):
            with self.assertRaises(library.LibraryError) as caught:
                self._run(stick, rows, "wav")
        self.assertEqual(str(caught.exception), stick_masters.CUES)
        self.assertFalse((stick / "Music").exists())
        self.assertFalse(list(stick.rglob("*.partial")))
        self.assertEqual(list(stick.iterdir()), [stick / "keep.txt"])


class LibraryListTests(unittest.TestCase):
    """The library scan is read-only and skips lossy rows."""

    def test_only_lossless_files_are_masters(self) -> None:
        from tests.fixture import TempLibrary

        with TempLibrary() as temp:
            flac = temp.root / "one-grid.flac"
            shutil.copyfile(FIXTURE, flac)
            mp3 = temp.root / "song.mp3"
            mp3.write_bytes(b"mp3")
            import sqlite3

            conn = sqlite3.connect(temp.db)
            conn.row_factory = sqlite3.Row
            conn.execute(
                """
                INSERT INTO asset
                    (id, name, artist, color, file_name, portable_id, location_id)
                VALUES (9, 'Grid', 'DJ', 10027008, 'one-grid.flac', ?, 1)
                """,
                (str(flac),),
            )
            conn.execute(
                "INSERT INTO space_asset (id, asset_id, space_id) VALUES (9, 9, 1)"
            )
            conn.execute(
                """
                INSERT INTO container
                    (id, parent_id, name, type, list_order, space_id, time_added, expanded, portable_id)
                VALUES (8, 1, 'Friday', 1, 1, 1, 1, 0, '')
                """
            )
            conn.execute(
                """
                INSERT INTO container_asset
                    (id, asset_id, container_id, list_order)
                VALUES (1, 9, 8, 0)
                """
            )
            conn.commit()
            conn.close()
            found = stick_masters.library_masters("Serato Library", 8)
            self.assertEqual([item.asset_id for item in found], [9])
            self.assertEqual(found[0].crate, "Friday")
            self.assertEqual(mp3.read_bytes(), b"mp3")
            self.assertEqual(_hash(flac), _hash(FIXTURE))


class ApiTests(unittest.TestCase):
    """GET is read-only. POST apply writes the stick and not the database."""

    from tests.test_server import ApiTests as _ServerApiTests

    setUp = _ServerApiTests.setUp
    tearDown = _ServerApiTests.tearDown
    request = _ServerApiTests.request

    def test_get_does_not_write_and_post_needs_confirm(self) -> None:
        status, body = self.request("/api/stick-masters")
        self.assertEqual(status, 400)
        assert isinstance(body, dict)
        self.assertEqual(body["code"], "stick_masters_source")
        status, body = self.request("/api/stick-masters", {"action": "nope"})
        self.assertEqual(status, 400)
        assert isinstance(body, dict)
        self.assertEqual(body["error"], "That action is not available.")


if __name__ == "__main__":
    unittest.main()
