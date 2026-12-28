"""What crateCraft last wrote, and the 3-way rule for a re-sync (#529).

crateCraft keeps its own record of the values it last wrote: crate
membership from Sync folder, track fields from Tag spellings, and the
playlists, cues, and tags of the last Rekordbox export, and the members of
each USB playlist crateCraft last wrote. That record sits in
``last-written.json`` beside ``settings.json``. It is not a copy of the
Serato library and it is never written inside the Serato folder.

On a re-sync the record is the base of a 3-way compare:

- A value crateCraft wrote that is now missing in Serato (or in rekordbox,
  for a re-export) was removed on purpose. It is not added back.
- A value the DJ added on that side, which crateCraft never wrote, is left
  alone.
- When both sides changed the same field since the last write, that is a
  conflict. It is listed in the preview and nothing is written for it.

With no record, behavior is unchanged: the first sync after this lands
writes as before, then records.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import app_config

STORE_NAME = "last-written.json"
VERSION = 1

FieldOutcome = Literal["same", "write", "removed", "theirs", "conflict"]
"""Result of :func:`decide_field`.

``same``: the other side already holds the proposed value.
``write``: only crateCraft changed it, or there is no record yet.
``removed``: crateCraft wrote a value that the other side has since cleared.
``theirs``: only the other side changed it; that change stays.
``conflict``: both sides changed it since the last write; nothing is written.
"""


def path_key(path: str) -> str:
    """Key a stored track path so spellings of one file agree.

    Args:
        path: Stored or resolved path, or a ``file://`` location.

    Returns:
        NFC text with ``/`` separators. Case folds on macOS and Windows.
    """
    text = unicodedata.normalize("NFC", path.replace("\\", "/"))
    if sys.platform in ("darwin", "win32"):
        text = text.casefold()
    return text


def store_path() -> Path:
    """Return ``last-written.json`` beside ``settings.json``.

    Returns:
        The path. The file may not exist yet.
    """
    return app_config.config_dir() / STORE_NAME


def library_key() -> str:
    """Key records by the library file they belong to.

    Returns:
        The resolved path of ``library.MASTER``.
    """
    import library

    return str(Path(library.MASTER).resolve())


def _read() -> dict[str, object]:
    """Read the whole store.

    Returns:
        ``{"version": 1, "libraries": {...}}``. A missing or damaged file
        reads as empty so a bad record never blocks a write; it only means
        the next sync has no base.
    """
    try:
        data = json.loads(store_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"version": VERSION, "libraries": {}}
    if not isinstance(data, dict) or not isinstance(data.get("libraries"), dict):
        return {"version": VERSION, "libraries": {}}
    return data


def _write(data: Mapping[str, object]) -> None:
    """Replace the store in one step.

    Args:
        data: The whole store.
    """
    path = store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp = tempfile.mkstemp(prefix=".last-written-", suffix=".json", dir=path.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            json.dump(data, out, indent=2, sort_keys=True, ensure_ascii=False)
        os.replace(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


def _section(name: str, library: str | None = None) -> dict[str, object]:
    """Return one section of this library's record, read-only.

    Args:
        name: ``crates``, ``tracks``, or ``rekordbox``.
        library: Library key. None uses :func:`library_key`.

    Returns:
        A fresh dict. Empty when nothing is recorded.
    """
    data = _read()
    libraries = data.get("libraries")
    assert isinstance(libraries, dict)
    held = libraries.get(library or library_key())
    if not isinstance(held, dict):
        return {}
    section = held.get(name)
    return dict(section) if isinstance(section, dict) else {}


def _update(name: str, change: Mapping[str, object], library: str | None = None) -> None:
    """Merge ``change`` into one section and save.

    Args:
        name: Section name.
        change: Keys to set. A None value removes that key.
        library: Library key. None uses :func:`library_key`.
    """
    data = _read()
    libraries = data.setdefault("libraries", {})
    assert isinstance(libraries, dict)
    key = library or library_key()
    held = libraries.get(key)
    held = dict(held) if isinstance(held, dict) else {}
    section = held.get(name)
    section = dict(section) if isinstance(section, dict) else {}
    for item, value in change.items():
        if value is None:
            section.pop(item, None)
        else:
            section[item] = value
    held[name] = section
    libraries[key] = held
    data["version"] = VERSION
    _write(data)


# --- crate membership -----------------------------------------------------


def crate_record_key(crate_id: int, added: object) -> str:
    """Key one crate so a reused id never reads another crate's record.

    Args:
        crate_id: Container id.
        added: The crate's stored added time, or None.

    Returns:
        ``"<id>@<added>"``.
    """
    return f"{crate_id}@{added if added is not None else ''}"


def crate_members(key: str) -> set[str] | None:
    """Return the track keys crateCraft last wrote into one crate.

    Args:
        key: From :func:`crate_record_key`.

    Returns:
        Path keys, or None when that crate has no record.
    """
    raw = _section("crates").get(key)
    if not isinstance(raw, list):
        return None
    return {str(item) for item in raw if isinstance(item, str)}


def remember_crates(members: Mapping[str, Iterable[str]]) -> None:
    """Record the members crateCraft just wrote, per crate.

    Args:
        members: Crate record key to track keys (``#<asset id>``).
    """
    if not members:
        return
    _update("crates", {key: sorted(set(items)) for key, items in members.items()})


@dataclass(frozen=True, slots=True)
class MembershipPlan:
    """A 3-way plan for one crate.

    Attributes:
        add: Wanted tracks to add, in wanted order.
        remove: Tracks to remove (only ones crateCraft wrote).
        kept_out: Wanted tracks crateCraft wrote that the DJ removed in
            Serato since. They are not added back.
        left_alone: Tracks in Serato that crateCraft never wrote and the
            sync would otherwise remove. They stay.
    """

    add: tuple[str, ...] = ()
    remove: tuple[str, ...] = ()
    kept_out: tuple[str, ...] = ()
    left_alone: tuple[str, ...] = ()


def plan_membership(
    base: set[str] | None,
    current: Sequence[str],
    wanted: Sequence[str],
    *,
    remove_extra: bool,
) -> MembershipPlan:
    """Compare what crateCraft wants with Serato now and the last write.

    Args:
        base: Path keys crateCraft last wrote, or None with no record.
        current: Path keys in the crate in Serato now.
        wanted: Path keys the sync wants in the crate.
        remove_extra: True when the sync removes tracks that are not wanted.

    Returns:
        The plan. With no record, every wanted track missing in Serato is
        added and, with ``remove_extra``, every extra track is removed.
    """
    now = set(current)
    want = list(dict.fromkeys(wanted))
    want_set = set(want)
    if base is None:
        add = tuple(item for item in want if item not in now)
        remove = tuple(item for item in current if item not in want_set) if remove_extra else ()
        return MembershipPlan(add=add, remove=remove)
    removed_there = base - now
    add = tuple(item for item in want if item not in now and item not in removed_there)
    kept_out = tuple(item for item in want if item in removed_there)
    remove: list[str] = []
    left_alone: list[str] = []
    if remove_extra:
        for item in current:
            if item in want_set:
                continue
            if item in base:
                remove.append(item)
            else:
                left_alone.append(item)
    return MembershipPlan(add=add, remove=tuple(remove), kept_out=kept_out, left_alone=tuple(left_alone))


# --- track fields ---------------------------------------------------------


def decide_field(base: str | None, theirs: str | None, proposed: str) -> FieldOutcome:
    """Decide one field with the last-written value as the base.

    Args:
        base: What crateCraft last wrote, or None with no record.
        theirs: The value on the other side now. None or blank is empty.
        proposed: What crateCraft would write.

    Returns:
        The outcome. Only ``write`` writes.
    """
    have = theirs or ""
    if have == proposed:
        return "same"
    if base is None or have == base:
        return "write"
    if not have:
        return "removed"
    if proposed == base:
        return "theirs"
    return "conflict"


def track_key(asset_id: int) -> str:
    """Key one track's field record by its asset id.

    Args:
        asset_id: Asset id in this library.

    Returns:
        ``#<asset id>``.
    """
    return f"#{asset_id}"


def track_fields(key: str) -> dict[str, str]:
    """Return the field values crateCraft last wrote on one track.

    Args:
        key: From :func:`track_key`.

    Returns:
        Field name to value. Empty with no record.
    """
    raw = _section("tracks").get(key)
    if not isinstance(raw, dict):
        return {}
    return {str(key): str(value) for key, value in raw.items() if isinstance(value, str)}


def all_track_fields() -> dict[str, dict[str, str]]:
    """Return every track record for this library.

    Returns:
        Track key to field values.
    """
    out: dict[str, dict[str, str]] = {}
    for key, raw in _section("tracks").items():
        if isinstance(raw, dict):
            out[key] = {str(name): str(value) for name, value in raw.items() if isinstance(value, str)}
    return out


def field_hash(value: str) -> str:
    """Hash one written field value.

    Args:
        value: The text crateCraft stored.

    Returns:
        Lowercase SHA-256 hex of the UTF-8 bytes.
    """
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def all_track_hashes() -> dict[str, dict[str, str]]:
    """Return the hash of every field value crateCraft last wrote.

    Returns:
        Track key to field name to :func:`field_hash`. The ``tracks``
        section stays strings only. Hashes live in ``hashes``.
    """
    out: dict[str, dict[str, str]] = {}
    for key, raw in _section("hashes").items():
        if isinstance(raw, dict):
            out[key] = {
                str(name): str(value)
                for name, value in raw.items()
                if isinstance(value, str)
            }
    return out


def remember_fields(written: Mapping[str, Mapping[str, str]]) -> None:
    """Record track fields crateCraft just wrote, and a hash of each value.

    Args:
        written: Track key (:func:`track_key`) to the field values written.
    """
    if not written:
        return
    tracks = all_track_fields()
    change: dict[str, object] = {}
    hashes = all_track_hashes()
    hash_change: dict[str, object] = {}
    for key, fields in written.items():
        merged = dict(tracks.get(key, {}))
        merged.update({name: value for name, value in fields.items() if isinstance(value, str)})
        change[key] = merged
        hashed = dict(hashes.get(key, {}))
        for name, value in fields.items():
            if isinstance(value, str):
                hashed[name] = field_hash(value)
        hash_change[key] = hashed
    _update("tracks", change)
    _update("hashes", hash_change)


def remember_key_restore(snapshot_id: str, rows: Sequence[Mapping[str, object]]) -> None:
    """Remember which keys one restore wrote, so a later undo can refuse.

    Args:
        snapshot_id: Pre-write snapshot from that restore.
        rows: ``id`` and ``key`` for each row that was written.
    """
    if not snapshot_id:
        return
    kept: list[dict[str, object]] = []
    for row in rows:
        asset_id = row.get("id")
        key = row.get("key")
        if isinstance(asset_id, int) and isinstance(key, str):
            kept.append({"id": asset_id, "key": key})
    _update("key_restores", {snapshot_id: kept})


def key_restore_rows(snapshot_id: str) -> list[dict[str, object]]:
    """Return the keys one restore wrote.

    Args:
        snapshot_id: Id passed to :func:`remember_key_restore`.

    Returns:
        ``id`` and ``key`` rows. Empty when this snapshot was not a key restore.
    """
    raw = _section("key_restores").get(snapshot_id)
    if not isinstance(raw, list):
        return []
    out: list[dict[str, object]] = []
    for row in raw:
        if not isinstance(row, dict):
            continue
        asset_id = row.get("id")
        key = row.get("key")
        if isinstance(asset_id, int) and isinstance(key, str):
            out.append({"id": asset_id, "key": key})
    return out


# --- rekordbox export -----------------------------------------------------


@dataclass
class ExportRecord:
    """What one Rekordbox export carried, keyed for the next export.

    Attributes:
        playlists: Playlist path (names joined with ``/``) to track
            location keys.
        tracks: Location key to ``{"attrs": {...}, "cues": {num: start}}``.
        prints: Location key to a fingerprint of the exported track.
            A changes-only export compares these. An older record with no
            fingerprints treats every track as changed.
    """

    playlists: dict[str, list[str]] = field(default_factory=dict)
    tracks: dict[str, dict[str, dict[str, str]]] = field(default_factory=dict)
    prints: dict[str, str] = field(default_factory=dict)


def rekordbox_record() -> ExportRecord | None:
    """Return the last Rekordbox export record.

    Returns:
        The record, or None when no export was recorded.
    """
    section = _section("rekordbox")
    playlists = section.get("playlists")
    tracks = section.get("tracks")
    if not isinstance(playlists, dict) or not isinstance(tracks, dict):
        return None
    record = ExportRecord()
    prints = section.get("prints")
    if isinstance(prints, dict):
        record.prints = {
            str(key): str(value) for key, value in prints.items() if isinstance(value, str)
        }
    for name, items in playlists.items():
        if isinstance(items, list):
            record.playlists[str(name)] = [str(item) for item in items if isinstance(item, str)]
    for key, raw in tracks.items():
        if not isinstance(raw, dict):
            continue
        attrs = raw.get("attrs")
        cues = raw.get("cues")
        record.tracks[str(key)] = {
            "attrs": {str(k): str(v) for k, v in attrs.items()} if isinstance(attrs, dict) else {},
            "cues": {str(k): str(v) for k, v in cues.items()} if isinstance(cues, dict) else {},
        }
    return record


def remember_rekordbox(record: ExportRecord) -> None:
    """Replace the Rekordbox export record.

    Args:
        record: What this export carried.
    """
    _update(
        "rekordbox",
        {"playlists": record.playlists, "tracks": record.tracks, "prints": record.prints},
    )


def rekordbox_baseline() -> ExportRecord | None:
    """Return the last full Rekordbox export, or None when there is no baseline.

    An empty record is not a baseline. A first changes-only download must
    not make the next changes-only export treat every track as changed.

    Returns:
        The record when it names at least one track or fingerprint.
    """
    record = rekordbox_record()
    if record is None:
        return None
    if not record.tracks and not record.prints:
        return None
    return record


def merge_rekordbox(record: ExportRecord) -> None:
    """Update the Rekordbox record for tracks a changes-only export carried.

    Playlist membership from the last full export stays. A changes-only
    file does not replace that baseline with a partial playlist list.
    With no full-export baseline, nothing is saved.

    Args:
        record: Tracks this changes-only export carried.
    """
    current = rekordbox_baseline()
    if current is None:
        return
    current.tracks.update(record.tracks)
    current.prints.update(record.prints)
    remember_rekordbox(current)


# --- USB playlist membership ---------------------------------------------


def usb_stick_key(stick: str) -> str:
    """Key USB playlist records by the resolved stick root.

    Args:
        stick: Stick path.

    Returns:
        NFC path with ``/`` separators. Case folds on macOS and Windows.
    """
    return path_key(str(Path(stick).resolve()))


def usb_playlist_key(stick: str, rel: str) -> str:
    """Key one playlist on one stick.

    Args:
        stick: Stick path.
        rel: Playlist path relative to the stick root.

    Returns:
        ``"<stick>|<rel>"``.
    """
    return f"{usb_stick_key(stick)}|{path_key(rel)}"


def usb_members(stick: str, rel: str) -> set[str] | None:
    """Return the members crateCraft last wrote into one USB playlist.

    Args:
        stick: Stick path.
        rel: Playlist path relative to the stick root.

    Returns:
        Path keys, or None when that playlist has no record.
    """
    raw = _section("usb").get(usb_playlist_key(stick, rel))
    if not isinstance(raw, list):
        return None
    return {str(item) for item in raw if isinstance(item, str)}


def usb_stick_records(stick: str) -> dict[str, list[str]]:
    """Return every USB playlist record for one stick.

    Args:
        stick: Stick path.

    Returns:
        Relative playlist path to the members last written. Empty when
        nothing is recorded.
    """
    prefix = usb_stick_key(stick) + "|"
    found: dict[str, list[str]] = {}
    for key, raw in _section("usb").items():
        if not str(key).startswith(prefix) or not isinstance(raw, list):
            continue
        found[str(key)[len(prefix):]] = [str(item) for item in raw if isinstance(item, str)]
    return found


def remember_usb(stick: str, members: Mapping[str, Iterable[str]]) -> None:
    """Record the members crateCraft just wrote, per USB playlist.

    Args:
        stick: Stick path.
        members: Relative playlist path to track path keys.
    """
    if not members:
        return
    _update(
        "usb",
        {
            usb_playlist_key(stick, rel): sorted({path_key(item) for item in items})
            for rel, items in members.items()
        },
    )


def restore_usb(stick: str, records: Mapping[str, Sequence[str]] | None) -> None:
    """Put one stick's USB playlist records back.

    Args:
        stick: Stick path.
        records: Relative path to members, or None to drop every record
            for that stick.
    """
    prefix = usb_stick_key(stick) + "|"
    change: dict[str, object] = {
        key: None for key in _section("usb") if str(key).startswith(prefix)
    }
    if records:
        for rel, items in records.items():
            change[usb_playlist_key(stick, rel)] = sorted(
                {path_key(item) for item in items}
            )
    if change:
        _update("usb", change)
