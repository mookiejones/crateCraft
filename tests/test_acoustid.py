"""Optional AcoustID user key, error 21, and the local MBID cache (#589).

HTTP is mocked. No request leaves the machine. The module does not read
audio and does not write tags.
"""

from __future__ import annotations

import io
import json
import os
import sqlite3
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from email.message import EmailMessage
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import acoustid
import app_config
import error_codes
import library
import server

ROOT = Path(__file__).resolve().parents[1]
USER = "userKey123"
CLIENT = "clientKey123"
FINGERPRINT = "AQADtEmi"
MBID = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
OTHER = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"


class _Response:
    def __init__(self, raw: bytes) -> None:
        self.raw = raw

    def read(self, _n: int = -1) -> bytes:
        return self.raw

    def __enter__(self) -> _Response:
        return self

    def __exit__(self, *_args: object) -> bool:
        return False


def _ok_body(mbid: str = MBID.upper(), score: float = 0.9) -> bytes:
    payload = {
        "status": "ok",
        "results": [
            {"score": 0.1, "recordings": [{"id": OTHER}]},
            {"score": score, "recordings": [{"id": mbid}]},
        ],
    }
    return json.dumps(payload).encode("utf-8")


def _error_body(code: object, message: str) -> bytes:
    return json.dumps({"status": "error", "error": {"code": code, "message": message}}).encode("utf-8")


class AcoustidTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = tempfile.TemporaryDirectory()
        self.addCleanup(self.config.cleanup)
        self.env = mock.patch.dict(
            os.environ,
            {app_config.CONFIG_ENV: self.config.name, acoustid.CLIENT_ENV: ""},
        )
        self.env.start()
        self.addCleanup(self.env.stop)
        self.calls: list[urllib.request.Request] = []

    def _opener(self, raw: bytes):
        def open_one(request: urllib.request.Request, timeout: float):
            self.assertEqual(timeout, acoustid.TIMEOUT)
            self.calls.append(request)
            return _Response(raw)

        return open_one

    def _fields(self, request: urllib.request.Request) -> dict[str, list[str]]:
        self.assertEqual(request.full_url, acoustid.LOOKUP_URL)
        self.assertNotIn("?", request.full_url)
        body = request.data
        self.assertIsInstance(body, bytes)
        return urllib.parse.parse_qs(body.decode("utf-8"))

    def test_confirmed_lookup_sends_the_user_key_and_caches_the_mbid(self) -> None:
        app_config.set_acoustid_user_key(USER)
        os.environ[acoustid.CLIENT_ENV] = CLIENT
        with mock.patch.object(acoustid, "_open", self._opener(_ok_body())):
            result = acoustid.action({
                "action": "lookup",
                "confirm": True,
                "fingerprint": f"  {FINGERPRINT}  ",
                "duration": 180,
            })
        self.assertEqual(len(self.calls), 1)
        fields = self._fields(self.calls[0])
        self.assertEqual(fields["client"], [CLIENT])
        self.assertEqual(fields["user"], [USER])
        self.assertEqual(fields["meta"], ["recordingids"])
        self.assertEqual(fields["fingerprint"], [FINGERPRINT])
        self.assertEqual(fields["duration"], ["180"])
        agent = self.calls[0].get_header("User-agent")
        self.assertIsNotNone(agent)
        self.assertNotIn(USER, agent or "")
        self.assertNotIn(CLIENT, agent or "")
        self.assertEqual(result["mbid"], MBID)
        self.assertFalse(result["cached"])
        self.assertTrue(result["needs_confirm"])
        self.assertFalse(result["wrote_tags"])
        self.assertNotIn("fingerprint", result)
        self.assertNotIn(USER, json.dumps(result))
        stored = json.loads(acoustid.cache_path().read_text(encoding="utf-8"))
        self.assertEqual(stored["version"], 1)
        self.assertEqual(len(stored["entries"]), 1)
        entry = stored["entries"][0]
        self.assertEqual(entry["fingerprint"], FINGERPRINT)
        self.assertEqual(entry["mbid"], MBID)
        self.assertRegex(entry["recorded_at"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
        self.assertEqual(result["recorded_at"], entry["recorded_at"])

    def test_error_21_prompts_for_a_free_key_once(self) -> None:
        app_config.set_acoustid_user_key(USER)
        os.environ[acoustid.CLIENT_ENV] = CLIENT
        opener = self._opener(_error_body(21, "user_key_required"))
        with mock.patch.object(acoustid, "_open", opener):
            with self.assertRaises(library.LibraryError) as caught:
                acoustid.action({
                    "action": "lookup",
                    "confirm": True,
                    "fingerprint": FINGERPRINT,
                })
            with self.assertRaises(library.LibraryError):
                acoustid.action({
                    "action": "lookup",
                    "confirm": True,
                    "fingerprint": FINGERPRINT,
                })
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(caught.exception.message, acoustid.USER_KEY_REQUIRED)
        self.assertEqual(caught.exception.status, 400)
        self.assertEqual(error_codes.code_for(caught.exception.message), "acoustid_user_key_required")
        self.assertFalse(acoustid.cache_path().exists())

    def test_string_code_21_and_an_http_error_body_use_the_same_prompt(self) -> None:
        app_config.set_acoustid_user_key(USER)
        os.environ[acoustid.CLIENT_ENV] = CLIENT
        with mock.patch.object(acoustid, "_open", self._opener(_error_body("21", "user_key_required"))):
            with self.assertRaises(library.LibraryError) as as_text:
                acoustid.action({"action": "lookup", "confirm": True, "fingerprint": FINGERPRINT})
        self.assertEqual(as_text.exception.message, acoustid.USER_KEY_REQUIRED)

        def raise_http(request: urllib.request.Request, timeout: float):
            self.calls.append(request)
            self.assertEqual(timeout, acoustid.TIMEOUT)
            raise urllib.error.HTTPError(
                acoustid.LOOKUP_URL,
                403,
                "forbidden",
                EmailMessage(),
                io.BytesIO(_error_body(21, "user_key_required")),
            )

        with mock.patch.object(acoustid, "_open", raise_http):
            with self.assertRaises(library.LibraryError) as from_http:
                acoustid.action({"action": "lookup", "confirm": True, "fingerprint": "other-print"})
        self.assertEqual(from_http.exception.message, acoustid.USER_KEY_REQUIRED)
        self.assertFalse(acoustid.cache_path().exists())

    def test_cache_hit_does_not_call_the_network_again(self) -> None:
        app_config.set_acoustid_user_key(USER)
        os.environ[acoustid.CLIENT_ENV] = CLIENT
        payload = {"action": "lookup", "confirm": True, "fingerprint": FINGERPRINT}
        with mock.patch.object(acoustid, "_open", self._opener(_ok_body())):
            first = acoustid.action(payload)
        app_config.set_acoustid_user_key("")
        os.environ[acoustid.CLIENT_ENV] = ""

        def refuse(*_args: object, **_kwargs: object) -> None:
            raise AssertionError("cache hit called the network")

        with mock.patch.object(acoustid, "_open", refuse):
            second = acoustid.action(payload)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(second["mbid"], first["mbid"])
        self.assertTrue(second["cached"])
        self.assertTrue(second["needs_confirm"])
        self.assertFalse(second["wrote_tags"])
        self.assertNotIn(USER, json.dumps(second))

    def test_cancelled_lookup_does_not_call_the_network_or_write(self) -> None:
        audio = Path(self.config.name) / "track.mp3"
        audio.write_bytes(b"not-audio-bytes")
        before = audio.read_bytes()

        def refuse(*_args: object, **_kwargs: object) -> None:
            raise AssertionError("cancelled lookup called the network")

        with mock.patch.object(acoustid, "_open", refuse):
            for confirm in (None, False, "true"):
                body: dict[str, object] = {"action": "lookup", "fingerprint": FINGERPRINT}
                if confirm is not None:
                    body["confirm"] = confirm
                result = acoustid.action(body)
                self.assertEqual(result, {"cancelled": True, "preview": True, "wrote_tags": False})
        self.assertEqual(audio.read_bytes(), before)
        self.assertFalse(acoustid.cache_path().exists())
        self.assertFalse(list(Path(self.config.name).glob("*.mp3.tmp")))

    def test_missing_keys_do_not_call_the_network(self) -> None:
        def refuse(*_args: object, **_kwargs: object) -> None:
            raise AssertionError("missing key called the network")

        with mock.patch.object(acoustid, "_open", refuse):
            with self.assertRaises(library.LibraryError) as no_user:
                acoustid.action({"action": "lookup", "confirm": True, "fingerprint": FINGERPRINT})
            os.environ[acoustid.CLIENT_ENV] = CLIENT
            app_config.set_acoustid_user_key(USER)
            os.environ[acoustid.CLIENT_ENV] = ""
            with self.assertRaises(library.LibraryError) as no_client:
                acoustid.action({"action": "lookup", "confirm": True, "fingerprint": FINGERPRINT})
            os.environ[acoustid.CLIENT_ENV] = "not a key"
            with self.assertRaises(library.LibraryError) as bad_client:
                acoustid.action({"action": "lookup", "confirm": True, "fingerprint": FINGERPRINT})
        self.assertEqual(no_user.exception.message, acoustid.USER_KEY_REQUIRED)
        self.assertEqual(no_client.exception.message, acoustid.CLIENT_MISSING)
        self.assertEqual(bad_client.exception.message, acoustid.CLIENT_MISSING)
        self.assertEqual(error_codes.code_for(acoustid.CLIENT_MISSING), "acoustid_client_missing")
        self.assertFalse(acoustid.cache_path().exists())

    def test_a_server_sentence_that_contains_the_key_is_replaced(self) -> None:
        app_config.set_acoustid_user_key(USER)
        os.environ[acoustid.CLIENT_ENV] = CLIENT
        with mock.patch.object(acoustid, "_open", self._opener(_error_body(4, f"bad {USER}"))):
            with self.assertRaises(library.LibraryError) as caught:
                acoustid.action({"action": "lookup", "confirm": True, "fingerprint": FINGERPRINT})
        self.assertEqual(caught.exception.message, acoustid.LOOKUP_FAILED)
        self.assertNotIn(USER, caught.exception.message)
        self.assertEqual(len(self.calls), 1)

    def test_no_match_is_not_cached(self) -> None:
        app_config.set_acoustid_user_key(USER)
        os.environ[acoustid.CLIENT_ENV] = CLIENT
        raw = json.dumps({"status": "ok", "results": []}).encode("utf-8")
        with mock.patch.object(acoustid, "_open", self._opener(raw)):
            with self.assertRaises(library.LibraryError) as caught:
                acoustid.action({"action": "lookup", "confirm": True, "fingerprint": FINGERPRINT})
        self.assertEqual(caught.exception.message, acoustid.NO_MATCH)
        self.assertFalse(acoustid.cache_path().exists())

    def test_the_same_fingerprint_replaces_the_cached_row(self) -> None:
        acoustid._store(FINGERPRINT, MBID, "2020-01-01T00:00:00Z")
        acoustid._store(FINGERPRINT, OTHER, "2026-01-01T00:00:00Z")
        stored = json.loads(acoustid.cache_path().read_text(encoding="utf-8"))
        self.assertEqual(stored["entries"], [{
            "fingerprint": FINGERPRINT,
            "mbid": OTHER,
            "recorded_at": "2026-01-01T00:00:00Z",
        }])

    def test_a_corrupt_cache_is_a_miss(self) -> None:
        app_config.set_acoustid_user_key(USER)
        os.environ[acoustid.CLIENT_ENV] = CLIENT
        acoustid.cache_path().write_text("{", encoding="utf-8")
        with mock.patch.object(acoustid, "_open", self._opener(_ok_body())):
            result = acoustid.action({"action": "lookup", "confirm": True, "fingerprint": FINGERPRINT})
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(result["mbid"], MBID)
        self.assertFalse(result["cached"])

    def test_preview_is_read_only(self) -> None:
        def refuse(*_args: object, **_kwargs: object) -> None:
            raise AssertionError("preview called the network")

        with mock.patch.object(acoustid, "_open", refuse):
            cold = acoustid.action({"action": "preview"})
            app_config.set_acoustid_user_key(USER)
            os.environ[acoustid.CLIENT_ENV] = CLIENT
            warm = acoustid.action({"action": "preview", "fingerprint": FINGERPRINT})
        self.assertFalse(cold["user_key_set"])
        self.assertFalse(cold["client_key_set"])
        self.assertFalse(cold["cached"])
        self.assertIsNone(cold["mbid"])
        self.assertFalse(cold["wrote_tags"])
        self.assertTrue(warm["preview"])
        self.assertTrue(warm["user_key_set"])
        self.assertTrue(warm["client_key_set"])
        self.assertFalse(warm["cached"])
        self.assertFalse(acoustid.cache_path().exists())

    def test_lookup_does_not_open_sqlite(self) -> None:
        app_config.set_acoustid_user_key(USER)
        os.environ[acoustid.CLIENT_ENV] = CLIENT
        real = sqlite3.connect

        def refuse(*_args: object, **_kwargs: object):
            raise AssertionError("lookup opened sqlite")

        sqlite3.connect = refuse
        try:
            with mock.patch.object(acoustid, "_open", self._opener(_ok_body())):
                acoustid.action({"action": "lookup", "confirm": True, "fingerprint": FINGERPRINT})
        finally:
            sqlite3.connect = real

    def test_a_bad_stored_key_is_ignored_without_logging_it(self) -> None:
        secret = "superSecretKey"
        with self.assertLogs("serato.library.acoustid", level="WARNING") as logs:
            self.assertEqual(acoustid.stored_user_key(f"{secret} no"), "")
        self.assertNotIn(secret, "\n".join(logs.output))
        with self.assertRaises(ValueError) as caught:
            acoustid.normalize_user_key(f"{secret} no")
        self.assertNotIn(secret, str(caught.exception))

    def test_source_does_not_fingerprint_or_write_tags(self) -> None:
        text = (ROOT / "acoustid.py").read_text(encoding="utf-8")
        for banned in ("import tags", "mutagen", "chromaprint", "sqlite", "last.fm", "lastfm"):
            self.assertNotIn(banned, text.lower() if banned.startswith("last") else text)
        path = acoustid.cache_path()
        self.assertEqual(path.parent, Path(self.config.name))
        self.assertEqual(path.name, "acoustid-cache.json")
        self.assertNotIn("_Serato_", str(path))

    def test_docs_name_the_route_and_the_setting(self) -> None:
        agents = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("`acoustid.py`", agents)
        self.assertIn("`/api/acoustid`", agents)
        self.assertIn("acoustid_user_key_set", agents)
        self.assertEqual(agents, (ROOT / "CLAUDE.md").read_text(encoding="utf-8"))
        architecture = (ROOT / "docs" / "architecture.md").read_text(encoding="utf-8")
        self.assertIn("`/api/acoustid`", architecture)
        self.assertIn("acoustid-cache.json", architecture)
        privacy = (ROOT / "PRIVACY.md").read_text(encoding="utf-8")
        self.assertIn("AcoustID", privacy)
        self.assertIn("acoustid-cache.json", privacy)


class RouteTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = tempfile.TemporaryDirectory()
        self.addCleanup(self.config.cleanup)
        self.env = mock.patch.dict(
            os.environ,
            {app_config.CONFIG_ENV: self.config.name, acoustid.CLIENT_ENV: CLIENT},
        )
        self.env.start()
        self.addCleanup(self.env.stop)

    def _serve(self):
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(httpd.shutdown)
        self.addCleanup(httpd.server_close)
        host, port = httpd.server_address[:2]
        return f"http://{host}:{port}"

    def _exchange(self, base: str, method: str, path: str, payload: object | None = None) -> tuple[int, dict[str, object]]:
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(
            f"{base}{path}",
            data=data,
            headers={"Content-Type": "application/json"},
            method=method,
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            try:
                return exc.code, json.loads(exc.read().decode("utf-8"))
            finally:
                exc.close()

    def test_settings_keep_the_key_local_and_lookup_reports_error_21(self) -> None:
        base = self._serve()
        secret = "localUserKey"
        status, saved = self._exchange(base, "POST", "/api/settings", {"acoustid_user_key": secret})
        self.assertEqual(status, 200)
        self.assertTrue(saved["acoustid_user_key_set"])
        self.assertNotIn("acoustid_user_key", saved)
        self.assertNotIn(secret, json.dumps(saved))
        status, listed = self._exchange(base, "GET", "/api/settings")
        self.assertEqual(status, 200)
        self.assertTrue(listed["acoustid_user_key_set"])
        self.assertNotIn(secret, json.dumps(listed))
        on_disk = (Path(self.config.name) / "settings.json").read_text(encoding="utf-8")
        self.assertIn(secret, on_disk)

        def raise_21(_request: urllib.request.Request, _timeout: float) -> _Response:
            return _Response(_error_body(21, "user_key_required"))

        with mock.patch.object(acoustid, "_open", raise_21):
            status, body = self._exchange(base, "POST", "/api/acoustid", {
                "action": "lookup",
                "confirm": True,
                "fingerprint": FINGERPRINT,
            })
        self.assertEqual(status, 400)
        self.assertEqual(body["error"], acoustid.USER_KEY_REQUIRED)
        self.assertEqual(body["code"], "acoustid_user_key_required")
        self.assertNotIn(secret, json.dumps(body))

        status, cancelled = self._exchange(base, "POST", "/api/acoustid", {"action": "lookup"})
        self.assertEqual(status, 200)
        self.assertTrue(cancelled["cancelled"])
        self.assertFalse(cancelled["wrote_tags"])

        before = (Path(self.config.name) / "settings.json").read_text(encoding="utf-8")
        status, rejected = self._exchange(base, "POST", "/api/settings", {"acoustid_user_key": "has a space"})
        self.assertEqual(status, 400)
        self.assertEqual(rejected["error"], "That request is not valid.")
        self.assertEqual((Path(self.config.name) / "settings.json").read_text(encoding="utf-8"), before)

        status, cleared = self._exchange(base, "POST", "/api/settings", {"acoustid_user_key": ""})
        self.assertEqual(status, 200)
        self.assertFalse(cleared["acoustid_user_key_set"])
        self.assertNotIn(secret, (Path(self.config.name) / "settings.json").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
