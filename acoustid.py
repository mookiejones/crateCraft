"""Optional AcoustID user key and a local recording-id cache (#589).

A confirmed lookup posts a fingerprint string the caller already has to
``https://api.acoustid.org/v2/lookup``. The body carries the application
key from the environment variable ``CRATECRAFT_ACOUSTID_CLIENT`` and the
user's own free AcoustID key. This module does not read audio, does not
compute a fingerprint, and does not write tags.

From 1 January 2027 AcoustID answers error 21 ``user_key_required`` when
the user key is missing. That answer is one coded prompt. A missing user
key or a missing application key never opens the network.

Recording ids are stored in ``acoustid-cache.json`` beside settings. A
later lookup of the same fingerprint reads that file and does not call
AcoustID again. The hit still reports ``needs_confirm`` so a later write
can ask first. This module does not perform that write.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path

import library

logger = logging.getLogger("serato.library.acoustid")

LOOKUP_URL = "https://api.acoustid.org/v2/lookup"
CACHE_NAME = "acoustid-cache.json"
CLIENT_ENV = "CRATECRAFT_ACOUSTID_CLIENT"
CACHE_LIMIT = 2000
RESPONSE_LIMIT = 1_000_000
FINGERPRINT_LIMIT = 200_000
TIMEOUT = 10
_KEY_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_MBID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
)

USER_KEY_REQUIRED = "Add your free AcoustID key."
CLIENT_MISSING = "This copy has no AcoustID application key, so the lookup was not sent."
INVALID = "That request is not valid."
LOOKUP_FAILED = "The AcoustID lookup did not answer."
NO_MATCH = "AcoustID did not return a recording id."
SAVE_FAILED = "The AcoustID cache could not be saved."
KEY_NOT_SAVED = "The AcoustID key could not be saved."

_lock = threading.Lock()


def normalize_user_key(value: object) -> str:
    """Return a stored AcoustID user key, or an empty string to clear it.

    Args:
        value: Candidate key. A string of spaces clears the key.

    Returns:
        The stripped key when it is empty or matches the AcoustID token
        shape (letters, digits, underscore, hyphen, at most 128 characters).

    Raises:
        ValueError: ``value`` is not a string, or the stripped text is
            not that shape. The message does not include the text.
    """
    if not isinstance(value, str):
        raise ValueError("acoustid_user_key must be a string.")
    stripped = value.strip()
    if stripped and _KEY_RE.fullmatch(stripped) is None:
        raise ValueError("acoustid_user_key must be a string.")
    return stripped


def stored_user_key(value: object) -> str:
    """Return a key loaded from settings, or empty when it cannot be used.

    A bad type or a bad token is ignored. The warning does not include
    the stored text.

    Args:
        value: Raw ``acoustid_user_key`` from ``settings.json``.

    Returns:
        The normalized key, or ``""``.
    """
    try:
        return normalize_user_key(value)
    except ValueError:
        logger.warning("Config key 'acoustid_user_key' has wrong type — ignored")
        return ""


def cache_path() -> Path:
    """Return the cache file beside settings. The file is not created."""
    import app_config

    return app_config.config_dir() / CACHE_NAME


def _open(request: urllib.request.Request, timeout: float):
    """Open one HTTP response. Tests replace this. There is no retry."""
    return urllib.request.urlopen(request, timeout=timeout)


def _user_key() -> str:
    import app_config

    return app_config.load_settings().acoustid_user_key


def _client_key() -> str:
    raw = os.environ.get(CLIENT_ENV, "")
    try:
        return normalize_user_key(raw)
    except ValueError:
        return ""


def _fingerprint(payload: Mapping[str, object]) -> str:
    raw = payload.get("fingerprint")
    if not isinstance(raw, str):
        raise library.LibraryError(INVALID, 400)
    text = raw.strip()
    if not text or len(text) > FINGERPRINT_LIMIT or "\x00" in text:
        raise library.LibraryError(INVALID, 400)
    return text


def _duration(payload: Mapping[str, object]) -> int | None:
    if "duration" not in payload:
        return None
    value = payload.get("duration")
    if isinstance(value, bool) or not isinstance(value, int):
        raise library.LibraryError(INVALID, 400)
    if value < 1 or value > 86_400:
        raise library.LibraryError(INVALID, 400)
    return value


def _read_entries() -> list[dict[str, str]]:
    try:
        data = json.loads(cache_path().read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return []
    if not isinstance(data, dict) or data.get("version") != 1:
        return []
    raw_entries = data.get("entries")
    if not isinstance(raw_entries, list):
        return []
    kept: list[dict[str, str]] = []
    for item in raw_entries:
        if not isinstance(item, dict):
            continue
        fingerprint = item.get("fingerprint")
        mbid = item.get("mbid")
        recorded_at = item.get("recorded_at")
        if not isinstance(fingerprint, str) or not isinstance(mbid, str) or not isinstance(recorded_at, str):
            continue
        if _MBID_RE.fullmatch(mbid) is None:
            continue
        kept.append({
            "fingerprint": fingerprint,
            "mbid": mbid,
            "recorded_at": recorded_at,
        })
    return kept


def _cached(fingerprint: str) -> dict[str, str] | None:
    for entry in _read_entries():
        if entry["fingerprint"] == fingerprint:
            return entry
    return None


def _store(fingerprint: str, mbid: str, recorded_at: str) -> None:
    with _lock:
        entries = [entry for entry in _read_entries() if entry["fingerprint"] != fingerprint]
        entries.append({
            "fingerprint": fingerprint,
            "mbid": mbid,
            "recorded_at": recorded_at,
        })
        entries.sort(key=lambda entry: entry["recorded_at"], reverse=True)
        trimmed = entries[:CACHE_LIMIT]
        path = cache_path()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_suffix(".json.tmp")
            body = {"version": 1, "entries": trimmed}
            temporary.write_text(
                json.dumps(body, sort_keys=True) + "\n",
                encoding="utf-8",
            )
            os.replace(temporary, path)
        except OSError:
            logger.warning("AcoustID cache failed")
            raise library.LibraryError(SAVE_FAILED, 500) from None


def _safe_message(message: object, secrets: tuple[str, ...]) -> str:
    if not isinstance(message, str):
        return LOOKUP_FAILED
    text = message.strip()
    if not text or len(text) > 200:
        return LOOKUP_FAILED
    for secret in secrets:
        if secret and secret in text:
            return LOOKUP_FAILED
    return text


def _interpret(raw: bytes, secrets: tuple[str, ...]) -> dict[str, object]:
    if len(raw) > RESPONSE_LIMIT:
        logger.warning("AcoustID lookup failed")
        raise library.LibraryError(LOOKUP_FAILED, 502)
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError):
        logger.warning("AcoustID lookup failed")
        raise library.LibraryError(LOOKUP_FAILED, 502) from None
    if not isinstance(payload, dict):
        logger.warning("AcoustID lookup failed")
        raise library.LibraryError(LOOKUP_FAILED, 502)
    status = payload.get("status")
    if status == "error":
        error = payload.get("error")
        code = error.get("code") if isinstance(error, dict) else None
        message = error.get("message") if isinstance(error, dict) else None
        if code == 21 or code == "21":
            raise library.LibraryError(USER_KEY_REQUIRED, 400)
        raise library.LibraryError(_safe_message(message, secrets), 400)
    if status != "ok":
        logger.warning("AcoustID lookup failed")
        raise library.LibraryError(LOOKUP_FAILED, 502)
    return payload


def _best_mbid(payload: Mapping[str, object]) -> str:
    results = payload.get("results")
    if not isinstance(results, list):
        raise library.LibraryError(NO_MATCH, 400)
    ranked: list[tuple[float, dict[str, object]]] = []
    for item in results:
        if not isinstance(item, dict):
            continue
        score = item.get("score")
        if isinstance(score, bool) or not isinstance(score, (int, float)):
            number = 0.0
        else:
            number = float(score)
        ranked.append((number, item))
    ranked.sort(key=lambda pair: pair[0], reverse=True)
    for _score, item in ranked:
        recordings = item.get("recordings")
        if not isinstance(recordings, list):
            continue
        for recording in recordings:
            if not isinstance(recording, dict):
                continue
            raw = recording.get("id")
            if isinstance(raw, str) and _MBID_RE.fullmatch(raw.lower()) is not None:
                return raw.lower()
    raise library.LibraryError(NO_MATCH, 400)


def _lookup_once(
    client: str,
    user: str,
    fingerprint: str,
    duration: int | None,
) -> dict[str, object]:
    import app_config

    fields = {
        "client": client,
        "user": user,
        "meta": "recordingids",
        "fingerprint": fingerprint,
    }
    if duration is not None:
        fields["duration"] = str(duration)
    request = urllib.request.Request(
        LOOKUP_URL,
        data=urllib.parse.urlencode(fields).encode("utf-8"),
        headers={
            "Accept": "application/json",
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": f"crateCraft/{app_config.APP_VERSION}",
        },
        method="POST",
    )
    secrets = (client, user)
    try:
        with _open(request, TIMEOUT) as response:
            raw = response.read(RESPONSE_LIMIT + 1)
    except urllib.error.HTTPError as exc:
        try:
            raw = exc.read(RESPONSE_LIMIT + 1)
        except OSError:
            logger.warning("AcoustID lookup failed")
            raise library.LibraryError(LOOKUP_FAILED, 502) from None
        return _interpret(raw, secrets)
    except OSError:
        logger.warning("AcoustID lookup failed")
        raise library.LibraryError(LOOKUP_FAILED, 502) from None
    return _interpret(raw, secrets)


def _preview(payload: Mapping[str, object]) -> dict[str, object]:
    cached = False
    mbid: str | None = None
    if "fingerprint" in payload:
        fingerprint = _fingerprint(payload)
        hit = _cached(fingerprint)
        if hit is not None:
            cached = True
            mbid = hit["mbid"]
    return {
        "preview": True,
        "user_key_set": bool(_user_key()),
        "client_key_set": bool(_client_key()),
        "cached": cached,
        "mbid": mbid,
        "wrote_tags": False,
    }


def _lookup(payload: Mapping[str, object]) -> dict[str, object]:
    if payload.get("confirm") is not True:
        return {"cancelled": True, "preview": True, "wrote_tags": False}
    fingerprint = _fingerprint(payload)
    hit = _cached(fingerprint)
    if hit is not None:
        return {
            "cached": True,
            "mbid": hit["mbid"],
            "recorded_at": hit["recorded_at"],
            "needs_confirm": True,
            "wrote_tags": False,
        }
    duration = _duration(payload)
    user = _user_key()
    if not user:
        raise library.LibraryError(USER_KEY_REQUIRED, 400)
    client = _client_key()
    if not client:
        raise library.LibraryError(CLIENT_MISSING, 400)
    payload_ok = _lookup_once(client, user, fingerprint, duration)
    mbid = _best_mbid(payload_ok)
    recorded_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    _store(fingerprint, mbid, recorded_at)
    return {
        "cached": False,
        "mbid": mbid,
        "recorded_at": recorded_at,
        "needs_confirm": True,
        "wrote_tags": False,
    }


def action(payload: object) -> dict[str, object]:
    """Preview or run one AcoustID lookup.

    ``preview`` is read-only. ``lookup`` without ``confirm`` true does
    not call the network. A confirmed lookup uses the cache before it
    checks keys, and it checks keys before it calls the network.

    Args:
        payload: JSON object with ``action`` of ``preview`` or ``lookup``.

    Returns:
        A preview, a cancelled lookup, or a recording id. ``wrote_tags``
        is false. A cache hit and a fresh lookup both set
        ``needs_confirm``.

    Raises:
        LibraryError: The body is not a known action, the fingerprint
            is unusable, a key is missing, AcoustID did not answer, or
            the cache file could not be saved.
    """
    if not isinstance(payload, dict):
        raise library.LibraryError(INVALID, 400)
    name = payload.get("action")
    if name == "preview":
        return _preview(payload)
    if name == "lookup":
        return _lookup(payload)
    raise library.LibraryError(INVALID, 400)
