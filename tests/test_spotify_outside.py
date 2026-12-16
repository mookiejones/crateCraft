"""Serato analyzing Spotify tracks names the outside-change banner.

The restore plan hides those analysis rows until the DJ asks. Identity
follows a stored URI, path segment, type name, or portable id. A title,
an artist, and a third_party_type integer are not Spotify. The library
in these tests is a TempLibrary. Nothing here opens a live master.sqlite.
"""

from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import snapshot_frames
import spotify_outside
from tests.fixture import TempLibrary
from tests.test_snapshots import _audio_file, _drive

ROOT = Path(__file__).resolve().parents[1]
WIKI = ROOT / "docs" / "wiki" / "Backups-and-Restore.md"
GUIDE = ROOT / "docs" / "guide" / "safety.md"


def _open_handles(path: Path) -> list[str]:
    """Return this process's descriptors that still name a database file.

    Args:
        path: Database file.

    Returns:
        Descriptor targets from ``/proc`` or ``/dev/fd``. An empty list
        when neither directory exists.
    """
    needle = os.path.normpath(path)
    found: list[str] = []
    seen: set[str] = set()
    for proc in (Path("/proc") / str(os.getpid()) / "fd", Path("/dev/fd")):
        if not proc.is_dir():
            continue
        for entry in proc.iterdir():
            try:
                target = os.readlink(entry)
            except OSError:
                continue
            base = os.path.normpath(target.removesuffix(" (deleted)"))
            if base != needle and not base.startswith(needle + "-"):
                continue
            if target in seen:
                continue
            seen.add(target)
            found.append(target)
    return found


def _write(db: Path, sql: str, params: tuple[object, ...] = ()) -> None:
    """Run one statement and checkpoint so the snapshot copy sees it."""
    conn = sqlite3.connect(db)
    try:
        conn.execute(sql, params)
        conn.commit()
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        conn.close()


def _insert(db: Path, asset_id: int, **fields: object) -> None:
    """Insert one asset. Extra fields override the local-file defaults."""
    cols: dict[str, object] = {
        "id": asset_id,
        "name": "Track",
        "artist": "Artist",
        "bpm": 100,
        "file_name": "",
        "portable_id": "",
        "type": "",
        "is_missing": 0,
        "time_added": 1,
    }
    cols.update(fields)
    names = list(cols)
    slots = ", ".join("?" for _ in names)
    _write(
        db,
        f"INSERT INTO asset ({', '.join(names)}) VALUES ({slots})",
        tuple(cols[name] for name in names),
    )


def _bpm(db: Path, asset_id: int) -> float | None:
    """Return one stored BPM."""
    conn = sqlite3.connect(db)
    try:
        row = conn.execute("SELECT bpm FROM asset WHERE id = ?", (asset_id,)).fetchone()
    finally:
        conn.close()
    if row is None or row[0] is None:
        return None
    return float(row[0])


def _set_analysis(db: Path, asset_id: int, bpm: float) -> None:
    """Change BPM and the analyze clock. The clock is not a material edit."""
    _write(
        db,
        "UPDATE asset SET bpm = ?, time_modified = ? WHERE id = ?",
        (bpm, 999_999, asset_id),
    )


def _flip_markers(path: Path) -> None:
    """Flip the last byte of the Markers2 frame and leave BeatGrid alone."""
    stored = snapshot_frames.read_stored_frames(path)
    blob = stored.get("Markers2")
    if not isinstance(blob, bytes) or not blob:
        raise AssertionError("Markers2 was not stored on the Spotify file")
    data = bytearray(path.read_bytes())
    index = data.find(blob)
    if index < 0:
        raise AssertionError("Markers2 bytes were not in the file")
    data[index + len(blob) - 1] ^= 0xFF
    path.write_bytes(bytes(data))


def _flip_grid(path: Path) -> None:
    """Flip the last byte of the BeatGrid frame and leave Markers2 alone."""
    stored = snapshot_frames.read_stored_frames(path)
    blob = stored.get("BeatGrid")
    if not isinstance(blob, bytes) or not blob:
        raise AssertionError("BeatGrid was not stored on the Spotify file")
    data = bytearray(path.read_bytes())
    index = data.find(blob)
    if index < 0:
        raise AssertionError("BeatGrid bytes were not in the file")
    data[index + len(blob) - 1] ^= 0xFF
    path.write_bytes(bytes(data))


def _ids(rows: object) -> set[int]:
    """Return asset ids from analysis rows."""
    found: set[int] = set()
    if not isinstance(rows, list):
        return found
    for row in rows:
        if isinstance(row, dict) and isinstance(row.get("id"), int):
            found.add(row["id"])
    return found


def _row(rows: object, asset_id: int) -> dict[str, object]:
    """Return one analysis row."""
    if isinstance(rows, list):
        for row in rows:
            if isinstance(row, dict) and row.get("id") == asset_id:
                return row
    raise AssertionError(f"asset {asset_id} was not in the analysis rows")


class SpotifyIdentityTests(unittest.TestCase):
    """URI, path, type, and portable id name Spotify. A title does not."""

    def test_uri_path_type_and_portable_id_count_title_and_integer_do_not(self) -> None:
        """Count the four identity shapes and reject title, integer, and audio names.

        Returns:
            None. The test fails if a title or third_party_type integer counts,
            or if a URI, path segment, type name, or portable id does not.
        """
        self.assertIsNotNone(spotify_outside.spotify_marker("Spotify:track:ABC"))
        self.assertIsNotNone(spotify_outside.spotify_marker("streaming/spotify/id"))
        self.assertIsNotNone(spotify_outside.spotify_marker("streaming\\spotify\\abc"))
        self.assertIsNone(spotify_outside.spotify_marker("MySpotify"))
        self.assertIsNone(spotify_outside.spotify_marker("notspotify"))
        self.assertIsNone(spotify_outside.spotify_marker("spotify.mp3"))
        self.assertIsNone(spotify_outside.spotify_marker(17))
        self.assertTrue(spotify_outside.is_spotify({
            "portable_id": "Spotify:track:ABC",
            "file_name": "",
            "type": "",
            "name": "Local",
            "artist": "Local",
            "third_party_type": None,
        }))
        self.assertTrue(spotify_outside.is_spotify({
            "portable_id": "streaming/spotify/id",
            "file_name": "id",
            "type": "",
        }))
        self.assertTrue(spotify_outside.is_spotify({
            "portable_id": "streaming\\spotify\\abc",
            "file_name": "abc",
            "type": "",
        }))
        self.assertTrue(spotify_outside.is_spotify({
            "portable_id": "crate-note",
            "file_name": "note",
            "type": "spotify",
            "name": "Night",
        }))
        self.assertFalse(spotify_outside.is_spotify({
            "portable_id": "Music/same-a.mp3",
            "file_name": "same-a.mp3",
            "type": "",
            "name": "Spotify Summer",
            "artist": "Spotify",
            "third_party_type": 17,
        }))
        self.assertFalse(spotify_outside.is_spotify({
            "portable_id": "Music/third.mp3",
            "file_name": "third.mp3",
            "type": "audio",
            "name": "Plain",
            "third_party_type": 3,
        }))
        self.assertFalse(spotify_outside.is_spotify({
            "portable_id": "spotify.mp3",
            "file_name": "spotify.mp3",
            "type": "",
            "name": "MySpotify",
        }))


def _empty_copy(path: Path) -> None:
    """Create the two tables the classifier reads, then close."""
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE asset (id INTEGER PRIMARY KEY)")
        conn.execute(
            "CREATE TABLE container_asset ("
            "container_id INTEGER, asset_id INTEGER, list_order INTEGER)"
        )
        conn.commit()
    conn.close()


class SpotifyOutsideTests(unittest.TestCase):
    """Poll classifies snapshot copies. Plan hides analysis until asked."""

    def test_database_reads_close_the_connection(self) -> None:
        """Classify closes each read. A Row must not keep the file open.

        Returns:
            None. The test fails when a connection still accepts a query.
        """
        opened: list[sqlite3.Connection] = []
        real_connect = spotify_outside.connect_ro

        def wrapped(path: Path) -> sqlite3.Connection:
            conn = real_connect(path)
            opened.append(conn)
            return conn

        with tempfile.TemporaryDirectory() as tmp:
            before = Path(tmp) / "before.sqlite"
            after = Path(tmp) / "after.sqlite"
            _empty_copy(before)
            _empty_copy(after)
            with mock.patch.object(spotify_outside, "connect_ro", wrapped):
                result = spotify_outside.classify_databases(before, after, {}, {})
            self.assertEqual(result["kind"], "other")
            self.assertEqual(result["spotify_count"], 0)
            self.assertGreaterEqual(len(opened), 4)
            for conn in opened:
                with self.assertRaises(sqlite3.ProgrammingError):
                    conn.execute("SELECT 1")
            self.assertEqual(_open_handles(before), [])
            self.assertEqual(_open_handles(after), [])

    def test_analysis_only_spotify_sets_kind_and_count(self) -> None:
        """Four identity-positive BPM edits are spotify-analysis.

        time_modified moves with the BPM. That clock is not material.
        The live BPM stays where Serato left it.

        Returns:
            None. The test fails if the kind, the count, or the source is wrong.
        """
        with TempLibrary() as temp:
            _music, _serato, store = _drive(temp.root, temp.db)
            specs = (
                (10, {"portable_id": "Spotify:track:AAA", "file_name": "AAA"}),
                (11, {"portable_id": "streaming/spotify/id", "file_name": "id"}),
                (12, {"portable_id": "streaming\\spotify\\abc", "file_name": "abc"}),
                (13, {"portable_id": "crate-note", "file_name": "note", "type": "spotify"}),
            )
            for asset_id, fields in specs:
                _insert(temp.db, asset_id, **fields)
                self.assertTrue(spotify_outside.is_spotify({
                    "portable_id": fields["portable_id"],
                    "file_name": fields["file_name"],
                    "type": fields.get("type", ""),
                    "name": "Track",
                }))
            store.take("manual", "Before Spotify analysis.")
            store.rebase_fingerprint()
            for asset_id, _fields in specs:
                _set_analysis(temp.db, asset_id, 128)
            pending = store.poll()
            self.assertIsNotNone(pending)
            assert pending is not None
            self.assertEqual(pending["kind"], "spotify-analysis")
            self.assertEqual(pending["spotify_count"], 4)
            self.assertIsNone(pending["source"])
            self.assertEqual(_bpm(temp.db, 10), 128.0)
            self.assertEqual(_open_handles(temp.db), [])

    def test_title_and_third_party_bpm_is_not_spotify_analysis(self) -> None:
        """A title or an integer beside real Spotify rows is not analysis-only.

        The four positive rows still count. The title and the integer do not.

        Returns:
            None. The test fails if the window is called spotify-analysis
            or the Spotify count includes the title or the integer.
        """
        with TempLibrary() as temp:
            _music, _serato, store = _drive(temp.root, temp.db)
            _insert(temp.db, 10, portable_id="Spotify:track:AAA", file_name="AAA")
            _insert(temp.db, 11, portable_id="streaming/spotify/id", file_name="id")
            _insert(temp.db, 12, portable_id="streaming\\spotify\\abc", file_name="abc")
            _insert(temp.db, 13, portable_id="crate-note", file_name="note", type="spotify")
            _insert(
                temp.db,
                14,
                portable_id="Music/title.mp3",
                file_name="title.mp3",
                name="Spotify Summer",
                artist="Spotify",
            )
            _insert(
                temp.db,
                15,
                portable_id="Music/third.mp3",
                file_name="third.mp3",
                type="audio",
                third_party_type=9,
            )
            store.take("manual", "Before the mixed identity edit.")
            store.rebase_fingerprint()
            for asset_id in (10, 11, 12, 13, 14, 15):
                _set_analysis(temp.db, asset_id, 128)
            pending = store.poll()
            self.assertIsNotNone(pending)
            assert pending is not None
            self.assertNotEqual(pending["kind"], "spotify-analysis")
            self.assertEqual(pending["spotify_count"], 4)

    def test_local_bpm_is_not_spotify(self) -> None:
        """A library file BPM change is not a Spotify analysis.

        Returns:
            None. The test fails if a local track is counted as Spotify.
        """
        with TempLibrary() as temp:
            _music, _serato, store = _drive(temp.root, temp.db)
            store.take("manual", "Before a local BPM edit.")
            store.rebase_fingerprint()
            _set_analysis(temp.db, 1, 99)
            pending = store.poll()
            self.assertIsNotNone(pending)
            assert pending is not None
            self.assertEqual(pending["kind"], "other")
            self.assertEqual(pending["spotify_count"], 0)
            self.assertNotEqual(pending["kind"], "spotify-analysis")

    def test_markers2_on_spotify_is_mixed(self) -> None:
        """A cue change on a Spotify file is material, not analysis-only.

        Returns:
            None. The test fails if Markers2 is classified as spotify-analysis.
        """
        with TempLibrary() as temp:
            music, _serato, store = _drive(temp.root, temp.db)
            track = music / "spot.mp3"
            _audio_file(track)
            _insert(
                temp.db,
                10,
                portable_id="spot.mp3",
                file_name="spot.mp3",
                type="spotify",
                name="Stream",
                bpm=120,
            )
            store.take("manual", "Before the Spotify cue edit.")
            store.rebase_fingerprint()
            _flip_markers(track)
            os.utime(temp.db, None)
            pending = store.poll()
            self.assertIsNotNone(pending)
            assert pending is not None
            self.assertEqual(pending["kind"], "mixed")
            self.assertNotEqual(pending["kind"], "spotify-analysis")

    def test_plan_hides_spotify_analysis_until_asked(self) -> None:
        """include_analysis false parks Spotify rows. True shows them.

        A local BPM stays in the shown list either way. A BeatGrid on the
        Spotify file follows the same hide. Plan does not put the BPM back.

        Returns:
            None. The test fails if a Spotify analysis row stays visible
            while include_analysis is false, or stays hidden when it is true.
        """
        with TempLibrary() as temp:
            music, _serato, store = _drive(temp.root, temp.db)
            track = music / "spotgrid.mp3"
            _audio_file(track)
            _insert(temp.db, 10, portable_id="Spotify:track:AAA", file_name="AAA", bpm=100)
            _insert(
                temp.db,
                11,
                portable_id="spotgrid.mp3",
                file_name="spotgrid.mp3",
                type="spotify",
                bpm=100,
            )
            saved = store.take("manual", "Before analysis.")
            _set_analysis(temp.db, 10, 128)
            _set_analysis(temp.db, 11, 128)
            _set_analysis(temp.db, 1, 140)
            _flip_grid(track)
            before = temp.db.read_bytes()
            hidden = store.plan(saved["id"])
            self.assertFalse(hidden["include_analysis"])
            self.assertEqual(hidden["spotify_analysis_count"], 2)
            self.assertEqual(_ids(hidden["analysis_hidden"]), {10, 11})
            self.assertNotIn(10, _ids(hidden["analysis"]))
            self.assertNotIn(11, _ids(hidden["analysis"]))
            self.assertIn(1, _ids(hidden["analysis"]))
            self.assertNotIn(1, _ids(hidden["analysis_hidden"]))
            parked = _row(hidden["analysis_hidden"], 11)
            self.assertIn("bpm", parked["fields"])
            self.assertIn("BeatGrid", parked["frames"])
            self.assertTrue(parked["spotify"])
            self.assertFalse(any(str(item.get("path", "")).endswith("spotgrid.mp3") for item in hidden["grids"]))
            deleted = hidden["deleted"]["grids"]
            self.assertFalse(any(str(item.get("path", "")).endswith("spotgrid.mp3") for item in deleted))
            shown = store.plan(saved["id"], include_analysis=True)
            self.assertTrue(shown["include_analysis"])
            self.assertEqual(shown["analysis_hidden"], [])
            self.assertEqual(shown["spotify_analysis_count"], 2)
            self.assertEqual(_ids(shown["analysis"]), {10, 11, 1})
            visible = _row(shown["analysis"], 11)
            self.assertIn("BeatGrid", visible["frames"])
            self.assertTrue(any(str(item.get("path", "")).endswith("spotgrid.mp3") for item in shown["grids"]))
            self.assertEqual(_bpm(temp.db, 10), 128.0)
            self.assertEqual(_bpm(temp.db, 1), 140.0)
            self.assertEqual(temp.db.read_bytes(), before)

    def test_spotify_cue_stays_in_the_plan(self) -> None:
        """A Markers2 change on the same Spotify asset stays listed.

        The BPM on that asset stays visible too. It is not analysis-only.

        Returns:
            None. The test fails if the cue is dropped or the row is hidden.
        """
        with TempLibrary() as temp:
            music, _serato, store = _drive(temp.root, temp.db)
            track = music / "spot.mp3"
            _audio_file(track)
            _insert(
                temp.db,
                10,
                portable_id="spot.mp3",
                file_name="spot.mp3",
                type="spotify",
                bpm=100,
            )
            saved = store.take("manual", "Before the cue and BPM.")
            _set_analysis(temp.db, 10, 128)
            _flip_markers(track)
            plan = store.plan(saved["id"])
            self.assertTrue(any(str(item.get("path", "")).endswith("spot.mp3") for item in plan["cues"]))
            self.assertIn(10, _ids(plan["analysis"]))
            self.assertNotIn(10, _ids(plan["analysis_hidden"]))
            self.assertEqual(plan["spotify_analysis_count"], 0)
            self.assertEqual(_bpm(temp.db, 10), 128.0)
            self.assertEqual(_open_handles(temp.db), [])


class SpotifyOutsideDocsTests(unittest.TestCase):
    """The wiki and the guide name the restore checkbox."""

    def test_wiki_and_guide_name_include_spotify_analysis(self) -> None:
        """Both DJ pages say Include Spotify analysis and name probed 5.2.0.

        Returns:
            None. The test fails when either page drops that phrase or 5.2.0.
        """
        wiki = WIKI.read_text(encoding="utf-8")
        guide = GUIDE.read_text(encoding="utf-8")
        self.assertIn("Include Spotify analysis", wiki)
        self.assertIn("Include Spotify analysis", guide)
        self.assertIn("5.2.0", wiki)
        self.assertIn("5.2.0", guide)
