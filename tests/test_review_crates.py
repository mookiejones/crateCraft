"""Review crates for uncrated tracks and never-imported audio (#560).

The scan is read-only. Apply writes two named children under
``_crateCraft generated`` only after confirm, and only the lists the DJ
picked. Audio is not imported, moved, or deleted. A path reveal is limited
to a file this scan returned, under a collapsed music root.
"""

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
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Iterator, cast
from unittest import mock
from urllib.parse import quote

import library
import review_crates
import server
from library import LibraryError, SeratoOpen
from tests.fixture import TempLibrary, open_database
from tests.test_smart_presets import _members
from tests.test_tags import _id3_pack

SPACE = library.LIBRARY_SPACE


def _digest(path: Path) -> str:
    """Return the SHA-256 of one file."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _ids(section: object) -> list[int]:
    """Return track ids from an uncrated section."""
    payload = section if isinstance(section, dict) else {}
    tracks = payload.get("tracks") or []
    return [int(row["id"]) for row in tracks if isinstance(row, dict)]


def _paths(section: object) -> list[str]:
    """Return file paths from an orphan section."""
    payload = section if isinstance(section, dict) else {}
    files = payload.get("files") or []
    return [str(row["path"]) for row in files if isinstance(row, dict)]


def _resolved(paths: list[str]) -> set[str]:
    """Return resolved spellings so ``/var`` and ``/private/var`` match."""
    return {str(Path(item).resolve()) for item in paths}


def _listed_path(paths: list[str], planted: Path) -> str:
    """Return the scan string for one planted file."""
    wanted = str(planted.resolve())
    for item in paths:
        if str(Path(item).resolve()) == wanted:
            return item
    raise AssertionError(f"{planted} not found in {paths}")


@contextmanager
def _serato_quit() -> Iterator[None]:
    """Treat Serato as quit so a write test can run while the app is open."""
    with mock.patch("snapshots.serato_dj_running", return_value=False):
        yield


def _asset_count() -> int:
    """Return how many asset rows the open library has."""
    with closing(library.read_conn()) as conn:
        row = conn.execute("SELECT COUNT(*) FROM asset").fetchone()
    return int(row[0]) if row is not None else 0


def _find(name: str, parent: int | None = None) -> int | None:
    """Return a crate id by display name, optionally under one parent."""
    with closing(library.read_conn()) as conn:
        if parent is None:
            root = library._space_root(conn, SPACE)
            return library._find_child(conn, root, name, 1)
        return library._find_child(conn, parent, name, 1)


def _seed(temp: TempLibrary) -> dict[str, Path]:
    """Plant one crated file, one uncrated file, one loose file, and a symlink.

    Two album folders collapse to the shared music folder, so the loose
    file is walked. The symlink points outside that folder.

    Returns:
        Paths named ``music``, ``crated``, ``uncrated``, ``loose``,
        ``outside``, and ``link``.
    """
    music = temp.root / "music"
    album_a = music / "a"
    album_b = music / "b"
    album_a.mkdir(parents=True)
    album_b.mkdir(parents=True)
    crated = album_a / "crated.mp3"
    uncrated = album_b / "uncrated.mp3"
    loose = music / "loose.mp3"
    body = _id3_pack([])
    crated.write_bytes(body)
    uncrated.write_bytes(body)
    loose.write_bytes(body)
    outside = temp.root / "outside"
    outside.mkdir()
    hidden = outside / "hidden.mp3"
    hidden.write_bytes(body)
    link = music / "escape.mp3"
    try:
        link.symlink_to(hidden)
    except OSError:
        link = hidden
    with open_database(temp.db) as conn:
        conn.execute(
            "UPDATE asset SET portable_id = ?, file_name = ? WHERE id = 1",
            (str(crated), crated.name),
        )
        conn.execute(
            "UPDATE asset SET portable_id = ?, file_name = ? WHERE id = 2",
            (str(uncrated), uncrated.name),
        )
        conn.execute(
            """
            INSERT INTO container (id, parent_id, name, type, space_id)
            VALUES (5, 1, 'Gig', 1, 1)
            """
        )
        conn.execute(
            "INSERT INTO container_asset (asset_id, container_id) VALUES (1, 5)",
            (),
        )
    return {
        "music": music,
        "crated": crated,
        "uncrated": uncrated,
        "loose": loose,
        "outside": hidden,
        "link": link,
    }


class PathFormTests(unittest.TestCase):
    """A file is under a music root on both path flavours."""

    def test_macos_and_windows_forms(self) -> None:
        music = PurePosixPath("/Users/dj/Music")
        self.assertTrue(review_crates.under_root(PurePosixPath("/Users/dj/Music/loose.mp3"), music))
        self.assertTrue(
            review_crates.under_root(PurePosixPath("/Users/dj/Music/Album/loose.mp3"), music)
        )
        self.assertFalse(
            review_crates.under_root(PurePosixPath("/Users/dj/MusicOther/loose.mp3"), music)
        )
        self.assertFalse(review_crates.under_root(PurePosixPath("/Users/dj/music/loose.mp3"), music))
        self.assertFalse(review_crates.under_root(music, music))
        windows = PureWindowsPath(r"D:\Music")
        self.assertTrue(
            review_crates.under_root(PureWindowsPath(r"D:\Music\Album\loose.mp3"), windows)
        )
        self.assertTrue(review_crates.under_root(PureWindowsPath(r"d:\music\loose.mp3"), windows))
        self.assertFalse(
            review_crates.under_root(PureWindowsPath(r"D:\MusicOther\loose.mp3"), windows)
        )
        self.assertFalse(review_crates.under_root(PureWindowsPath(r"E:\Music\loose.mp3"), windows))
        self.assertFalse(
            review_crates.under_root(PureWindowsPath(r"D:\Music\loose.mp3"), music)
        )


class ScanTests(unittest.TestCase):
    """The scan lists uncrated tracks and never-imported audio."""

    def test_lists_uncrated_and_orphan_and_skips_crated(self) -> None:
        with TempLibrary() as temp:
            planted = _seed(temp)
            before = _digest(temp.db)
            body = review_crates.scan(temp.db, SPACE)
            self.assertEqual(_digest(temp.db), before)
            self.assertEqual((body["preview"], body["written"]), (True, False))
            self.assertEqual(body["folder"], "_crateCraft generated")
            self.assertEqual(body["uncrated_name"], "Not in a crate")
            self.assertEqual(body["orphan_name"], "Not in the library")
            self.assertEqual(_ids(body["uncrated"]), [2])
            self.assertNotIn(1, _ids(body["uncrated"]))
            listed = _paths(body["orphans"])
            self.assertIn(str(planted["loose"].resolve()), _resolved(listed))
            self.assertNotIn(str(planted["crated"]), listed)
            self.assertNotIn(str(planted["uncrated"]), listed)
            self.assertNotIn(str(planted["outside"]), listed)
            self.assertNotIn(str(planted["link"]), listed)
            self.assertIsNone(body.get("snapshot_id"))
            self.assertNotIn(str(temp.db.resolve()), review_crates._read_store())

    def test_preview_writes_nothing(self) -> None:
        with TempLibrary() as temp:
            _seed(temp)
            store = review_crates._store_path()
            if store.exists():
                store.unlink()
            before = _digest(temp.db)
            loose_before = _digest(temp.root / "music" / "loose.mp3")
            preview = review_crates.preview(temp.db, SPACE)
            self.assertEqual((preview["preview"], preview["written"]), (True, False))
            self.assertEqual(_digest(temp.db), before)
            self.assertEqual(_digest(temp.root / "music" / "loose.mp3"), loose_before)
            self.assertFalse(review_crates._store_path().exists())
            self.assertIsNone(_find("_crateCraft generated"))

    def test_missing_library_is_empty_and_does_not_create_the_file(self) -> None:
        with TempLibrary() as temp:
            missing = temp.root / "absent" / "master.sqlite"
            body = review_crates.scan(missing, SPACE)
            self.assertFalse(missing.exists())
            self.assertFalse(missing.parent.exists())
            self.assertEqual(body["uncrated"]["count"], 0)
            self.assertEqual(body["orphans"]["count"], 0)
            self.assertFalse(body["written"])
            library.MASTER = missing
            preview = review_crates.action({"action": "preview", "space": SPACE})
            self.assertFalse(missing.exists())
            self.assertFalse(missing.parent.exists())
            self.assertEqual(preview["uncrated"]["count"], 0)

    def test_empty_library_does_not_write(self) -> None:
        with TempLibrary() as temp:
            with open_database(temp.db) as conn:
                conn.execute("DELETE FROM history_entry")
                conn.execute("DELETE FROM space_asset")
                conn.execute("DELETE FROM asset")
            before = _digest(temp.db)
            body = review_crates.scan(temp.db, SPACE)
            self.assertEqual(body["uncrated"]["count"], 0)
            self.assertEqual(body["orphans"]["count"], 0)
            result = review_crates.apply(temp.db, SPACE, uncrated=True, orphans=True)
            self.assertFalse(result["written"])
            self.assertEqual(_digest(temp.db), before)
            self.assertIsNone(_find("_crateCraft generated"))

    def test_symlink_outside_the_root_is_not_listed_or_revealable(self) -> None:
        with TempLibrary() as temp:
            planted = _seed(temp)
            link = planted["link"]
            if not link.is_symlink():
                self.skipTest("symlinks unavailable")
            self.assertTrue(review_crates.escapes_root(link, [planted["music"]]))
            body = review_crates.scan(temp.db, SPACE)
            self.assertNotIn(str(link), _paths(body["orphans"]))
            self.assertNotIn(str(planted["outside"]), _paths(body["orphans"]))
            with mock.patch("review_crates.subprocess.run") as run:
                with self.assertRaises(LibraryError) as caught:
                    review_crates.reveal_path(temp.db, SPACE, str(link))
                self.assertEqual(caught.exception.status, 404)
                run.assert_not_called()
                with self.assertRaises(LibraryError):
                    review_crates.reveal_path(temp.db, SPACE, str(planted["outside"]))
                run.assert_not_called()

    def test_reveal_only_a_scanned_orphan(self) -> None:
        with TempLibrary() as temp:
            planted = _seed(temp)
            listed = _listed_path(_paths(review_crates.scan(temp.db, SPACE)["orphans"]), planted["loose"])
            with mock.patch("review_crates.subprocess.run") as run:
                result = review_crates.reveal_path(temp.db, SPACE, listed)
                run.assert_called_once_with(library.reveal_command(listed), check=False)
            self.assertEqual(result["path"], listed)
            self.assertFalse(result["written"])
            with mock.patch("review_crates.subprocess.run") as run:
                with self.assertRaises(LibraryError) as caught:
                    review_crates.reveal_path(temp.db, SPACE, str(planted["crated"]))
                self.assertEqual(caught.exception.status, 404)
                run.assert_not_called()
                with self.assertRaises(LibraryError):
                    review_crates.reveal_path(temp.db, SPACE, str(temp.db))
                run.assert_not_called()


class ApplyTests(unittest.TestCase):
    """Apply writes the two review crates and can undo them."""

    def test_apply_creates_both_children_and_does_not_import_audio(self) -> None:
        with _serato_quit(), TempLibrary() as temp:
            planted = _seed(temp)
            audio = _digest(planted["loose"])
            assets = _asset_count()
            result = review_crates.apply(temp.db, SPACE, uncrated=True, orphans=True)
            self.assertTrue(result["written"])
            self.assertIsInstance(result.get("snapshot_id"), str)
            self.assertTrue(result.get("snapshot_id"))
            store = review_crates._store_path()
            self.assertEqual(store.name, "review-undo.json")
            self.assertFalse(str(store.resolve()).startswith(str(temp.db.resolve().parent)))
            generated = _find("_crateCraft generated")
            self.assertIsNotNone(generated)
            uncrated_id = _find("Not in a crate", generated)
            orphan_id = _find("Not in the library", generated)
            self.assertIsNotNone(uncrated_id)
            self.assertIsNotNone(orphan_id)
            self.assertEqual(set(_members(int(str(uncrated_id)))), {2})
            self.assertEqual(_members(int(str(orphan_id))), [])
            with closing(library.read_conn()) as conn:
                row = conn.execute(
                    "SELECT name FROM container WHERE id = ?", (orphan_id,)
                ).fetchone()
            self.assertEqual(library.display_name(str(row[0])), "Not in the library")
            self.assertEqual(_asset_count(), assets)
            self.assertEqual(_digest(planted["loose"]), audio)
            self.assertTrue(planted["loose"].is_file())

    def test_rerun_replaces_only_the_named_children(self) -> None:
        with _serato_quit(), TempLibrary() as temp:
            _seed(temp)
            review_crates.apply(temp.db, SPACE, uncrated=True, orphans=True)
            generated = _find("_crateCraft generated")
            assert generated is not None
            first_uncrated = _find("Not in a crate", generated)
            with mock.patch("snapshots.serato_dj_running", return_value=False):
                keep = cast(
                    int,
                    library.crate_action(
                        {
                            "action": "create",
                            "name": "Keep me",
                            "parent": generated,
                            "assets": [1],
                        }
                    )["id"],
                )
                outside = cast(
                    int,
                    library.crate_action(
                        {"action": "create", "name": "Not in a crate", "assets": [1]}
                    )["id"],
                )
            review_crates.apply(temp.db, SPACE, uncrated=True, orphans=True)
            self.assertEqual(_find("Keep me", generated), keep)
            self.assertEqual(_find("Not in a crate"), outside)
            second = _find("Not in a crate", generated)
            self.assertIsNotNone(second)
            self.assertNotEqual(second, first_uncrated)
            self.assertEqual(set(_members(int(str(second)))), {2})
            self.assertIsNotNone(_find("Not in the library", generated))

    def test_one_list_does_not_create_the_other(self) -> None:
        with _serato_quit(), TempLibrary() as temp:
            _seed(temp)
            result = review_crates.apply(temp.db, SPACE, uncrated=True, orphans=False)
            generated = _find("_crateCraft generated")
            self.assertTrue(result["written"])
            self.assertIsNotNone(_find("Not in a crate", generated))
            self.assertIsNone(_find("Not in the library", generated))

    def test_confirm_required_and_neither_list_is_refused(self) -> None:
        with TempLibrary() as temp:
            _seed(temp)
            before = _digest(temp.db)
            preview = review_crates.action(
                {
                    "action": "apply",
                    "confirm": False,
                    "uncrated": True,
                    "orphans": True,
                    "space": SPACE,
                }
            )
            self.assertEqual((preview["preview"], preview["written"]), (True, False))
            self.assertEqual(_digest(temp.db), before)
            self.assertIsNone(_find("_crateCraft generated"))
            with self.assertRaises(LibraryError) as caught:
                review_crates.action({"action": "apply", "confirm": True, "space": SPACE})
            self.assertEqual(caught.exception.status, 400)
            self.assertEqual(_digest(temp.db), before)

    def test_undo_puts_the_preimage_back(self) -> None:
        with _serato_quit(), TempLibrary() as temp:
            _seed(temp)
            made = review_crates.apply(temp.db, SPACE, uncrated=True, orphans=True)
            snapshot_id = str(made["snapshot_id"])
            status = review_crates.action({"action": "undo", "space": SPACE})
            self.assertEqual(status["snapshot_id"], snapshot_id)
            self.assertFalse(status["written"])
            undone = review_crates.undo(snapshot_id)
            self.assertTrue(undone["undone"])
            self.assertIsNone(_find("_crateCraft generated"))
            self.assertIsNone(review_crates.action({"action": "undo"})["snapshot_id"])

    def test_serato_running_blocks_the_write(self) -> None:
        with TempLibrary() as temp:
            _seed(temp)
            with open_database(temp.db) as conn:
                conn.execute(
                    "INSERT INTO lock (owner_process_id, owner_process_name) VALUES (99, 'Serato DJ Pro')"
                )
            before = _digest(temp.db)
            with mock.patch("library._process_is_serato", return_value=True), self.assertRaises(
                SeratoOpen
            ):
                review_crates.apply(temp.db, SPACE, uncrated=True, orphans=True)
            self.assertEqual(_digest(temp.db), before)
            self.assertIsNone(_find("_crateCraft generated"))


class HttpTests(unittest.TestCase):
    """GET and POST stay on the same scan.

    This class does not subclass the server suite. Those tests talk to the
    live Serato lock and are not part of this scan.
    """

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
        planted = _seed(self.library)
        before = _digest(self.library.db)
        status, body = self.request("/api/review-crates?space=" + quote(SPACE))
        self.assertEqual(status, 200)
        self.assertIsInstance(body, dict)
        payload = cast(dict[str, object], body)
        self.assertEqual(_ids(payload["uncrated"]), [2])
        listed = _paths(payload["orphans"])
        loose = _listed_path(listed, planted["loose"])
        self.assertIn(str(planted["loose"].resolve()), _resolved(listed))
        self.assertEqual(_digest(self.library.db), before)
        status, preview = self.request(
            "/api/review-crates",
            {"action": "preview", "space": SPACE},
        )
        self.assertEqual(status, 200)
        self.assertEqual(_digest(self.library.db), before)
        with _serato_quit():
            status, applied = self.request(
                "/api/review-crates",
                {
                    "action": "apply",
                    "confirm": True,
                    "uncrated": True,
                    "orphans": True,
                    "space": SPACE,
                },
            )
        self.assertEqual(status, 200)
        applied_body = cast(dict[str, object], applied)
        self.assertTrue(applied_body["written"])
        self.assertIsNotNone(_find("Not in a crate", _find("_crateCraft generated")))
        with mock.patch("review_crates.subprocess.run") as run:
            status, revealed = self.request(
                "/api/review-crates",
                {"action": "reveal", "path": loose, "space": SPACE},
            )
            run.assert_called_once()
        self.assertEqual(status, 200)
        self.assertEqual(cast(dict[str, object], revealed)["path"], loose)


class DocTests(unittest.TestCase):
    """The route is named in the architecture note and both agent copies."""

    def test_docs_name_the_route(self) -> None:
        root = Path(__file__).resolve().parents[1]
        architecture = (root / "docs" / "architecture.md").read_text(encoding="utf-8")
        agents = (root / "AGENTS.md").read_text(encoding="utf-8")
        claude = (root / "CLAUDE.md").read_text(encoding="utf-8")
        guide = (root / "docs" / "guide" / "library-health.md").read_text(encoding="utf-8")
        home = (root / "docs" / "wiki" / "Home.md").read_text(encoding="utf-8")
        self.assertIn("/api/review-crates", architecture)
        self.assertIn("review_crates.py", architecture)
        self.assertIn("Not in a crate", architecture)
        self.assertIn("Not in the library", architecture)
        self.assertEqual(agents, claude)
        self.assertIn("/api/review-crates", agents)
        self.assertIn("review_crates.py", agents)
        self.assertIn("Not in a crate", guide)
        self.assertIn("Not in the library", guide)
        self.assertIn("Not in a crate", home)
        section = architecture.split("### `review_crates.py`", 1)[1].split(
            "### `suspicious_cues.py`", 1
        )[0]
        self.assertNotIn("5.2.0", section)
        self.assertNotIn("5.2.0", guide)
