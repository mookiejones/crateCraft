"""Stale stick check. Temp folders only. The stick and the library stay unread-only."""

from __future__ import annotations

import hashlib
import json
import os
import threading
import unittest
from unittest import mock
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import app_config
import drive_check
import library
import loss_codes
import stale_stick
import server
from tests.fixture import TempLibrary, open_database


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _listing(root: Path) -> list[tuple[str, int]]:
    rows: list[tuple[str, int]] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for name in sorted(filenames):
            file = Path(dirpath) / name
            size = -1 if file.is_symlink() else file.stat().st_size
            rows.append((str(file.relative_to(root)), size))
    return rows


def _touch(path: Path, when: int, text: str = "audio") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    os.utime(path, (when, when))


class StaleStickTests(unittest.TestCase):
    def setUp(self) -> None:
        self.fixture = TempLibrary().__enter__()
        self._config = tempfile_dir()
        self._env = mock.patch.dict(
            os.environ, {app_config.CONFIG_ENV: self._config.name}
        )
        self._env.start()
        self.stick = Path(self._config.name) / "stick"
        self.stick.mkdir()
        self.audio = Path(self._config.name) / "audio"
        self.audio.mkdir()

    def tearDown(self) -> None:
        self._env.stop()
        self._config.cleanup()
        self.fixture.__exit__(None, None, None)

    def test_read_does_not_write_the_library_or_the_stick(self) -> None:
        old = 1_600_000_000
        exported = 1_700_000_000
        _touch(self.audio / "same-a.mp3", old)
        _touch(self.stick / "PIONEER" / "rekordbox" / "export.pdb", exported, "pdb")
        _set_track(self.fixture.db, 1, str(self.audio / "same-a.mp3"), "same-a.mp3", old)
        _add_crate(self.fixture.db, 10, "Friday", (1,), via="container_id")
        before_db = _sha(self.fixture.db)
        before_stick = _listing(self.stick)
        result = stale_stick.check(str(self.stick), "Serato Library", filesystem="apfs")
        self.assertEqual(_sha(self.fixture.db), before_db)
        self.assertEqual(_listing(self.stick), before_stick)
        self.assertEqual(result["missing_count"], 1)
        missing = result["crates"][0]["missing"]
        self.assertEqual(missing[0]["code"], loss_codes.NOT_ON_STICK)
        saved = Path(self._config.name) / "stick-checks.json"
        self.assertTrue(str(saved.resolve()).startswith(str(Path(self._config.name).resolve())))
        payload = json.loads(saved.read_text(encoding="utf-8"))
        self.assertEqual(set(payload), {"reports"})
        row = payload["reports"][0]
        self.assertEqual(
            set(row),
            {"id", "checked_at", "stick", "target", "missing_count", "coverage"},
        )
        self.assertNotIn("crates", row)
        self.assertNotIn("passed", row)
        text = Path(stale_stick.__file__).read_text(encoding="utf-8")
        self.assertIn("library.read_conn", text)
        self.assertNotIn("safe_write", text)
        self.assertNotIn("crate_action", text)
        self.assertNotIn("diskutil", text)
        self.assertNotIn("urllib", text)
        self.assertNotIn("socket", text)

    def test_reasons_and_both_membership_schemas(self) -> None:
        old = 1_600_000_000
        exported = 1_700_000_000
        newer = 1_800_000_000
        _touch(self.audio / "old.mp3", old)
        _touch(self.audio / "new.mp3", newer)
        _touch(self.stick / "PIONEER" / "rekordbox" / "export.pdb", exported, "pdb")
        (self.stick / "kept.mp3").write_text("on stick", encoding="utf-8")
        _set_track(self.fixture.db, 1, str(self.audio / "old.mp3"), "old.mp3", old)
        _set_track(self.fixture.db, 2, str(self.audio / "new.mp3"), "new.mp3", old)
        _insert_asset(
            self.fixture.db,
            3,
            r"Z:\Music\kept.mp3",
            "kept.mp3",
            10,
            None,
        )
        _insert_asset(
            self.fixture.db,
            4,
            r"Z:\Music\bad?.mp3",
            "bad?.mp3",
            10,
            None,
        )
        _insert_asset(
            self.fixture.db,
            5,
            "/Volumes/cratecraft-stale-absent/Music/gone.mp3",
            "gone.mp3",
            10,
            None,
        )
        _insert_asset(
            self.fixture.db,
            6,
            str(self.audio / "huge.mp3"),
            "huge.mp3",
            old,
            drive_check.FAT32_MAX_BYTES + 1,
        )
        _touch(self.audio / "huge.mp3", old)
        _insert_asset(self.fixture.db, 7, "Music/relative.mp3", "relative.mp3", 10, None)
        _insert_asset(self.fixture.db, 8, r"Z:\Music\gone.mp3", "gone.mp3", 10, None)
        _add_crate(
            self.fixture.db,
            10,
            "Friday",
            (1, 2, 3, 4, 5, 6, 7, 8),
            via="container_id",
        )
        fat = stale_stick.check(str(self.stick), "Serato Library", filesystem="fat32")
        by_path = {row["path"]: row["code"] for row in fat["crates"][0]["missing"]}
        self.assertNotIn(r"Z:\Music\kept.mp3", by_path)
        self.assertEqual(by_path[str(self.audio / "old.mp3")], loss_codes.NOT_ON_STICK)
        self.assertEqual(by_path[str(self.audio / "new.mp3")], loss_codes.ADDED_AFTER_EXPORT)
        self.assertEqual(by_path[r"Z:\Music\bad?.mp3"], loss_codes.FORMAT_UNSUPPORTED)
        # ``/Volumes`` is a drive on macOS. On Windows it is not absolute.
        # ``Z:`` is a drive on Windows. On macOS it is not absolute.
        posix_offline = "/Volumes/cratecraft-stale-absent/Music/gone.mp3"
        letter_offline = r"Z:\Music\gone.mp3"
        if os.name == "nt":
            self.assertEqual(by_path[posix_offline], loss_codes.FILE_MISSING)
            self.assertEqual(by_path[letter_offline], loss_codes.SOURCE_OFFLINE)
        else:
            self.assertEqual(by_path[posix_offline], loss_codes.SOURCE_OFFLINE)
            self.assertEqual(by_path[letter_offline], loss_codes.FILE_MISSING)
        self.assertEqual(by_path[str(self.audio / "huge.mp3")], loss_codes.FORMAT_UNSUPPORTED)
        self.assertEqual(by_path["Music/relative.mp3"], loss_codes.FILE_MISSING)
        plain = stale_stick.check(str(self.stick), "Serato Library", filesystem="apfs")
        plain_codes = {row["path"]: row["code"] for row in plain["crates"][0]["missing"]}
        self.assertEqual(plain_codes[str(self.audio / "huge.mp3")], loss_codes.NOT_ON_STICK)
        self.assertEqual(plain_codes[r"Z:\Music\bad?.mp3"], loss_codes.FORMAT_UNSUPPORTED)

        with open_database(self.fixture.db) as conn:
            conn.execute("DELETE FROM container_asset")
            conn.execute("DELETE FROM container WHERE id = 10")
        _add_crate(self.fixture.db, 11, "Saturday", (1,), via="location_container")
        joined = stale_stick.check(str(self.stick), "Serato Library", filesystem="apfs")
        self.assertEqual(joined["crates"][0]["name"], "Saturday")
        self.assertEqual(joined["crates"][0]["missing"][0]["code"], loss_codes.NOT_ON_STICK)

    def test_time_added_newer_than_the_export_is_added_after(self) -> None:
        old = 1_600_000_000
        exported = 1_700_000_000
        added = 1_800_000_000
        _touch(self.audio / "old.mp3", old)
        _touch(self.stick / "PIONEER" / "rekordbox" / "export.pdb", exported, "pdb")
        _set_track(self.fixture.db, 1, str(self.audio / "old.mp3"), "old.mp3", added)
        _add_crate(self.fixture.db, 10, "Friday", (1,), via="container_id")
        result = stale_stick.check(str(self.stick), "Serato Library", filesystem="apfs")
        self.assertEqual(result["crates"][0]["missing"][0]["code"], loss_codes.ADDED_AFTER_EXPORT)

    def test_serato_only_does_not_pass_the_other_formats(self) -> None:
        folder = self.stick / "_Serato_"
        folder.mkdir()
        (folder / "database V2").write_bytes(b"v2")
        result = stale_stick.check(str(self.stick), "Serato Library", filesystem="apfs")
        self.assertEqual(result["coverage"]["serato"], "checked")
        self.assertTrue(result["passed"]["serato"])
        self.assertEqual(result["coverage"]["export_pdb"], "not_checked")
        self.assertFalse(result["passed"]["export_pdb"])
        self.assertEqual(result["coverage"]["onelibrary"], "not_checked")
        self.assertFalse(result["passed"]["onelibrary"])
        self.assertEqual(result["target"], "_Serato_")
        for item_id, word in result["coverage"].items():
            if word != "checked":
                self.assertFalse(result["passed"][item_id])

    def test_onelibrary_folder_counts_as_checked_and_unreadable_does_not_pass(self) -> None:
        folder = self.stick / "OneLibrary"
        folder.mkdir()
        (folder / "note.txt").write_text("x", encoding="utf-8")
        export = self.stick / "PIONEER" / "rekordbox" / "export.pdb"
        export.parent.mkdir(parents=True)
        export.write_bytes(b"pdb")
        os.chmod(export, 0)
        try:
            try:
                with open(export, "rb") as handle:
                    handle.read(1)
                still_readable = True
            except OSError:
                still_readable = False
            if still_readable:
                real_open = open

                def refuse_export(file, mode="r", *args, **kwargs):
                    if os.path.basename(os.fspath(file)).casefold() == "export.pdb":
                        raise OSError("unreadable")
                    return real_open(file, mode, *args, **kwargs)

                with mock.patch("builtins.open", refuse_export):
                    result = stale_stick.check(
                        str(self.stick), "Serato Library", filesystem="apfs"
                    )
            else:
                result = stale_stick.check(
                    str(self.stick), "Serato Library", filesystem="apfs"
                )
        finally:
            os.chmod(export, 0o644)
        self.assertEqual(result["coverage"]["onelibrary"], "checked")
        self.assertTrue(result["passed"]["onelibrary"])
        self.assertEqual(result["coverage"]["export_pdb"], "checked")
        self.assertFalse(result["passed"]["export_pdb"])
        self.assertEqual(result["target"], "export.pdb")

    def test_empty_library_has_no_missing_tracks(self) -> None:
        result = stale_stick.check(str(self.stick), "Serato Library", filesystem="apfs")
        self.assertEqual(result["missing_count"], 0)
        self.assertEqual(result["crates"], [])
        self.assertEqual(result["target"], "")
        self.assertEqual(
            set(result["coverage"]),
            {"export_pdb", "onelibrary", "serato"},
        )

    def test_missing_library_and_unmounted_drive(self) -> None:
        missing = self.fixture.root / "nope.sqlite"
        library.MASTER = str(missing)
        with self.assertRaises(library.LibraryError) as caught:
            stale_stick.check(str(self.stick), "Serato Library", filesystem="apfs")
        self.assertEqual(caught.exception.status, 404)
        self.assertFalse((Path(self._config.name) / "stick-checks.json").exists())
        self.assertEqual(_listing(self.stick), [])
        library.MASTER = str(self.fixture.db)
        for drive in (
            "",
            "Music",
            "stick\x00",
            "\x00",
            "/Volumes/cratecraft-stale-missing",
        ):
            with self.assertRaises(library.LibraryError) as refused:
                stale_stick.check(drive, "Serato Library", filesystem="apfs")
            self.assertEqual(refused.exception.status, 400)
            if drive:
                self.assertEqual(
                    refused.exception.message, "That drive is not connected."
                )

    def test_symlink_on_the_stick_is_not_the_file(self) -> None:
        outside = Path(self._config.name) / "outside.mp3"
        outside.write_text("no", encoding="utf-8")
        (self.stick / "same-a.mp3").symlink_to(outside)
        export = self.stick / "PIONEER" / "rekordbox" / "export.pdb"
        export.parent.mkdir(parents=True)
        real = Path(self._config.name) / "real.pdb"
        real.write_bytes(b"pdb")
        export.symlink_to(real)
        _touch(self.audio / "same-a.mp3", 10)
        _set_track(self.fixture.db, 1, str(self.audio / "same-a.mp3"), "same-a.mp3", 10)
        _add_crate(self.fixture.db, 10, "Friday", (1,), via="container_id")
        result = stale_stick.check(str(self.stick), "Serato Library", filesystem="apfs")
        self.assertEqual(result["coverage"]["export_pdb"], "not_checked")
        self.assertFalse(result["passed"]["export_pdb"])
        self.assertEqual(result["missing_count"], 1)
        self.assertEqual(result["crates"][0]["missing"][0]["code"], loss_codes.NOT_ON_STICK)
        with self.assertRaises(library.LibraryError) as space:
            stale_stick.check(str(self.stick), "Not a space", filesystem="apfs")
        self.assertEqual(space.exception.status, 400)

    def test_reports_are_newest_first_and_capped(self) -> None:
        first = stale_stick.check(str(self.stick), "Serato Library", filesystem="apfs")
        second = stale_stick.check(str(self.stick), "Serato Library", filesystem="apfs")
        saved = json.loads(
            (Path(self._config.name) / "stick-checks.json").read_text(encoding="utf-8")
        )
        self.assertEqual(saved["reports"][0]["id"], second["id"])
        self.assertEqual(saved["reports"][1]["id"], first["id"])
        for _ in range(stale_stick.REPORT_CAP):
            stale_stick.check(str(self.stick), "Serato Library", filesystem="apfs")
        capped = json.loads(
            (Path(self._config.name) / "stick-checks.json").read_text(encoding="utf-8")
        )
        self.assertEqual(len(capped["reports"]), stale_stick.REPORT_CAP)

    def test_casefold_name_on_the_stick_is_not_missing(self) -> None:
        (self.stick / "SAME-A.MP3").write_text("x", encoding="utf-8")
        _set_track(self.fixture.db, 1, str(self.audio / "same-a.mp3"), "same-a.mp3", 10)
        _add_crate(self.fixture.db, 10, "Friday", (1,), via="container_id")
        result = stale_stick.check(str(self.stick), "Serato Library", filesystem="apfs")
        self.assertEqual(result["missing_count"], 0)
        self.assertEqual(result["crates"][0]["missing"], [])


class RouteTests(unittest.TestCase):
    def test_get_is_read_only(self) -> None:
        fixture = TempLibrary().__enter__()
        config = tempfile_dir()
        env = mock.patch.dict(os.environ, {app_config.CONFIG_ENV: config.name})
        env.start()
        stick = Path(config.name) / "stick"
        stick.mkdir()
        before = _sha(fixture.db)
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        host, port = httpd.server_address[:2]
        base = f"http://{host}:{port}"
        try:
            with urllib.request.urlopen(
                f"{base}/api/stale-stick?drive={urllib.request.quote(str(stick))}"
                "&space=Serato%20Library",
                timeout=10,
            ) as response:
                body = json.loads(response.read().decode("utf-8"))
            with self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(
                    f"{base}/api/stale-stick?drive=&space=Serato%20Library",
                    timeout=10,
                )
            refused = json.loads(caught.exception.read().decode("utf-8"))
        finally:
            httpd.shutdown()
            httpd.server_close()
            after = _sha(Path(fixture.db))
            env.stop()
            config.cleanup()
            fixture.__exit__(None, None, None)
        self.assertEqual(body["missing_count"], 0)
        self.assertIn("coverage", body)
        self.assertEqual(after, before)
        self.assertEqual(caught.exception.code, 400)
        self.assertIn("error", refused)


def tempfile_dir():
    import tempfile

    return tempfile.TemporaryDirectory()


def _set_track(db: Path, asset_id: int, portable: str, file_name: str, added: int) -> None:
    with open_database(db) as conn:
        conn.execute(
            """
            UPDATE asset
            SET portable_id = ?, file_name = ?, time_added = ?
            WHERE id = ?
            """,
            (portable, file_name, added, asset_id),
        )


def _insert_asset(
    db: Path,
    asset_id: int,
    portable: str,
    file_name: str,
    added: int,
    size: int | None,
) -> None:
    with open_database(db) as conn:
        conn.execute(
            """
            INSERT INTO asset
                (id, name, file_name, portable_id, time_added, file_size, is_missing)
            VALUES (?, ?, ?, ?, ?, ?, 0)
            """,
            (asset_id, file_name, file_name, portable, added, size),
        )
        conn.execute(
            "INSERT INTO space_asset (id, asset_id, space_id) VALUES (?, ?, 1)",
            (asset_id, asset_id),
        )


def _add_crate(db: Path, crate_id: int, name: str, asset_ids: tuple[int, ...], *, via: str) -> None:
    with open_database(db) as conn:
        conn.execute(
            """
            INSERT INTO container
                (id, parent_id, name, type, list_order, space_id, time_added)
            VALUES (?, 1, ?, 1, ?, 1, 1)
            """,
            (crate_id, name, crate_id),
        )
        if via == "location_container":
            conn.execute(
                """
                INSERT INTO location (id, path)
                VALUES (?, '')
                ON CONFLICT(id) DO NOTHING
                """,
                (1,),
            )
            conn.execute(
                """
                INSERT INTO location_container (id, container_id, location_id)
                VALUES (?, ?, 1)
                """,
                (crate_id, crate_id),
            )
        for index, asset_id in enumerate(asset_ids, start=1):
            if via == "location_container":
                conn.execute(
                    """
                    INSERT INTO container_asset
                        (id, asset_id, location_container_id, container_id, list_order)
                    VALUES (?, ?, ?, NULL, ?)
                    """,
                    (crate_id * 100 + index, asset_id, crate_id, index),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO container_asset
                        (id, asset_id, location_container_id, container_id, list_order)
                    VALUES (?, ?, NULL, ?, ?)
                    """,
                    (crate_id * 100 + index, asset_id, crate_id, index),
                )
