"""Warn-only set-crate spacing on Ready (#582).

Each test builds a temporary database. The live Serato library is not
opened. File hashes are taken before and after the check.
"""

from __future__ import annotations

import hashlib
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

import gig_check
import set_spacing
from tests.test_gig_check import _add_crate, _add_track, _write_db

NOW = datetime(2026, 10, 28, 12, 0, tzinfo=timezone.utc)


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _track(
    asset_id: int, title: str, artist: str, crate: str = "Friday"
) -> set_spacing.SpacingTrack:
    return set_spacing.SpacingTrack(asset_id, title, artist, crate)


class StemTests(unittest.TestCase):
    def test_remix_and_edit_share_the_original_stem(self) -> None:
        self.assertEqual(set_spacing.song_stem("Club Dub"), "club dub")
        self.assertEqual(set_spacing.song_stem("Club Dub (Remix)"), "club dub")
        self.assertEqual(set_spacing.song_stem("Club Dub (Radio Edit)"), "club dub")
        self.assertEqual(set_spacing.song_stem("Club Dub Remix"), "club dub")

    def test_a_plain_title_keeps_mix_when_it_is_the_song_name(self) -> None:
        self.assertEqual(set_spacing.song_stem("Club Mix"), "club mix")
        self.assertEqual(set_spacing.song_stem("Club Mix (Remix)"), "club mix")


class CheckCratesTests(unittest.TestCase):
    def test_original_plus_remix_is_flagged(self) -> None:
        result = set_spacing.check_crates(
            [
                (
                    "Friday",
                    (
                        _track(1, "Club Dub", "Nova"),
                        _track(2, "Club Dub (Remix)", "Nova"),
                    ),
                )
            ]
        )
        self.assertEqual(len(result.same_song), 1)
        self.assertEqual(result.same_song[0].stem, "club dub")
        self.assertEqual(
            [item.title for item in result.same_song[0].tracks],
            ["Club Dub", "Club Dub (Remix)"],
        )

    def test_edit_pair_is_flagged(self) -> None:
        result = set_spacing.check_crates(
            [
                (
                    "Friday",
                    (
                        _track(1, "Harbor", "Ivy"),
                        _track(2, "Harbor (Radio Edit)", "Ivy"),
                    ),
                )
            ]
        )
        self.assertEqual(len(result.same_song), 1)
        self.assertEqual(result.same_song[0].stem, "harbor")

    def test_same_artist_back_to_back_is_flagged(self) -> None:
        result = set_spacing.check_crates(
            [
                (
                    "Friday",
                    (
                        _track(1, "One", "Nova"),
                        _track(2, "Two", "Nova"),
                    ),
                )
            ]
        )
        self.assertEqual(result.same_song, ())
        self.assertEqual(len(result.same_artist), 1)
        self.assertEqual(result.same_artist[0].first.title, "One")
        self.assertEqual(result.same_artist[0].second.title, "Two")

    def test_same_artist_with_a_gap_is_not_back_to_back(self) -> None:
        result = set_spacing.check_crates(
            [
                (
                    "Friday",
                    (
                        _track(1, "One", "Nova"),
                        _track(2, "Two", "Ivy"),
                        _track(3, "Three", "Nova"),
                    ),
                )
            ]
        )
        self.assertEqual(result.same_artist, ())
        self.assertFalse(result.flagged())

    def test_a_crate_with_neither_stays_quiet(self) -> None:
        result = set_spacing.check_crates(
            [
                (
                    "Friday",
                    (
                        _track(1, "One", "Nova"),
                        _track(2, "Two", "Ivy"),
                    ),
                )
            ]
        )
        self.assertEqual(result.same_song, ())
        self.assertEqual(result.same_artist, ())
        self.assertFalse(result.flagged())

    def test_two_copies_of_the_same_title_are_not_versions(self) -> None:
        result = set_spacing.check_crates(
            [
                (
                    "Friday",
                    (
                        _track(1, "Club Dub", "Nova"),
                        _track(2, "Club Dub", "Nova"),
                    ),
                )
            ]
        )
        self.assertEqual(result.same_song, ())
        self.assertEqual(len(result.same_artist), 1)

    def test_the_same_title_by_another_artist_is_not_the_same_song(self) -> None:
        result = set_spacing.check_crates(
            [
                (
                    "Friday",
                    (
                        _track(1, "Club Dub", "Nova"),
                        _track(2, "Club Dub (Remix)", "Ivy"),
                    ),
                )
            ]
        )
        self.assertEqual(result.same_song, ())
        self.assertEqual(result.same_artist, ())

    def test_a_blank_artist_is_not_matched(self) -> None:
        result = set_spacing.check_crates(
            [
                (
                    "Friday",
                    (
                        _track(1, "Club Dub", ""),
                        _track(2, "Club Dub (Remix)", ""),
                    ),
                )
            ]
        )
        self.assertFalse(result.flagged())

    def test_neighbours_do_not_cross_crate_boundaries(self) -> None:
        result = set_spacing.check_crates(
            [
                ("Friday", (_track(1, "One", "Nova", "Friday"),)),
                ("Peak", (_track(2, "Two", "Nova", "Peak"),)),
            ]
        )
        self.assertEqual(result.same_artist, ())


class GigCheckSpacingTests(unittest.TestCase):
    def test_ready_warns_on_a_remix_pair_and_does_not_write(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)

            def setup(conn: sqlite3.Connection) -> None:
                _add_crate(conn, 5, "Friday")
                _add_track(conn, 1, str(root / "a.mp3"), title="Club Dub", artist="Nova", crate_id=5)
                _add_track(
                    conn, 2, str(root / "b.mp3"), title="Club Dub (Remix)", artist="Nova", crate_id=5
                )
                (root / "a.mp3").write_bytes(b"a")
                (root / "b.mp3").write_bytes(b"b")

            database = _write_db(root, setup)
            before = _digest(database)
            names_before = sorted(item.name for item in root.iterdir())
            report = gig_check.run_gig_check(database, crate_id=5, now=NOW)
            self.assertIsNotNone(report.set_spacing)
            assert report.set_spacing is not None
            self.assertEqual(len(report.set_spacing.same_song), 1)
            self.assertEqual(report.set_spacing.same_song[0].stem, "club dub")
            codes = [line.code for line in report.holding_it_back]
            self.assertIn("set_spacing", codes)
            line = next(item for item in report.holding_it_back if item.code == "set_spacing")
            self.assertEqual(line.points, 0)
            self.assertFalse(line.hard_red)
            payload = gig_check.report_to_dict(report)
            spacing = payload["set_spacing"]
            assert isinstance(spacing, dict)
            self.assertEqual(len(spacing["same_song"]), 1)
            text = gig_check.format_report(report)
            self.assertIn("Set spacing", text)
            self.assertIn("Club Dub (Remix)", text)
            self.assertEqual(_digest(database), before)
            self.assertEqual(sorted(item.name for item in root.iterdir()), names_before)

    def test_ready_warns_when_the_same_artist_is_back_to_back(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)

            def setup(conn: sqlite3.Connection) -> None:
                _add_crate(conn, 5, "Friday")
                _add_track(conn, 1, str(root / "a.mp3"), title="One", artist="Nova", crate_id=5)
                _add_track(conn, 2, str(root / "b.mp3"), title="Two", artist="Nova", crate_id=5)
                (root / "a.mp3").write_bytes(b"a")
                (root / "b.mp3").write_bytes(b"b")

            database = _write_db(root, setup)
            report = gig_check.run_gig_check(database, crate_id=5, now=NOW)
            assert report.set_spacing is not None
            self.assertEqual(report.set_spacing.same_song, ())
            self.assertEqual(len(report.set_spacing.same_artist), 1)
            self.assertIn("set_spacing", [line.code for line in report.holding_it_back])

    def test_a_crate_with_neither_does_not_add_a_holding_line(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)

            def setup(conn: sqlite3.Connection) -> None:
                _add_crate(conn, 5, "Friday")
                _add_track(conn, 1, str(root / "a.mp3"), title="One", artist="Nova", crate_id=5)
                _add_track(conn, 2, str(root / "b.mp3"), title="Two", artist="Ivy", crate_id=5)
                (root / "a.mp3").write_bytes(b"a")
                (root / "b.mp3").write_bytes(b"b")

            database = _write_db(root, setup)
            quiet = gig_check.run_gig_check(database, crate_id=5, now=NOW)
            assert quiet.set_spacing is not None
            self.assertFalse(quiet.set_spacing.flagged())
            self.assertNotIn("set_spacing", [line.code for line in quiet.holding_it_back])
            whole = gig_check.run_gig_check(database, now=NOW)
            self.assertIsNone(whole.set_spacing)
            self.assertIsNone(gig_check.report_to_dict(whole)["set_spacing"])

    def test_crate_order_follows_list_order_not_asset_id(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)

            def setup(conn: sqlite3.Connection) -> None:
                _add_crate(conn, 5, "Friday")
                _add_track(conn, 1, str(root / "a.mp3"), title="One", artist="Nova", crate_id=5)
                _add_track(conn, 2, str(root / "b.mp3"), title="Two", artist="Ivy", crate_id=5)
                _add_track(conn, 3, str(root / "c.mp3"), title="Three", artist="Nova", crate_id=5)
                conn.execute("UPDATE container_asset SET list_order = 0 WHERE asset_id = 1")
                conn.execute("UPDATE container_asset SET list_order = 2 WHERE asset_id = 2")
                conn.execute("UPDATE container_asset SET list_order = 1 WHERE asset_id = 3")
                (root / "a.mp3").write_bytes(b"a")
                (root / "b.mp3").write_bytes(b"b")
                (root / "c.mp3").write_bytes(b"c")

            database = _write_db(root, setup)
            report = gig_check.run_gig_check(database, crate_id=5, now=NOW)
            assert report.set_spacing is not None
            self.assertEqual(len(report.set_spacing.same_artist), 1)
            pair = report.set_spacing.same_artist[0]
            self.assertEqual(pair.first.title, "One")
            self.assertEqual(pair.second.title, "Three")

    def test_spacing_does_not_drop_the_ready_score(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)

            def setup(conn: sqlite3.Connection) -> None:
                _add_crate(conn, 5, "Friday")
                _add_track(conn, 1, str(root / "a.mp3"), title="Club Dub", artist="Nova", crate_id=5)
                _add_track(
                    conn, 2, str(root / "b.mp3"), title="Club Dub (Remix)", artist="Nova", crate_id=5
                )
                (root / "a.mp3").write_bytes(b"a")
                (root / "b.mp3").write_bytes(b"b")

            database = _write_db(root, setup)
            flagged = gig_check.run_gig_check(database, crate_id=5, now=NOW)
            with tempfile.TemporaryDirectory() as other:
                other_root = Path(other)

                def quiet_setup(conn: sqlite3.Connection) -> None:
                    _add_crate(conn, 5, "Friday")
                    _add_track(
                        conn, 1, str(other_root / "a.mp3"), title="One", artist="Nova", crate_id=5
                    )
                    _add_track(
                        conn, 2, str(other_root / "b.mp3"), title="Two", artist="Ivy", crate_id=5
                    )
                    (other_root / "a.mp3").write_bytes(b"a")
                    (other_root / "b.mp3").write_bytes(b"b")

                quiet_db = _write_db(other_root, quiet_setup)
                quiet = gig_check.run_gig_check(quiet_db, crate_id=5, now=NOW)
            self.assertEqual(flagged.score, quiet.score)
            self.assertEqual(flagged.ready, quiet.ready)
            self.assertFalse(flagged.hard_red)
