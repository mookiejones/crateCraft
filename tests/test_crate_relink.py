"""Swap streaming crate rows for matching local files in place (#646).

The cases build a temporary library and temporary audio. They do not open
a live Serato library. A swap writes only through ``safe_write``. Crate
order is asserted after apply and again after undo.
"""

from __future__ import annotations

import hashlib
import json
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
import crate_relink
import library
import safe_write
import server
from library import LibraryError
from tests.fixture import TempLibrary, open_database

SPACE = library.LIBRARY_SPACE


def _digest(path: Path) -> str:
    """Return the SHA-256 of one file."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _audio(path: Path) -> None:
    """Write a stand-in audio file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"not-a-real-mp3")


def _insert_asset(
    db: Path,
    asset_id: int,
    stored: str,
    *,
    title: str,
    artist: str,
    length_ms: int | None,
    third_party: int | None = None,
) -> None:
    """Insert one asset in the Serato Library space."""
    with open_database(db) as conn:
        conn.execute(
            """
            INSERT INTO asset
                (id, name, artist, length_ms, portable_id, file_name,
                 third_party_type, is_missing, location_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)
            """,
            (
                asset_id,
                title,
                artist,
                length_ms,
                stored,
                Path(stored.replace("\\", "/")).name,
                third_party,
                0 if third_party is None else 1,
            ),
        )
        conn.execute(
            "INSERT INTO space_asset (id, asset_id, space_id) VALUES (?, ?, 1)",
            (asset_id, asset_id),
        )


def _crate(db: Path, crate_id: int, members: list[tuple[int, int]], name: str = "Friday") -> None:
    """Create a crate and place members at the given list orders."""
    with open_database(db) as conn:
        conn.execute(
            """
            INSERT INTO container
                (id, parent_id, name, type, list_order, space_id, time_added, expanded, portable_id, color)
            VALUES (?, 1, ?, 1, 1, 1, 1, 0, '', 0)
            """,
            (crate_id, name),
        )
        conn.execute(
            "INSERT INTO location_container (id, container_id, location_id) VALUES (?, ?, 1)",
            (crate_id, crate_id),
        )
        for asset_id, order in members:
            conn.execute(
                """
                INSERT INTO container_asset
                    (asset_id, location_container_id, space_asset_id, list_order, container_id)
                VALUES (?, ?, ?, ?, ?)
                """,
                (asset_id, crate_id, asset_id, order, crate_id),
            )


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


def _orders(crate_id: int) -> list[int]:
    """Return list_order values in crate order."""
    with closing(library.read_conn()) as conn:
        rows = conn.execute(
            """
            SELECT ca.list_order FROM container_asset ca
            JOIN location_container lc ON lc.id = ca.location_container_id
            WHERE lc.container_id = ?
            ORDER BY ca.list_order, ca.id
            """,
            (crate_id,),
        ).fetchall()
    return [int(row[0]) for row in rows]


@contextmanager
def _serato_quit() -> Iterator[None]:
    """Treat Serato as quit so a write test can run."""
    with mock.patch("snapshots.serato_dj_running", return_value=False):
        yield


def _seed_pair(temp: TempLibrary, *, local_ms: int = 180500) -> tuple[int, Path]:
    """Seed one streaming row and one matching local file."""
    music = temp.root / "Music"
    local = music / "Ada - Night Drive.mp3"
    _audio(local)
    _insert_asset(
        temp.db,
        10,
        "beatport:10",
        title="Night Drive",
        artist="Ada",
        length_ms=180000,
        third_party=4,
    )
    _insert_asset(
        temp.db,
        11,
        str(local),
        title="Night Drive",
        artist="Ada",
        length_ms=local_ms,
    )
    _insert_asset(
        temp.db,
        12,
        str(music / "keep.mp3"),
        title="Keep",
        artist="Bea",
        length_ms=200000,
    )
    _audio(music / "keep.mp3")
    _crate(temp.db, 50, [(12, 1), (10, 2)])
    return 50, local


class MatchTests(unittest.TestCase):
    """Artist, title, brackets, and duration decide a match."""

    def test_exact_artist_title_and_duration_match(self) -> None:
        with TempLibrary() as temp:
            crate, _local = _seed_pair(temp)
            before = _digest(temp.db)
            report = crate_relink.plan(temp.db, SPACE, [crate])
            crates = cast(list[dict[str, object]], report["crates"])
            rows = cast(list[dict[str, object]], crates[0]["rows"])
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["reason"], crate_relink.REASON_EXACT)
            self.assertEqual(rows[0]["local_id"], 11)
            self.assertEqual(rows[0]["stream_id"], 10)
            self.assertEqual(report["swap_count"], 1)
            self.assertFalse(report["written"])
            self.assertEqual(_digest(temp.db), before)

    def test_remix_brackets_do_not_match_the_original(self) -> None:
        with TempLibrary() as temp:
            music = temp.root / "Music"
            local = music / "original.mp3"
            _audio(local)
            _insert_asset(
                temp.db,
                10,
                "beatport:10",
                title="Night Drive (Club Mix)",
                artist="Ada",
                length_ms=180000,
                third_party=4,
            )
            _insert_asset(
                temp.db,
                11,
                str(local),
                title="Night Drive",
                artist="Ada",
                length_ms=180000,
            )
            _crate(temp.db, 50, [(10, 1)])
            report = crate_relink.plan(temp.db, SPACE, [50])
            row = cast(list[dict[str, object]], cast(list[dict[str, object]], report["crates"])[0]["rows"])[0]
            self.assertEqual(row["reason"], crate_relink.REASON_NO_MATCH)
            self.assertIsNone(row["local_id"])
            self.assertEqual(report["swap_count"], 0)

    def test_duration_gap_over_two_seconds_does_not_match(self) -> None:
        with TempLibrary() as temp:
            crate, _local = _seed_pair(temp, local_ms=182001)
            report = crate_relink.plan(temp.db, SPACE, [crate])
            row = cast(list[dict[str, object]], cast(list[dict[str, object]], report["crates"])[0]["rows"])[0]
            self.assertEqual(row["reason"], crate_relink.REASON_NO_MATCH)
            self.assertEqual(report["swap_count"], 0)

    def test_duration_gap_of_two_seconds_matches(self) -> None:
        with TempLibrary() as temp:
            crate, _local = _seed_pair(temp, local_ms=182000)
            report = crate_relink.plan(temp.db, SPACE, [crate])
            row = cast(list[dict[str, object]], cast(list[dict[str, object]], report["crates"])[0]["rows"])[0]
            self.assertEqual(row["reason"], crate_relink.REASON_EXACT)

    def test_two_local_matches_are_skipped(self) -> None:
        with TempLibrary() as temp:
            music = temp.root / "Music"
            first = music / "a.mp3"
            second = music / "b.mp3"
            _audio(first)
            _audio(second)
            _insert_asset(
                temp.db, 10, "beatport:10", title="Night Drive", artist="Ada",
                length_ms=180000, third_party=4,
            )
            _insert_asset(temp.db, 11, str(first), title="Night Drive", artist="Ada", length_ms=180000)
            _insert_asset(temp.db, 13, str(second), title="Night Drive", artist="Ada", length_ms=180400)
            _crate(temp.db, 50, [(10, 1)])
            report = crate_relink.plan(temp.db, SPACE, [50])
            row = cast(list[dict[str, object]], cast(list[dict[str, object]], report["crates"])[0]["rows"])[0]
            self.assertEqual(row["reason"], crate_relink.REASON_AMBIGUOUS)
            self.assertEqual(len(cast(list[object], row["candidates"])), 2)
            self.assertEqual(report["swap_count"], 0)

    def test_already_present_local_file_keeps_the_streaming_row(self) -> None:
        with TempLibrary() as temp:
            crate, local = _seed_pair(temp)
            with open_database(temp.db) as conn:
                conn.execute(
                    """
                    INSERT INTO container_asset
                        (asset_id, location_container_id, space_asset_id, list_order, container_id)
                    VALUES (11, 50, 11, 3, 50)
                    """
                )
            report = crate_relink.plan(temp.db, SPACE, [crate])
            row = cast(list[dict[str, object]], cast(list[dict[str, object]], report["crates"])[0]["rows"])[0]
            self.assertEqual(row["reason"], crate_relink.REASON_ALREADY)
            self.assertEqual(row["local_id"], 11)
            self.assertEqual(report["swap_count"], 0)
            self.assertEqual(_members(crate), [12, 10, 11])
            self.assertTrue(local.is_file())


class WriteTests(unittest.TestCase):
    """Apply swaps in place. Undo restores the preimage."""

    def test_apply_keeps_order_and_undo_restores(self) -> None:
        with TempLibrary() as temp:
            crate, _local = _seed_pair(temp)
            self.assertEqual(_members(crate), [12, 10])
            self.assertEqual(_orders(crate), [1, 2])
            with _serato_quit():
                applied = crate_relink.apply(temp.db, SPACE, [crate])
            self.assertTrue(applied["written"])
            self.assertEqual(applied["swap_count"], 1)
            self.assertEqual(_members(crate), [12, 11])
            self.assertEqual(_orders(crate), [1, 2])
            snapshot_id = applied["snapshot_id"]
            assert isinstance(snapshot_id, str)
            with _serato_quit():
                undone = crate_relink.undo(snapshot_id)
            self.assertTrue(undone["undone"])
            self.assertEqual(_members(crate), [12, 10])
            self.assertEqual(_orders(crate), [1, 2])

    def test_preview_and_unconfirmed_apply_write_nothing(self) -> None:
        with TempLibrary() as temp:
            crate, _local = _seed_pair(temp)
            digest = _digest(temp.db)
            preview = crate_relink.action(
                {"action": "preview", "space": SPACE, "crate": crate}
            )
            quiet = crate_relink.action(
                {"action": "apply", "space": SPACE, "crate": crate, "confirm": False}
            )
            self.assertTrue(preview["preview"])
            self.assertFalse(preview["written"])
            self.assertTrue(quiet["preview"])
            self.assertFalse(quiet["written"])
            self.assertEqual(_digest(temp.db), digest)
            self.assertEqual(_members(crate), [12, 10])

    def test_empty_plan_does_not_write(self) -> None:
        with TempLibrary() as temp:
            music = temp.root / "Music"
            keep = music / "keep.mp3"
            _audio(keep)
            _insert_asset(temp.db, 12, str(keep), title="Keep", artist="Bea", length_ms=200000)
            _crate(temp.db, 50, [(12, 1)])
            digest = _digest(temp.db)
            with _serato_quit():
                applied = crate_relink.apply(temp.db, SPACE, [50])
            self.assertFalse(applied["written"])
            self.assertEqual(_digest(temp.db), digest)

    def test_missing_crate_is_refused(self) -> None:
        with TempLibrary() as temp:
            with self.assertRaises(LibraryError) as caught:
                crate_relink.action({"action": "preview", "space": SPACE})
            self.assertEqual(str(caught.exception), crate_relink.NEEDS_CRATE)

    def test_same_streaming_track_twice_swaps_only_the_first_row(self) -> None:
        with TempLibrary() as temp:
            crate, _local = _seed_pair(temp)
            with open_database(temp.db) as conn:
                conn.execute(
                    """
                    INSERT INTO container_asset
                        (asset_id, location_container_id, space_asset_id, list_order, container_id)
                    VALUES (10, 50, 10, 3, 50)
                    """
                )
            report = crate_relink.plan(temp.db, SPACE, [crate])
            rows = cast(list[dict[str, object]], cast(list[dict[str, object]], report["crates"])[0]["rows"])
            self.assertEqual([row["reason"] for row in rows], ["exact", "already_present"])
            with _serato_quit():
                applied = crate_relink.apply(temp.db, SPACE, [crate])
            self.assertTrue(applied["written"])
            self.assertEqual(applied["swap_count"], 1)
            self.assertEqual(_members(crate), [12, 11, 10])
            self.assertEqual(_orders(crate), [1, 2, 3])

    def test_existing_duplicate_local_row_does_not_block_a_swap(self) -> None:
        with TempLibrary() as temp:
            crate, _local = _seed_pair(temp)
            with open_database(temp.db) as conn:
                conn.execute(
                    """
                    INSERT INTO container_asset
                        (asset_id, location_container_id, space_asset_id, list_order, container_id)
                    VALUES (12, 50, 12, 3, 50)
                    """
                )
            self.assertEqual(_members(crate), [12, 10, 12])
            with _serato_quit():
                applied = crate_relink.apply(temp.db, SPACE, [crate])
            self.assertTrue(applied["written"])
            self.assertEqual(applied["swap_count"], 1)
            self.assertEqual(_members(crate), [12, 11, 12])

    def test_location_order_restore_skips_a_track_that_is_not_on_location_3(self) -> None:
        with TempLibrary() as temp:
            crate, _local = _seed_pair(temp)
            root = temp.root / "root.sqlite"
            with open_database(root) as conn:
                conn.executescript(
                    """
                    CREATE TABLE space (id INTEGER PRIMARY KEY, name TEXT);
                    CREATE TABLE space_asset (id INTEGER PRIMARY KEY, asset_id INTEGER, space_id INTEGER);
                    CREATE TABLE container_asset (
                        id INTEGER PRIMARY KEY, container_id INTEGER,
                        space_asset_id INTEGER, list_order INTEGER
                    );
                    INSERT INTO space (id, name) VALUES (1, 'Serato Library');
                    INSERT INTO space_asset (id, asset_id, space_id) VALUES (7, 11, 1);
                    INSERT INTO container_asset (id, container_id, space_asset_id, list_order)
                    VALUES (1, 50, 7, 9);
                    """
                )
            with closing(library.read_conn(temp.db)) as conn:
                crate_relink._restore_location_order(conn, crate, 11, SPACE, 2)
            with open_database(root) as conn:
                order = conn.execute("SELECT list_order FROM container_asset WHERE id = 1").fetchone()
            self.assertEqual(order[0], 9)

    def test_drive_mismatch_is_reported_and_not_swapped(self) -> None:
        with TempLibrary() as temp:
            crate, local = _seed_pair(temp)
            drive = temp.root / "drive"
            drive.mkdir()
            drive_db = drive / "root.sqlite"
            drive_db.write_bytes(b"")
            with open_database(temp.db) as conn:
                conn.execute(
                    "INSERT INTO connection (location_id, database_uri) VALUES (4, ?)",
                    (str(drive_db),),
                )
                conn.execute("UPDATE asset SET location_id = 4 WHERE id = 11")
            report = crate_relink.plan(temp.db, SPACE, [crate])
            row = cast(list[dict[str, object]], cast(list[dict[str, object]], report["crates"])[0]["rows"])[0]
            self.assertEqual(row["reason"], crate_relink.REASON_DRIVE)
            self.assertEqual(report["swap_count"], 0)
            self.assertTrue(local.is_file())

    def test_undo_refuses_when_the_library_changed(self) -> None:
        with TempLibrary() as temp:
            crate, _local = _seed_pair(temp)
            with _serato_quit():
                applied = crate_relink.apply(temp.db, SPACE, [crate])
            snapshot_id = applied["snapshot_id"]
            assert isinstance(snapshot_id, str)
            with open_database(temp.db) as conn:
                conn.execute("UPDATE asset SET name = 'Changed' WHERE id = 12")
            with _serato_quit():
                with self.assertRaises(LibraryError) as caught:
                    crate_relink.undo(snapshot_id)
            self.assertEqual(str(caught.exception), crate_relink.UNDO_STALE)
            self.assertEqual(_members(crate), [12, 11])


class ServerTests(unittest.TestCase):
    """GET and POST /api/crate-relink against a temporary library."""

    def setUp(self) -> None:
        self.library = TempLibrary()
        self.library.__enter__()
        self.crate, _local = _seed_pair(self.library)
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        host, port = self.httpd.server_address
        self.base = f"http://{host}:{port}"

    def tearDown(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=3)
        self.library.__exit__(None, None, None)

    def request(self, path: str, payload: dict[str, object] | None = None) -> tuple[int, object]:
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
        before = _digest(self.library.db)
        status, body = self.request(
            f"/api/crate-relink?space={quote(SPACE)}&crate={self.crate}"
        )
        self.assertEqual(status, 200)
        payload = cast(dict[str, object], body)
        self.assertEqual(payload["swap_count"], 1)
        self.assertEqual(_digest(self.library.db), before)
        with _serato_quit():
            status, applied = self.request(
                "/api/crate-relink",
                {
                    "action": "apply",
                    "confirm": True,
                    "space": SPACE,
                    "crate": self.crate,
                },
            )
        self.assertEqual(status, 200)
        self.assertTrue(cast(dict[str, object], applied)["written"])
        self.assertEqual(_members(self.crate), [12, 11])


class DocTests(unittest.TestCase):
    """The route is named in the architecture note and both agent copies."""

    def test_docs_name_the_route(self) -> None:
        root = Path(__file__).resolve().parents[1]
        architecture = (root / "docs" / "architecture.md").read_text(encoding="utf-8")
        agents = (root / "AGENTS.md").read_text(encoding="utf-8")
        claude = (root / "CLAUDE.md").read_text(encoding="utf-8")
        guide = (root / "docs" / "guide" / "crates.md").read_text(encoding="utf-8")
        wiki = (root / "docs" / "wiki" / "Crates.md").read_text(encoding="utf-8")
        self.assertIn("`/api/crate-relink`", architecture)
        self.assertIn("crate_relink.py", architecture)
        self.assertIn("### `crate_relink.py`", architecture)
        self.assertEqual(agents, claude)
        self.assertIn("/api/crate-relink", agents)
        self.assertIn("crate_relink.py", agents)
        self.assertIn("Swap streaming", guide)
        self.assertIn("Swap streaming", wiki)
        english = json.loads((root / "locales" / "en.json").read_text(encoding="utf-8"))
        spanish = json.loads((root / "locales" / "es.json").read_text(encoding="utf-8"))
        self.assertIn("crateRelink.button", english)
        self.assertIn("crateRelink.button", spanish)
        self.assertNotEqual(english["tooltip.crateRelink"], spanish["tooltip.crateRelink"])
        self.assertNotEqual(english["tooltip.crateRelink"], english["crateRelink.button"])
