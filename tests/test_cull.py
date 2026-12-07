"""Cull adds tracks to a crate named Cull and does not delete files (#527)."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import unittest
import urllib.error
import urllib.request
from contextlib import closing, contextmanager
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Iterator, cast
from unittest import mock
from urllib.parse import quote

import app_config
import cull
import library
import safe_write
import server
from library import LibraryError, SeratoOpen
from tests.fixture import TempLibrary, open_database

SPACE = library.LIBRARY_SPACE


def _digest(path: Path) -> str:
    """Return the SHA-256 of one file."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _images() -> int:
    """Return how many preimage directories the open library has."""
    root = safe_write.store_dir() / "write-images"
    if not root.is_dir():
        return 0
    return sum(1 for child in root.iterdir() if child.is_dir() and not child.is_symlink())


def _members(crate_id: int) -> list[int]:
    """Return asset ids in one crate, in list order."""
    with closing(library.read_conn()) as conn:
        rows = conn.execute(
            """
            SELECT ca.asset_id FROM container_asset ca
            JOIN location_container lc ON lc.id = ca.location_container_id
            WHERE lc.container_id = ?
            ORDER BY ca.list_order, ca.id
            """,
            (crate_id,),
        ).fetchall()
    return [int(row[0]) for row in rows]


def _asset_count() -> int:
    """Return how many asset rows the open library has."""
    with closing(library.read_conn()) as conn:
        row = conn.execute("SELECT COUNT(*) FROM asset").fetchone()
    return int(row[0]) if row is not None else 0


def _cull_rows() -> list[tuple[int, int]]:
    """Return ``(id, type)`` for every visible crate named Cull."""
    with closing(library.read_conn()) as conn:
        rows = conn.execute("SELECT id, name, type FROM container").fetchall()
    found: list[tuple[int, int]] = []
    for row in rows:
        if library.display_name(str(row[1])) == cull.CULL_NAME and int(row[2]) != 0:
            found.append((int(row[0]), int(row[2])))
    return found


def _undo_record() -> dict[str, object] | None:
    """Return the undo record for the open library, if one was stored."""
    path = app_config.config_dir() / cull.STORE_NAME
    if not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        return None
    found = data.get(str(Path(library.MASTER).resolve()))
    if not isinstance(found, dict):
        return None
    return cast(dict[str, object], found)


@contextmanager
def _serato_quit() -> Iterator[None]:
    """Treat Serato as quit so a write test can run."""
    with mock.patch("snapshots.serato_dj_running", return_value=False):
        yield


def _lock(db: Path) -> None:
    """Insert a Serato lock row."""
    with open_database(db) as conn:
        conn.execute(
            "INSERT INTO lock (owner_process_id, owner_process_name) VALUES (99, 'Serato DJ Pro')"
        )


def _source(temp: TempLibrary, assets: list[int] | None = None) -> int:
    """Create a normal crate and return its id."""
    with _serato_quit():
        made = library.crate_action(
            {
                "action": "create",
                "name": "Warmup",
                "space": SPACE,
                "assets": [1, 2] if assets is None else assets,
            }
        )
    raw = made["id"]
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise AssertionError(made)
    return raw


class ClockTests(unittest.TestCase):
    """Preview starts come from BPM and hot-cue names, not from a file write."""

    def test_beatgrid_bpm_and_drop_name_beat_memory_cues(self) -> None:
        clock = cull.preview_clock(
            120,
            [
                {"index": 8, "start_ms": 1000, "name": "Drop"},
                {"index": 3, "start_ms": 9000, "name": "The Drop"},
                {"index": 2, "start_ms": 4000, "name": "drop early"},
            ],
            [{"position": 0.0, "bpm": 100}],
        )
        self.assertEqual(clock["intro_seconds"], 0)
        self.assertAlmostEqual(cast(float, clock["bars_32_seconds"]), 19.2)
        self.assertIsNone(clock["bars_32_reason"])
        self.assertAlmostEqual(cast(float, clock["drop_seconds"]), 4.0)
        self.assertIsNone(clock["drop_reason"])

    def test_stored_bpm_and_last_hot_cue_when_no_drop_name(self) -> None:
        clock = cull.preview_clock(
            120,
            [
                {"index": 0, "start_ms": 500, "name": "Start"},
                {"index": 5, "start_ms": 8000, "name": "End"},
            ],
            [],
        )
        self.assertAlmostEqual(cast(float, clock["bars_32_seconds"]), 16.0)
        self.assertAlmostEqual(cast(float, clock["drop_seconds"]), 8.0)

    def test_unusable_grid_falls_back_to_stored_bpm(self) -> None:
        clock = cull.preview_clock(120, [], [{"bpm": 0}])
        self.assertAlmostEqual(cast(float, clock["bars_32_seconds"]), 16.0)

    def test_no_bpm_and_no_hot_cue_stay_disabled(self) -> None:
        clock = cull.preview_clock(True, [{"index": 8, "start_ms": 1000, "name": "Drop"}], [])
        self.assertIsNone(clock["bars_32_seconds"])
        self.assertEqual(clock["bars_32_reason"], "no_bpm")
        self.assertIsNone(clock["drop_seconds"])
        self.assertEqual(clock["drop_reason"], "no_hot_cue")

    def test_bool_index_is_not_a_hot_cue(self) -> None:
        clock = cull.preview_clock(90, [{"index": True, "start_ms": 1000, "name": "drop"}], [])
        self.assertIsNone(clock["drop_seconds"])
        self.assertEqual(clock["drop_reason"], "no_hot_cue")
        self.assertAlmostEqual(cast(float, clock["bars_32_seconds"]), 32.0 * 60.0 / 90.0)


class ApplyTests(unittest.TestCase):
    """A confirmed batch is one snapshot. Quiet paths do not write."""

    def test_apply_adds_membership_and_keeps_file_row_and_source(self) -> None:
        with TempLibrary() as temp:
            audio = temp.root / "keep.mp3"
            audio.write_bytes(b"keep-these-bytes")
            with open_database(temp.db) as conn:
                conn.execute(
                    "UPDATE asset SET portable_id = ? WHERE id = 1",
                    (str(audio),),
                )
            crate = _source(temp)
            before_assets = _asset_count()
            before_images = _images()
            with _serato_quit():
                applied = cull.apply(temp.db, SPACE, crate, [1])
            self.assertTrue(applied["written"])
            self.assertEqual(applied["added"], [1])
            self.assertEqual(applied["created"], True)
            self.assertIsInstance(applied["snapshot_id"], str)
            self.assertEqual(_images(), before_images + 1)
            cull_id = applied["cull_id"]
            self.assertIsInstance(cull_id, int)
            assert isinstance(cull_id, int)
            self.assertEqual(_members(cull_id), [1])
            self.assertEqual(_members(crate), [1, 2])
            self.assertEqual(_asset_count(), before_assets)
            self.assertEqual(audio.read_bytes(), b"keep-these-bytes")
            with closing(library.read_conn()) as conn:
                row = conn.execute("SELECT id FROM asset WHERE id = 1").fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(len(_cull_rows()), 1)
            self.assertEqual(_cull_rows()[0][1], 1)

    def test_undo_restores_the_one_preimage(self) -> None:
        with TempLibrary() as temp:
            crate = _source(temp)
            with _serato_quit():
                applied = cull.apply(temp.db, SPACE, crate, [1, 2])
                snapshot_id = applied["snapshot_id"]
                assert isinstance(snapshot_id, str)
                undone = cull.undo(snapshot_id)
            self.assertTrue(undone["undone"])
            self.assertEqual(_cull_rows(), [])
            self.assertEqual(_members(crate), [1, 2])
            self.assertEqual(_asset_count(), 2)
            self.assertIsNone(_undo_record())

    def test_preview_and_confirm_false_write_nothing(self) -> None:
        with TempLibrary() as temp:
            crate = _source(temp)
            digest = _digest(temp.db)
            images = _images()
            preview = cull.action(
                {"action": "preview", "space": SPACE, "crate": crate, "ids": [1]}
            )
            quiet = cull.action(
                {
                    "action": "apply",
                    "space": SPACE,
                    "crate": crate,
                    "ids": [1],
                    "confirm": False,
                }
            )
            self.assertTrue(preview["preview"])
            self.assertFalse(preview["written"])
            self.assertEqual(preview["ids"], [1])
            self.assertTrue(quiet["preview"])
            self.assertFalse(quiet["written"])
            self.assertEqual(_digest(temp.db), digest)
            self.assertEqual(_images(), images)
            self.assertEqual(_cull_rows(), [])
            self.assertIsNone(_undo_record())

    def test_empty_batch_writes_nothing_even_if_serato_is_open(self) -> None:
        with TempLibrary() as temp:
            crate = _source(temp)
            _lock(temp.db)
            digest = _digest(temp.db)
            images = _images()
            with mock.patch("library._process_is_serato", return_value=True):
                applied = cull.apply(temp.db, SPACE, crate, [])
            self.assertFalse(applied["written"])
            self.assertFalse(applied["preview"])
            self.assertEqual(_digest(temp.db), digest)
            self.assertEqual(_images(), images)
            self.assertIsNone(_undo_record())

    def test_second_apply_with_nothing_new_does_not_write(self) -> None:
        with TempLibrary() as temp:
            crate = _source(temp)
            with _serato_quit():
                first = cull.apply(temp.db, SPACE, crate, [1])
                images = _images()
                record = _undo_record()
                second = cull.apply(temp.db, SPACE, crate, [1])
            self.assertTrue(first["written"])
            self.assertFalse(second["written"])
            self.assertEqual(second["added"], [])
            self.assertEqual(_images(), images)
            self.assertEqual(_undo_record(), record)
            cull_id = first["cull_id"]
            assert isinstance(cull_id, int)
            self.assertEqual(_members(cull_id), [1])

    def test_second_apply_adds_only_the_new_id(self) -> None:
        with TempLibrary() as temp:
            crate = _source(temp)
            with _serato_quit():
                first = cull.apply(temp.db, SPACE, crate, [1])
                images = _images()
                second = cull.apply(temp.db, SPACE, crate, [1, 2])
            self.assertEqual(second["added"], [2])
            self.assertTrue(second["written"])
            self.assertFalse(second["created"])
            self.assertEqual(_images(), images + 1)
            self.assertNotEqual(second["snapshot_id"], first["snapshot_id"])
            cull_id = second["cull_id"]
            assert isinstance(cull_id, int)
            self.assertEqual(_members(cull_id), [1, 2])
            self.assertEqual(_members(crate), [1, 2])

    def test_existing_cull_crate_is_reused(self) -> None:
        with TempLibrary() as temp:
            with _serato_quit():
                made = library.crate_action(
                    {"action": "create", "name": "Cull", "space": SPACE, "assets": [1]}
                )
            crate = _source(temp)
            existing = made["id"]
            assert isinstance(existing, int)
            with _serato_quit():
                applied = cull.apply(temp.db, SPACE, crate, [1, 2])
            self.assertFalse(applied["created"])
            self.assertEqual(applied["added"], [2])
            self.assertEqual(applied["cull_id"], existing)
            self.assertEqual(len(_cull_rows()), 1)
            self.assertEqual(_members(existing), [1, 2])

    def test_smart_cull_is_refused_before_a_second_crate(self) -> None:
        with TempLibrary() as temp:
            with _serato_quit():
                library.crate_action(
                    {"action": "create", "name": "Cull", "space": SPACE, "smart": True}
                )
            crate = _source(temp)
            digest = _digest(temp.db)
            images = _images()
            with self.assertRaises(LibraryError) as caught:
                cull.apply(temp.db, SPACE, crate, [1])
            self.assertEqual(caught.exception.message, cull.SMART_CRATE)
            self.assertEqual(_digest(temp.db), digest)
            self.assertEqual(_images(), images)
            self.assertEqual(len(_cull_rows()), 1)
            self.assertEqual(_cull_rows()[0][1], 2)
            self.assertIsNone(_undo_record())

    def test_missing_library_does_not_create_a_file(self) -> None:
        with TempLibrary() as temp:
            missing = temp.root / "missing-dir" / "master.sqlite"
            library.MASTER = missing
            with self.assertRaises(LibraryError) as caught:
                cull.list_crate(missing, SPACE, 2)
            self.assertEqual(caught.exception.status, 404)
            self.assertEqual(caught.exception.message, cull.NO_LIBRARY)
            self.assertNotIn("missing-dir", caught.exception.message)
            self.assertFalse(missing.parent.exists())
            with self.assertRaises(LibraryError) as again:
                cull.action(
                    {
                        "action": "apply",
                        "confirm": True,
                        "space": SPACE,
                        "crate": 2,
                        "ids": [1],
                    }
                )
            self.assertEqual(again.exception.message, cull.NO_LIBRARY)
            self.assertFalse(missing.parent.exists())

    def test_symlink_library_is_refused(self) -> None:
        with TempLibrary() as temp:
            link = temp.root / "link.sqlite"
            link.symlink_to(temp.db)
            library.MASTER = link
            digest = _digest(temp.db)
            with self.assertRaises(LibraryError) as caught:
                cull.list_crate(link, SPACE, 2)
            self.assertEqual(caught.exception.message, cull.NO_LIBRARY)
            self.assertEqual(_digest(temp.db), digest)

    def test_missing_crate_and_space_root_do_not_write(self) -> None:
        with TempLibrary() as temp:
            digest = _digest(temp.db)
            images = _images()
            with self.assertRaises(LibraryError) as missing:
                cull.list_crate(temp.db, SPACE, 99999)
            self.assertEqual(missing.exception.status, 400)
            self.assertEqual(missing.exception.message, cull.NOT_IN_SPACE)
            with self.assertRaises(LibraryError) as root:
                cull.list_crate(temp.db, SPACE, 1)
            self.assertEqual(root.exception.message, cull.NEEDS_CRATE)
            with self.assertRaises(LibraryError) as whole:
                cull.action({"action": "preview", "space": SPACE, "crate": "all", "ids": [1]})
            self.assertEqual(whole.exception.message, cull.NEEDS_CRATE)
            self.assertEqual(_digest(temp.db), digest)
            self.assertEqual(_images(), images)

    def test_track_outside_the_crate_is_refused(self) -> None:
        with TempLibrary() as temp:
            crate = _source(temp, [1])
            digest = _digest(temp.db)
            with self.assertRaises(LibraryError) as caught:
                cull.apply(temp.db, SPACE, crate, [2])
            self.assertEqual(caught.exception.message, cull.NOT_IN_CRATE)
            self.assertEqual(_digest(temp.db), digest)
            self.assertEqual(_cull_rows(), [])

    def test_bool_and_string_ids_are_rejected(self) -> None:
        with TempLibrary() as temp:
            crate = _source(temp)
            digest = _digest(temp.db)
            images = _images()
            for ids in ([True], [1.5], ["1"]):
                with self.assertRaises(LibraryError) as caught:
                    cull.action(
                        {
                            "action": "apply",
                            "confirm": True,
                            "space": SPACE,
                            "crate": crate,
                            "ids": ids,
                        }
                    )
                self.assertEqual(caught.exception.message, cull.INVALID)
            self.assertEqual(_digest(temp.db), digest)
            self.assertEqual(_images(), images)

    def test_serato_running_refuses_before_any_write(self) -> None:
        with TempLibrary() as temp:
            crate = _source(temp)
            _lock(temp.db)
            digest = _digest(temp.db)
            images = _images()
            with mock.patch("library._process_is_serato", return_value=True), self.assertRaises(
                SeratoOpen
            ):
                cull.apply(temp.db, SPACE, crate, [1])
            self.assertEqual(_digest(temp.db), digest)
            self.assertEqual(_images(), images)
            self.assertEqual(_cull_rows(), [])
            self.assertIsNone(_undo_record())

    def test_stale_undo_refuses_and_leaves_membership(self) -> None:
        with TempLibrary() as temp:
            crate = _source(temp)
            with _serato_quit():
                applied = cull.apply(temp.db, SPACE, crate, [1])
            snapshot_id = applied["snapshot_id"]
            assert isinstance(snapshot_id, str)
            cull_id = applied["cull_id"]
            assert isinstance(cull_id, int)
            with open_database(temp.db) as conn:
                conn.execute("UPDATE asset SET name = ? WHERE id = 1", ("Changed",))
            with self.assertRaises(LibraryError) as caught:
                cull.undo(snapshot_id)
            self.assertEqual(caught.exception.status, 409)
            self.assertEqual(caught.exception.message, cull.UNDO_STALE)
            self.assertEqual(_members(cull_id), [1])
            self.assertIsNotNone(_undo_record())

    def test_get_uses_beatgrid_and_does_not_rewrite_audio(self) -> None:
        with TempLibrary() as temp:
            audio = temp.root / "tagged.mp3"
            audio.write_bytes(b"tagged-bytes")
            with open_database(temp.db) as conn:
                conn.execute(
                    "UPDATE asset SET portable_id = ?, bpm = 120 WHERE id = 1",
                    (str(audio),),
                )
            crate = _source(temp, [1])
            digest = _digest(temp.db)

            def fake(_path: str, on_disk: bool) -> dict[str, object]:
                self.assertTrue(on_disk)
                return {
                    "cues": [
                        {"index": 8, "start_ms": 1000, "name": "Drop"},
                        {"index": 2, "start_ms": 4000, "name": "drop early"},
                    ],
                    "beatgrid": [{"position": 0.0, "bpm": 100}],
                    "found": True,
                    "unavailable": False,
                }

            with mock.patch("cull.library.markers_for", side_effect=fake):
                body = cull.list_crate(temp.db, SPACE, str(crate))
            tracks = cast(list[dict[str, object]], body["tracks"])
            self.assertEqual(len(tracks), 1)
            self.assertEqual(tracks[0]["intro_seconds"], 0)
            self.assertAlmostEqual(cast(float, tracks[0]["bars_32_seconds"]), 19.2)
            self.assertAlmostEqual(cast(float, tracks[0]["drop_seconds"]), 4.0)
            self.assertIsNone(tracks[0]["drop_reason"])
            self.assertEqual(tracks[0]["title"], "Same")
            self.assertEqual(audio.read_bytes(), b"tagged-bytes")
            self.assertEqual(_digest(temp.db), digest)

    def test_get_without_bpm_or_cues_names_the_reason(self) -> None:
        with TempLibrary() as temp:
            with open_database(temp.db) as conn:
                conn.execute("UPDATE asset SET bpm = 0 WHERE id = 1")
            crate = _source(temp, [1])
            body = cull.list_crate(temp.db, SPACE, crate)
            tracks = cast(list[dict[str, object]], body["tracks"])
            self.assertIsNone(tracks[0]["bars_32_seconds"])
            self.assertEqual(tracks[0]["bars_32_reason"], "no_bpm")
            self.assertIsNone(tracks[0]["drop_seconds"])
            self.assertEqual(tracks[0]["drop_reason"], "no_hot_cue")
            self.assertEqual(tracks[0]["intro_seconds"], 0)


class HttpTests(unittest.TestCase):
    """GET and POST stay on the cull route."""

    def setUp(self) -> None:
        """Start one temporary library and one local server."""
        self.library = TempLibrary()
        self.library.__enter__()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        host, port = self.httpd.server_address
        self.base = f"http://{host}:{port}"

    def tearDown(self) -> None:
        """Stop the server and delete the temporary library."""
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=3)
        self.library.__exit__(None, None, None)

    def request(self, path: str, payload: dict[str, object] | None = None) -> tuple[int, object]:
        """Send one JSON request and return status plus body."""
        data = None
        headers: dict[str, str] = {}
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(self.base + path, data=data, headers=headers)
        try:
            with urllib.request.urlopen(request) as response:
                body = response.read()
                status = response.status
        except urllib.error.HTTPError as exc:
            body = exc.read()
            status = exc.code
            exc.close()
        return status, json.loads(body.decode("utf-8"))

    def test_get_is_read_only_and_post_apply_writes(self) -> None:
        crate = _source(self.library)
        before = _digest(self.library.db)
        status, body = self.request(f"/api/cull?space={quote(SPACE)}&crate={crate}")
        self.assertEqual(status, 200)
        payload = cast(dict[str, object], body)
        tracks = cast(list[dict[str, object]], payload["tracks"])
        self.assertEqual([row["id"] for row in tracks], [1, 2])
        self.assertEqual(_digest(self.library.db), before)
        status, preview = self.request(
            "/api/cull",
            {"action": "preview", "space": SPACE, "crate": crate, "ids": [1]},
        )
        self.assertEqual(status, 200)
        self.assertFalse(cast(dict[str, object], preview)["written"])
        self.assertEqual(_digest(self.library.db), before)
        with _serato_quit():
            status, applied = self.request(
                "/api/cull",
                {
                    "action": "apply",
                    "confirm": True,
                    "space": SPACE,
                    "crate": crate,
                    "ids": [2],
                },
            )
        self.assertEqual(status, 200)
        applied_body = cast(dict[str, object], applied)
        self.assertTrue(applied_body["written"])
        self.assertEqual(applied_body["added"], [2])
        cull_id = applied_body["cull_id"]
        assert isinstance(cull_id, int)
        self.assertEqual(_members(cull_id), [2])
        self.assertEqual(_members(crate), [1, 2])


class DocTests(unittest.TestCase):
    """The route is named in the architecture note and both agent copies."""

    def test_docs_name_the_route(self) -> None:
        root = Path(__file__).resolve().parents[1]
        architecture = (root / "docs" / "architecture.md").read_text(encoding="utf-8")
        agents = (root / "AGENTS.md").read_text(encoding="utf-8")
        claude = (root / "CLAUDE.md").read_text(encoding="utf-8")
        guide = (root / "docs" / "guide" / "crates.md").read_text(encoding="utf-8")
        wiki = (root / "docs" / "wiki" / "Crates.md").read_text(encoding="utf-8")
        self.assertIn("`/api/cull`", architecture)
        self.assertIn("cull.py", architecture)
        self.assertIn("### `cull.py`", architecture)
        self.assertEqual(agents, claude)
        self.assertIn("/api/cull", agents)
        self.assertIn("cull.py", agents)
        self.assertIn("Cull", guide)
        self.assertIn("Cull", wiki)
