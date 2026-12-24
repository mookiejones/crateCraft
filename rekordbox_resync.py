"""Re-export to Rekordbox without undoing the DJ's rekordbox edits (#529).

Each confirmed Rekordbox export records what it carried (playlist entries,
hot and memory cues, and a few text fields) through :mod:`last_written`.
On the next export the DJ can name the collection XML exported from
rekordbox (File > Export Collection in xml format). The new export is then
compared three ways, with the last export as the base:

- A playlist entry, cue, or field that the last export carried and that is
  gone from rekordbox was removed there on purpose. It is left out.
- A cue or field changed in rekordbox, and not in Serato, keeps
  rekordbox's value.
- Changed in both since the last export is a conflict. Rekordbox's value
  stays and the report names it. Nothing is merged.

A track or playlist rekordbox does not have is exported as before. With no
recorded export, or no collection named, nothing is compared. The
collection XML is only read.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from xml.etree import ElementTree

from defusedxml import ElementTree as SafeElementTree
from defusedxml.common import DefusedXmlException

import last_written

TEXT_FIELDS = ("Name", "Artist", "Genre", "Comments")
"""Track attributes the 3-way rule compares."""

MAX_COLLECTION_BYTES = 512 * 1024 * 1024


@dataclass
class Resync:
    """What the 3-way compare changed in one export.

    Attributes:
        compared: True when a record and a collection were both present.
        entries_kept_out: Playlist entries removed in rekordbox, left out.
        cues_kept_out: Cues removed in rekordbox, left out.
        fields_kept_out: Fields cleared in rekordbox, left blank.
        theirs: Cues or fields changed only in rekordbox; its value kept.
        conflicts: ``"<track>: <what>"`` for each value changed on both sides.
    """

    compared: bool = False
    entries_kept_out: int = 0
    cues_kept_out: int = 0
    fields_kept_out: int = 0
    theirs: int = 0
    conflicts: list[str] = field(default_factory=list)


def _start(value: str | None) -> str:
    """Normalize a cue start so ``1.5`` and ``1.500`` agree.

    Args:
        value: ``Start`` attribute text.

    Returns:
        Seconds with three decimals, or ``""`` when blank or not a number.
    """
    try:
        return f"{float(value or ''):.3f}"
    except ValueError:
        return ""


def _playlist_paths(root: ElementTree.Element) -> dict[str, ElementTree.Element]:
    """Map each playlist to its path under ROOT.

    Args:
        root: ``DJ_PLAYLISTS`` element.

    Returns:
        ``"Folder/Playlist"`` to the playlist ``NODE`` (``Type="1"``).
    """
    found: dict[str, ElementTree.Element] = {}
    top = root.find("PLAYLISTS/NODE")
    if top is None:
        return found

    def walk(node: ElementTree.Element, prefix: tuple[str, ...]) -> None:
        for child in node.findall("NODE"):
            path = (*prefix, child.get("Name") or "")
            if child.get("Type") == "1":
                found.setdefault("/".join(path), child)
            else:
                walk(child, path)

    walk(top, ())
    return found


def _track_ids(root: ElementTree.Element) -> dict[str, str]:
    """Map collection ``TrackID`` to a location key.

    Args:
        root: ``DJ_PLAYLISTS`` element.

    Returns:
        TrackID to :func:`last_written.path_key` of its Location.
    """
    ids: dict[str, str] = {}
    for track in root.findall("COLLECTION/TRACK"):
        location = track.get("Location")
        track_id = track.get("TrackID")
        if location and track_id:
            ids[track_id] = last_written.path_key(location)
    return ids


def _entries(node: ElementTree.Element, ids: dict[str, str]) -> list[str]:
    """List one playlist's tracks as location keys.

    Args:
        node: Playlist ``NODE``.
        ids: From :func:`_track_ids`.

    Returns:
        Location keys in playlist order. ``KeyType="1"`` keys are locations.
    """
    keys: list[str] = []
    by_location = node.get("KeyType") == "1"
    for entry in node.findall("TRACK"):
        raw = entry.get("Key") or ""
        key = last_written.path_key(raw) if by_location else ids.get(raw)
        if key:
            keys.append(key)
    return keys


def _cues(track: ElementTree.Element) -> tuple[dict[str, ElementTree.Element], dict[str, ElementTree.Element]]:
    """Split a track's position marks into hot cues and memory cues.

    Args:
        track: Collection ``TRACK``.

    Returns:
        Hot cues by ``Num``, and memory cues (``Num="-1"``) by start.
    """
    hot: dict[str, ElementTree.Element] = {}
    memory: dict[str, ElementTree.Element] = {}
    for mark in track.findall("POSITION_MARK"):
        num = mark.get("Num") or "-1"
        if num == "-1":
            memory.setdefault(_start(mark.get("Start")), mark)
        else:
            hot.setdefault(num, mark)
    return hot, memory


def record(document: ElementTree.Element) -> last_written.ExportRecord:
    """Describe what an export document carries.

    Args:
        document: ``DJ_PLAYLISTS`` element of the export.

    Returns:
        Playlist entries, text fields, and cue starts keyed for next time.
    """
    ids = _track_ids(document)
    out = last_written.ExportRecord()
    for path, node in _playlist_paths(document).items():
        out.playlists[path] = _entries(node, ids)
    for track in document.findall("COLLECTION/TRACK"):
        location = track.get("Location")
        if not location:
            continue
        hot, memory = _cues(track)
        cues = {num: _start(mark.get("Start")) for num, mark in hot.items()}
        cues.update({f"m{start}": start for start in memory})
        key = last_written.path_key(location)
        out.tracks[key] = {
            "attrs": {name: track.get(name) or "" for name in TEXT_FIELDS},
            "cues": cues,
        }
        out.prints[key] = track_fingerprint(track)
    return out


def track_fingerprint(track: ElementTree.Element) -> str:
    """Hash one exported track's fields, cues, and beatgrid.

    Args:
        track: A ``COLLECTION/TRACK`` element.

    Returns:
        Lowercase SHA-256 hex. Two tracks with the same attributes,
        ``TEMPO`` markers, and ``POSITION_MARK`` rows share a fingerprint.
    """
    payload = {
        "attrs": sorted(track.attrib.items()),
        "tempos": [sorted(item.attrib.items()) for item in track.findall("TEMPO")],
        "marks": [sorted(item.attrib.items()) for item in track.findall("POSITION_MARK")],
    }
    blob = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def remember(xml_text: str, *, changes_only: bool = False) -> None:
    """Record a confirmed export so the next one can compare.

    Args:
        xml_text: The exported document.
        changes_only: True merges the carried tracks into the last full
            export. False replaces the record, which is what a full
            export does.
    """
    held = record(ElementTree.fromstring(xml_text.encode("utf-8")))
    if changes_only:
        last_written.merge_rekordbox(held)
        return
    last_written.remember_rekordbox(held)


def read_collection(path: str, home: str | None = None) -> ElementTree.Element:
    """Read a collection XML exported from rekordbox, read-only.

    The file must be an ``.xml`` file inside the user's home folder, after
    links are resolved. That keeps a request from reading any other file.

    Args:
        path: Absolute path to the XML file.
        home: Folder the file must sit in. None uses the user's home.

    Returns:
        The ``DJ_PLAYLISTS`` element.

    Raises:
        ValueError: If the path is relative, outside the home folder, not
            ``.xml``, missing, too large, or not rekordbox XML.
    """
    if not os.path.isabs(os.path.expanduser(path)):
        raise ValueError("Name the rekordbox collection with a full path.")
    base = os.path.realpath(home if home is not None else os.path.expanduser("~"))
    real = os.path.realpath(os.path.expanduser(path))
    if not real.startswith(base + os.sep) or not real.lower().endswith(".xml"):
        raise ValueError("Choose a rekordbox collection .xml file in your user folder.")
    source = Path(real)
    try:
        size = source.stat().st_size
    except OSError as exc:
        raise ValueError("That rekordbox collection file was not found.") from exc
    if not source.is_file() or size > MAX_COLLECTION_BYTES:
        raise ValueError("That rekordbox collection file was not found.")
    try:
        # defusedxml refuses a DTD, so entity expansion (an XML bomb) never runs.
        root = SafeElementTree.parse(source, forbid_dtd=True).getroot()
    except (ElementTree.ParseError, DefusedXmlException, OSError) as exc:
        raise ValueError("That file is not rekordbox XML.") from exc
    if root.tag != "DJ_PLAYLISTS":
        raise ValueError("That file is not rekordbox XML.")
    return root


def _label(track: ElementTree.Element) -> str:
    """Name a track for the report.

    Args:
        track: Collection ``TRACK``.

    Returns:
        ``Artist - Title``, or the file name.
    """
    name = track.get("Name") or ""
    artist = track.get("Artist") or ""
    if name and artist:
        return f"{artist} - {name}"
    location = track.get("Location") or ""
    return name or location.rsplit("/", 1)[-1] or "track"


def apply(
    document: ElementTree.Element,
    base: last_written.ExportRecord | None,
    theirs: ElementTree.Element | None,
) -> Resync:
    """Rewrite a new export so it keeps rekordbox's edits since the last one.

    Args:
        document: The new export. Changed in place.
        base: The last export's record, or None.
        theirs: The collection exported from rekordbox, or None.

    Returns:
        What changed. ``compared`` is false and nothing changes when either
        side is missing.
    """
    result = Resync()
    if base is None or theirs is None:
        return result
    result.compared = True
    their_ids = _track_ids(theirs)
    their_lists = _playlist_paths(theirs)
    our_ids = _track_ids(document)
    for path, node in _playlist_paths(document).items():
        if path not in base.playlists or path not in their_lists:
            continue
        removed = set(base.playlists[path]) - set(_entries(their_lists[path], their_ids))
        if not removed:
            continue
        by_location = node.get("KeyType") == "1"
        for entry in list(node.findall("TRACK")):
            raw = entry.get("Key") or ""
            key = last_written.path_key(raw) if by_location else our_ids.get(raw)
            if key in removed:
                node.remove(entry)
                result.entries_kept_out += 1
        node.set("Entries", str(len(node.findall("TRACK"))))
    their_tracks = {
        last_written.path_key(track.get("Location") or ""): track
        for track in theirs.findall("COLLECTION/TRACK")
        if track.get("Location")
    }
    for track in document.findall("COLLECTION/TRACK"):
        key = last_written.path_key(track.get("Location") or "")
        held = base.tracks.get(key)
        other = their_tracks.get(key)
        if held is None or other is None:
            continue
        _fields(track, held["attrs"], other, result)
        _hot_cues(track, held["cues"], other, result)
        _memory_cues(track, held["cues"], other, result)
    return result


def _fields(
    track: ElementTree.Element,
    base: dict[str, str],
    other: ElementTree.Element,
    result: Resync,
) -> None:
    """Apply the 3-way rule to the text fields of one track.

    Args:
        track: Our ``TRACK``. Changed in place.
        base: Fields the last export carried.
        other: rekordbox's ``TRACK``.
        result: Counters. Changed in place.
    """
    label = _label(other)
    for name in TEXT_FIELDS:
        if name not in base:
            continue
        ours = track.get(name) or ""
        their_value = other.get(name) or ""
        outcome = last_written.decide_field(base[name], their_value, ours)
        if outcome == "removed":
            track.set(name, "")
            result.fields_kept_out += 1
        elif outcome == "theirs":
            track.set(name, their_value)
            result.theirs += 1
        elif outcome == "conflict":
            track.set(name, their_value)
            result.conflicts.append(f"{label}: {name}")


def _hot_cues(
    track: ElementTree.Element,
    base: dict[str, str],
    other: ElementTree.Element,
    result: Resync,
) -> None:
    """Apply the 3-way rule to hot cue pads, one pad number at a time.

    Args:
        track: Our ``TRACK``. Changed in place.
        base: Cue starts the last export carried, by pad number.
        other: rekordbox's ``TRACK``.
        result: Counters. Changed in place.
    """
    ours, _ = _cues(track)
    theirs, _ = _cues(other)
    label = _label(other)
    pads = {num for num in base if not num.startswith("m")} | set(ours) | set(theirs)
    for num in sorted(pads):
        if num not in base:
            continue
        mine = ours.get(num)
        their_mark = theirs.get(num)
        outcome = last_written.decide_field(
            base[num],
            _start(their_mark.get("Start")) if their_mark is not None else "",
            _start(mine.get("Start")) if mine is not None else "",
        )
        if outcome in ("same", "write"):
            continue
        if mine is not None:
            track.remove(mine)
        if outcome == "removed":
            result.cues_kept_out += 1
            continue
        if their_mark is not None:
            track.append(_copy(their_mark))
        if outcome == "theirs":
            result.theirs += 1
        else:
            result.conflicts.append(f"{label}: hot cue {chr(ord('A') + int(num)) if num.isdigit() and int(num) < 26 else num}")


def _memory_cues(
    track: ElementTree.Element,
    base: dict[str, str],
    other: ElementTree.Element,
    result: Resync,
) -> None:
    """Leave out memory cues the last export carried and rekordbox removed.

    Args:
        track: Our ``TRACK``. Changed in place.
        base: Cue record; memory cues are keyed ``m<start>``.
        other: rekordbox's ``TRACK``.
        result: Counters. Changed in place.
    """
    exported = {value for key, value in base.items() if key.startswith("m")}
    if not exported:
        return
    _, theirs = _cues(other)
    removed = exported - set(theirs)
    _, ours = _cues(track)
    for start, mark in ours.items():
        if start in removed:
            track.remove(mark)
            result.cues_kept_out += 1


def _copy(mark: ElementTree.Element) -> ElementTree.Element:
    """Copy one position mark.

    Args:
        mark: Source element.

    Returns:
        A new element with the same attributes.
    """
    return ElementTree.Element(mark.tag, dict(mark.attrib))


def playlist_identity(
    document: ElementTree.Element,
    theirs: ElementTree.Element | None,
    base: last_written.ExportRecord | None,
) -> dict[str, object]:
    """Count playlists this export updates in place versus adds.

    Identity is the playlist name and folder path under ROOT. A playlist
    the DJ renamed in the destination is not matched under the old name,
    and this export does not rename it back. No ``Playlist (1)`` suffix
    is invented.

    Args:
        document: The export about to be written.
        theirs: Collection exported from rekordbox, or None.
        base: Last recorded export, or None.

    Returns:
        ``updated``, ``added``, counts, and an empty ``suffixed`` list.
    """
    ours = _playlist_paths(document)
    if theirs is not None:
        dest = set(_playlist_paths(theirs))
    elif base is not None:
        dest = set(base.playlists)
    else:
        dest = set()
    updated = sorted(path for path in ours if path in dest)
    added = sorted(path for path in ours if path not in dest)
    return {
        "updated": updated,
        "added": added,
        "updated_count": len(updated),
        "added_count": len(added),
        "suffixed": [],
    }


def identity_lines(identity: Mapping[str, object]) -> list[str]:
    """Say how many playlists this export updates or adds.

    Args:
        identity: From :func:`playlist_identity`.

    Returns:
        One report sentence. Names stay stable. No ``(1)`` copy is named
        as created.
    """
    updated = int(identity.get("updated_count") or 0)
    added = int(identity.get("added_count") or 0)
    return [
        f"{updated} playlists updated in place, {added} playlists added. "
        "Names and folder paths stay as they are. "
        "This export does not create a Playlist (1) copy."
    ]


def report_lines(result: Resync, asked: bool) -> list[str]:
    """Explain the compare in the loss report.

    Args:
        result: From :func:`apply`.
        asked: True when the DJ named a rekordbox collection.

    Returns:
        Report lines. Empty when no collection was named.
    """
    if not asked:
        return []
    if not result.compared:
        return ["No earlier export is recorded, so the rekordbox collection was not compared. This export is recorded for next time."]
    lines: list[str] = []
    if result.entries_kept_out:
        lines.append(f"{result.entries_kept_out} playlist entries you removed in rekordbox since the last export stay out.")
    if result.cues_kept_out:
        lines.append(f"{result.cues_kept_out} cues you removed in rekordbox since the last export stay out.")
    if result.fields_kept_out:
        lines.append(f"{result.fields_kept_out} fields you cleared in rekordbox stay blank.")
    if result.theirs:
        lines.append(f"{result.theirs} cues or fields you changed in rekordbox keep the rekordbox value.")
    if result.conflicts:
        shown = ", ".join(result.conflicts[:5])
        more = f", and {len(result.conflicts) - 5} more" if len(result.conflicts) > 5 else ""
        lines.append(
            f"{len(result.conflicts)} values changed in both Serato and rekordbox since the last export. "
            f"rekordbox's value is kept and nothing was merged: {shown}{more}."
        )
    if not lines:
        lines.append("Nothing was removed or changed in rekordbox since the last export.")
    return lines

