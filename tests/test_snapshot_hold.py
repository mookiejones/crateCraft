"""Label, hold, and compare for snapshots.

The cases use a temporary library. They do not open a live Serato
database.
"""

from __future__ import annotations

import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import app_config
import serato_web.completeness as completeness
from library import LibraryError
from tests.fixture import TempLibrary
from tests.test_snapshots import _drive
from tests.test_untrusted_input import _crate


def _digest(path: Path) -> str:
    """Hash one file or every file under a directory.

    Args:
        path: File or directory.

    Returns:
        SHA-256 of the bytes, with relative names mixed in for a directory.
    """
    digest = hashlib.sha256()
    if path.is_file():
        digest.update(path.read_bytes())
        return digest.hexdigest()
    for item in sorted(path.rglob("*")):
        if item.is_file():
            digest.update(item.relative_to(path).as_posix().encode())
            digest.update(item.read_bytes())
    return digest.hexdigest()


class _ConfigCase(unittest.TestCase):
    """Point settings at a throwaway directory for one test."""

    def setUp(self) -> None:
        """Create an empty config directory.

        Returns:
            None.
        """
        self._tmp = tempfile.TemporaryDirectory()
        self.config = Path(self._tmp.name) / "config"
        self.config.mkdir()
        self._env = mock.patch.dict(
            os.environ, {app_config.CONFIG_ENV: str(self.config)}
        )
        self._env.start()
        self._running = mock.patch("snapshots.serato_dj_running", return_value=False)
        self._running.start()
        self._block = mock.patch("snapshots.write_block_message", return_value=None)
        self._block.start()

    def tearDown(self) -> None:
        """Remove the temporary config directory.

        Returns:
            None.
        """
        self._block.stop()
        self._running.stop()
        self._env.stop()
        self._tmp.cleanup()


class SnapshotHoldTests(_ConfigCase):
    """Hold blocks prune. A label stays on the manifest. Compare is read-only."""

    def test_held_snapshot_stays_when_prune_is_confirmed(self) -> None:
        """Refuse prune of a held snapshot before the copy gate.

        Returns:
            None. The test fails if the directory is removed or the code
            is not ``snapshot_held``.
        """
        with TempLibrary() as temp:
            _music, _serato, store = _drive(temp.root, temp.db)
            first = store.take("manual", "keep")
            store.take("manual", "other copy")
            store.set_held(first["id"], True, confirm=True)
            folder = store._snapshot_dir(first["id"])
            with self.assertRaises(LibraryError) as ctx:
                store.prune(first["id"], confirm=True)
            self.assertEqual(ctx.exception.code, "snapshot_held")
            self.assertEqual(
                str(ctx.exception),
                "This backup is held. Release the hold before pruning it.",
            )
            self.assertTrue(completeness.is_complete(folder))
            self.assertTrue(folder.is_dir())

    def test_release_without_confirm_keeps_the_hold(self) -> None:
        """A release preview does not clear held.

        Returns:
            None. The test fails if the manifest drops the hold.
        """
        with TempLibrary() as temp:
            _music, _serato, store = _drive(temp.root, temp.db)
            saved = store.take("manual", "keep")
            store.set_held(saved["id"], True, confirm=True)
            preview = store.set_held(saved["id"], False, confirm=False)
            self.assertTrue(preview["preview"])
            self.assertFalse(preview["held"])
            listed = store.list_snapshots()
            row = next(item for item in listed if item["id"] == saved["id"])
            self.assertTrue(row["held"])

    def test_unheld_snapshot_still_needs_another_copy(self) -> None:
        """One complete copy still raises ``copies_need_more``.

        Returns:
            None. The test fails if prune removes the only snapshot.
        """
        with TempLibrary() as temp:
            _music, _serato, store = _drive(temp.root, temp.db)
            saved = store.take("manual", "only copy")
            folder = store._snapshot_dir(saved["id"])
            with self.assertRaises(LibraryError) as ctx:
                store.prune(saved["id"], confirm=True)
            self.assertEqual(ctx.exception.code, "copies_need_more")
            self.assertTrue(folder.is_dir())

    def test_newline_label_is_refused(self) -> None:
        """A new line or carriage return leaves the manifest unchanged.

        Returns:
            None. The test fails if the label is stored.
        """
        with TempLibrary() as temp:
            _music, _serato, store = _drive(temp.root, temp.db)
            saved = store.take("manual", "label")
            folder = store._snapshot_dir(saved["id"])
            before = _digest(folder)
            for bad in ("Friday\nset", "Friday\rset"):
                with self.assertRaises(LibraryError) as ctx:
                    store.set_label(saved["id"], bad)
                self.assertEqual(ctx.exception.code, "snapshot_label")
                self.assertEqual(
                    str(ctx.exception),
                    "A backup label cannot contain a new line.",
                )
            self.assertEqual(_digest(folder), before)
            row = next(item for item in store.list_snapshots() if item["id"] == saved["id"])
            self.assertEqual(row["label"], "")

    def test_empty_label_clears_and_long_label_is_capped(self) -> None:
        """Whitespace clears a label. Text past 80 characters is cut.

        Returns:
            None. The test fails if the stored label is longer than 80
            or if a blank label remains.
        """
        with TempLibrary() as temp:
            _music, _serato, store = _drive(temp.root, temp.db)
            saved = store.take("manual", "label")
            long_text = "A" * 100
            stored = store.set_label(saved["id"], "  " + long_text + "  ")
            self.assertEqual(stored["label"], "A" * 80)
            cleared = store.set_label(saved["id"], "   ")
            self.assertEqual(cleared["label"], "")
            row = next(item for item in store.list_snapshots() if item["id"] == saved["id"])
            self.assertEqual(row["label"], "")
            self.assertFalse(row["held"])

    def test_compare_does_not_change_snapshots_or_the_library(self) -> None:
        """Compare two snapshots and leave both directories and the database.

        A crate file written between the two takes shows up as added.

        Returns:
            None. The test fails if a snapshot directory or
            ``master.sqlite`` changes, or if the new crate is missing
            from the diff.
        """
        with TempLibrary() as temp:
            _music, serato, store = _drive(temp.root, temp.db)
            first = store.take("manual", "before")
            subcrates = serato / "Subcrates"
            subcrates.mkdir()
            (subcrates / "Friday.crate").write_bytes(_crate(["Users/music/a.mp3"]))
            second = store.take("manual", "after")
            before_master = _digest(temp.db)
            before_first = _digest(store._snapshot_dir(first["id"]))
            before_second = _digest(store._snapshot_dir(second["id"]))
            diff = store.compare(first["id"], second["id"])
            self.assertTrue(diff["dry_run"])
            self.assertFalse(diff["changed"])
            names = [item["name"] for item in diff["crates"]["added"]]
            self.assertIn("Friday", names)
            self.assertEqual(_digest(temp.db), before_master)
            self.assertEqual(_digest(store._snapshot_dir(first["id"])), before_first)
            self.assertEqual(_digest(store._snapshot_dir(second["id"])), before_second)
            with self.assertRaises(Exception):
                store.compare(first["id"], first["id"])
