"""Provenance for carried BPM, key, and cues (#532).

The cases use a temporary library and a synthetic rekordbox collection.
They do not open a real Serato database, a real rekordbox library, or a
real audio file.
"""

from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
import wave
from contextlib import closing
from pathlib import Path
from unittest import mock
from xml.sax.saxutils import escape

import carried_tags
import library
import rekordbox
import tags
from tests.fixture import TempLibrary, open_database
from tests.test_auto_cues import _mp3
from tests.test_library_health import _add_track

SPACE = library.LIBRARY_SPACE


def _set_track(
    db: Path,
    asset_id: int,
    *,
    name: str | None = None,
    artist: str | None = None,
    bpm: float | None = None,
    key: str | None = None,
    length_ms: int | None = None,
    portable: str | None = None,
    clear_bpm: bool = False,
    clear_key: bool = False,
) -> None:
    """Update one fixture row."""
    with closing(sqlite3.connect(db)) as conn:
        if name is not None:
            conn.execute("UPDATE asset SET name = ? WHERE id = ?", (name, asset_id))
        if artist is not None:
            conn.execute("UPDATE asset SET artist = ? WHERE id = ?", (artist, asset_id))
        if clear_bpm:
            conn.execute("UPDATE asset SET bpm = NULL WHERE id = ?", (asset_id,))
        elif bpm is not None:
            conn.execute("UPDATE asset SET bpm = ? WHERE id = ?", (bpm, asset_id))
        if clear_key:
            conn.execute("UPDATE asset SET key = NULL WHERE id = ?", (asset_id,))
        elif key is not None:
            conn.execute("UPDATE asset SET key = ? WHERE id = ?", (key, asset_id))
        if length_ms is not None:
            conn.execute("UPDATE asset SET length_ms = ? WHERE id = ?", (length_ms, asset_id))
        if portable is not None:
            conn.execute(
                "UPDATE asset SET portable_id = ?, file_name = ? WHERE id = ?",
                (portable, Path(portable).name, asset_id),
            )
        conn.commit()


def _row(db: Path, asset_id: int) -> sqlite3.Row:
    """Return bpm, key, and key_value for one asset."""
    with closing(sqlite3.connect(db)) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT bpm, key, key_value FROM asset WHERE id = ?",
            (asset_id,),
        ).fetchone()
    assert row is not None
    return row


def _wav(path: Path) -> None:
    """Write a short silent WAV. The bytes start with RIFF."""
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(8000)
        handle.writeframes(b"\x00\x00" * 80)


def _collection(
    folder: Path,
    tracks: list[dict[str, object]],
    name: str = "rekordbox.xml",
) -> Path:
    """Write a synthetic DJ_PLAYLISTS collection."""
    parts = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<DJ_PLAYLISTS Version="1.0.0">',
        f'<COLLECTION Entries="{len(tracks)}">',
    ]
    for index, track in enumerate(tracks, start=1):
        location = rekordbox.location_uri(str(track["path"]))
        marks = track.get("marks") or []
        mark_xml = "".join(
            (
                f'<POSITION_MARK Name="{escape(str(mark.get("name") or ""))}" '
                f'Type="0" Start="{mark["start"]}" Num="{mark["num"]}" '
                f'Red="255" Green="0" Blue="0"/>'
            )
            for mark in marks  # type: ignore[union-attr]
        )
        parts.append(
            "<TRACK "
            f'TrackID="{index}" '
            f'Name="{escape(str(track.get("name") or ""))}" '
            f'Artist="{escape(str(track.get("artist") or ""))}" '
            f'AverageBpm="{escape(str(track.get("bpm") or ""))}" '
            f'Tonality="{escape(str(track.get("key") or ""))}" '
            f'TotalTime="{escape(str(track.get("length") or ""))}" '
            f'Location="{escape(location)}">'
            f"{mark_xml}</TRACK>"
        )
    parts.append("</COLLECTION></DJ_PLAYLISTS>")
    path = folder / name
    path.write_text("\n".join(parts), encoding="utf-8")
    return path


class MatchMethodTests(unittest.TestCase):
    """Path, path tail, and artist + title + length."""

    def test_path_from_location_reads_mac_and_windows_uris(self) -> None:
        """A Location URI becomes a filesystem path on both platforms."""
        self.assertEqual(
            carried_tags.path_from_location("file://localhost/Users/dj/Music/a.mp3"),
            "/Users/dj/Music/a.mp3",
        )
        self.assertEqual(
            carried_tags.path_from_location("file://localhost/C:/Users/dj/a.mp3"),
            "C:/Users/dj/a.mp3",
        )
        self.assertEqual(
            carried_tags.path_tail("/Users/dj/Music/Night Drive.mp3"),
            carried_tags.path_tail("C:/Users/dj/Music/Night Drive.mp3"),
        )

    def test_match_prefers_path_then_tail_then_weak(self) -> None:
        """The first unique method wins. An ambiguous key falls through."""
        source = carried_tags._SourceTrack({
            "location": "/Volumes/Music/gig/night.mp3",
            "name": "Night Drive",
            "artist": "Ada",
            "bpm": "128",
            "key": "8A",
            "length": "180",
            "marks": [],
        })
        index = carried_tags._index_source([source])
        hit = carried_tags.match_source(
            "/Volumes/Music/gig/night.mp3", "Night Drive", "Ada", 180000, index
        )
        self.assertIsNotNone(hit)
        assert hit is not None
        self.assertEqual(hit[1], carried_tags.METHOD_PATH)
        tail = carried_tags.match_source(
            "/Users/dj/gig/night.mp3", "Night Drive", "Ada", 180000, index
        )
        self.assertIsNotNone(tail)
        assert tail is not None
        self.assertEqual(tail[1], carried_tags.METHOD_TAIL)
        weak = carried_tags.match_source(
            "/other/place/song.mp3", "Night Drive", "Ada", 180400, index
        )
        self.assertIsNotNone(weak)
        assert weak is not None
        self.assertEqual(weak[1], carried_tags.METHOD_WEAK)

    def test_ambiguous_path_tail_does_not_match(self) -> None:
        """Two source rows with the same tail are not a path-tail match."""
        first = carried_tags._SourceTrack({
            "location": "/a/gig/night.mp3",
            "name": "One",
            "artist": "Ada",
            "bpm": "120",
            "key": "8A",
            "length": "180",
            "marks": [],
        })
        second = carried_tags._SourceTrack({
            "location": "/b/gig/night.mp3",
            "name": "Two",
            "artist": "Bea",
            "bpm": "124",
            "key": "9A",
            "length": "200",
            "marks": [],
        })
        index = carried_tags._index_source([first, second])
        hit = carried_tags.match_source("/c/gig/night.mp3", "Other", "Zed", 90000, index)
        self.assertIsNone(hit)


class CarryFillTests(unittest.TestCase):
    """Scan, apply, weak matches, restore, and the loss-report lines."""

    def setUp(self) -> None:
        """Point settings at a temporary folder."""
        self._config = tempfile.TemporaryDirectory()
        self._home = tempfile.TemporaryDirectory()
        self._env = mock.patch.dict(
            os.environ,
            {"CRATECRAFT_CONFIG_DIR": str(Path(self._config.name).resolve())},
        )
        self._env.start()
        self.home = Path(self._home.name).resolve()
        self._home_env = mock.patch.dict(os.environ, {"HOME": str(self.home), "USERPROFILE": str(self.home)})
        self._home_env.start()

    def tearDown(self) -> None:
        """Drop the temporary folders."""
        self._home_env.stop()
        self._env.stop()
        self._config.cleanup()
        self._home.cleanup()

    def _ready(self, temp: TempLibrary) -> tuple[Path, Path]:
        """Blank BPM and key on track 1, with a local audio file."""
        audio = temp.root / "Music" / "same-a.mp3"
        audio.parent.mkdir(parents=True, exist_ok=True)
        _mp3(audio, grid=None, cues=[])
        _set_track(
            temp.db,
            1,
            name="Night Drive",
            artist="Ada",
            clear_bpm=True,
            clear_key=True,
            length_ms=180000,
            portable=str(audio),
        )
        collection = _collection(
            self.home,
            [{
                "path": str(audio),
                "name": "Night Drive",
                "artist": "Ada",
                "bpm": "128",
                "key": "8A",
                "length": "180",
                "marks": [{"num": 0, "start": "1.5", "name": "Intro"}],
            }],
        )
        return audio, collection

    def test_scan_records_path_match_and_writes_nothing(self) -> None:
        """A path match lists filled-from lines. The library stays."""
        with TempLibrary() as temp:
            audio, collection = self._ready(temp)
            before = temp.db.read_bytes()
            report = carried_tags.scan(SPACE, str(collection), home=str(self.home))
            self.assertFalse(report["written"])
            self.assertEqual(len(report["tracks"]), 1)
            row = report["tracks"][0]
            self.assertEqual(row["method"], "path")
            self.assertFalse(row["weak"])
            joined = " ".join(report["lines"])
            self.assertIn("filled from rekordbox.xml (path)", joined)
            self.assertIn("Night Drive bpm 128", joined)
            self.assertIn("Night Drive key 8A", joined)
            self.assertIn("Night Drive cues 1 cues", joined)
            self.assertEqual(temp.db.read_bytes(), before)
            self.assertEqual(_row(temp.db, 1)["bpm"], None)
            self.assertFalse(carried_tags.store_path().exists())
            self.assertEqual(tags.read_serato_tags(str(audio))["cues"], [])

    def test_path_tail_match_when_the_folder_moved(self) -> None:
        """A moved folder still matches on the last two path components."""
        with TempLibrary() as temp:
            audio, _collection_path = self._ready(temp)
            moved = self.home / "old" / "Music" / "same-a.mp3"
            collection = _collection(
                self.home,
                [{
                    "path": str(moved),
                    "name": "Night Drive",
                    "artist": "Ada",
                    "bpm": "128",
                    "key": "8A",
                    "length": "180",
                    "marks": [],
                }],
            )
            report = carried_tags.scan(SPACE, str(collection), home=str(self.home))
            self.assertEqual(report["tracks"][0]["method"], "path_tail")
            self.assertIn("path tail", " ".join(report["lines"]))
            self.assertTrue(audio.is_file())

    def test_weak_match_is_labelled_and_not_applied_silently(self) -> None:
        """Artist + title + length is listed as weak and skipped on apply."""
        with TempLibrary() as temp:
            audio, _ignored = self._ready(temp)
            other = self.home / "elsewhere" / "copy.mp3"
            collection = _collection(
                self.home,
                [{
                    "path": str(other),
                    "name": "Night Drive",
                    "artist": "Ada",
                    "bpm": "128",
                    "key": "8A",
                    "length": "180",
                    "marks": [],
                }],
            )
            report = carried_tags.scan(SPACE, str(collection), home=str(self.home))
            row = report["tracks"][0]
            self.assertEqual(row["method"], "artist_title_length")
            self.assertTrue(row["weak"])
            self.assertIn("weak match", " ".join(report["lines"]))
            with mock.patch("snapshots.serato_dj_running", return_value=False):
                silent = carried_tags.apply(
                    SPACE,
                    str(collection),
                    [1],
                    include_weak=False,
                    home=str(self.home),
                    rekordbox_open=lambda: False,
                )
            self.assertFalse(silent["written"])
            self.assertIsNone(_row(temp.db, 1)["bpm"])
            with mock.patch("snapshots.serato_dj_running", return_value=False):
                accepted = carried_tags.apply(
                    SPACE,
                    str(collection),
                    [1],
                    include_weak=True,
                    home=str(self.home),
                    rekordbox_open=lambda: False,
                )
            self.assertTrue(accepted["written"])
            self.assertEqual(carried_tags._bpm_text(_row(temp.db, 1)["bpm"]), "128")
            self.assertEqual(_row(temp.db, 1)["key"], "8A")
            stored = carried_tags.stored_report(SPACE)
            self.assertEqual(stored["tracks"][0]["method"], "artist_title_length")
            self.assertTrue(audio.is_file())

    def test_apply_fills_blanks_and_leaves_existing_values(self) -> None:
        """A track that already has BPM keeps it. Blank key is filled."""
        with TempLibrary() as temp:
            audio, collection = self._ready(temp)
            _set_track(temp.db, 1, bpm=120)
            with mock.patch("snapshots.serato_dj_running", return_value=False):
                result = carried_tags.apply(
                    SPACE,
                    str(collection),
                    [1],
                    home=str(self.home),
                    rekordbox_open=lambda: False,
                )
            self.assertTrue(result["written"])
            row = _row(temp.db, 1)
            self.assertEqual(carried_tags._bpm_text(row["bpm"]), "120")
            self.assertEqual(row["key"], "8A")
            self.assertEqual(row["key_value"], library.serato_key_type("8A"))
            cues = tags.read_serato_tags(str(audio))["cues"]
            self.assertEqual(cues[0]["start_ms"], 1500)
            stored = carried_tags._records()["1"]
            fields = stored["fields"]
            self.assertNotIn("bpm", fields)
            self.assertEqual(fields["key"]["method"], "path")
            self.assertEqual(fields["key"]["source"], "rekordbox.xml")

    def test_apply_without_confirm_writes_nothing(self) -> None:
        """POST apply without confirm is a preview."""
        with TempLibrary() as temp:
            _audio, collection = self._ready(temp)
            result = carried_tags.action({
                "action": "apply",
                "confirm": False,
                "space": SPACE,
                "collection": str(collection),
                "ids": [1],
            })
            self.assertFalse(result["written"])
            self.assertTrue(result["preview"])
            self.assertIsNone(_row(temp.db, 1)["bpm"])

    def test_restore_undoes_only_filled_values(self) -> None:
        """Restore clears the filled key and leaves a hand-entered BPM."""
        with TempLibrary() as temp:
            _audio, collection = self._ready(temp)
            _set_track(temp.db, 1, bpm=99)
            with mock.patch("snapshots.serato_dj_running", return_value=False):
                carried_tags.apply(
                    SPACE,
                    str(collection),
                    [1],
                    home=str(self.home),
                    rekordbox_open=lambda: False,
                )
                _set_track(temp.db, 2, bpm=140, key="5A")
                restored = carried_tags.restore(
                    SPACE,
                    [1],
                    rekordbox_open=lambda: False,
                )
            self.assertTrue(restored["written"])
            row = _row(temp.db, 1)
            self.assertEqual(carried_tags._bpm_text(row["bpm"]), "99")
            self.assertIn(row["key"], (None, ""))
            other = _row(temp.db, 2)
            self.assertEqual(carried_tags._bpm_text(other["bpm"]), "140")
            self.assertEqual(other["key"], "5A")
            audio = Path(str(temp.root / "Music" / "same-a.mp3"))
            self.assertEqual(tags.read_serato_tags(str(audio))["cues"], [])

    def test_restore_leaves_a_value_the_dj_changed(self) -> None:
        """A filled key the DJ edited afterwards is not put back."""
        with TempLibrary() as temp:
            _audio, collection = self._ready(temp)
            with mock.patch("snapshots.serato_dj_running", return_value=False):
                carried_tags.apply(
                    SPACE,
                    str(collection),
                    [1],
                    home=str(self.home),
                    rekordbox_open=lambda: False,
                )
            _set_track(temp.db, 1, key="9A")
            stored = carried_tags.stored_report(SPACE)
            track = stored["tracks"][0]
            self.assertIn("key", track["changed"])
            with mock.patch("snapshots.serato_dj_running", return_value=False):
                carried_tags.restore(SPACE, [1], rekordbox_open=lambda: False)
            self.assertEqual(_row(temp.db, 1)["key"], "9A")

    def test_rekordbox_open_refuses_the_write(self) -> None:
        """Apply writes nothing while rekordbox is open."""
        with TempLibrary() as temp:
            _audio, collection = self._ready(temp)
            with mock.patch("snapshots.serato_dj_running", return_value=False):
                with self.assertRaises(library.LibraryError) as caught:
                    carried_tags.apply(
                        SPACE,
                        str(collection),
                        [1],
                        home=str(self.home),
                        rekordbox_open=lambda: True,
                    )
            self.assertEqual(caught.exception.status, 409)
            self.assertIsNone(_row(temp.db, 1)["bpm"])

    def test_collection_outside_home_is_refused(self) -> None:
        """A collection outside the user folder is not read."""
        with tempfile.TemporaryDirectory() as outside:
            path = Path(outside) / "rekordbox.xml"
            path.write_text("<DJ_PLAYLISTS Version='1.0.0'></DJ_PLAYLISTS>", encoding="utf-8")
            with TempLibrary():
                with self.assertRaises(library.LibraryError) as caught:
                    carried_tags.scan(SPACE, str(path), home=str(self.home))
            self.assertEqual(caught.exception.status, 400)

    def test_missing_library_is_an_error(self) -> None:
        """A missing master.sqlite is not an empty fill list."""
        missing = self.home / "no-library" / "master.sqlite"
        old = library.MASTER
        library.MASTER = missing
        try:
            with self.assertRaises(library.LibraryError) as caught:
                carried_tags.stored_report(SPACE)
            self.assertEqual(caught.exception.status, 404)
        finally:
            library.MASTER = old

    def test_empty_space_lists_nothing(self) -> None:
        """A space with no tracks checks zero and writes nothing."""
        with TempLibrary() as temp:
            with open_database(temp.db) as conn:
                conn.execute("DELETE FROM space_asset")
                conn.commit()
            collection = _collection(self.home, [])
            report = carried_tags.scan(SPACE, str(collection), home=str(self.home))
            self.assertEqual(report["checked"], 0)
            self.assertEqual(report["tracks"], [])
            self.assertFalse(report["written"])

    def test_export_loss_report_names_filled_values(self) -> None:
        """The Rekordbox loss report says filled from the collection."""
        with TempLibrary() as temp:
            _audio, collection = self._ready(temp)
            with mock.patch("snapshots.serato_dj_running", return_value=False):
                carried_tags.apply(
                    SPACE,
                    str(collection),
                    [1],
                    home=str(self.home),
                    rekordbox_open=lambda: False,
                )
            lines = carried_tags.export_lines(SPACE)
            joined = " ".join(lines)
            self.assertIn("filled from rekordbox.xml (path)", joined)
            report = rekordbox._loss_report({}, True, False, "asis", filled_lines=lines)
            self.assertTrue(any("filled from rekordbox.xml" in line for line in report))

    def test_scan_does_not_branch_on_serato_generation(self) -> None:
        """The match rule is the same for a Serato 4 or Serato 5 library."""
        with TempLibrary() as temp:
            _audio, collection = self._ready(temp)
            first = carried_tags.scan(SPACE, str(collection), home=str(self.home))
            second = carried_tags.scan(SPACE, str(collection), home=str(self.home))
            self.assertEqual(first["tracks"][0]["method"], second["tracks"][0]["method"])
            self.assertEqual(first["lines"], second["lines"])
            source = Path(carried_tags.__file__).read_text(encoding="utf-8")
            self.assertNotIn("serato5", source)
            self.assertNotIn("Serato 5", source)

    def test_wav_cues_are_skipped_and_the_file_stays(self) -> None:
        """A WAV is not given cues. Apply leaves the RIFF bytes as they were."""
        with TempLibrary() as temp:
            audio = temp.root / "Music" / "same-a.wav"
            audio.parent.mkdir(parents=True, exist_ok=True)
            _wav(audio)
            before = audio.read_bytes()
            self.assertTrue(before.startswith(b"RIFF"))
            _set_track(
                temp.db,
                1,
                name="Night Drive",
                artist="Ada",
                clear_bpm=True,
                clear_key=True,
                length_ms=180000,
                portable=str(audio),
            )
            collection = _collection(
                self.home,
                [{
                    "path": str(audio),
                    "name": "Night Drive",
                    "artist": "Ada",
                    "bpm": "128",
                    "key": "8A",
                    "length": "180",
                    "marks": [{"num": 0, "start": "1.5", "name": "Intro"}],
                }],
            )
            report = carried_tags.scan(SPACE, str(collection), home=str(self.home))
            fills = report["tracks"][0]["fills"]
            self.assertEqual([item["field"] for item in fills], ["bpm", "key"])
            self.assertEqual(report["skipped"][0]["reason"], "wav")
            self.assertIn("WAV files are not filled", " ".join(report["lines"]))
            preview = carried_tags.action({
                "action": "apply",
                "confirm": False,
                "space": SPACE,
                "collection": str(collection),
                "ids": [1],
            })
            self.assertFalse(preview["written"])
            self.assertEqual(audio.read_bytes(), before)
            with mock.patch("snapshots.serato_dj_running", return_value=False):
                applied = carried_tags.apply(
                    SPACE,
                    str(collection),
                    [1],
                    home=str(self.home),
                    rekordbox_open=lambda: False,
                )
            self.assertTrue(applied["written"])
            self.assertEqual(carried_tags._bpm_text(_row(temp.db, 1)["bpm"]), "128")
            self.assertEqual(_row(temp.db, 1)["key"], "8A")
            after = audio.read_bytes()
            self.assertEqual(after, before)
            self.assertTrue(after.startswith(b"RIFF"))
            self.assertFalse(after.startswith(b"ID3"))
            stored = carried_tags._records()["1"]["fields"]
            self.assertNotIn("cues", stored)
            with mock.patch("snapshots.serato_dj_running", return_value=False):
                carried_tags.restore(SPACE, [1], rekordbox_open=lambda: False)
            self.assertEqual(audio.read_bytes(), before)

    def test_second_apply_keeps_earlier_field_provenance(self) -> None:
        """Filling cues later keeps the BPM and key records restore needs."""
        with TempLibrary() as temp:
            audio, _ignored = self._ready(temp)
            first = _collection(
                self.home,
                [{
                    "path": str(audio),
                    "name": "Night Drive",
                    "artist": "Ada",
                    "bpm": "128",
                    "key": "8A",
                    "length": "180",
                    "marks": [],
                }],
                name="first.xml",
            )
            second = _collection(
                self.home,
                [{
                    "path": str(audio),
                    "name": "Night Drive",
                    "artist": "Ada",
                    "bpm": "128",
                    "key": "8A",
                    "length": "180",
                    "marks": [{"num": 0, "start": "1.5", "name": "Intro"}],
                }],
                name="second.xml",
            )
            with mock.patch("snapshots.serato_dj_running", return_value=False):
                carried_tags.apply(
                    SPACE,
                    str(first),
                    [1],
                    home=str(self.home),
                    rekordbox_open=lambda: False,
                )
                carried_tags.apply(
                    SPACE,
                    str(second),
                    [1],
                    home=str(self.home),
                    rekordbox_open=lambda: False,
                )
            fields = carried_tags._records()["1"]["fields"]
            self.assertEqual(fields["bpm"]["value"], "128")
            self.assertEqual(fields["key"]["value"], "8A")
            self.assertIn("cues", fields)
            stored = carried_tags.stored_report(SPACE)
            names = {item["field"] for item in stored["tracks"][0]["fills"]}
            self.assertEqual(names, {"bpm", "key", "cues"})
            with mock.patch("snapshots.serato_dj_running", return_value=False):
                carried_tags.restore(SPACE, [1], rekordbox_open=lambda: False)
            row = _row(temp.db, 1)
            self.assertIsNone(row["bpm"])
            self.assertIn(row["key"], (None, ""))
            self.assertEqual(tags.read_serato_tags(str(audio))["cues"], [])

    def test_undo_apply_puts_provenance_back(self) -> None:
        """Undo of apply clears carried-tags.json so a later restore stays off."""
        with TempLibrary() as temp:
            _audio, collection = self._ready(temp)
            with mock.patch("snapshots.serato_dj_running", return_value=False):
                applied = carried_tags.apply(
                    SPACE,
                    str(collection),
                    [1],
                    home=str(self.home),
                    rekordbox_open=lambda: False,
                )
                self.assertTrue(carried_tags.store_path().is_file())
                snapshot_id = str(applied["snapshot_id"])
                carried_tags.undo(snapshot_id)
            self.assertIsNone(_row(temp.db, 1)["bpm"])
            self.assertFalse(carried_tags.store_path().exists())
            self.assertEqual(carried_tags.stored_report(SPACE)["tracks"], [])
            _set_track(temp.db, 1, bpm=99)
            with mock.patch("snapshots.serato_dj_running", return_value=False):
                restored = carried_tags.restore(SPACE, [1], rekordbox_open=lambda: False)
            self.assertFalse(restored["written"])
            self.assertEqual(carried_tags._bpm_text(_row(temp.db, 1)["bpm"]), "99")

    def test_undo_restore_puts_provenance_back(self) -> None:
        """Undo of restore brings the filled values and their records back."""
        with TempLibrary() as temp:
            audio, collection = self._ready(temp)
            with mock.patch("snapshots.serato_dj_running", return_value=False):
                carried_tags.apply(
                    SPACE,
                    str(collection),
                    [1],
                    home=str(self.home),
                    rekordbox_open=lambda: False,
                )
                restored = carried_tags.restore(
                    SPACE,
                    [1],
                    rekordbox_open=lambda: False,
                )
                self.assertTrue(restored["written"])
                self.assertEqual(carried_tags.stored_report(SPACE)["tracks"], [])
                carried_tags.undo(str(restored["snapshot_id"]))
            self.assertEqual(carried_tags._bpm_text(_row(temp.db, 1)["bpm"]), "128")
            self.assertEqual(_row(temp.db, 1)["key"], "8A")
            fields = carried_tags._records()["1"]["fields"]
            self.assertEqual(fields["bpm"]["value"], "128")
            self.assertEqual(fields["key"]["value"], "8A")
            self.assertIn("cues", fields)
            stored = carried_tags.stored_report(SPACE)
            self.assertTrue(stored["tracks"][0]["restorable"])
            self.assertEqual(tags.read_serato_tags(str(audio))["cues"][0]["start_ms"], 1500)
