#!/usr/bin/env python3
"""List and optionally delete stick clutter (#204).

``.DS_Store``, ``Thumbs.db``, and AppleDouble ``._`` files slow some
standalone players. Cleanup stays off until the DJ turns it on. Preview
lists every matching file and writes nothing. Apply deletes only that
listed set, after ``cleanup`` and ``confirm`` are both true and the
preview fingerprint still matches. The previous bytes are copied beside
settings first so undo can put them back.

The Serato library, ``export.pdb``, OneLibrary, and audio files are not
touched. An archive drive is refused. The stick is never formatted.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
import uuid
from collections.abc import Mapping
from pathlib import Path

import app_config
import drive_roles
from library import LibraryError

_SNAPSHOT_ID = re.compile(r"^[0-9a-f]{32}$")

JOURNAL_NAME = "stick-cleanup-undo"
MAX_FILES = 4000
MAX_DIRS = 400
CLUTTER_NAMES = frozenset({".ds_store", "thumbs.db"})
APPLEDOUBLE_MAGIC = b"\x00\x05\x16\x07"
REKORDBOX = "Quit rekordbox first. Nothing was changed."

INVALID = "That request is not valid."
CHOOSE_STICK = "Choose a gig or backup stick."
NEED_OPT_IN = "Turn on stick cleanup before deleting files. Nothing was deleted."
NEED_CONFIRM = "Confirm to delete the listed stick files. Nothing was deleted."
FINGERPRINT = "The stick cleanup list changed. Review it again. Nothing was deleted."
STICK_SHORTCUT = "That stick path is a shortcut. Nothing was deleted."
NOT_STICK_ROOT = "Choose the stick itself. Nothing was deleted."
UNDO_MISSING = "That stick cleanup cannot be undone."
UNDO_CHANGED = "The stick changed after cleanup. Nothing was written."
UNDO_CONFIRM = "Confirm to put the cleaned stick files back."
VERIFY = "The stick cleanup did not match. The files were put back."


def listing(drive: str = "") -> dict[str, object]:
    """Return connected drives, or the clutter list for one stick.

    Args:
        drive: Absolute stick directory. Empty lists connected drives.

    Returns:
        The listing. ``cleanup`` is false. Nothing is deleted.

    Raises:
        LibraryError: When the stick path is refused.
    """
    if not str(drive).strip():
        return {
            "connected": drive_roles.connected_drives(),
            "cleanup": False,
            "preview": True,
            "written": False,
            "files": [],
        }
    return preview(Path(drive), cleanup=False)


def preview(stick: Path, *, cleanup: bool) -> dict[str, object]:
    """List clutter files. The stick is not changed.

    Args:
        stick: Stick root.
        cleanup: True when the DJ asked to clean. Listing still writes
            nothing. Default callers pass false.

    Returns:
        The plan. ``written`` is false.

    Raises:
        LibraryError: When the stick is refused.
    """
    root = _require_stick(stick, write=False)
    files = _scan(root)
    plan = _plan(root, files, cleanup=cleanup)
    return _report(root, plan, preview=True, written=False, snapshot_id="")


def apply(
    stick: Path,
    *,
    cleanup: bool,
    confirm: bool,
    fingerprint: str,
) -> dict[str, object]:
    """Delete the listed clutter, or describe it.

    Cleanup stays off unless ``cleanup`` is true. Confirm false returns
    the preview and deletes nothing.

    Args:
        stick: Stick root.
        cleanup: True when the DJ opted in. False deletes nothing.
        confirm: True deletes after the checks.
        fingerprint: Value from the preview.

    Returns:
        The report. ``written`` is true only when the listed files are gone.

    Raises:
        LibraryError: When the stick, the opt-in, or the fingerprint
            refuses the write.
    """
    root = _require_stick(stick, write=cleanup is True and confirm is True)
    files = _scan(root)
    plan = _plan(root, files, cleanup=cleanup)
    if cleanup is not True:
        return _report(root, plan, preview=True, written=False, snapshot_id="")
    if not confirm:
        return _report(root, plan, preview=True, written=False, snapshot_id="")
    if fingerprint != plan["fingerprint"]:
        raise LibraryError(FINGERPRINT, 409)
    _require_apps()
    if not files:
        return _report(root, plan, preview=False, written=False, snapshot_id="")
    journal = _Journal(root)
    try:
        for row in files:
            rel = _safe_rel(str(row["rel"]))
            if rel is None:
                raise LibraryError(FINGERPRINT, 409)
            path = _safe_under(root, rel)
            if path is None:
                raise LibraryError(FINGERPRINT, 409)
            path_prefix = _fs_prefix(path)
            # CodeQL accepts this check only as its own true branch, after normpath.
            if not path_prefix or not path.startswith(path_prefix):
                raise LibraryError(FINGERPRINT, 409)
            if (
                _is_link(path)
                or not os.path.isfile(path)
                or not _listed_clutter(path)
            ):
                raise LibraryError(FINGERPRINT, 409)
            journal.remember(Path(path), rel)
            os.unlink(path)
            if os.path.lexists(path):
                raise LibraryError(VERIFY, 409)
        journal.save()
    except LibraryError:
        journal.rollback()
        raise
    except OSError as exc:
        journal.rollback()
        raise LibraryError(VERIFY, 409) from exc
    gone = _scan(root)
    if gone:
        journal.rollback()
        raise LibraryError(VERIFY, 409)
    return _report(root, plan, preview=False, written=True, snapshot_id=journal.snapshot_id)


def undo(stick: Path, snapshot_id: str, *, confirm: bool) -> dict[str, object]:
    """Put one cleanup back.

    Args:
        stick: Stick root.
        snapshot_id: Id returned by :func:`apply`.
        confirm: True restores after the checks.

    Returns:
        The report. ``written`` is true only when the previous bytes match.

    Raises:
        LibraryError: When the journal is missing or the stick changed.
    """
    root = _require_stick(stick, write=confirm is True)
    journal = _Journal.load(snapshot_id)
    root_real = _realpath_under_fs(os.fspath(root))
    if (
        journal is None
        or root_real is None
        or _fold_path(os.fspath(journal.root)) != _fold_path(root_real)
    ):
        raise LibraryError(UNDO_MISSING, 409)
    if not confirm:
        return {
            "preview": True,
            "written": False,
            "snapshot_id": snapshot_id,
            "stick": str(root),
            "files": journal.files,
        }
    _require_apps()
    try:
        journal.restore()
    except OSError as exc:
        raise LibraryError(UNDO_CHANGED, 409) from exc
    return {
        "preview": False,
        "written": True,
        "snapshot_id": snapshot_id,
        "stick": str(root),
        "files": journal.files,
        "cleanup": False,
    }


def action(payload: Mapping[str, object]) -> dict[str, object]:
    """Dispatch one POST body.

    Args:
        payload: JSON object. ``action`` is ``preview``, ``apply``, or ``undo``.

    Returns:
        The plan or the write report.

    Raises:
        LibraryError: When the body or the stick is refused.
    """
    kind = payload.get("action")
    drive = payload.get("drive")
    if not isinstance(drive, str):
        raise LibraryError(CHOOSE_STICK, 400)
    if kind == "preview":
        return preview(Path(drive), cleanup=payload.get("cleanup") is True)
    if kind == "apply":
        fingerprint = payload.get("fingerprint")
        if fingerprint is None:
            fingerprint = ""
        if not isinstance(fingerprint, str):
            raise LibraryError(INVALID, 400)
        return apply(
            Path(drive),
            cleanup=payload.get("cleanup") is True,
            confirm=payload.get("confirm") is True,
            fingerprint=fingerprint,
        )
    if kind == "undo":
        snapshot_id = payload.get("snapshot_id")
        if not isinstance(snapshot_id, str) or not snapshot_id:
            raise LibraryError(UNDO_MISSING, 409)
        return undo(Path(drive), snapshot_id, confirm=payload.get("confirm") is True)
    raise LibraryError("That action is not available.", 404)


def is_clutter(name: str) -> bool:
    """Return whether a file name is stick clutter this cleanup may list.

    Args:
        name: File name, not a path.

    Returns:
        True for ``.DS_Store``, ``Thumbs.db``, and AppleDouble ``._`` names.
        A ``._`` name still needs the AppleDouble header before it is listed.
    """
    if not name or name in {".", ".."} or "/" in name or "\\" in name or "\x00" in name:
        return False
    if name.startswith("._") and len(name) > 2:
        return True
    return name.casefold() in CLUTTER_NAMES


def _listed_clutter(path: str) -> bool:
    """Return whether ``path`` is a clutter file this cleanup may delete."""
    checked = os.path.normpath(path)
    prefix = _fs_prefix(checked)
    # CodeQL accepts this check only as its own true branch, after normpath.
    if not os.path.isabs(checked) or not prefix or not checked.startswith(prefix):
        return False
    name = os.path.basename(checked)
    if not is_clutter(name):
        return False
    if not name.startswith("._"):
        return True
    try:
        with open(checked, "rb") as handle:
            return handle.read(4) == APPLEDOUBLE_MAGIC
    except OSError:
        return False


def _scan(root: Path) -> list[dict[str, object]]:
    """Return clutter files under the stick, without following shortcuts."""
    found: list[dict[str, object]] = []
    dirs = 0
    walk_root = _realpath_under_fs(os.fspath(root))
    if walk_root is None:
        return found
    walk_prefix = _fs_prefix(walk_root)
    # CodeQL accepts this check only as its own true branch, after realpath.
    if not walk_prefix or not walk_root.startswith(walk_prefix):
        return found
    for current, dirnames, filenames in os.walk(walk_root, followlinks=False):
        dirs += 1
        if dirs > MAX_DIRS:
            break
        here = Path(current)
        kept: list[str] = []
        for name in dirnames:
            child = here / name
            try:
                if _is_link(os.fspath(child)):
                    continue
            except OSError:
                continue
            kept.append(name)
        dirnames[:] = kept
        for name in filenames:
            if not is_clutter(name):
                continue
            path = here / name
            try:
                if _is_link(os.fspath(path)) or not os.path.isfile(path):
                    continue
                safe = _safe_under(root, path.relative_to(root).as_posix())
                if safe is None or not _listed_clutter(safe):
                    continue
                safe_prefix = _fs_prefix(safe)
                # CodeQL accepts this check only as its own true branch, after normpath.
                if not safe_prefix or not safe.startswith(safe_prefix):
                    continue
                stat = os.stat(safe)
            except (OSError, LibraryError, ValueError):
                continue
            rel = Path(safe).relative_to(Path(os.fspath(root))).as_posix()
            found.append({
                "name": name,
                "rel": rel,
                "size": int(stat.st_size),
                "mtime": int(stat.st_mtime),
            })
            if len(found) >= MAX_FILES:
                found.sort(key=lambda row: str(row["rel"]))
                return found
    found.sort(key=lambda row: str(row["rel"]))
    return found


def _plan(root: Path, files: list[dict[str, object]], *, cleanup: bool) -> dict[str, object]:
    """Build the fingerprint and the listed files."""
    body = {
        "stick": str(root),
        "files": files,
    }
    encoded = json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return {
        "cleanup": cleanup is True,
        "files": files,
        "fingerprint": hashlib.sha256(encoded).hexdigest(),
        "count": len(files),
    }


def _report(
    root: Path,
    plan: Mapping[str, object],
    *,
    preview: bool,
    written: bool,
    snapshot_id: str,
) -> dict[str, object]:
    """Return the JSON the page reads."""
    files = plan.get("files")
    return {
        "preview": preview,
        "written": written,
        "cleanup": plan.get("cleanup") is True,
        "files": files if isinstance(files, list) else [],
        "count": plan.get("count") or 0,
        "fingerprint": plan.get("fingerprint") or "",
        "snapshot_id": snapshot_id,
        "stick": str(root),
        "library_written": False,
        "export_written": False,
        "formatted": False,
    }


def _fs_prefix(path: str) -> str:
    """Return the filesystem root that ``path`` must stay under."""
    if os.name == "nt":
        return os.path.splitdrive(path)[0] + "\\"
    return os.path.abspath(os.sep)


def _fold_path(path: str) -> str:
    """Fold path case on Windows and macOS, where volumes ignore case."""
    if os.name == "nt" or sys.platform == "darwin":
        return path.casefold()
    return path


def _raw_under_fs(path: str) -> str | None:
    """Return ``path`` only when the raw string stays under its filesystem root.

    The prefix is ``abspath`` of that root, not a ``normcase`` copy. On
    Windows and macOS a case-folded match rewrites only the root prefix so
    the returned string itself starts with the raw prefix.
    """
    prefix = _fs_prefix(path)
    if not prefix:
        return None
    # CodeQL accepts this check only as its own true branch, on the raw variable.
    if path.startswith(prefix):
        return path
    if os.name != "nt" and sys.platform != "darwin":
        return None
    folded_prefix = _fold_path(prefix)
    folded_path = _fold_path(path)
    if not folded_prefix or not folded_path.startswith(folded_prefix):
        return None
    return prefix + path[len(prefix):]


def _realpath_under_fs(path: str) -> str | None:
    """Return a real path that stays under the filesystem root.

    ``os.path.realpath`` plus a prefix check is the sanitizer CodeQL
    recognizes for ``py/path-injection``. ``Path.resolve`` is not.
    """
    try:
        normalized = os.path.normpath(os.path.realpath(path))
    except (OSError, ValueError):
        return None
    prefix = os.path.normcase(_fs_prefix(normalized))
    checked = os.path.normcase(normalized)
    # CodeQL accepts this check only as its own true branch, after realpath.
    if not prefix or not checked.startswith(prefix):
        return None
    return normalized


def _require_stick(stick: Path, *, write: bool) -> Path:
    """Return the stick root after the path and shortcut checks.

    abspath first, then a volume-root prefix check, before any directory
    read. CodeQL only treats the path as safe in that order.
    """
    text = str(stick).strip()
    if not text or text == "." or "\x00" in text or not os.path.isabs(text):
        raise LibraryError(CHOOSE_STICK, 400)
    absolute = os.path.abspath(text)
    prefix = os.path.normcase(_fs_prefix(absolute))
    if not prefix or not os.path.normcase(absolute).startswith(prefix):
        raise LibraryError(drive_roles.NOT_CONNECTED, 400)
    key = drive_roles.volume_key(absolute)
    root = os.path.abspath(key)
    root_prefix = os.path.normcase(_fs_prefix(root))
    if not root_prefix or not os.path.normcase(root).startswith(root_prefix):
        raise LibraryError(drive_roles.NOT_A_DRIVE, 400)
    if _fold_path(absolute) != _fold_path(root):
        raise LibraryError(NOT_STICK_ROOT, 400)
    checked_absolute = _raw_under_fs(absolute)
    checked_root = _raw_under_fs(root)
    if checked_absolute is None:
        raise LibraryError(drive_roles.NOT_CONNECTED, 400)
    if checked_root is None:
        raise LibraryError(drive_roles.NOT_A_DRIVE, 400)
    absolute = checked_absolute
    root = checked_root
    raw_prefix = _fs_prefix(absolute)
    # CodeQL accepts this check only as its own true branch, on the raw variable.
    if not raw_prefix or not absolute.startswith(raw_prefix):
        raise LibraryError(drive_roles.NOT_CONNECTED, 400)
    raw_root_prefix = _fs_prefix(root)
    # CodeQL accepts this check only as its own true branch, on the raw variable.
    if not raw_root_prefix or not root.startswith(raw_root_prefix):
        raise LibraryError(drive_roles.NOT_A_DRIVE, 400)
    try:
        if _is_link(absolute) or _is_link(root):
            raise LibraryError(STICK_SHORTCUT, 400)
        if not os.path.isdir(absolute) or not os.path.isdir(root):
            raise LibraryError(drive_roles.NOT_CONNECTED, 400)
    except OSError as exc:
        raise LibraryError(drive_roles.NOT_CONNECTED, 400) from exc
    real = _realpath_under_fs(absolute)
    volume_real = _realpath_under_fs(root)
    if real is None or volume_real is None:
        raise LibraryError(drive_roles.NOT_CONNECTED, 400)
    if _fold_path(real) != _fold_path(volume_real):
        raise LibraryError(NOT_STICK_ROOT, 400)
    if write:
        drive_roles.assert_writable(drive_roles.get_role(key))
    elif drive_roles.get_role(key) == "archive":
        raise LibraryError(drive_roles.ARCHIVE_MESSAGE, 400)
    return Path(real)


def _safe_rel(rel: str) -> str | None:
    """Return a relative clutter path, or None when it is not safe."""
    if not rel or rel.startswith("/") or "\\" in rel or "\x00" in rel:
        return None
    parts = rel.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return None
    if not is_clutter(parts[-1]):
        return None
    return rel


def _is_link(path: str) -> bool:
    """Return whether ``path`` is a symlink or a Windows junction."""
    checked = os.path.normpath(path)
    prefix = _fs_prefix(checked)
    # CodeQL accepts this check only as its own true branch, after normpath.
    if not os.path.isabs(checked) or not prefix or not checked.startswith(prefix):
        return True
    try:
        if os.path.islink(checked):
            return True
        isjunction = getattr(os.path, "isjunction", None)
        return bool(isjunction and isjunction(checked))
    except OSError:
        return True


def _no_links_under(base: str, joined: str) -> bool:
    """Return whether every component from ``base`` to ``joined`` is a real path."""
    try:
        relative = os.path.relpath(joined, base)
    except ValueError:
        return False
    if relative in (os.curdir, ""):
        return not _is_link(base)
    current = base
    for part in Path(relative).parts:
        if part in ("", ".", ".."):
            return False
        current = os.path.join(current, part)
        if _is_link(current):
            return False
    return True


def _safe_under(root: Path, rel: str) -> str | None:
    """Join ``rel`` under the stick and keep the listed path, not a resolved target.

    A symlink or junction on the listed path, or on a parent under the stick,
    is refused. ``realpath`` must equal the joined path so a swap cannot
    redirect the delete onto another file inside the stick.
    """
    safe_rel = _safe_rel(rel)
    if safe_rel is None:
        return None
    base = _realpath_under_fs(os.fspath(root))
    if base is None:
        return None
    joined = os.path.normpath(os.path.join(base, safe_rel))
    prefix = base if base.endswith(os.sep) else base + os.sep
    checked_joined = os.path.normcase(joined)
    checked_prefix = os.path.normcase(prefix)
    if checked_joined != os.path.normcase(base) and not checked_joined.startswith(checked_prefix):
        return None
    if not _no_links_under(base, joined):
        return None
    try:
        full = os.path.normpath(os.path.realpath(joined))
    except (OSError, ValueError):
        return None
    checked_full = os.path.normcase(full)
    # CodeQL accepts this check only as its own true branch, after realpath.
    if checked_full != os.path.normcase(base) and not checked_full.startswith(checked_prefix):
        return None
    if _fold_path(full) != _fold_path(joined):
        return None
    if not is_clutter(os.path.basename(joined)):
        return None
    return joined


def _require_apps() -> None:
    """Refuse a stick write while Serato DJ or rekordbox is open."""
    import other_dj
    import snapshots

    if snapshots.serato_dj_running():
        raise LibraryError(drive_roles.SERATO_MESSAGE, 409)
    if other_dj.apps_open(["rekordbox"]):
        raise LibraryError(REKORDBOX, 409)


def _journal_dir() -> Path:
    """Return the undo folder beside settings."""
    folder = Path(app_config.config_dir()) / JOURNAL_NAME
    folder.mkdir(parents=True, exist_ok=True)
    return folder


class _Journal:
    """Copy clutter bytes beside settings before delete."""

    def __init__(self, root: Path) -> None:
        normalized = _realpath_under_fs(os.fspath(root))
        if normalized is None:
            raise LibraryError(CHOOSE_STICK, 400)
        self.root = Path(normalized)
        self.snapshot_id = uuid.uuid4().hex
        self.folder = _journal_dir() / self.snapshot_id
        self.files: list[dict[str, object]] = []

    def remember(self, path: Path, rel: str) -> None:
        """Copy one file into the journal."""
        self.folder.mkdir(parents=True, exist_ok=True)
        safe_rel = _safe_rel(rel)
        if safe_rel is None:
            raise LibraryError(FINGERPRINT, 409)
        dest = self.folder / safe_rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, dest)
        self.files.append({"rel": rel, "size": path.stat().st_size})

    def save(self) -> None:
        """Write the journal manifest."""
        payload = {
            "stick": str(self.root),
            "files": self.files,
        }
        (self.folder / "manifest.json").write_text(
            json.dumps(payload, sort_keys=True),
            encoding="utf-8",
        )

    def rollback(self) -> None:
        """Put copied files back and drop the journal."""
        try:
            self.restore()
        except OSError:
            pass
        shutil.rmtree(self.folder, ignore_errors=True)

    def restore(self) -> None:
        """Copy journal files back onto the stick."""
        for row in self.files:
            rel = _safe_rel(str(row.get("rel") or ""))
            if rel is None:
                raise OSError(UNDO_CHANGED)
            source = self.folder / rel
            dest_text = _safe_under(self.root, rel)
            if dest_text is None:
                raise OSError(UNDO_CHANGED)
            dest_prefix = _fs_prefix(dest_text)
            # CodeQL accepts this check only as its own true branch, after normpath.
            if not dest_prefix or not dest_text.startswith(dest_prefix):
                raise OSError(UNDO_CHANGED)
            dest = Path(dest_text)
            dest.parent.mkdir(parents=True, exist_ok=True)
            if dest.exists() and not _listed_clutter(os.fspath(dest)):
                raise OSError(UNDO_CHANGED)
            if dest.exists() and dest.is_file() and not _is_link(os.fspath(dest)):
                if dest.read_bytes() == source.read_bytes():
                    continue
                raise OSError(UNDO_CHANGED)
            shutil.copy2(source, dest)

    @classmethod
    def load(cls, snapshot_id: str) -> _Journal | None:
        """Load a saved journal, or None when it is missing."""
        if _SNAPSHOT_ID.fullmatch(snapshot_id) is None:
            return None
        folder = Path(app_config.config_dir()) / JOURNAL_NAME / snapshot_id
        manifest = folder / "manifest.json"
        try:
            payload = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        stick = payload.get("stick")
        files = payload.get("files")
        if not isinstance(stick, str) or not isinstance(files, list):
            return None
        journal = cls.__new__(cls)
        normalized = _realpath_under_fs(stick)
        if normalized is None:
            return None
        journal.root = Path(normalized)
        journal.snapshot_id = snapshot_id
        journal.folder = folder
        journal.files = [row for row in files if isinstance(row, dict)]
        return journal
