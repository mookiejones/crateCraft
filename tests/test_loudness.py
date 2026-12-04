"""Loudness flags in the Ready gig check (#544).

Audio is synthetic WAV written into a temporary folder. The live Serato
library is not opened. Audio bytes and the database are hashed before and
after each check.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import sqlite3
import struct
import tempfile
import unittest
import wave
from contextlib import redirect_stdout
from datetime import datetime, timezone
from io import StringIO
from pathlib import Path
from unittest import mock

import numpy as np

import app_config
import gig_check
import loudness
from tests.test_gig_check import _add_crate, _add_track, _write_db

NOW = datetime(2026, 10, 28, 12, 0, tzinfo=timezone.utc)
ROOT = Path(__file__).resolve().parents[1]


def _sine(seconds: float, amplitude: float, freq: float = 997.0) -> np.ndarray:
    t = np.arange(int(44_100 * seconds)) / 44_100
    return amplitude * np.sin(2 * math.pi * freq * t)


def _wav(path: Path, amplitude: float, seconds: float = 2.0) -> Path:
    samples = np.clip(_sine(seconds, amplitude) * 32767, -32768, 32767).astype("<i2")
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(44_100)
        handle.writeframes(samples.tobytes())
    return path


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class MeasureTests(unittest.TestCase):
    def test_full_scale_997_hz_sine_reads_minus_3_lufs(self) -> None:
        # BS.1770 calibration: a 0 dBFS 997 Hz sine on one channel is -3.01.
        self.assertEqual(loudness.integrated([_sine(10, 1.0)]), -3.0)
        self.assertEqual(loudness.integrated([_sine(10, 0.1)]), -23.0)

    def test_k_weighting_matches_the_48k_reference_at_997_hz(self) -> None:
        weights = loudness.k_weights(48_000, 48_000)
        self.assertAlmostEqual(10 * math.log10(weights[997]), 0.691, places=2)
        self.assertLess(10 * math.log10(weights[20]), -10)

    def test_chunk_boundaries_do_not_change_the_value(self) -> None:
        whole = _sine(6, 0.3)
        pieces = [whole[i : i + 1234] for i in range(0, whole.size, 1234)]
        self.assertEqual(loudness.integrated([whole]), loudness.integrated(pieces))

    def test_silence_and_short_audio_have_no_value(self) -> None:
        self.assertIsNone(loudness.integrated([np.zeros(44_100 * 3)]))
        self.assertIsNone(loudness.integrated([np.ones(1000)]))

    def test_relative_gate_ignores_a_quiet_tail(self) -> None:
        loud = _sine(8, 0.5)
        tail = _sine(8, 0.005)
        self.assertAlmostEqual(
            loudness.integrated([loud, tail]) or 0, loudness.integrated([loud]) or 0, delta=0.2
        )


class CrateTests(unittest.TestCase):
    def setUp(self) -> None:
        self._config = tempfile.TemporaryDirectory()
        self._env = mock.patch.dict(os.environ, {app_config.CONFIG_ENV: self._config.name})
        self._env.start()
        self._music = tempfile.TemporaryDirectory()
        self.music = Path(self._music.name)

    def tearDown(self) -> None:
        self._env.stop()
        self._music.cleanup()
        self._config.cleanup()

    def _tracks(self, amplitudes: list[float]) -> list[tuple[str, str, str]]:
        rows = []
        for index, amplitude in enumerate(amplitudes):
            path = _wav(self.music / f"t{index}.wav", amplitude)
            rows.append((str(path), f"Track {index}", "DJ"))
        return rows

    def test_quiet_outlier_is_flagged_and_the_audio_is_unchanged(self) -> None:
        tracks = self._tracks([0.5, 0.5, 0.45, 0.5, 0.05])
        before = {path: _digest(Path(path)) for path, _t, _a in tracks}
        check = loudness.crate_check(tracks, measure=True)
        self.assertEqual(check.measured, 5)
        self.assertEqual([item.title for item in check.outliers], ["Track 4"])
        self.assertLess(check.outliers[0].gap, -loudness.GAP)
        self.assertEqual({path: _digest(Path(path)) for path, _t, _a in tracks}, before)
        self.assertEqual(sorted(p.name for p in self.music.iterdir()), [f"t{i}.wav" for i in range(5)])
        self.assertEqual(loudness.cache_path().parent, app_config.config_dir())

    def test_typical_crate_flags_nothing(self) -> None:
        check = loudness.crate_check(self._tracks([0.5, 0.4, 0.45, 0.5, 0.35]), measure=True)
        self.assertIsNotNone(check.median)
        self.assertEqual(check.outliers, ())

    def test_no_cache_reads_nothing_and_flags_nothing(self) -> None:
        tracks = self._tracks([0.5, 0.5, 0.5, 0.05])
        with mock.patch.object(loudness, "measure_many", side_effect=AssertionError("decoded")):
            check = loudness.crate_check(tracks)
        self.assertIsNone(check.median)
        self.assertEqual((check.measured, check.unmeasured, check.outliers), (0, 4, ()))
        self.assertFalse(loudness.cache_path().exists())

    def test_second_check_reads_the_cache_and_a_changed_file_is_measured_again(self) -> None:
        tracks = self._tracks([0.5, 0.5, 0.5, 0.05])
        loudness.crate_check(tracks, measure=True)
        with mock.patch.object(loudness, "measure_many", side_effect=AssertionError("decoded")):
            cached = loudness.crate_check(tracks)
        self.assertEqual(cached.measured, 4)
        self.assertEqual(len(cached.outliers), 1)
        quiet = Path(tracks[3][0])
        _wav(quiet, 0.5, seconds=2.5)
        os.utime(quiet, ns=(1, 1))
        stale = loudness.crate_check(tracks)
        self.assertEqual((stale.measured, stale.unmeasured, stale.outliers), (3, 1, ()))
        stored = json.loads(loudness.cache_path().read_text(encoding="utf-8"))
        self.assertEqual(stored["version"], loudness.VERSION)

    def test_unreadable_file_is_counted_and_not_flagged(self) -> None:
        tracks = self._tracks([0.5, 0.5, 0.5])
        junk = self.music / "junk.mp3"
        junk.write_bytes(b"<html>not audio</html>")
        tracks.append((str(junk), "Junk", ""))
        check = loudness.crate_check(tracks, measure=True)
        self.assertEqual(check.unreadable, 1)
        self.assertEqual(check.outliers, ())
        again = loudness.crate_check(tracks)
        self.assertEqual(again.unreadable, 1)

    def test_half_quiet_crate_flags_nothing(self) -> None:
        # Two loud and two quiet: no majority sits with the median.
        check = loudness.crate_check(self._tracks([0.5, 0.5, 0.02, 0.02]), measure=True)
        self.assertEqual(check.outliers, ())

    def test_cache_save_failure_still_returns_values(self) -> None:
        tracks = self._tracks([0.5, 0.5, 0.5, 0.05])
        with mock.patch.object(loudness.os, "replace", side_effect=OSError("full")):
            check = loudness.crate_check(tracks, measure=True)
        self.assertEqual(len(check.outliers), 1)


class GigReadyTests(unittest.TestCase):
    def setUp(self) -> None:
        self._config = tempfile.TemporaryDirectory()
        self._env = mock.patch.dict(os.environ, {app_config.CONFIG_ENV: self._config.name})
        self._env.start()
        self._root = tempfile.TemporaryDirectory()
        self.root = Path(self._root.name)
        amplitudes = [0.5, 0.5, 0.45, 0.5, 0.03]
        self.paths = [_wav(self.root / f"song {i}.wav", amp) for i, amp in enumerate(amplitudes)]

        def setup(conn: sqlite3.Connection) -> None:
            _add_crate(conn, 5, "Friday")
            for index, path in enumerate(self.paths, start=1):
                _add_track(conn, index, str(path), title=f"Song {index}", crate_id=5)

        self.database = _write_db(self.root, setup)

    def tearDown(self) -> None:
        self._env.stop()
        self._root.cleanup()
        self._config.cleanup()

    def test_ready_lists_the_quiet_track_without_writing(self) -> None:
        before = {path: _digest(path) for path in [*self.paths, self.database]}
        report = gig_check.run_gig_check(self.database, crate_id=5, now=NOW, measure_loudness=True)
        line = next(item for item in report.holding_it_back if item.code == "loudness_outliers")
        self.assertFalse(line.hard_red)
        self.assertIn("1 track in the selected crate is 6 LU or more away", line.summary)
        self.assertFalse(report.hard_red)
        assert report.loudness is not None
        self.assertEqual([item.title for item in report.loudness.outliers], ["Song 5"])
        body = gig_check.report_to_dict(report)
        assert isinstance(body["loudness"], dict)
        self.assertEqual(body["loudness"]["outliers"][0]["title"], "Song 5")
        self.assertIsNone(body["loudness"]["structure"])
        self.assertEqual({path: _digest(path) for path in [*self.paths, self.database]}, before)
        self.assertFalse((self.root / "master.sqlite-wal").exists())

    def test_no_cache_is_not_a_ready_fail(self) -> None:
        baseline = gig_check.run_gig_check(self.database, crate_id=5, now=NOW)
        assert baseline.loudness is not None
        self.assertEqual(baseline.loudness.unmeasured, 5)
        self.assertNotIn("loudness_outliers", [line.code for line in baseline.holding_it_back])
        measured = gig_check.run_gig_check(self.database, crate_id=5, now=NOW, measure_loudness=True)
        self.assertEqual(measured.score, baseline.score - gig_check.LOUDNESS_POINTS)
        self.assertEqual(measured.hard_red, baseline.hard_red)

    def test_whole_space_has_no_loudness_block(self) -> None:
        report = gig_check.run_gig_check(self.database, now=NOW, measure_loudness=True)
        self.assertIsNone(report.loudness)
        self.assertIsNone(gig_check.report_to_dict(report)["loudness"])
        self.assertFalse(loudness.cache_path().exists())

    def test_cli_prints_the_same_rows(self) -> None:
        out = StringIO()
        with mock.patch.object(gig_check, "run_gig_check", wraps=gig_check.run_gig_check) as spy:
            with redirect_stdout(out), mock.patch("session_flush.warn"):
                gig_check.main(["--database", str(self.database), "--crate", "5", "--loudness"])
        self.assertTrue(spy.call_args.kwargs["measure_loudness"])
        text = out.getvalue()
        self.assertIn("Loudness\n", text)
        self.assertIn("Song 5:", text)
        self.assertIn("LU quieter", text)
        self.assertIn("away from the crate's loudness", text)
        self.assertIn("Structure: no section analysis yet.", text)
        cold = StringIO()
        loudness.cache_path().unlink()
        with redirect_stdout(cold), mock.patch("session_flush.warn"):
            gig_check.main(["--database", str(self.database), "--crate", "5"])
        self.assertIn("Run with --loudness to measure.", cold.getvalue())
        self.assertIn("5 tracks not measured yet.", cold.getvalue())

    def test_docs_and_policy(self) -> None:
        import write_policy

        self.assertIn("loudness.py", dict(write_policy.FILESYSTEM_ALLOW))
        agents = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("`loudness.py`", agents)
        self.assertEqual(agents, (ROOT / "CLAUDE.md").read_text(encoding="utf-8"))
        self.assertIn("loudness=measure", (ROOT / "docs" / "architecture.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
