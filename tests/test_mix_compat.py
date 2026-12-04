"""Mix-compatibility suggestions next to related tracks (#543).

Catalogs are synthetic. The live Serato library is not opened, no network
call is made, and Serato is not written.
"""

from __future__ import annotations

import hashlib
import json
import os
import socket
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import app_config
import error_codes
import library
import mix_compat
import related
import server
from tests.fixture import TempLibrary

SPACE = library.LIBRARY_SPACE


def _p(name: str) -> str:
    """Library path for a synthetic track, in this platform's form."""
    return related.identity_path(f"/Music/{name}.mp3")


def _track(
    asset_id: int,
    title: str,
    *,
    key: str = "8A",
    bpm: float | None = 124.0,
    crates: tuple[int, ...] = (),
    path: str | None = None,
) -> related.CatalogTrack:
    return related.CatalogTrack(
        asset_id=asset_id,
        path=path if path is not None else _p(title),
        portable_id=f"Music/{title}.mp3",
        title=title,
        artist="DJ",
        length_ms=180_000,
        bpm=bpm,
        key=key,
        file_name=f"{title}.mp3",
        crate_ids=frozenset(crates),
    )


ANCHOR = _track(1, "Anchor", key="8A", bpm=124.0, crates=(5,))
CATALOG = [
    ANCHOR,
    _track(2, "Same key same tempo", key="8A", bpm=124.0),
    _track(3, "Relative key", key="8B", bpm=124.0, crates=(5,)),
    _track(4, "Adjacent key near tempo", key="9A", bpm=126.0),
    _track(5, "Half time", key="8A", bpm=62.0),
    _track(6, "Clash key", key="3B", bpm=124.0),
    _track(7, "Too fast", key="8A", bpm=140.0),
    _track(8, "No key", key="", bpm=124.0),
    _track(9, "No bpm", key="8A", bpm=None),
    _track(10, "Same file copy", key="8A", bpm=124.0, path=_p("Anchor")),
]


class RankingTests(unittest.TestCase):
    def test_only_tracks_whose_key_and_tempo_both_fit_are_listed(self) -> None:
        ranked = mix_compat.rank(ANCHOR, CATALOG)
        self.assertEqual(
            [row["asset_id"] for row in ranked],
            # Exact half time ties a perfect match; the title breaks the tie.
            [5, 2, 3, 4],
        )
        top = ranked[1]
        self.assertEqual(top["score"], 100)
        self.assertEqual(top["key_relation"], "same")
        self.assertEqual(top["tempo_relation"], "tempo")
        self.assertEqual(top["tempo_delta"], 0.0)
        half = next(row for row in ranked if row["asset_id"] == 5)
        self.assertEqual(half["tempo_relation"], "half")

    def test_the_track_itself_and_its_same_file_are_excluded(self) -> None:
        ids = [row["asset_id"] for row in mix_compat.rank(ANCHOR, CATALOG)]
        self.assertNotIn(1, ids)
        self.assertNotIn(10, ids)

    def test_closer_tempo_and_closer_key_rank_higher(self) -> None:
        near = mix_compat.compatibility(ANCHOR, _track(20, "near", key="9A", bpm=124.5))
        far = mix_compat.compatibility(ANCHOR, _track(21, "far", key="9A", bpm=130.0))
        assert near is not None and far is not None
        self.assertGreater(near["score"], far["score"])
        relative = mix_compat.compatibility(ANCHOR, _track(22, "rel", key="8B", bpm=124.0))
        adjacent = mix_compat.compatibility(ANCHOR, _track(23, "adj", key="9A", bpm=124.0))
        assert relative is not None and adjacent is not None
        self.assertGreater(relative["score"], adjacent["score"])

    def test_unknown_key_or_bpm_on_the_anchor_lists_nothing(self) -> None:
        self.assertEqual(mix_compat.rank(_track(30, "nokey", key=""), CATALOG), [])
        self.assertEqual(mix_compat.rank(_track(31, "nobpm", bpm=None), CATALOG), [])

    def test_crate_scope_and_stable_tie_order(self) -> None:
        self.assertEqual([row["asset_id"] for row in mix_compat.rank(ANCHOR, CATALOG, crate_id=5)], [3])
        ties = [ANCHOR, _track(41, "b", key="8A"), _track(40, "a", key="8A"), _track(42, "a", key="8A")]
        self.assertEqual([row["asset_id"] for row in mix_compat.rank(ANCHOR, ties)], [40, 42, 41])

    def test_at_most_twelve(self) -> None:
        many = [ANCHOR, *(_track(100 + n, f"t{n:02d}", key="8A") for n in range(20))]
        self.assertEqual(len(mix_compat.rank(ANCHOR, many)), mix_compat.SUGGEST_LIMIT)


class CacheTests(unittest.TestCase):
    def setUp(self) -> None:
        self._config = tempfile.TemporaryDirectory()
        self._env = mock.patch.dict(os.environ, {app_config.CONFIG_ENV: self._config.name})
        self._env.start()
        self.catalog = list(CATALOG)
        self._catalog = mock.patch.object(related, "load_catalog", side_effect=lambda space: list(self.catalog))
        self._catalog.start()
        self._old = library.MASTER
        self.master = Path(self._config.name) / "Library" / "master.sqlite"
        self.master.parent.mkdir()
        self.master.write_bytes(b"synthetic")
        library.MASTER = str(self.master)

    def tearDown(self) -> None:
        library.MASTER = self._old
        self._catalog.stop()
        self._env.stop()
        self._config.cleanup()

    def test_first_call_builds_and_stores_beside_settings_then_reads_the_cache(self) -> None:
        before = hashlib.sha256(self.master.read_bytes()).hexdigest()
        first = mix_compat.report(_p("Anchor"), space=SPACE)
        self.assertFalse(first["cached"])
        self.assertEqual(mix_compat.cache_path().parent, app_config.config_dir())
        self.assertTrue(mix_compat.cache_path().is_file())
        self.assertEqual(sorted(p.name for p in self.master.parent.iterdir()), ["master.sqlite"])
        with mock.patch.object(mix_compat, "rank", side_effect=AssertionError("recomputed")):
            second = mix_compat.report(_p("Anchor"), space=SPACE)
        self.assertTrue(second["cached"])
        self.assertEqual(second["suggestions"], first["suggestions"])
        self.assertEqual(hashlib.sha256(self.master.read_bytes()).hexdigest(), before)

    def test_a_changed_key_or_bpm_makes_the_entry_stale(self) -> None:
        mix_compat.report(_p("Anchor"), space=SPACE)
        self.catalog[6] = _track(6, "Clash key", key="8A", bpm=124.0)
        fresh = mix_compat.report(_p("Anchor"), space=SPACE)
        self.assertFalse(fresh["cached"])
        self.assertIn(6, [row["asset_id"] for row in fresh["suggestions"]])

    def test_rebuild_drops_every_entry(self) -> None:
        mix_compat.report(_p("Anchor"), space=SPACE)
        mix_compat.report(_p("Anchor"), space=SPACE, crate=5)
        self.assertEqual(mix_compat.action({"action": "rebuild"}), {"cleared": 2})
        self.assertFalse(mix_compat.cache_path().exists())
        self.assertFalse(mix_compat.report(_p("Anchor"), space=SPACE)["cached"])
        self.assertEqual(mix_compat.rebuild(), {"cleared": 1})
        with self.assertRaises(library.LibraryError):
            mix_compat.action({"action": "clear-everything"})

    def test_cache_is_kept_per_crate_and_trimmed(self) -> None:
        whole = mix_compat.report(_p("Anchor"), space=SPACE)
        scoped = mix_compat.report(_p("Anchor"), space=SPACE, crate=5)
        self.assertNotEqual(whole["suggestions"], scoped["suggestions"])
        with mock.patch.object(mix_compat, "CACHE_LIMIT", 1):
            mix_compat.report(_p("Relative key"), space=SPACE)
        self.assertEqual(len(mix_compat._read_cache()), 1)

    def test_damaged_cache_is_rebuilt(self) -> None:
        mix_compat.cache_path().parent.mkdir(parents=True, exist_ok=True)
        mix_compat.cache_path().write_text("{nope", encoding="utf-8")
        body = mix_compat.report(_p("Anchor"), space=SPACE)
        self.assertFalse(body["cached"])
        self.assertEqual(json.loads(mix_compat.cache_path().read_text(encoding="utf-8"))["version"], 1)

    def test_a_track_not_in_the_library_has_no_suggestions_and_is_not_cached(self) -> None:
        body = mix_compat.report("/Elsewhere/unknown.mp3", space=SPACE)
        self.assertEqual(body["suggestions"], [])
        self.assertFalse(mix_compat.cache_path().exists())

    def test_no_network_call(self) -> None:
        with mock.patch.object(socket, "create_connection", side_effect=AssertionError("network")):
            mix_compat.report(_p("Anchor"), space=SPACE)

    def test_failed_save_is_reported(self) -> None:
        with mock.patch.object(mix_compat.os, "replace", side_effect=OSError("full")):
            with self.assertRaises(library.LibraryError) as caught:
                mix_compat.report(_p("Anchor"), space=SPACE)
        self.assertEqual(caught.exception.message, mix_compat.SAVE_FAILED)
        self.assertEqual(error_codes.code_for(mix_compat.SAVE_FAILED), "mix_compat_not_saved")


class RouteTests(unittest.TestCase):
    def test_get_and_rebuild_through_the_server(self) -> None:
        config = tempfile.TemporaryDirectory()
        env = mock.patch.dict(os.environ, {app_config.CONFIG_ENV: config.name})
        env.start()
        try:
            with TempLibrary() as temp:
                db_before = hashlib.sha256(temp.db.read_bytes()).hexdigest()
                catalog = related.load_catalog(SPACE)
                path = catalog[0].path
                httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
                threading.Thread(target=httpd.serve_forever, daemon=True).start()
                host, port = httpd.server_address[:2]
                base = f"http://{host}:{port}"
                try:
                    query = urllib.parse.urlencode({"path": path, "space": SPACE})
                    with urllib.request.urlopen(f"{base}/api/mix-compat?{query}", timeout=10) as response:
                        first = json.loads(response.read().decode("utf-8"))
                    with urllib.request.urlopen(f"{base}/api/mix-compat?{query}", timeout=10) as response:
                        second = json.loads(response.read().decode("utf-8"))
                    with self.assertRaises(urllib.error.HTTPError) as missing:
                        urllib.request.urlopen(f"{base}/api/mix-compat?space=Serato%20Library", timeout=10)
                    request = urllib.request.Request(
                        f"{base}/api/mix-compat",
                        data=json.dumps({"action": "rebuild"}).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with urllib.request.urlopen(request, timeout=10) as response:
                        rebuilt = json.loads(response.read().decode("utf-8"))
                finally:
                    httpd.shutdown()
                    httpd.server_close()
                self.assertEqual(hashlib.sha256(temp.db.read_bytes()).hexdigest(), db_before)
        finally:
            env.stop()
            config.cleanup()
        # The fixture's two "Same" tracks share key 1A and 120 BPM.
        self.assertFalse(first["cached"])
        self.assertTrue(second["cached"])
        self.assertEqual([row["asset_id"] for row in first["suggestions"]], [2])
        self.assertEqual(missing.exception.code, 400)
        self.assertEqual(rebuilt, {"cleared": 1})

    def test_docs_name_the_route(self) -> None:
        root = Path(__file__).resolve().parents[1]
        self.assertIn("`/api/mix-compat`", (root / "docs" / "architecture.md").read_text(encoding="utf-8"))
        agents = (root / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("`mix_compat.py`", agents)
        self.assertIn("`/api/mix-compat`", agents)
        self.assertEqual(agents, (root / "CLAUDE.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
