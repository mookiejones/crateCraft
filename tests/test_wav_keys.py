"""WAV keys travel in rekordbox XML. Masters stay unchanged.

The cases build a temporary library and tiny WAV or MP3 files. They do
not open a person's Serato library and they do not run rekordbox.
"""

from __future__ import annotations

import hashlib
import unittest
import wave
from pathlib import Path
from xml.etree import ElementTree

import library
import rekordbox
from library import LibraryError
from tests.fixture import TempLibrary, open_database


def _tiny_wav(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(44100)
        handle.writeframes(b"\x00\x00" * 32)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class WavPathTests(unittest.TestCase):
    """Suffix checks cover Windows and macOS spellings."""

    def test_wav_suffixes_on_windows_and_macos_paths(self) -> None:
        self.assertTrue(rekordbox.wav_path(r"C:\Music\Track.WAV"))
        self.assertTrue(rekordbox.wav_path(r"D:\crate\tone.wave"))
        self.assertTrue(rekordbox.wav_path("/Users/dj/Music/Track.wav"))
        self.assertTrue(rekordbox.wav_path("/Volumes/GIG/tone.WAVE"))
        self.assertFalse(rekordbox.wav_path("/Users/dj/Music/Track.mp3"))
        self.assertFalse(rekordbox.wav_path(r"C:\Music\Track.aiff"))
        self.assertFalse(rekordbox.wav_path(""))


class WavXmlExportTests(unittest.TestCase):
    """WAV keys are written in Tonality. The loss report names that path."""

    def test_wav_with_a_key_is_in_the_xml_and_the_file_is_unchanged(self) -> None:
        with TempLibrary() as temp:
            audio = temp.root / "Music" / "booth.wav"
            _tiny_wav(audio)
            before = _sha(audio)
            with open_database(temp.db) as conn:
                conn.execute(
                    """
                    UPDATE asset
                    SET name = 'Booth', key = '8A', portable_id = ?, file_name = 'booth.wav'
                    WHERE id = 1
                    """,
                    (str(audio),),
                )
            xml, report = rekordbox.export_rekordbox("Serato Library", None, key_notation="asis")
            parsed = rekordbox.parse_rekordbox(xml)
            tracks = parsed["tracks"]
            assert isinstance(tracks, list)
            booth = next(track for track in tracks if track["name"] == "Booth")
            self.assertEqual(booth["key"], "8A")
            document = ElementTree.fromstring(xml.encode("utf-8"))
            row = next(
                item
                for item in document.find("COLLECTION").findall("TRACK")
                if item.get("Name") == "Booth"
            )
            self.assertEqual(row.get("Tonality"), "8A")
            text = " ".join(report)
            self.assertIn("1 WAV tracks: key comes from the XML, not the file tag.", text)
            self.assertIn("WAV files are not rewritten", text)
            self.assertNotIn("file tag will be read", text)
            self.assertEqual(_sha(audio), before)

    def test_mp3_with_a_key_does_not_add_the_wav_line(self) -> None:
        with TempLibrary() as temp:
            xml, report = rekordbox.export_rekordbox("Serato Library", None, key_notation="asis")
            parsed = rekordbox.parse_rekordbox(xml)
            tracks = parsed["tracks"]
            assert isinstance(tracks, list)
            self.assertTrue(any(track["key"] == "1A" for track in tracks))
            text = " ".join(report)
            self.assertNotIn("WAV tracks: key comes from the XML", text)
            self.assertTrue(xml.startswith("<?xml"))

    def test_wav_without_a_key_does_not_add_the_line(self) -> None:
        with TempLibrary() as temp:
            audio = temp.root / "Music" / "silent.wav"
            _tiny_wav(audio)
            with open_database(temp.db) as conn:
                conn.execute(
                    """
                    UPDATE asset
                    SET name = 'Silent', key = '', portable_id = ?, file_name = 'silent.wav'
                    WHERE id = 1
                    """,
                    (str(audio),),
                )
                conn.execute("UPDATE asset SET key = '' WHERE id = 2")
            _xml, report = rekordbox.export_rekordbox("Serato Library", None)
            self.assertNotIn("WAV tracks: key comes from the XML", " ".join(report))

    def test_windows_portable_id_still_counts_as_wav(self) -> None:
        with TempLibrary() as temp:
            audio = temp.root / "Music" / "win.wav"
            _tiny_wav(audio)
            stored = r"C:\Users\dj\Music\win.wav"
            with open_database(temp.db) as conn:
                conn.execute(
                    """
                    UPDATE asset
                    SET name = 'Win', key = '9A', portable_id = ?, file_name = 'win.wav'
                    WHERE id = 1
                    """,
                    (stored,),
                )
            # The stored Windows path is not on this disk. The suffix still
            # marks the track as WAV, and Tonality still carries the key.
            xml, report = rekordbox.export_rekordbox("Serato Library", None, key_notation="asis")
            parsed = rekordbox.parse_rekordbox(xml)
            tracks = parsed["tracks"]
            assert isinstance(tracks, list)
            win = next(track for track in tracks if track["name"] == "Win")
            self.assertEqual(win["key"], "9A")
            self.assertIn("WAV tracks: key comes from the XML, not the file tag.", " ".join(report))

    def test_macos_path_and_wave_suffix_carry_the_key(self) -> None:
        with TempLibrary() as temp:
            audio = temp.root / "Users" / "dj" / "Music" / "club.wave"
            _tiny_wav(audio)
            before = audio.read_bytes()
            with open_database(temp.db) as conn:
                conn.execute(
                    """
                    UPDATE asset
                    SET name = 'Club', key = 'Am', portable_id = ?, file_name = 'club.wave'
                    WHERE id = 1
                    """,
                    (str(audio),),
                )
            xml, report = rekordbox.export_rekordbox(
                "Serato Library", None, key_notation="classical"
            )
            parsed = rekordbox.parse_rekordbox(xml)
            tracks = parsed["tracks"]
            assert isinstance(tracks, list)
            club = next(track for track in tracks if track["name"] == "Club")
            self.assertEqual(club["key"], "Am")
            self.assertIn("1 WAV tracks: key comes from the XML, not the file tag.", " ".join(report))
            self.assertEqual(audio.read_bytes(), before)

    def test_empty_library_has_no_wav_line(self) -> None:
        with TempLibrary() as temp:
            with open_database(temp.db) as conn:
                conn.execute("DELETE FROM container_asset")
                conn.execute("DELETE FROM space_asset")
                conn.execute("DELETE FROM asset")
            xml, report = rekordbox.export_rekordbox("Serato Library", None)
            parsed = rekordbox.parse_rekordbox(xml)
            tracks = parsed["tracks"]
            assert isinstance(tracks, list)
            self.assertEqual(tracks, [])
            self.assertNotIn("WAV tracks: key comes from the XML", " ".join(report))

    def test_missing_library_does_not_write_xml(self) -> None:
        with TempLibrary() as temp:
            missing = temp.root / "gone" / "master.sqlite"
            previous = library.MASTER
            library.MASTER = missing
            try:
                with self.assertRaises(LibraryError):
                    rekordbox.export_rekordbox("Serato Library", None)
            finally:
                library.MASTER = previous
            self.assertFalse(missing.exists())

    def test_serato5_style_wav_still_writes_tonality(self) -> None:
        """A WAV whose grid has many markers still carries the library key."""
        with TempLibrary() as temp:
            audio = temp.root / "Music" / "flex.wav"
            _tiny_wav(audio)
            before = _sha(audio)
            with open_database(temp.db) as conn:
                conn.execute(
                    """
                    UPDATE asset
                    SET name = 'Flex', key = '5A', portable_id = ?, file_name = 'flex.wav'
                    WHERE id = 1
                    """,
                    (str(audio),),
                )
            xml, report = rekordbox.export_rekordbox("Serato Library", None, key_notation="asis")
            parsed = rekordbox.parse_rekordbox(xml)
            tracks = parsed["tracks"]
            assert isinstance(tracks, list)
            flex = next(track for track in tracks if track["name"] == "Flex")
            self.assertEqual(flex["key"], "5A")
            self.assertIn("WAV tracks: key comes from the XML", " ".join(report))
            self.assertEqual(_sha(audio), before)
