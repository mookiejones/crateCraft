"""Beatgrid fixtures for the two Serato DJ Pro 5.2.0 grid fixes (issue #548).

Serato 5.2.0 fixed two bugs that can change a stored grid: a Flexible grid
applied while Beatgrid Mode was Fixed, and a Warp Marker before Grid Start
that blocked setting a new grid. These payloads are synthetic and
spec-derived, built with ``tests/fixtures/build_fixtures.beatgrid_payload``.
A 5.2.0 library was probed on 2026-12-13 (issue #548). These payloads were
not captured from that library. The cases read bytes only. They do not open
a live Serato library.
"""

from __future__ import annotations

import struct
import unittest

import rekordbox
import tags
from tests.fixtures.build_fixtures import beatgrid_payload

# Fixed mode: one terminal marker that stores the BPM. No earlier markers.
FIXED_MODE = beatgrid_payload([{"position": 0.12, "bpm": 124.0}], 0x5A)

# The 5.0 Flexible-grid bug: Fixed mode, but one marker per tempo change.
FLEXIBLE_IN_FIXED = beatgrid_payload(
    [
        {"position": 0.12, "beats": 64},
        {"position": 31.08, "beats": 64},
        {"position": 62.05, "bpm": 124.0},
    ],
    0x5A,
)

# A Warp Marker stored before Grid Start: the first marker sits before 0 s.
WARP_BEFORE_GRID_START = beatgrid_payload(
    [
        {"position": -0.5, "beats": 4},
        {"position": 1.5, "bpm": 120.0},
    ],
    0x5A,
)


class FixedModeGridTests(unittest.TestCase):
    """A Fixed-mode grid reads as one marker and exports as one tempo."""

    def test_fixed_mode_is_one_terminal_marker(self) -> None:
        """Read a Fixed-mode payload as one marker with its BPM.

        Returns:
            None. The test fails if the reader rejects it, invents a second
            marker, or loses the BPM.
        """
        self.assertIsNone(tags.beatgrid_issue_code(FIXED_MODE))
        markers = tags._parse_beatgrid(FIXED_MODE)
        self.assertEqual(len(markers), 1)
        self.assertAlmostEqual(float(markers[0]["position"]), 0.12, places=5)
        self.assertEqual(markers[0]["bpm"], 124.0)
        entries = rekordbox.tempo_entries(markers)
        self.assertEqual([entry["Bpm"] for entry in entries], ["124.00"])
        self.assertEqual(entries[0]["Battito"], "1")

    def test_flexible_grid_in_fixed_mode_keeps_every_marker(self) -> None:
        """Keep each marker the 5.0 bug stored, without collapsing them.

        Returns:
            None. The test fails if a marker is dropped or reordered, so a
            grid Serato 5.2.0 rewrites would not be seen as a change.
        """
        self.assertIsNone(tags.beatgrid_issue_code(FLEXIBLE_IN_FIXED))
        markers = tags._parse_beatgrid(FLEXIBLE_IN_FIXED)
        self.assertEqual([marker.get("beats") for marker in markers[:2]], [64, 64])
        self.assertEqual(markers[-1]["bpm"], 124.0)
        positions = [float(marker["position"]) for marker in markers]
        self.assertEqual(positions, sorted(positions))
        self.assertNotEqual(
            tags._parse_beatgrid(FIXED_MODE),
            markers,
        )
        self.assertEqual(len(rekordbox.tempo_entries(markers)), 3)


class WarpBeforeGridStartTests(unittest.TestCase):
    """A marker before Grid Start is read and exported at 0, not dropped."""

    def test_warp_marker_before_grid_start_is_read(self) -> None:
        """Read a first marker stored before 0 seconds.

        Returns:
            None. The test fails if the reader rejects the payload or
            changes the stored negative position.
        """
        self.assertIsNone(tags.beatgrid_issue_code(WARP_BEFORE_GRID_START))
        markers = tags._parse_beatgrid(WARP_BEFORE_GRID_START)
        self.assertEqual(len(markers), 2)
        self.assertEqual(float(markers[0]["position"]), -0.5)
        self.assertEqual(markers[0]["beats"], 4)
        self.assertEqual(markers[1]["bpm"], 120.0)

    def test_warp_marker_before_grid_start_exports_at_zero(self) -> None:
        """Export that marker at 0 with the BPM from its stored span.

        ``clamped`` counts only times the MP3 correction pushed below 0,
        so a stored negative time does not add to it.

        Returns:
            None. The test fails if a time is written below 0, if a marker
            is dropped, or if the BPM from the stored span drifts.
        """
        markers = tags._parse_beatgrid(WARP_BEFORE_GRID_START)
        stats: dict[str, int] = {}
        entries = rekordbox.tempo_entries(markers, stats=stats)
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0]["Inizio"], "0.000")
        self.assertEqual(entries[0]["Bpm"], "120.00")
        self.assertEqual(entries[1]["Inizio"], "1.500")
        self.assertEqual(stats.get("clamped", 0), 0)
        self.assertEqual(stats.get("grid_markers"), 2)
        for entry in entries:
            self.assertGreaterEqual(float(entry["Inizio"]), 0.0)

    def test_payload_bytes_are_what_the_spec_says(self) -> None:
        """Pin the fixture bytes so a builder change cannot hide a format change.

        Returns:
            None. The test fails if the version byte, count, or first float
            is not the documented layout.
        """
        self.assertEqual(WARP_BEFORE_GRID_START[0], 1)
        self.assertEqual(int.from_bytes(WARP_BEFORE_GRID_START[2:6], "big"), 2)
        self.assertEqual(struct.unpack(">f", WARP_BEFORE_GRID_START[6:10])[0], -0.5)
        self.assertEqual(len(WARP_BEFORE_GRID_START), 6 + 2 * 8 + 1)


if __name__ == "__main__":
    unittest.main()
