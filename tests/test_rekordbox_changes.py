"""Changes-only Rekordbox XML export (#599).

The cases use a temporary library. They do not open a live Serato library,
and they do not run rekordbox. The Import To Collection fixture records the
modeled Yes and No answers.
"""

from __future__ import annotations

import hashlib
import json
import unittest
from pathlib import Path
from unittest import mock
from xml.etree import ElementTree

import last_written
import rekordbox
import rekordbox_resync
from tests.fixture import ROOT, TempLibrary, open_database

FIXTURE = ROOT / "tests" / "rekordbox_import_collection.json"


def _names(xml_text: str) -> list[str]:
    """Return collection track names from one export.

    Args:
        xml_text: DJ_PLAYLISTS text.

    Returns:
        Names in collection order.
    """
    root = ElementTree.fromstring(xml_text.encode("utf-8"))
    collection = root.find("COLLECTION")
    if collection is None:
        return []
    return [track.get("Name") or "" for track in collection.findall("TRACK")]


class RekordboxChangesTests(unittest.TestCase):
    """Changes-only export beside the full export."""

    def setUp(self) -> None:
        """Drop any Rekordbox export record left by an earlier test."""
        last_written.store_path().unlink(missing_ok=True)

    def tearDown(self) -> None:
        """Drop the export record this test wrote."""
        last_written.store_path().unlink(missing_ok=True)

    def test_first_export_with_no_baseline_lists_no_tracks(self) -> None:
        """A changes-only export with no previous record lists no tracks.

        The full export of the same library still lists both fixture tracks.
        """
        with TempLibrary():
            full, _report = rekordbox.export_rekordbox("Serato Library", None)
            changed, report = rekordbox.export_rekordbox(
                "Serato Library", None, changes_only=True
            )
        self.assertEqual(_names(full), ["Same", "Same"])
        self.assertEqual(_names(changed), [])
        self.assertIn(rekordbox.CHANGES_ONLY_NO_BASELINE, report)
        self.assertIn(rekordbox.IMPORT_FIXTURE_YES, report)
        self.assertIn(rekordbox.IMPORT_FIXTURE_NO, report)
        self.assertIn(rekordbox.CHANGES_ONLY_SCOPE, report)

    def test_recording_a_first_changes_only_file_does_not_become_the_baseline(self) -> None:
        """A first changes-only download must not make the next one export every track."""
        with TempLibrary():
            first, _report = rekordbox.export_rekordbox(
                "Serato Library", None, changes_only=True
            )
            rekordbox_resync.remember(first, changes_only=True)
            self.assertIsNone(last_written.rekordbox_baseline())
            second, report = rekordbox.export_rekordbox(
                "Serato Library", None, changes_only=True
            )
            full, _full_report = rekordbox.export_rekordbox("Serato Library", None)
        self.assertEqual(_names(first), [])
        self.assertEqual(_names(second), [])
        self.assertIn(rekordbox.CHANGES_ONLY_NO_BASELINE, report)
        self.assertEqual(_names(full), ["Same", "Same"])

    def test_changes_only_does_not_clobber_an_existing_full_baseline(self) -> None:
        """A later changes-only download keeps the full-export baseline."""
        with TempLibrary() as temp:
            full, _report = rekordbox.export_rekordbox("Serato Library", None)
            rekordbox_resync.remember(full)
            before = last_written.rekordbox_baseline()
            self.assertIsNotNone(before)
            assert before is not None
            track_count = len(before.tracks)
            changed, _changed_report = rekordbox.export_rekordbox(
                "Serato Library", None, changes_only=True
            )
            rekordbox_resync.remember(changed, changes_only=True)
            after = last_written.rekordbox_baseline()
            self.assertIsNotNone(after)
            assert after is not None
            self.assertEqual(len(after.tracks), track_count)
            with open_database(temp.db) as conn:
                conn.execute("UPDATE asset SET key = ? WHERE id = ?", ("9A", 1))
            again, report = rekordbox.export_rekordbox(
                "Serato Library", None, changes_only=True
            )
        self.assertEqual(len(_names(again)), 1)
        self.assertIn("1 tracks changed", " ".join(report))

    def test_changed_track_is_included_and_unchanged_track_is_omitted(self) -> None:
        """After a full export, only the track whose key changed is listed."""
        with TempLibrary() as temp:
            full, _report = rekordbox.export_rekordbox("Serato Library", None)
            rekordbox_resync.remember(full)
            with open_database(temp.db) as conn:
                conn.execute("UPDATE asset SET key = ? WHERE id = ?", ("9A", 1))
            changed, report = rekordbox.export_rekordbox(
                "Serato Library", None, changes_only=True
            )
            again, _again_report = rekordbox.export_rekordbox("Serato Library", None)
        names = _names(changed)
        self.assertEqual(len(names), 1)
        parsed = rekordbox.parse_rekordbox(changed)
        tracks = parsed["tracks"]
        assert isinstance(tracks, list)
        self.assertEqual(tracks[0]["key"], "9A")
        self.assertEqual(_names(again), ["Same", "Same"])
        self.assertIn("1 tracks changed", " ".join(report))
        self.assertIn("unchanged tracks were left out", " ".join(report))

    def test_full_export_stays_available_and_unchanged(self) -> None:
        """The default export still lists every track after a changes-only build."""
        with TempLibrary():
            before, _report = rekordbox.export_rekordbox("Serato Library", None)
            rekordbox_resync.remember(before)
            _changed, _changed_report = rekordbox.export_rekordbox(
                "Serato Library", None, changes_only=True
            )
            after, _after_report = rekordbox.export_rekordbox("Serato Library", None)
        self.assertEqual(_names(before), _names(after))
        self.assertEqual(len(_names(after)), 2)
        self.assertNotIn("Changes only:", " ".join(_report))

    def test_export_does_not_rewrite_audio(self) -> None:
        """A changes-only export leaves a fixture audio file's bytes alone."""
        with TempLibrary() as temp:
            audio = temp.root / "tone.mp3"
            audio.write_bytes(b"ID3fixture-audio")
            digest = hashlib.sha256(audio.read_bytes()).hexdigest()
            full, _report = rekordbox.export_rekordbox("Serato Library", None)
            rekordbox_resync.remember(full)
            rekordbox.export_rekordbox("Serato Library", None, changes_only=True)
            self.assertEqual(hashlib.sha256(audio.read_bytes()).hexdigest(), digest)

    def test_import_to_collection_fixture_records_yes_and_no(self) -> None:
        """Yes updates key and comment and keeps cues, grids, and playlists. No changes nothing."""
        fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
        before = fixture["before"]
        incoming = fixture["incoming"]
        yes = rekordbox.import_to_collection(before, incoming, "yes")
        no = rekordbox.import_to_collection(before, incoming, "no")
        track = yes["tracks"]["file://localhost/Music/a.mp3"]
        self.assertEqual(track["Tonality"], fixture["yes"]["Tonality"])
        self.assertEqual(track["Comments"], fixture["yes"]["Comments"])
        self.assertEqual(track["cues"], fixture["yes"]["cues"])
        self.assertEqual(track["tempos"], fixture["yes"]["tempos"])
        self.assertEqual(track["playlists"], fixture["yes"]["playlists"])
        self.assertEqual(no, before)
        self.assertEqual(fixture["no"], "unchanged")
        self.assertIn("not a live rekordbox run", fixture["note"])

    def test_xml_write_refuses_open_apps_and_reads_back(self) -> None:
        """A file write needs Serato and rekordbox quit, then reads the file back."""
        with TempLibrary() as temp:
            output = temp.root / "rekordbox-changes.xml"
            xml_text, _report = rekordbox.export_rekordbox("Serato Library", None)
            with mock.patch("snapshots.serato_dj_running", return_value=True):
                with self.assertRaises(rekordbox.library.LibraryError):
                    rekordbox.write_export(output, xml_text)
            self.assertFalse(output.exists())
            with mock.patch("snapshots.serato_dj_running", return_value=False):
                rekordbox.write_export(output, xml_text)
            self.assertEqual(output.read_text(encoding="utf-8"), xml_text)
            replacement = xml_text.replace("Same", "Changed", 1)
            with mock.patch("snapshots.serato_dj_running", return_value=False):
                rekordbox.write_export(output, replacement)
            self.assertEqual(output.read_text(encoding="utf-8"), replacement)
            with mock.patch("snapshots.serato_dj_running", return_value=False):
                rekordbox.undo_export(output)
            self.assertEqual(output.read_text(encoding="utf-8"), xml_text)
            crlf = temp.root / "rekordbox-crlf.xml"
            crlf.write_bytes(b"<?xml version=\"1.0\"?>\r\n<DJ_PLAYLISTS/>\r\n")
            before = crlf.read_bytes()
            with mock.patch("snapshots.serato_dj_running", return_value=False):
                rekordbox.write_export(crlf, xml_text)
                rekordbox.undo_export(crlf)
            self.assertEqual(crlf.read_bytes(), before)

    def test_page_keeps_the_full_download_beside_changes_only(self) -> None:
        """The dialog still has the full Download button and a changes-only button."""
        html = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="rekordbox-download"', html)
        self.assertIn('id="rekordbox-download-changes"', html)
        self.assertIn("Download changes only", html)
        self.assertIn("Our test file shows that when rekordbox asks Import to Collection = Yes", html)
        self.assertIn("not a live rekordbox run", html)
        self.assertIn("Adding or removing a track in a crate", html)
