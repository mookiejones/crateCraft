"""Rekordbox re-export keeps what the DJ changed in rekordbox (#529).

Synthetic DJ_PLAYLISTS documents only. Nothing here opens a Serato library
or a real rekordbox collection.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from xml.etree import ElementTree

import last_written
import rekordbox_resync

A = "file://localhost/Music/a.mp3"
B = "file://localhost/Music/b.mp3"
C = "file://localhost/Music/c.mp3"


def doc(
    tracks: list[tuple[str, str, dict[str, str], list[tuple[str, str]]]],
    playlists: dict[str, list[str]],
) -> ElementTree.Element:
    """Build a DJ_PLAYLISTS document.

    Args:
        tracks: ``(TrackID, Location, attrs, [(Num, Start), ...])``.
        playlists: Playlist name to TrackIDs, all under ROOT.

    Returns:
        The root element.
    """
    root = ElementTree.Element("DJ_PLAYLISTS", Version="1.0.0")
    collection = ElementTree.SubElement(root, "COLLECTION", Entries=str(len(tracks)))
    for track_id, location, attrs, marks in tracks:
        track = ElementTree.SubElement(collection, "TRACK", TrackID=track_id, Location=location, **attrs)
        for num, start in marks:
            ElementTree.SubElement(track, "POSITION_MARK", Name="", Type="0", Start=start, Num=num)
    top = ElementTree.SubElement(ElementTree.SubElement(root, "PLAYLISTS"), "NODE", Type="0", Name="ROOT")
    for name, ids in playlists.items():
        node = ElementTree.SubElement(top, "NODE", Name=name, Type="1", KeyType="0", Entries=str(len(ids)))
        for track_id in ids:
            ElementTree.SubElement(node, "TRACK", Key=track_id)
    return root


def playlist(root: ElementTree.Element, name: str) -> list[str]:
    """Return one playlist's TrackIDs.

    Args:
        root: Document.
        name: Playlist name.

    Returns:
        TrackIDs in order.
    """
    node = rekordbox_resync._playlist_paths(root)[name]
    return [entry.get("Key") or "" for entry in node.findall("TRACK")]


def marks(root: ElementTree.Element, location: str) -> list[tuple[str, str]]:
    """Return one track's ``(Num, Start)`` marks.

    Args:
        root: Document.
        location: Track Location.

    Returns:
        Marks sorted by Num then Start.
    """
    for track in root.findall("COLLECTION/TRACK"):
        if track.get("Location") == location:
            return sorted((m.get("Num") or "", m.get("Start") or "") for m in track.findall("POSITION_MARK"))
    raise AssertionError(location)


def attr(root: ElementTree.Element, location: str, name: str) -> str:
    """Return one track attribute.

    Args:
        root: Document.
        location: Track Location.
        name: Attribute.

    Returns:
        Its value, or empty.
    """
    for track in root.findall("COLLECTION/TRACK"):
        if track.get("Location") == location:
            return track.get(name) or ""
    raise AssertionError(location)


LAST = doc(
    [
        ("1", A, {"Name": "A", "Artist": "X", "Genre": "House", "Comments": "warm"}, [("0", "1.000"), ("1", "8.000"), ("-1", "30.000")]),
        ("2", B, {"Name": "B", "Artist": "Y", "Genre": "Techno", "Comments": ""}, [("0", "2.000")]),
    ],
    {"Set": ["1", "2"]},
)


class ResyncTests(unittest.TestCase):
    def setUp(self) -> None:
        """Record the last export.

        Returns:
            None.
        """
        self.base = rekordbox_resync.record(LAST)

    def test_playlist_entry_removed_in_rekordbox_stays_out(self) -> None:
        """B left the Set playlist in rekordbox; the new export keeps it out.

        Returns:
            None. The test fails if B comes back or C (new in Serato) is lost.
        """
        theirs = doc([("10", A, {}, []), ("11", B, {}, [])], {"Set": ["10"]})
        ours = doc(
            [("1", A, {}, []), ("2", B, {}, []), ("3", C, {}, [])],
            {"Set": ["1", "2", "3"]},
        )
        result = rekordbox_resync.apply(ours, self.base, theirs)
        self.assertEqual(playlist(ours, "Set"), ["1", "3"])
        self.assertEqual(rekordbox_resync._playlist_paths(ours)["Set"].get("Entries"), "2")
        self.assertEqual(result.entries_kept_out, 1)

    def test_cue_removed_in_rekordbox_is_not_put_back(self) -> None:
        """Pad B and the memory cue were deleted in rekordbox; they stay out.

        Returns:
            None. The test fails if a removed cue is exported again.
        """
        theirs = doc([("10", A, {}, [("0", "1.000")])], {})
        ours = doc([("1", A, {}, [("0", "1.000"), ("1", "8.000"), ("-1", "30.000")])], {})
        result = rekordbox_resync.apply(ours, self.base, theirs)
        self.assertEqual(marks(ours, A), [("0", "1.000")])
        self.assertEqual(result.cues_kept_out, 2)

    def test_a_new_serato_value_is_exported(self) -> None:
        """A cue and a genre changed only in Serato go out as Serato has them.

        Returns:
            None. The test fails if a Serato-only change is dropped.
        """
        theirs = doc([("10", A, {"Genre": "House"}, [("0", "1.000"), ("1", "8.000"), ("-1", "30.000")])], {})
        ours = doc([("1", A, {"Genre": "Deep House"}, [("0", "1.500"), ("1", "8.000"), ("2", "12.000"), ("-1", "30.000")])], {})
        result = rekordbox_resync.apply(ours, self.base, theirs)
        self.assertEqual(attr(ours, A, "Genre"), "Deep House")
        self.assertEqual(marks(ours, A), [("-1", "30.000"), ("0", "1.500"), ("1", "8.000"), ("2", "12.000")])
        self.assertEqual(result.conflicts, [])

    def test_rekordbox_only_change_keeps_rekordbox_value(self) -> None:
        """Pad A moved in rekordbox only; the export carries rekordbox's start.

        Returns:
            None. The test fails if Serato's old value overwrites it.
        """
        theirs = doc([("10", A, {"Genre": "Garage"}, [("0", "4.000"), ("1", "8.000"), ("-1", "30.000")])], {})
        ours = doc([("1", A, {"Genre": "House"}, [("0", "1.000"), ("1", "8.000"), ("-1", "30.000")])], {})
        result = rekordbox_resync.apply(ours, self.base, theirs)
        self.assertEqual(attr(ours, A, "Genre"), "Garage")
        self.assertIn(("0", "4.000"), marks(ours, A))
        self.assertNotIn(("0", "1.000"), marks(ours, A))
        self.assertEqual(result.theirs, 2)

    def test_both_sides_changed_is_listed_and_not_merged(self) -> None:
        """Pad A and Genre changed in both: rekordbox's value stays, the report names them.

        Returns:
            None. The test fails if Serato's value wins or the conflict is silent.
        """
        theirs = doc([("10", A, {"Name": "A", "Artist": "X", "Genre": "Garage"}, [("0", "4.000")])], {})
        ours = doc([("1", A, {"Name": "A", "Artist": "X", "Genre": "Disco"}, [("0", "2.000")])], {})
        result = rekordbox_resync.apply(ours, self.base, theirs)
        self.assertEqual(attr(ours, A, "Genre"), "Garage")
        self.assertIn(("0", "4.000"), marks(ours, A))
        self.assertEqual(sorted(result.conflicts), ["X - A: Genre", "X - A: hot cue A"])
        lines = " ".join(rekordbox_resync.report_lines(result, True))
        self.assertIn("2 values changed in both Serato and rekordbox", lines)
        self.assertIn("nothing was merged", lines)

    def test_cleared_field_stays_blank(self) -> None:
        """Comments cleared in rekordbox are not filled again.

        Returns:
            None. The test fails if the old comment returns.
        """
        theirs = doc([("10", A, {"Comments": ""}, [])], {})
        ours = doc([("1", A, {"Comments": "warm"}, [])], {})
        result = rekordbox_resync.apply(ours, self.base, theirs)
        self.assertEqual(attr(ours, A, "Comments"), "")
        self.assertEqual(result.fields_kept_out, 1)

    def test_no_record_or_no_collection_changes_nothing(self) -> None:
        """Without a base or a collection, the export is untouched.

        Returns:
            None. The test fails if anything is compared.
        """
        theirs = doc([("10", A, {}, [])], {"Set": []})
        ours = doc([("1", A, {}, [("0", "1.000")])], {"Set": ["1"]})
        before = ElementTree.tostring(ours)
        self.assertFalse(rekordbox_resync.apply(ours, None, theirs).compared)
        self.assertFalse(rekordbox_resync.apply(ours, self.base, None).compared)
        self.assertEqual(ElementTree.tostring(ours), before)
        self.assertEqual(rekordbox_resync.report_lines(rekordbox_resync.Resync(), False), [])
        self.assertIn("not compared", rekordbox_resync.report_lines(rekordbox_resync.Resync(), True)[0])

    def test_track_rekordbox_does_not_have_is_exported_as_is(self) -> None:
        """A track missing from the collection is not compared.

        Returns:
            None. The test fails if its cues are dropped.
        """
        theirs = doc([], {})
        ours = doc([("1", A, {}, [("0", "1.000")])], {})
        rekordbox_resync.apply(ours, self.base, theirs)
        self.assertEqual(marks(ours, A), [("0", "1.000")])


class StoreTests(unittest.TestCase):
    def test_record_round_trips_beside_settings(self) -> None:
        """remember writes last-written.json beside settings and reads it back.

        Returns:
            None. The test fails if the record is lost or lands elsewhere.
        """
        with tempfile.TemporaryDirectory() as tmp, mock.patch("app_config.config_dir", return_value=Path(tmp)), mock.patch(
            "last_written.library_key", return_value="lib"
        ):
            rekordbox_resync.remember(ElementTree.tostring(LAST, encoding="unicode"))
            self.assertTrue((Path(tmp) / last_written.STORE_NAME).is_file())
            loaded = last_written.rekordbox_record()
        assert loaded is not None
        self.assertEqual(len(loaded.playlists["Set"]), 2)
        self.assertEqual(loaded.tracks[last_written.path_key(A)]["cues"]["1"], "8.000")

    def test_damaged_store_reads_as_empty(self) -> None:
        """A broken file never blocks an export; it only means no base.

        Returns:
            None. The test fails if a bad file raises.
        """
        with tempfile.TemporaryDirectory() as tmp, mock.patch("app_config.config_dir", return_value=Path(tmp)):
            (Path(tmp) / last_written.STORE_NAME).write_text("{not json", encoding="utf-8")
            with mock.patch("last_written.library_key", return_value="lib"):
                self.assertIsNone(last_written.rekordbox_record())

    def test_collection_path_must_be_absolute_and_rekordbox(self) -> None:
        """A relative path, a missing file, or other XML is refused.

        Returns:
            None. The test fails if a bad collection is read.
        """
        with self.assertRaises(ValueError):
            rekordbox_resync.read_collection("rekordbox.xml")
        with tempfile.TemporaryDirectory() as tmp:
            other = Path(tmp) / "other.xml"
            other.write_text("<NOT/>", encoding="utf-8")
            with self.assertRaises(ValueError):
                rekordbox_resync.read_collection(str(other), home=tmp)
            with self.assertRaises(ValueError):
                rekordbox_resync.read_collection(os.path.join(tmp, "missing.xml"), home=tmp)
            good = Path(tmp) / "good.xml"
            good.write_bytes(ElementTree.tostring(LAST))
            self.assertEqual(rekordbox_resync.read_collection(str(good), home=tmp).tag, "DJ_PLAYLISTS")
            # A DTD (the way into an XML bomb) is refused, not expanded.
            bomb = Path(tmp) / "bomb.xml"
            bomb.write_text(
                '<?xml version="1.0"?><!DOCTYPE DJ_PLAYLISTS [<!ENTITY a "aaaa">'
                '<!ENTITY b "&a;&a;&a;&a;">]><DJ_PLAYLISTS Version="1.0.0">&b;</DJ_PLAYLISTS>',
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "not rekordbox XML"):
                rekordbox_resync.read_collection(str(bomb), home=tmp)
            # Outside the home folder, or not .xml, is refused before any read.
            with tempfile.TemporaryDirectory() as elsewhere:
                with self.assertRaisesRegex(ValueError, "user folder"):
                    rekordbox_resync.read_collection(str(good), home=elsewhere)
            text = Path(tmp) / "good.txt"
            text.write_bytes(ElementTree.tostring(LAST))
            with self.assertRaisesRegex(ValueError, "user folder"):
                rekordbox_resync.read_collection(str(text), home=tmp)
            # A link inside home that points outside it is refused.
            with tempfile.TemporaryDirectory() as outside:
                target = Path(outside) / "c.xml"
                target.write_bytes(ElementTree.tostring(LAST))
                link = Path(tmp) / "link.xml"
                try:
                    link.symlink_to(target)
                except (OSError, NotImplementedError):
                    return
                with self.assertRaisesRegex(ValueError, "user folder"):
                    rekordbox_resync.read_collection(str(link), home=tmp)


class MembershipRuleTests(unittest.TestCase):
    def test_plan_membership(self) -> None:
        """Removed in Serato stays out; added in Serato stays; no record is the old behavior.

        Returns:
            None. The test fails if any of the three rules changes.
        """
        plan = last_written.plan_membership({"a", "b", "x"}, ["a", "s"], ["a", "b", "c"], remove_extra=True)
        self.assertEqual(plan.add, ("c",))
        self.assertEqual(plan.kept_out, ("b",))
        self.assertEqual(plan.left_alone, ("s",))
        self.assertEqual(plan.remove, ())
        first = last_written.plan_membership(None, ["a", "s"], ["a", "b"], remove_extra=True)
        self.assertEqual((first.add, first.remove), (("b",), ("s",)))


class PlaylistIdentityTests(unittest.TestCase):
    """Re-export counts updated vs added playlists and never suffixes a name (#547)."""

    def test_first_export_counts_every_playlist_as_added(self) -> None:
        ours = doc([("1", A, {}, [])], {"Openers": ["1"], "Closers": ["1"]})
        identity = rekordbox_resync.playlist_identity(ours, None, None)
        self.assertEqual(identity["added_count"], 2)
        self.assertEqual(identity["updated_count"], 0)
        self.assertEqual(identity["suffixed"], [])
        self.assertIn("Playlist (1)", rekordbox_resync.identity_lines(identity)[0])

    def test_second_export_updates_the_same_path(self) -> None:
        ours = doc([("1", A, {}, [])], {"Openers": ["1"]})
        base = last_written.ExportRecord()
        base.playlists["Openers"] = [last_written.path_key(A)]
        identity = rekordbox_resync.playlist_identity(ours, None, base)
        self.assertEqual(identity["updated"], ["Openers"])
        self.assertEqual(identity["added_count"], 0)
        self.assertNotIn("Openers (1)", identity["updated"])

    def test_renamed_destination_is_added_under_the_original_name(self) -> None:
        ours = doc([("1", A, {}, [])], {"Openers": ["1"]})
        theirs = doc([("1", A, {}, [])], {"Friday": ["1"]})
        identity = rekordbox_resync.playlist_identity(ours, theirs, None)
        self.assertEqual(identity["added"], ["Openers"])
        self.assertEqual(identity["updated_count"], 0)
        self.assertNotIn("Friday", identity["added"])
        self.assertEqual(playlist(theirs, "Friday"), ["1"])


if __name__ == "__main__":
    unittest.main()
