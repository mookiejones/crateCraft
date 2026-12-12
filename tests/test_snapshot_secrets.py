"""Saved keys stay out of a snapshot unless Take is asked to include them.

Restore can put back one part. A note after restore stays on this computer.
The key text is never in a manifest, a receipt, or a note.
"""

from __future__ import annotations

import json
import os
import sqlite3
import stat
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import app_config
import jobs
import library
import server
import snapshot_frames
import snapshots
from serato_web.completeness import write_complete_marker
from tests.fixture import TempLibrary
from tests.test_setup import _request
from tests.test_snapshots import _audio_file, _crate, _drive, _quiet, _set_user_version

KEY = "cratecraft-test-key-598"
OTHER = "cratecraft-other-key-598"
TOKEN = "cratecraft-test-token-598"
EXTRA = "cratecraft-extra-token-598"
BAD = "bad key!!"


def _user_version(path: Path) -> int:
    """Read ``PRAGMA user_version``.

    Args:
        path: Database file.

    Returns:
        The header user version.
    """
    conn = sqlite3.connect(path)
    try:
        row = conn.execute("PRAGMA user_version").fetchone()
    finally:
        conn.close()
    assert row is not None
    return int(row[0])


def _flip_frames(path: Path) -> None:
    """Flip the last byte of each stored Serato frame.

    Args:
        path: Audio file that already has frames.
    """
    frames = snapshot_frames.read_stored_frames(path)
    data = bytearray(path.read_bytes())
    for blob in frames.values():
        index = data.find(blob)
        if index < 0:
            raise AssertionError("stored frame was not found")
        data[index + len(blob) - 1] ^= 0xFF
    path.write_bytes(bytes(data))


def _hits(root: Path, needle: bytes) -> list[str]:
    """Return relative files under ``root`` whose bytes contain ``needle``.

    Args:
        root: Directory to walk.
        needle: Bytes that must not leak.

    Returns:
        Paths relative to ``root``. Shortcuts are not followed.
    """
    found: list[str] = []
    if not root.is_dir():
        return found
    for path in root.rglob("*"):
        if path.is_symlink() or not path.is_file():
            continue
        if needle in path.read_bytes():
            found.append(path.relative_to(root).as_posix())
    return found


class SnapshotSecretsTests(unittest.TestCase):
    """Take and restore a saved key only when that part is chosen."""

    def setUp(self) -> None:
        """Point settings at an empty directory for this test.

        Returns:
            None.
        """
        self._tmp = tempfile.TemporaryDirectory()
        self.config = Path(self._tmp.name) / "config"
        self.config.mkdir()
        self._env = mock.patch.dict(os.environ, {app_config.CONFIG_ENV: str(self.config)})
        self._env.start()
        # library.status asks the process list, not store.serato_running.
        # A live Serato DJ would block every library-part restore.
        self._running = mock.patch("snapshots.serato_dj_running", return_value=False)
        self._running.start()

    def tearDown(self) -> None:
        """Drop the temporary settings directory.

        Returns:
            None.
        """
        self._running.stop()
        self._env.stop()
        self._tmp.cleanup()

    def _write_settings(self, body: dict[str, object]) -> None:
        """Write raw settings, including keys ``save_settings`` would drop.

        Args:
            body: JSON object to store.
        """
        app_config.settings_path().write_text(
            json.dumps(body, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )

    def _settings(self) -> dict[str, object]:
        """Return the raw settings object.

        Returns:
            Parsed ``settings.json``. An unreadable file is an empty object.
        """
        path = app_config.settings_path()
        if not path.is_file():
            return {}
        parsed = json.loads(path.read_text(encoding="utf-8"))
        self.assertIsInstance(parsed, dict)
        assert isinstance(parsed, dict)
        return parsed

    def test_unticked_take_omits_the_key_even_when_the_key_is_invalid(self) -> None:
        """A normal snapshot does not read or copy the saved key.

        Returns:
            None.
        """
        self._write_settings({"language": "es", "acoustid_user_key": BAD, "vendor_token": TOKEN})
        with TempLibrary() as temp:
            _music, _serato, store = _drive(temp.root, temp.db)
            saved = store.take("manual", "No key.")
            self.assertIs(saved["contains_secrets"], False)
            folder = store._snapshot_dir(saved["id"])
            self.assertFalse((folder / "secrets.json").exists())
            self.assertEqual(_hits(folder, BAD.encode("utf-8")), [])
            self.assertEqual(_hits(folder, TOKEN.encode("utf-8")), [])
            self.assertNotIn(BAD, json.dumps(store.list_snapshots()))

    def test_ticked_take_stores_the_key_only_in_secrets_json(self) -> None:
        """The key is in secrets.json. The manifest and the list omit it.

        Returns:
            None.
        """
        self._write_settings({
            "language": "es",
            "acoustid_user_key": KEY,
            "vendor_token": TOKEN,
            "install_id": "not-a-secret",
        })
        recorded: list[int] = []
        real_chmod = os.chmod

        def _record(path: object, file_mode: int) -> None:
            if Path(os.fspath(path)).name == "secrets.json":
                recorded.append(file_mode)
            real_chmod(path, file_mode)

        with TempLibrary() as temp:
            _music, _serato, store = _drive(temp.root, temp.db)
            with mock.patch("snapshots.os.chmod", side_effect=_record):
                saved = store.take("manual", "With key.", include_secrets=True)
            self.assertIs(saved["contains_secrets"], True)
            folder = store._snapshot_dir(saved["id"])
            secret = folder / "secrets.json"
            self.assertTrue(secret.is_file())
            self.assertFalse(secret.is_symlink())
            self.assertEqual(recorded, [0o600])
            reported = stat.S_IMODE(secret.stat().st_mode)
            if os.name == "nt":
                # Windows keeps a read-only bit, not an owner-only mode.
                # 0o600 leaves that bit clear, so the file stays writable.
                self.assertNotEqual(reported & stat.S_IWRITE, 0)
            else:
                self.assertEqual(reported, 0o600)
            body = secret.read_text(encoding="utf-8")
            self.assertIn(KEY, body)
            self.assertIn(TOKEN, body)
            self.assertNotIn("install_id", body)
            manifest = (folder / "manifest.json").read_text(encoding="utf-8")
            self.assertNotIn(KEY, manifest)
            self.assertNotIn(TOKEN, manifest)
            self.assertIn("secrets_sha256", manifest)
            listed = json.dumps(store.list_snapshots())
            self.assertNotIn(KEY, listed)
            self.assertNotIn(TOKEN, listed)
            hits = _hits(folder, KEY.encode("utf-8"))
            self.assertEqual(hits, ["secrets.json"])

    def test_ticked_take_with_no_secret_values_writes_no_secrets_file(self) -> None:
        """Whitespace and an empty file do not claim a saved key.

        Returns:
            None.
        """
        self._write_settings({"language": "es", "acoustid_user_key": "   ", "vendor_token": "  "})
        with TempLibrary() as temp:
            _music, _serato, store = _drive(temp.root, temp.db)
            saved = store.take("manual", "Empty secrets.", include_secrets=True)
            self.assertIs(saved["contains_secrets"], False)
            self.assertFalse((store._snapshot_dir(saved["id"]) / "secrets.json").exists())

    def test_ticked_take_rejects_an_invalid_key_before_a_snapshot_exists(self) -> None:
        """A bad key is refused and is not echoed. No directory is published.

        Returns:
            None.
        """
        self._write_settings({"acoustid_user_key": BAD})
        with TempLibrary() as temp:
            _music, _serato, store = _drive(temp.root, temp.db)
            before = [item["id"] for item in store.list_snapshots()]
            with self.assertRaises(snapshots.SnapshotError) as caught:
                store.take("manual", "Bad key.", include_secrets=True)
            self.assertEqual(caught.exception.message, "The saved key is not valid.")
            self.assertIsNone(caught.exception.__cause__)
            self.assertNotIn(BAD, caught.exception.message)
            self.assertEqual([item["id"] for item in store.list_snapshots()], before)
            self.assertFalse(store.manifests.exists() and any(store.manifests.iterdir()))

    def test_restore_one_part_leaves_the_others(self) -> None:
        """Drives, frames, and the database can each be restored alone.

        Returns:
            None.
        """
        with TempLibrary() as temp:
            music, serato, store = _drive(temp.root, temp.db)
            _quiet(store)
            track = music / "track.mp3"
            _audio_file(track)
            crate = serato / "Subcrates" / "House.crate"
            crate.parent.mkdir(parents=True)
            original_crate = _crate(["track.mp3"])
            crate.write_bytes(original_crate)
            original_audio = track.read_bytes()
            original_version = _user_version(temp.db)
            saved = store.take("manual", "All three parts.")
            crate.write_bytes(_crate(["other.mp3"]))
            _flip_frames(track)
            _set_user_version(temp.db, original_version + 7)
            dirty_crate = crate.read_bytes()
            dirty_audio = track.read_bytes()
            dirty_version = _user_version(temp.db)
            self.assertNotEqual(dirty_crate, original_crate)
            self.assertNotEqual(dirty_audio, original_audio)
            self.assertNotEqual(dirty_version, original_version)

            store.restore(saved["id"], parts=["drives"])
            self.assertEqual(crate.read_bytes(), original_crate)
            self.assertEqual(track.read_bytes(), dirty_audio)
            self.assertEqual(_user_version(temp.db), dirty_version)

            crate.write_bytes(dirty_crate)
            store.restore(saved["id"], parts=["frames"])
            self.assertEqual(track.read_bytes(), original_audio)
            self.assertEqual(crate.read_bytes(), dirty_crate)
            self.assertEqual(_user_version(temp.db), dirty_version)

            store.restore(saved["id"], parts=["database"])
            self.assertEqual(_user_version(temp.db), original_version)
            self.assertEqual(crate.read_bytes(), dirty_crate)
            self.assertEqual(track.read_bytes(), original_audio)

    def test_empty_unknown_and_string_parts_are_refused(self) -> None:
        """An empty list, an unknown name, and a bare string do not restore.

        Returns:
            None.
        """
        with TempLibrary() as temp:
            _music, _serato, store = _drive(temp.root, temp.db)
            saved = store.take("manual", "Parts.")
            with self.assertRaises(snapshots.SnapshotError) as empty:
                store.restore(saved["id"], parts=[])
            self.assertEqual(empty.exception.message, "Choose at least one part.")
            for parts in (["nope"], "frames", ["frames", 1]):
                with self.subTest(parts=parts):
                    with self.assertRaises(snapshots.SnapshotError) as caught:
                        store.restore(saved["id"], parts=parts)
                    self.assertEqual(caught.exception.message, "That restore part is not valid.")

    def test_library_restore_reports_the_write_block_before_incomplete(self) -> None:
        """A missing snapshot still reports the write block.

        Returns:
            None. The test fails if completeness runs first.
        """
        with TempLibrary() as temp:
            _music, _serato, store = _drive(temp.root, temp.db)
            with mock.patch(
                "snapshots.write_block_message",
                return_value="Protect Library is unknown",
            ):
                with self.assertRaises(snapshots.SnapshotError) as empty:
                    store.restore("not-a-snapshot", parts=[])
                self.assertEqual(empty.exception.message, "Choose at least one part.")
                with self.assertRaises(snapshots.SnapshotBlocked) as caught:
                    store.restore("not-a-snapshot")
            self.assertIn("Protect Library is unknown", caught.exception.message)
            self.assertNotIn("incomplete", caught.exception.message)

    def test_secrets_only_without_a_file_writes_nothing(self) -> None:
        """No secrets file is a no-op, including while Serato is open.

        A shortcut is not followed.

        Returns:
            None.
        """
        self._write_settings({"language": "es", "acoustid_user_key": OTHER})
        with TempLibrary() as temp:
            _music, _serato, store = _drive(temp.root, temp.db)
            saved = store.take("manual", "No secrets file.")
            store.serato_running = lambda: True
            before = [item["id"] for item in store.list_snapshots()]
            log_before = safe_log(temp.db)
            result = store.restore(saved["id"], parts=["secrets"])
            self.assertIs(result["ok"], True)
            self.assertIsNone(result["undo_snapshot"])
            self.assertEqual(result["feedback"], {"ask": False})
            self.assertIsNone(result["receipt_id"])
            self.assertEqual(result["parts"], ["secrets"])
            self.assertEqual([item["id"] for item in store.list_snapshots()], before)
            self.assertEqual(safe_log(temp.db), log_before)
            self.assertEqual(self._settings()["acoustid_user_key"], OTHER)
            folder = store._snapshot_dir(saved["id"])
            target = self.config / "linked-secret.json"
            target.write_text(json.dumps({"acoustid_user_key": KEY}) + "\n", encoding="utf-8")
            os.symlink(target, folder / "secrets.json")
            linked = store.restore(saved["id"], parts=["secrets"])
            self.assertIsNone(linked["undo_snapshot"])
            self.assertEqual(self._settings()["acoustid_user_key"], OTHER)
            self.assertFalse((self.config / "restore-feedback.json").exists())

    def test_secrets_only_restores_the_key_and_leaves_the_library(self) -> None:
        """The key comes back. Crates and audio stay. Language stays.

        Returns:
            None.
        """
        self._write_settings({
            "language": "es",
            "acoustid_user_key": KEY,
            "vendor_token": TOKEN,
        })
        with TempLibrary() as temp:
            music, serato, store = _drive(temp.root, temp.db)
            track = music / "track.mp3"
            _audio_file(track)
            crate = serato / "Subcrates" / "House.crate"
            crate.parent.mkdir(parents=True)
            crate.write_bytes(_crate(["track.mp3"]))
            saved = store.take("manual", "Secrets.", include_secrets=True)
            self._write_settings({
                "language": "es",
                "acoustid_user_key": OTHER,
                "vendor_token": "gone-token-598",
                "extra_token": EXTRA,
            })
            library_before = {
                "crate": crate.read_bytes(),
                "audio": track.read_bytes(),
                "database": temp.db.read_bytes(),
            }
            ids_before = [item["id"] for item in store.list_snapshots()]
            store.serato_running = lambda: True
            result = store.restore(saved["id"], parts=["secrets"])
            self.assertIs(result["ok"], True)
            self.assertIsNone(result["undo_snapshot"])
            self.assertEqual(result["feedback"], {"ask": True})
            receipt_id = result["receipt_id"]
            self.assertIsInstance(receipt_id, str)
            assert isinstance(receipt_id, str)
            self.assertNotIn(receipt_id, ids_before)
            self.assertFalse(store._snapshot_dir(receipt_id).exists())
            self.assertEqual(crate.read_bytes(), library_before["crate"])
            self.assertEqual(track.read_bytes(), library_before["audio"])
            self.assertEqual(temp.db.read_bytes(), library_before["database"])
            self.assertEqual([item["id"] for item in store.list_snapshots()], ids_before)
            settings = self._settings()
            self.assertEqual(settings["language"], "es")
            self.assertEqual(settings["acoustid_user_key"], KEY)
            self.assertEqual(settings["vendor_token"], TOKEN)
            self.assertNotIn("extra_token", settings)
            receipt = store.read_receipt(receipt_id)
            self.assertEqual(receipt["restored"], saved["id"])
            self.assertNotIn(KEY, json.dumps(receipt))
            self.assertFalse((self.config / "restore-feedback.json").exists())

    def test_default_restore_does_not_copy_the_key(self) -> None:
        """Missing parts restore the library and leave the live key.

        The snapshot taken first does not include the key.

        Returns:
            None.
        """
        self._write_settings({"language": "es", "acoustid_user_key": KEY})
        with TempLibrary() as temp:
            _music, serato, store = _drive(temp.root, temp.db)
            _quiet(store)
            crate = serato / "Subcrates" / "House.crate"
            crate.parent.mkdir(parents=True)
            original = _crate(["track.mp3"])
            crate.write_bytes(original)
            saved = store.take("manual", "Keyed.", include_secrets=True)
            self._write_settings({"language": "es", "acoustid_user_key": OTHER})
            crate.write_bytes(_crate(["other.mp3"]))
            result = store.restore(saved["id"])
            self.assertEqual(crate.read_bytes(), original)
            self.assertEqual(self._settings()["acoustid_user_key"], OTHER)
            self.assertEqual(self._settings()["language"], "es")
            undo = store.load(str(result["undo_snapshot"]))
            self.assertIs(undo["info"]["contains_secrets"], False)
            self.assertEqual(result["feedback"], {"ask": True})
            self.assertFalse((self.config / "restore-feedback.json").exists())

    def test_library_failure_before_verify_does_not_change_the_key(self) -> None:
        """A fault after the files are copied rolls the library back first.

        The saved key is still the live key.

        Returns:
            None.
        """
        self._write_settings({"acoustid_user_key": KEY, "language": "es"})
        with TempLibrary() as temp:
            _music, serato, store = _drive(temp.root, temp.db)
            _quiet(store)
            crate = serato / "Subcrates" / "House.crate"
            crate.parent.mkdir(parents=True)
            crate.write_bytes(_crate(["track.mp3"]))
            saved = store.take("manual", "Keyed library.", include_secrets=True)
            self._write_settings({"acoustid_user_key": OTHER, "language": "es"})
            dirty = _crate(["other.mp3"])
            crate.write_bytes(dirty)

            def boom() -> None:
                raise snapshots.SnapshotError("stop after apply")

            store.restore_fault = snapshots.RestoreFault(after_apply=boom)
            with self.assertRaises(snapshots.SnapshotError) as caught:
                store.restore(saved["id"], parts=["database", "drives", "frames", "secrets"])
            self.assertIn("put back", caught.exception.message)
            self.assertEqual(crate.read_bytes(), dirty)
            self.assertEqual(self._settings()["acoustid_user_key"], OTHER)
            self.assertFalse((self.config / "restore-feedback.json").exists())

    def test_hash_mismatch_does_not_write_settings(self) -> None:
        """A secrets file that does not match its hash is not applied.

        Returns:
            None.
        """
        self._write_settings({"acoustid_user_key": KEY, "language": "es"})
        with TempLibrary() as temp:
            _music, _serato, store = _drive(temp.root, temp.db)
            saved = store.take("manual", "Keyed.", include_secrets=True)
            self._write_settings({"acoustid_user_key": OTHER, "language": "es"})
            secret = store._snapshot_dir(saved["id"]) / "secrets.json"
            data = bytearray(secret.read_bytes())
            data[0] ^= 0x01
            secret.write_bytes(bytes(data))
            write_complete_marker(store._snapshot_dir(saved["id"]))
            with self.assertRaises(snapshots.SnapshotError) as caught:
                store.restore(saved["id"], parts=["secrets"])
            self.assertEqual(caught.exception.message, "That snapshot could not be read.")
            self.assertEqual(self._settings()["acoustid_user_key"], OTHER)

    def test_feedback_redacts_the_key_and_dismiss_writes_nothing(self) -> None:
        """A note keeps the fact and drops the key. Dismiss does not save it.

        Returns:
            None.
        """
        self._write_settings({"acoustid_user_key": KEY, "language": "es"})
        with TempLibrary() as temp:
            _music, _serato, store = _drive(temp.root, temp.db)
            saved = store.take("manual", "Keyed.", include_secrets=True)
            self._write_settings({"acoustid_user_key": OTHER, "language": "es"})
            result = store.restore(saved["id"], parts=["secrets"])
            receipt_id = str(result["receipt_id"])
            note = ("pad-" * 120) + KEY + "-tail"
            written = store.record_feedback(receipt_id, True, note)
            self.assertEqual(written, {"ok": True, "wrote": True})
            feedback = (self.config / "restore-feedback.json").read_text(encoding="utf-8")
            self.assertIn("[redacted]", feedback)
            self.assertNotIn(KEY, feedback)
            self.assertNotIn("cratecraft-test-key", feedback)
            self.assertNotIn(OTHER, feedback)
            with self.assertRaises(snapshots.SnapshotError) as missing:
                store.record_feedback("missing-receipt", True, "no")
            self.assertEqual(missing.exception.status, 404)


def safe_log(master: Path) -> list[dict[str, object]]:
    """Return the operation log, or an empty list when it is absent.

    Args:
        master: Library database.

    Returns:
        Log rows.
    """
    import safe_write

    return safe_write.read_log(master)


class SnapshotSecretsApiTests(unittest.TestCase):
    """POST /api/snapshots reads the include flag and does not restore early."""

    def setUp(self) -> None:
        """Start a fixture library and isolate settings.

        Returns:
            None.
        """
        self.library = TempLibrary()
        self.library.__enter__()
        self._tmp = tempfile.TemporaryDirectory()
        self.config = Path(self._tmp.name) / "config"
        logs = Path(self._tmp.name) / "logs"
        self.config.mkdir()
        logs.mkdir()
        self._env = mock.patch.dict(
            os.environ,
            {app_config.CONFIG_ENV: str(self.config), app_config.LOG_ENV: str(logs)},
        )
        self._env.start()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        host, port = self.httpd.server_address
        self.base = f"http://{host}:{port}"

    def tearDown(self) -> None:
        """Stop the server and remove the temporary files.

        Returns:
            None.
        """
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=3)
        self._env.stop()
        self._tmp.cleanup()
        self.library.__exit__(None, None, None)

    def test_create_include_secrets_and_confirm_false_writes_nothing(self) -> None:
        """The flag is read. A restore that is not confirmed does not write.

        Returns:
            None.
        """
        app_config.settings_path().write_text(
            json.dumps({"acoustid_user_key": KEY, "language": "es"}, indent=2) + "\n",
            encoding="utf-8",
        )
        status, created = _request(self.base, "/api/snapshots", {
            "action": "create",
            "include_secrets": True,
        })
        self.assertEqual(status, 200)
        assert isinstance(created, dict)
        snapshot = created["snapshot"]
        assert isinstance(snapshot, dict)
        self.assertIs(snapshot["contains_secrets"], True)
        snapshot_id = str(snapshot["id"])
        version = _user_version(self.library.db)
        _set_user_version(self.library.db, version + 3)
        with mock.patch.object(snapshots.SnapshotStore, "restore") as spy:
            plan_status, plan = _request(self.base, "/api/snapshots", {
                "action": "restore",
                "id": snapshot_id,
                "confirm": False,
                "parts": ["frames"],
            })
        self.assertEqual(plan_status, 200)
        assert isinstance(plan, dict)
        self.assertIs(plan["dry_run"], True)
        spy.assert_not_called()
        self.assertEqual(_user_version(self.library.db), version + 3)
        with mock.patch.object(
            snapshots.SnapshotStore,
            "restore",
            return_value={"ok": True, "receipt_id": "receipt-598", "undo_snapshot": None},
        ) as restore:
            confirm_status, body = _request(self.base, "/api/snapshots", {
                "action": "restore",
                "id": snapshot_id,
                "confirm": True,
                "parts": ["frames"],
            })
        self.assertEqual(confirm_status, 200)
        self.assertEqual(body, {"ok": True, "receipt_id": "receipt-598", "undo_snapshot": None})
        self.assertEqual(restore.call_args.kwargs["parts"], ["frames"])
        self.assertEqual(restore.call_args.args[0], snapshot_id)
        dismissed, dismiss_body = _request(self.base, "/api/snapshots", {
            "action": "restore-feedback",
            "id": "receipt-598",
            "dismiss": True,
            "note": KEY,
        })
        self.assertEqual(dismissed, 200)
        self.assertEqual(dismiss_body, {"ok": True, "wrote": False})
        self.assertFalse((self.config / "restore-feedback.json").exists())

    def test_a_string_of_parts_is_rejected(self) -> None:
        """A bare string is not a list of part names.

        Returns:
            None.
        """
        with self.assertRaises(library.LibraryError) as caught:
            jobs.start({
                "kind": "snapshot_restore",
                "id": "20261028T000000000000Z-aaaa1111",
                "confirm": True,
                "parts": "frames",
            })
        self.assertEqual(caught.exception.message, "That restore part is not valid.")
        self.assertEqual(caught.exception.status, 400)
        with mock.patch.object(jobs, "_worker"):
            started = jobs.start({
                "kind": "snapshot_restore",
                "id": "20261028T000000000000Z-aaaa1111",
                "confirm": True,
                "parts": ["frames"],
            })
        self.assertIsNone(started["receipt_id"])
        self.assertEqual(jobs._jobs[str(started["id"])]["_body"]["parts"], ["frames"])


if __name__ == "__main__":
    unittest.main()
