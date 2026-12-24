#!/usr/bin/env python3
"""Write a lost-and-found text file onto a gig USB (#378).

The DJ opts in and enters a name, a phone, or other contact text. The
file sits at the stick root as ``LOST AND FOUND.txt`` so a finder can
reach them. Preview is read-only. Apply writes only that one file, after
confirm, and only on a gig or backup stick. An existing file is left
alone until ``confirm_overwrite`` is true. The previous bytes are copied
beside settings first. When the stick has ``_Serato_`` crates, those
crate files are snapshotted beside settings before the write, unless the
caller already took that snapshot as part of an export.

This step does not open ``master.sqlite``, does not write the library,
and does not write ``export.pdb``, OneLibrary, or any other export
database. An archive drive is refused. The stick is never formatted.

``python3 lost_and_found.py`` lists connected gig and backup sticks.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import uuid
from collections.abc import Mapping
from pathlib import Path

import app_config
import drive_roles
import stick_export
import volumes
from library import LibraryError

FILE_NAME = "LOST AND FOUND.txt"
JOURNAL_NAME = "lost-and-found-undo"
CONTACT_MAX = 80
ACTIONS = frozenset({"preview", "apply", "undo"})

INVALID = "That request is not valid."
CHOOSE_STICK = "Choose a gig or backup stick."
NEED_CONTACT = "Enter a name, a phone, or other contact text. Nothing was written."
NEED_OPT_IN = "Turn on lost-and-found before writing the file. Nothing was written."
EXISTS = "A lost-and-found file is already on this stick. Confirm to replace it. Nothing was written."
FINGERPRINT = "The lost-and-found plan changed. Review it again. Nothing was written."
STICK_SHORTCUT = "That stick path is a shortcut. Nothing was written."
FILE_SHORTCUT = "That lost-and-found file is a shortcut. Nothing was written."
PARTIAL_SHORTCUT = "That lost-and-found temp file is a shortcut. Nothing was written."
NOT_STICK_ROOT = "Choose the stick itself. Nothing was written."
CONTACT_BAD = "That contact text is not allowed. Nothing was written."
SNAPSHOT_FAILED = "The stick snapshot could not be saved. Nothing was written."
VERIFY = "The lost-and-found write did not match. The stick was put back."
UNDO_MISSING = "That lost-and-found write cannot be undone."
UNDO_CHANGED = "The stick changed after the lost-and-found write. Nothing was written."
UNDO_CONFIRM = "Confirm to put the previous lost-and-found file back."


def listing() -> dict[str, object]:
    """Return connected drives. Nothing is written.

    Returns:
        ``connected``, the lost-and-found file name, and ``written`` false.
        The library is not opened.
    """
    return {
        "connected": drive_roles.connected_drives(),
        "file_name": FILE_NAME,
        "preview": True,
        "written": False,
    }


def preview(
    stick: Path,
    *,
    opt_in: bool,
    name: str,
    phone: str,
    other: str,
) -> dict[str, object]:
    """Describe the write. The stick is not changed.

    Args:
        stick: Stick root.
        opt_in: True when the DJ asked to write the file.
        name: Contact name.
        phone: Contact phone.
        other: Other contact text.

    Returns:
        The plan. ``written`` is false.

    Raises:
        LibraryError: When the stick is refused.
    """
    root = _require_stick(stick)
    plan = _plan(root, opt_in=opt_in, name=name, phone=phone, other=other)
    return _report(root, plan, preview=True, written=False, snapshot_id="")


def apply(
    stick: Path,
    *,
    opt_in: bool,
    name: str,
    phone: str,
    other: str,
    confirm: bool,
    confirm_overwrite: bool,
    fingerprint: str,
    already_snapshotted: bool = False,
) -> dict[str, object]:
    """Write the lost-and-found file, or describe it.

    Confirm false returns the preview and does not create a file. Opting
    out writes nothing. An existing file stays until ``confirm_overwrite``
    is true.

    Args:
        stick: Stick root.
        opt_in: True when the DJ asked to write the file.
        name: Contact name.
        phone: Contact phone.
        other: Other contact text.
        confirm: True publishes after the checks.
        confirm_overwrite: True replaces an existing lost-and-found file.
        fingerprint: Value from the preview.
        already_snapshotted: True when an export already snapshotted the
            stick. The library and the export databases stay untouched
            either way.

    Returns:
        The report. ``written`` is true only when the file matches.

    Raises:
        LibraryError: When the stick, the contact, or the existing file
            refuses the write. A failed verify leaves the previous bytes.
    """
    root = _require_stick(stick)
    plan = _plan(root, opt_in=opt_in, name=name, phone=phone, other=other)
    if not confirm:
        return _report(root, plan, preview=True, written=False, snapshot_id="")
    if not opt_in:
        return _report(root, plan, preview=False, written=False, snapshot_id="")
    if not plan["contact"]:
        raise LibraryError(NEED_CONTACT, 400)
    if fingerprint != plan["fingerprint"]:
        raise LibraryError(FINGERPRINT, 409)
    if plan["exists"] and confirm_overwrite is not True:
        raise LibraryError(EXISTS, 409)
    if already_snapshotted is not True:
        _snapshot_stick(root)
    dest = root / FILE_NAME
    journal = _Journal(root)
    try:
        journal.remember(dest)
        _publish(dest, str(plan["text"]))
        journal.note_published(dest)
        _verify(dest, str(plan["text"]))
    except LibraryError:
        journal.rollback()
        raise
    except Exception as exc:
        journal.rollback()
        raise LibraryError(VERIFY, 409) from exc
    journal.save()
    return _report(
        root,
        plan,
        preview=False,
        written=True,
        snapshot_id=journal.snapshot_id,
    )


def undo(
    stick: Path,
    snapshot_id: str,
    *,
    confirm: bool,
) -> dict[str, object]:
    """Put one lost-and-found write back.

    Args:
        stick: Stick root.
        snapshot_id: Id returned by :func:`apply`.
        confirm: True restores after the checks.

    Returns:
        The report. ``written`` is true only when the previous bytes match.

    Raises:
        LibraryError: When the journal is missing or the stick changed.
    """
    root = _require_stick(stick)
    journal = _Journal.load(snapshot_id)
    if journal is None or journal.root != root.resolve():
        raise LibraryError(UNDO_MISSING, 409)
    if not confirm:
        return {
            "preview": True,
            "written": False,
            "snapshot_id": snapshot_id,
            "stick": str(root),
            "file_name": FILE_NAME,
        }
    if not journal.matches_published():
        raise LibraryError(UNDO_CHANGED, 409)
    journal.rollback()
    journal.mark_undone()
    return {
        "preview": False,
        "written": True,
        "snapshot_id": snapshot_id,
        "stick": str(root),
        "file_name": FILE_NAME,
        "undone": True,
    }


def action(payload: Mapping[str, object]) -> dict[str, object]:
    """Run preview, apply, or undo from a POST body.

    Args:
        payload: ``action`` plus the fields that action needs.

    Returns:
        The report for that action.

    Raises:
        LibraryError: When the action or the stick is refused.
    """
    name = str(payload.get("action") or "")
    if name not in ACTIONS:
        raise LibraryError("That action is not available.", 400)
    stick = Path(str(payload.get("stick") or ""))
    if name == "undo":
        return undo(
            stick,
            str(payload.get("snapshot_id") or ""),
            confirm=payload.get("confirm") is True,
        )
    opt_in = payload.get("opt_in") is True
    contact_name = _text(payload.get("name"))
    phone = _text(payload.get("phone"))
    other = _text(payload.get("other"))
    if name == "preview" or payload.get("confirm") is not True:
        return preview(
            stick,
            opt_in=opt_in,
            name=contact_name,
            phone=phone,
            other=other,
        )
    return apply(
        stick,
        opt_in=opt_in,
        name=contact_name,
        phone=phone,
        other=other,
        confirm=True,
        confirm_overwrite=payload.get("confirm_overwrite") is True,
        fingerprint=str(payload.get("fingerprint") or ""),
        already_snapshotted=payload.get("already_snapshotted") is True,
    )


def _text(value: object) -> str:
    """Return a stripped string, or blank when the value is not text."""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise LibraryError(INVALID, 400)
    return value.strip()


def _clean_contact(value: str) -> str:
    """Return contact text that can sit in the file.

    Args:
        value: Name, phone, or other contact.

    Returns:
        The stripped text.

    Raises:
        LibraryError: When the text is too long or has a control character.
    """
    cleaned = value.strip()
    if "\x00" in cleaned or any(ord(ch) < 32 for ch in cleaned):
        raise LibraryError(CONTACT_BAD, 400)
    if len(cleaned) > CONTACT_MAX:
        raise LibraryError(CONTACT_BAD, 400)
    return cleaned


def _contact_lines(name: str, phone: str, other: str) -> tuple[str, str]:
    """Return the file body and a single contact fingerprint string."""
    name = _clean_contact(name)
    phone = _clean_contact(phone)
    other = _clean_contact(other)
    lines = ["If found, please contact:"]
    if name:
        lines.append(f"Name: {name}")
    if phone:
        lines.append(f"Phone: {phone}")
    if other:
        lines.append(f"Contact: {other}")
    body = "\n".join(lines) + "\n"
    contact = "\n".join(part for part in (name, phone, other) if part)
    return body, contact


def _plan(
    root: Path,
    *,
    opt_in: bool,
    name: str,
    phone: str,
    other: str,
) -> dict[str, object]:
    """Build the write plan. Nothing on the stick is created."""
    dest = root / FILE_NAME
    exists = False
    current = ""
    try:
        if dest.is_symlink():
            raise LibraryError(FILE_SHORTCUT, 400)
        if dest.is_file():
            exists = True
            current = _hash_file(dest)
    except OSError as exc:
        raise LibraryError(drive_roles.NOT_CONNECTED, 400) from exc
    name = name.strip()
    phone = phone.strip()
    other = other.strip()
    text, contact = ("", "")
    if opt_in:
        text, contact = _contact_lines(name, phone, other)
        if not contact:
            text = ""
    fingerprint = _fingerprint(root, opt_in, name, phone, other, exists, current, text)
    return {
        "opt_in": opt_in,
        "name": name.strip(),
        "phone": phone.strip(),
        "other": other.strip(),
        "contact": contact,
        "text": text,
        "exists": exists,
        "current": current,
        "file_name": FILE_NAME,
        "fingerprint": fingerprint,
        "would_write": bool(opt_in and contact),
    }


def _fingerprint(
    root: Path,
    opt_in: bool,
    name: str,
    phone: str,
    other: str,
    exists: bool,
    current: str,
    text: str,
) -> str:
    body = {
        "stick": str(root),
        "opt_in": opt_in,
        "name": name.strip(),
        "phone": phone.strip(),
        "other": other.strip(),
        "exists": exists,
        "current": current,
        "text": text,
        "file_name": FILE_NAME,
    }
    encoded = json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _report(
    root: Path,
    plan: Mapping[str, object],
    *,
    preview: bool,
    written: bool,
    snapshot_id: str,
) -> dict[str, object]:
    """Return the JSON the page reads."""
    return {
        "preview": preview,
        "written": written,
        "opt_in": plan.get("opt_in") is True,
        "exists": plan.get("exists") is True,
        "would_write": plan.get("would_write") is True,
        "file_name": FILE_NAME,
        "text": plan.get("text") or "",
        "fingerprint": plan.get("fingerprint") or "",
        "snapshot_id": snapshot_id,
        "stick": str(root),
        "library_written": False,
        "export_written": False,
    }


def _require_stick(stick: Path) -> Path:
    """Return the stick root after the role and shortcut checks.

    The lost-and-found file belongs at the volume root. A subpath, a
    shortcut on that path, or a resolved path outside the volume is
    refused before any file is created.
    """
    text = str(stick).strip()
    if not text or text == "." or "\x00" in text:
        raise LibraryError(CHOOSE_STICK, 400)
    absolute = os.path.abspath(text)
    key = drive_roles.volume_key(absolute)
    root = os.path.abspath(key)
    volume_root = Path(root)
    candidate = Path(absolute)
    try:
        if volume_root.is_symlink() or candidate.is_symlink():
            raise LibraryError(STICK_SHORTCUT, 400)
        if not volume_root.is_dir() or not candidate.is_dir():
            raise LibraryError(drive_roles.NOT_CONNECTED, 400)
        resolved_volume = volume_root.resolve()
        resolved_candidate = candidate.resolve()
    except OSError as exc:
        raise LibraryError(drive_roles.NOT_CONNECTED, 400) from exc
    if resolved_candidate != resolved_volume:
        raise LibraryError(NOT_STICK_ROOT, 400)
    drive_roles.assert_writable(drive_roles.get_role(key))
    dest = resolved_volume / FILE_NAME
    try:
        if dest.is_symlink():
            raise LibraryError(FILE_SHORTCUT, 400)
        resolved_dest = dest.resolve()
    except OSError as exc:
        raise LibraryError(drive_roles.NOT_CONNECTED, 400) from exc
    if resolved_dest != resolved_volume / FILE_NAME:
        raise LibraryError(FILE_SHORTCUT, 400)
    if resolved_volume not in resolved_dest.parents:
        raise LibraryError(FILE_SHORTCUT, 400)
    return volume_root


def _snapshot_stick(root: Path) -> None:
    """Copy stick crate files beside settings when ``_Serato_`` is present.

    A stick with no crate folder has nothing for that snapshot to copy.
    The previous lost-and-found bytes are still journaled before replace.
    """
    serato = root / "_Serato_"
    try:
        if serato.is_symlink() or not serato.is_dir():
            return
    except OSError as exc:
        raise LibraryError(SNAPSHOT_FAILED, 409) from exc
    volume = volumes.volume_of(str(root))
    if volume is None:
        volume = volumes.Volume(root.name or "stick", str(root), os.name)
    try:
        stick_export.snapshot_volume(volume)
    except OSError as exc:
        raise LibraryError(SNAPSHOT_FAILED, 409) from exc


def _partial_path(dest: Path) -> Path:
    """Return the sibling temp path for one lost-and-found write."""
    return dest.with_name(dest.name + ".partial")


def _refuse_partial_symlink(partial: Path) -> None:
    """Refuse a temp path that is a shortcut."""
    try:
        if partial.is_symlink():
            raise LibraryError(PARTIAL_SHORTCUT, 400)
    except OSError as exc:
        raise LibraryError(VERIFY, 409) from exc


def _publish_bytes(dest: Path, data: bytes) -> None:
    """Write bytes through an exclusive temp file, then replace dest."""
    if dest.is_symlink():
        raise LibraryError(FILE_SHORTCUT, 400)
    partial = _partial_path(dest)
    _refuse_partial_symlink(partial)
    created = False
    try:
        if partial.exists():
            if partial.is_symlink() or not partial.is_file():
                raise LibraryError(PARTIAL_SHORTCUT, 400)
            partial.unlink()
        flags = (
            os.O_WRONLY
            | os.O_CREAT
            | os.O_EXCL
            | getattr(os, "O_BINARY", 0)
            | getattr(os, "O_NOFOLLOW", 0)
        )
        fd = os.open(str(partial), flags, 0o644)
        created = True
        try:
            view = memoryview(data)
            while view:
                written = os.write(fd, view)
                if written <= 0:
                    raise OSError("lost-and-found temp write stopped")
                view = view[written:]
        finally:
            os.close(fd)
        if partial.is_symlink() or partial.read_bytes() != data:
            raise LibraryError(VERIFY, 409)
        if dest.is_symlink():
            raise LibraryError(FILE_SHORTCUT, 400)
        os.replace(partial, dest)
        created = False
    except LibraryError:
        if created and partial.exists() and not partial.is_symlink():
            partial.unlink()
        raise
    except OSError as exc:
        if created and partial.exists() and not partial.is_symlink():
            partial.unlink()
        raise LibraryError(VERIFY, 409) from exc


def _publish(dest: Path, text: str) -> None:
    """Write the file through a sibling temp, then replace."""
    _publish_bytes(dest, text.encode("utf-8"))


def _verify(dest: Path, text: str) -> None:
    """Read the published file back."""
    try:
        if dest.is_symlink() or not dest.is_file():
            raise LibraryError(VERIFY, 409)
        if dest.read_text(encoding="utf-8") != text:
            raise LibraryError(VERIFY, 409)
    except OSError as exc:
        raise LibraryError(VERIFY, 409) from exc


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


class _Journal:
    """Preimage for one lost-and-found write, stored beside settings."""

    def __init__(self, root: Path):
        self.root = root.resolve()
        self.snapshot_id = uuid.uuid4().hex
        self.folder = app_config.config_dir() / JOURNAL_NAME / self.snapshot_id
        self.preimages: list[dict[str, object]] = []
        self.published: list[dict[str, str]] = []

    def remember(self, dest: Path) -> None:
        """Copy an existing stick file into the journal before it is replaced."""
        rel = FILE_NAME
        record: dict[str, object] = {"rel": rel, "existed": False}
        try:
            if dest.is_symlink():
                raise LibraryError(FILE_SHORTCUT, 400)
            if dest.is_file():
                self.folder.mkdir(parents=True, exist_ok=True)
                stored = self.folder / "preimage" / rel
                stored.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(dest, stored)
                record["existed"] = True
        except OSError as exc:
            raise LibraryError(VERIFY, 409) from exc
        self.preimages.append(record)

    def note_published(self, dest: Path) -> None:
        self.published.append({"rel": FILE_NAME, "hash": _hash_file(dest)})

    def save(self) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        body = {
            "stick": str(self.root),
            "preimages": self.preimages,
            "published": self.published,
            "undone": False,
        }
        (self.folder / "manifest.json").write_text(json.dumps(body), encoding="utf-8")

    def matches_published(self) -> bool:
        for item in self.published:
            path = self.root / str(item["rel"])
            expected = item.get("hash") or ""
            if path.is_symlink() or not path.is_file():
                return False
            digest = _hash_file(path)
            if digest != expected:
                return False
        return True

    def rollback(self) -> None:
        """Restore the preimage, or remove a file this write created."""
        dest = self.root / FILE_NAME
        pre = next((row for row in self.preimages if row.get("rel") == FILE_NAME), None)
        partial = _partial_path(dest)
        if partial.is_symlink() or partial.is_file():
            partial.unlink()
        if dest.is_symlink():
            dest.unlink()
        if pre is not None and pre.get("existed") is True:
            stored = self.folder / "preimage" / FILE_NAME
            if stored.is_file() and not stored.is_symlink():
                _publish_bytes(dest, stored.read_bytes())
            return
        if dest.is_file() and not dest.is_symlink():
            dest.unlink()

    def mark_undone(self) -> None:
        self.published = []
        path = self.folder / "manifest.json"
        if path.is_file():
            body = json.loads(path.read_text(encoding="utf-8"))
            body["undone"] = True
            body["published"] = []
            path.write_text(json.dumps(body), encoding="utf-8")

    @classmethod
    def load(cls, snapshot_id: str) -> "_Journal | None":
        if not snapshot_id or "/" in snapshot_id or "\\" in snapshot_id or snapshot_id.startswith("."):
            return None
        folder = app_config.config_dir() / JOURNAL_NAME / snapshot_id
        path = folder / "manifest.json"
        try:
            if not path.is_file() or path.is_symlink():
                return None
            body = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        if not isinstance(body, dict) or body.get("undone") is True:
            return None
        stick = body.get("stick")
        if not isinstance(stick, str):
            return None
        journal = cls(Path(stick))
        journal.snapshot_id = snapshot_id
        journal.folder = folder
        preimages = body.get("preimages")
        published = body.get("published")
        journal.preimages = [row for row in preimages if isinstance(row, dict)] if isinstance(preimages, list) else []
        journal.published = [row for row in published if isinstance(row, dict)] if isinstance(published, list) else []
        return journal


def main() -> None:
    """Print connected drives. Nothing is written."""
    print(json.dumps(listing(), indent=2))


if __name__ == "__main__":
    main()
