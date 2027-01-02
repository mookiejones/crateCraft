"""CI allowlists for filesystem writes and for audio, GEOB, and beatgrid writes.

This is the one place those exceptions are named. ``tests/test_write_policy.py``
scans the tree and fails when a module outside these lists calls a
filesystem write API, or writes bytes that can be audio, a Serato GEOB
marker, or a beatgrid. Growing a list is a review.

The check is static. It does not replace ``safe_write`` verify-and-rollback.
A caller of an allowlisted writer is not a second site; the site is the
call that writes. ``sqlite3.connect`` is not a filesystem write API.
Read-only opens and ``str.replace`` are not writes.

Page code is the dependency-cruiser equivalent, without adding that
package: a Node ``fs`` import, ``require``, or ``import()`` of a write
API fails the same suite. ``readFileSync`` does not. The page has no
separate audio exception, because that import can write audio bytes.
"""

from __future__ import annotations

import ast
import re
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

# Directory entries end with ``/``. Every other entry is one file, relative
# to the repository root, with forward slashes. ``tests/`` and ``scripts/``
# are not the running app. Do not add ``src/`` or a repo-wide prefix.
FILESYSTEM_ALLOW: tuple[tuple[str, str], ...] = (
    ("scripts/", "Release and benchmark scripts. Not the running app."),
    ("tests/", "Suite and synthetic fixtures. Not the running app."),
    ("acoustid.py", "Writes acoustid-cache.json beside settings."),
    ("app_config.py", "Writes settings.json and can copy a legacy config folder."),
    ("app_icons.py", "Writes the theme icons."),
    ("app_log.py", "Creates the log directory."),
    ("app_trash.py", "Holds removed files beside settings and can put them back."),
    ("audio_changed.py", "Writes audio-baseline.json beside settings."),
    ("batch_run.py", "Writes batch-run.json beside settings."),
    ("broken_smart.py", "Writes a temp copy of a snapshot database while it looks for rules."),
    ("build_config.py", "Writes the build key file."),
    ("carried_tags.py", "Writes carried-tags.json beside settings: source and match method for filled BPM, key, and cues (#532)."),
    ("cloud_files.py", "Writes icloud-optimize-warning.json beside settings. A confirmed download reads audio to hydrate it and does not write a second copy."),
    ("crate_pins.py", "Writes crate-pins.json beside settings."),
    ("crate_relink.py", "Writes crate-relink-undo.json beside settings."),
    ("crate_salvage.py", "Writes a temp rebuild of a crate or database V2 and replaces that file through safe_write after verify."),
    ("cull.py", "Writes cull-undo.json beside settings."),
    ("desktop.py", "Writes the instance lock and the smoke marker."),
    ("dev_library.py", "Copies a fixture library into a temp folder for a source run, and deletes it at exit."),
    ("drive_crates.py", "Writes crate files on a removable drive."),
    ("drive_roles.py", "Writes drive-roles.json and copies files onto a gig or backup drive."),
    ("engine_crates.py", "Rebuilds missing or stale Subcrates and database V2 files for Engine DJ (#551)."),
    ("files.py", "Renames, moves, and copies audio files, and writes the move journal."),
    ("flac_seek.py", "Writes a FLAC seek table into existing padding and a temp rewrite of that file."),
    ("genre_families.py", "Writes genre-families.json beside settings."),
    ("gig_check.py", "Writes a temp sqlite copy of a snapshot library."),
    ("gig_checklist.py", "Writes gig-checklist.json beside settings."),
    ("history_rescue.py", "Writes a temp sqlite copy while it compares history."),
    ("jobs.py", "Appends finished jobs to jobs.jsonl beside settings."),
    ("key_timeline.py", "Writes key-timelines.json beside settings."),
    ("lan_stage.py", "Writes lan-stage state and the staged file bytes."),
    ("laptop_sync.py", "Copies the shuttle onto a backup drive and writes laptop-sync.json beside settings."),
    ("last_written.py", "Writes last-written.json beside settings: what crateCraft last wrote, for a re-sync (#529)."),
    ("library.py", "Backs up and edits the Serato database, and copies drive files."),
    ("lost_and_found.py", "Writes LOST AND FOUND.txt on a gig or backup stick and a journal beside settings (#378)."),
    ("loudness.py", "Writes loudness-cache.json beside settings."),
    ("mix_compat.py", "Writes mix-compat.json beside settings."),
    ("music_mirror.py", "Copies library audio onto a folder the DJ picks."),
    ("never_export.py", "Writes never-export.json beside settings."),
    ("played_tonight.py", "Writes played-tonight.json and played-tonight-undo.json beside settings."),
    ("portable_smart.py", "Writes smart crates on a stick and can put the previous bytes back."),
    ("protected_fields.py", "Writes the protected-fields choice beside settings."),
    ("quality_line.py", "Writes quality-dismissals.json beside settings."),
    ("rekordbox.py", "Writes the rekordbox XML export."),
    ("related.py", "Creates the folder for related.sqlite beside settings."),
    ("review_crates.py", "Writes review-undo.json beside settings."),
    ("safe_write.py", "Stores the preimage and the journal, and puts a failed write back."),
    ("sample_run.py", "Writes left-alone.json and sample-runs.json beside settings."),
    ("serato_schema.py", "Copies a database so a probe can read it without opening the original."),
    ("serato_web/completeness.py", "Writes the COMPLETE marker and copies a database for the integrity check."),
    ("smart_presets.py", "Writes preset-crates.json beside settings."),
    ("snapshot_frames.py", "Rewrites Markers2, BeatGrid, and Autotags in an audio file."),
    ("snapshots.py", "Writes snapshot blobs, manifests, and the manifest key."),
    ("stale_stick.py", "Writes the stale-stick comparison state beside settings."),
    ("stems.py", "Rewrites the Serato Stems crate when a track moves or leaves the library (#528)."),
    ("stick_backup.py", "Copies a stick's music and _Serato_ folder, and remembers the backup."),
    ("stick_cleanup.py", "Deletes listed stick clutter after confirm, and copies those bytes beside settings for undo."),
    ("stick_clone.py", "Copies a gig stick onto a second USB and snapshots the target beside settings."),
    ("stick_export.py", "Copies stick crates into a snapshot beside settings."),
    ("stick_health.py", "Writes a temp read-back of stick audio and deletes it."),
    ("stick_import.py", "Copies new stick audio into the chosen folder and writes stick-import-undo.json beside settings."),
    ("stick_layout.py", "Writes last-good-layouts.json beside settings after a successful stick export (#203)."),
    ("stick_masters.py", "Writes WAV or AIFF copies, a stick crate, and the undo journal beside settings."),
    ("stick_rekordbox.py", "Copies rekordbox stick databases beside settings, writes export.pdb, and restores them on the stick."),
    ("tag_cleanup.py", "Writes tag-spellings.json beside settings."),
    ("tags.py", "Writes ID3 and MP4 text, front covers, and copied Serato frames."),
    ("tonight_crates.py", "Writes tonight-undo.json beside settings."),
    ("unfinished_writes.py", "Writes unfinished-writes.json beside settings."),
    ("update_check.py", "Writes updates.json beside settings."),
    ("usb_presets.py", "Writes usb-presets.json and a stick undo journal beside settings, and copies preset files onto a gig or backup stick."),
    ("venue_repeat.py", "Writes venue-sessions.json and venue-repeat-undo.json beside settings."),
    ("version_info.py", "Writes the version module and the Windows version file."),
    ("waveform.py", "Writes the SWF1 waveform cache."),
    ("waveform_native.py", "Links or copies audio into a temp file so a decoder can open it."),
    ("write_queue.py", "Writes write-queue.json beside settings."),
    ("xattr_publish.py", "Copies extended attributes onto a temp file before os.replace."),
)

# A binary content write: ``wb`` / ``rb+`` / ``ab``, ``write_bytes``,
# ``os.write``, ``shutil`` copy or move, a binary temp file, or ``mutagen``
# ``save``. Those calls can carry audio bytes, a GEOB marker, or a beatgrid.
# A text settings file is not on this list. Several entries copy a database
# or an icon; the reason says which bytes they write.
AUDIO_ALLOW: tuple[tuple[str, str], ...] = (
    ("scripts/", "Release and benchmark scripts may write a smoke WAV."),
    ("tests/", "Fixtures write synthetic audio and GEOB frames."),
    ("app_config.py", "Copies a legacy config folder. That copy can carry whatever file was there."),
    ("app_icons.py", "Writes png and ico bytes."),
    ("app_trash.py", "Copies or moves a removed file, which may be audio."),
    ("broken_smart.py", "Writes snapshot database bytes to a temp file."),
    ("desktop.py", "os.write stores the instance lock and the smoke marker."),
    ("dev_library.py", "Copies fixture database bytes into a temp folder for a source run."),
    ("drive_crates.py", "Appends and rewrites drive database and crate bytes."),
    ("drive_roles.py", "Writes the published file bytes onto a gig or backup drive."),
    ("engine_crates.py", "Writes crate and database V2 bytes for an Engine DJ repair."),
    ("files.py", "Copies audio bytes when a move crosses devices, and writes the journal."),
    ("flac_seek.py", "Rewrites FLAC metadata bytes to add a seek table inside padding."),
    ("gig_check.py", "Writes snapshot database bytes to a temp file."),
    ("history_rescue.py", "Writes a history database to a binary temp file."),
    ("lan_stage.py", "Writes staged file bytes, which include the audio that was sent."),
    ("laptop_sync.py", "Copies library audio bytes onto the backup drive and onto this Mac."),
    ("library.py", "Copies file bytes for a backup and patches a database header."),
    ("lost_and_found.py", "Copies a previous lost-and-found text file into a journal beside settings."),
    ("music_mirror.py", "Copies library audio bytes onto the mirror."),
    ("portable_smart.py", "Writes smart-crate bytes on a stick."),
    ("safe_write.py", "Copies preimage bytes, including an audio file a write named."),
    ("serato_schema.py", "Copies database bytes for a read-only probe."),
    ("serato_web/completeness.py", "Copies database bytes for the integrity check."),
    ("snapshot_frames.py", "Rewrites Markers2, BeatGrid, and Autotags bytes in the audio file."),
    ("snapshots.py", "Writes snapshot blob bytes, including stored Serato frames."),
    ("stems.py", "Rewrites the Serato Stems crate, a _Serato_ crate file, in place (#528)."),
    ("stick_backup.py", "Copies stick audio and _Serato_ bytes."),
    ("stick_cleanup.py", "Copies clutter file bytes into the undo journal beside settings."),
    ("stick_clone.py", "Copies stick audio, crate, analysis, and database bytes onto the target USB."),
    ("stick_export.py", "Copies stick crate bytes into a snapshot."),
    ("stick_health.py", "Writes a temp read-back of audio bytes sampled from the stick."),
    ("stick_import.py", "Copies new stick audio bytes into the chosen folder, and copies Serato GEOB frames onto a matched library file that has no cues."),
    ("stick_masters.py", "Writes 16-bit WAV and AIFF copies, Serato GEOB frames, and TKEY on AIFF copies of WAV masters, onto the stick."),
    ("stick_rekordbox.py", "Copies rekordbox export database bytes into a snapshot, writes export.pdb, and restores them on the stick."),
    ("tags.py", "mutagen rewrites the tag container. Frame copies and covers write the file."),
    ("usb_presets.py", "Copies library audio bytes and writes crate and playlist bytes onto a gig or backup stick."),
    ("waveform.py", "Writes SWF1 cache bytes."),
    ("waveform_native.py", "Copies audio bytes into a temp .m4a when a hard link is refused."),
)

# Node write imports. The page under ``src/`` is absent, including tests
# that only read. A write import in ``src/tests/`` has to be added here.
JS_WRITE_ALLOW: tuple[tuple[str, str], ...] = (
    ("e2e/", "Playwright writes screenshots under e2e/output."),
    ("scripts/", "The page bundle writer."),
)

_SKIP_DIRS = frozenset(
    {
        ".git",
        ".venv",
        "node_modules",
        "__pycache__",
        "dist",
        "build",
        "static",
        "coverage",
        ".mypy_cache",
        "typings",
    }
)
_JS_SUFFIXES = frozenset({".ts", ".tsx", ".mjs", ".cjs", ".js", ".mts"})
_MODE_CHARS = frozenset("rwxabt+")
_READ_FLAGS = frozenset(
    {
        "O_RDONLY",
        "O_BINARY",
        "O_CLOEXEC",
        "O_NOFOLLOW",
        "O_NONBLOCK",
        "O_DIRECTORY",
        "O_NOATIME",
        "O_LARGEFILE",
        "O_SYNC",
        "O_DSYNC",
        "O_RSYNC",
    }
)
_WRITE_FLAGS = frozenset(
    {"O_WRONLY", "O_RDWR", "O_CREAT", "O_TRUNC", "O_APPEND", "O_EXCL"}
)
_OS_META = frozenset(
    {
        "replace",
        "rename",
        "renames",
        "remove",
        "unlink",
        "makedirs",
        "mkdir",
        "link",
        "symlink",
        "truncate",
        "removedirs",
        "rmdir",
    }
)
_SHUTIL_BYTE = frozenset(
    {"copy", "copy2", "copyfile", "copyfileobj", "copytree", "move"}
)
_TEMP_META = frozenset(
    {
        "mkstemp",
        "mkdtemp",
        "TemporaryDirectory",
        "TemporaryFile",
        "SpooledTemporaryFile",
    }
)
_PATH_META = frozenset(
    {
        "write_text",
        "touch",
        "unlink",
        "rmdir",
        "mkdir",
        "symlink_to",
        "hardlink_to",
    }
)
_FS_MODULES = frozenset({"fs", "node:fs", "fs/promises", "node:fs/promises"})
_FS_WRITE = frozenset(
    {
        "appendFile",
        "appendFileSync",
        "chmod",
        "chmodSync",
        "chown",
        "chownSync",
        "copyFile",
        "copyFileSync",
        "cp",
        "cpSync",
        "createWriteStream",
        "lchmod",
        "lchmodSync",
        "link",
        "linkSync",
        "lutimes",
        "lutimesSync",
        "mkdir",
        "mkdirSync",
        "mkdtemp",
        "mkdtempSync",
        "open",
        "openSync",
        "rename",
        "renameSync",
        "rm",
        "rmSync",
        "rmdir",
        "rmdirSync",
        "symlink",
        "symlinkSync",
        "truncate",
        "truncateSync",
        "unlink",
        "unlinkSync",
        "utimes",
        "utimesSync",
        "write",
        "writeFile",
        "writeFileSync",
        "writeSync",
        "writev",
        "writevSync",
    }
)
_IMPORT_FROM = re.compile(
    r"""(?:import|export)\s+([\s\S]*?)\s+from\s+['"]([^'"]+)['"]""",
)
_REQUIRE = re.compile(
    r"""require\(\s*['"](fs|node:fs|fs/promises|node:fs/promises)['"]\s*\)""",
)
_DYNAMIC_IMPORT = re.compile(
    r"""import\(\s*['"](fs|node:fs|fs/promises|node:fs/promises)['"]\s*\)""",
)


@dataclass(frozen=True)
class WriteSite:
    """One static write, or one Node import that can write.

    Args:
        path: Repository-relative path with forward slashes.
        line: 1-based line number.
        api: The call or import that writes.
        audio: True when the call can carry audio bytes, GEOB, or a beatgrid.
        kind: ``python`` or ``node``.
    """

    path: str
    line: int
    api: str
    audio: bool
    kind: str


class _DynamicMode:
    """An open mode the scanner cannot prove is read-only."""


_DYNAMIC = _DynamicMode()


def scan_repository(root: Path) -> list[WriteSite]:
    """Return every write site under ``root``.

    Args:
        root: Repository root. ``node_modules``, virtualenvs, and ``static/``
            are skipped. ``static/`` is the built page, not a source write.

    Returns:
        Sites in path, then line, order.
    """
    sites: list[WriteSite] = []
    for path in _source_files(root):
        rel = path.relative_to(root).as_posix()
        text = path.read_text(encoding="utf-8")
        if path.suffix == ".py":
            sites.extend(scan_python(text, rel))
        else:
            sites.extend(scan_javascript(text, rel))
    sites.sort(key=lambda site: (site.path, site.line, site.api))
    return sites


def scan_python(source: str, relpath: str) -> list[WriteSite]:
    """Return write sites in one Python module.

    Args:
        source: Module text.
        relpath: Path recorded on each site.

    Returns:
        One site per write call. A syntax error is one filesystem site so
        the suite fails closed.

    Raises:
        Nothing. Bad text is reported as a site.
    """
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return [
            WriteSite(relpath, exc.lineno or 1, "syntax-error", False, "python")
        ]
    aliases = _import_aliases(tree)
    sites: list[WriteSite] = []
    for scope in _scopes(tree):
        assigns = _assignments(scope)
        for call in _calls(scope):
            site = _python_call(call, relpath, aliases, assigns)
            if site is not None:
                sites.append(site)
    return sites


def scan_javascript(source: str, relpath: str) -> list[WriteSite]:
    """Return Node filesystem write imports in one script.

    Args:
        source: TypeScript or JavaScript text.
        relpath: Path recorded on each site.

    Returns:
        One site per write import. A namespace import of ``fs`` is a write
        because the module can write. ``readFileSync`` is not a site.
        A write import is ``audio`` true: the same import can write audio.
    """
    stripped, spans = _mask_js(source)
    sites: list[WriteSite] = []
    for match in _IMPORT_FROM.finditer(stripped):
        if _in_span(match.start(), spans):
            continue
        module = match.group(2)
        if module not in _FS_MODULES:
            continue
        line = stripped.count("\n", 0, match.start()) + 1
        body = match.group(1).strip()
        if body.startswith("*") or (
            not body.startswith("{") and not body.startswith("type ")
        ):
            sites.append(WriteSite(relpath, line, f"import {module}", True, "node"))
            continue
        for original in _named_imports(body):
            if original in _FS_WRITE:
                sites.append(
                    WriteSite(relpath, line, f"import {original}", True, "node")
                )
    for match in _REQUIRE.finditer(stripped):
        if _in_span(match.start(), spans):
            continue
        line = stripped.count("\n", 0, match.start()) + 1
        sites.append(WriteSite(relpath, line, f"require {match.group(1)}", True, "node"))
    for match in _DYNAMIC_IMPORT.finditer(stripped):
        if _in_span(match.start(), spans):
            continue
        line = stripped.count("\n", 0, match.start()) + 1
        sites.append(WriteSite(relpath, line, f"import() {match.group(1)}", True, "node"))
    return sites


def drift(
    root: Path,
    filesystem: Sequence[tuple[str, str]] = FILESYSTEM_ALLOW,
    audio: Sequence[tuple[str, str]] = AUDIO_ALLOW,
    javascript: Sequence[tuple[str, str]] = JS_WRITE_ALLOW,
) -> list[str]:
    """Compare the tree with the allowlists.

    Args:
        root: Repository root.
        filesystem: Filesystem-write exceptions.
        audio: Audio, GEOB, and beatgrid exceptions.
        javascript: Node write-import exceptions.

    Returns:
        Empty when every site is allowed and every exact entry still
        writes. Otherwise one sentence per mismatch, sorted.
    """
    sites = scan_repository(root)
    problems: list[str] = []
    problems.extend(_unlisted(sites, filesystem, audio, javascript))
    problems.extend(_stale(sites, filesystem, audio, javascript))
    return sorted(problems)


def allowed(relpath: str, entries: Sequence[tuple[str, str]]) -> bool:
    """Return whether ``relpath`` matches an allow entry.

    Args:
        relpath: Repository-relative path with forward slashes.
        entries: Allow rows. A path ending in ``/`` is a directory prefix.

    Returns:
        True when an entry is ``relpath`` or a prefix of it.
    """
    for entry, _reason in entries:
        if entry.endswith("/"):
            if relpath.startswith(entry):
                return True
        elif relpath == entry:
            return True
    return False


def _unlisted(
    sites: Sequence[WriteSite],
    filesystem: Sequence[tuple[str, str]],
    audio: Sequence[tuple[str, str]],
    javascript: Sequence[tuple[str, str]],
) -> list[str]:
    """Return sentences for sites the lists do not name.

    Args:
        sites: Sites from one scan.
        filesystem: Filesystem exceptions.
        audio: Audio exceptions.
        javascript: Node exceptions.

    Returns:
        One sentence per missing allowance. A Node site uses the Node list
        for both the filesystem rule and the audio rule.
    """
    found: list[str] = []
    for site in sites:
        if site.kind == "node":
            if not allowed(site.path, javascript):
                found.append(
                    f"node write outside the list: {site.path}:{site.line} {site.api}"
                )
            continue
        if not allowed(site.path, filesystem):
            found.append(
                f"filesystem write outside the list: {site.path}:{site.line} {site.api}"
            )
        if site.audio and not allowed(site.path, audio):
            found.append(
                f"audio write outside the list: {site.path}:{site.line} {site.api}"
            )
    return found


def _stale(
    sites: Sequence[WriteSite],
    filesystem: Sequence[tuple[str, str]],
    audio: Sequence[tuple[str, str]],
    javascript: Sequence[tuple[str, str]],
) -> list[str]:
    """Return sentences for allow entries nothing uses.

    Args:
        sites: Sites from one scan.
        filesystem: Filesystem exceptions.
        audio: Audio exceptions.
        javascript: Node exceptions.

    Returns:
        One sentence per exact entry that does not write, and per prefix
        that covers no site of that kind. Prefixes still have to be the
        named test and script directories; the test locks that set.
    """
    found: list[str] = []
    fs_paths = {site.path for site in sites if site.kind == "python"}
    audio_paths = {site.path for site in sites if site.kind == "python" and site.audio}
    node_paths = {site.path for site in sites if site.kind == "node"}
    for entry, _reason in filesystem:
        if entry.endswith("/"):
            if not any(path.startswith(entry) for path in fs_paths):
                found.append(f"filesystem prefix has no write: {entry}")
            continue
        if entry not in fs_paths:
            found.append(f"filesystem allow entry does not write: {entry}")
    for entry, _reason in audio:
        if entry.endswith("/"):
            if not any(path.startswith(entry) for path in audio_paths):
                found.append(f"audio prefix has no audio write: {entry}")
            continue
        if entry not in audio_paths:
            found.append(f"audio allow entry does not write audio bytes: {entry}")
    for entry, _reason in javascript:
        if entry.endswith("/"):
            if not any(path.startswith(entry) for path in node_paths):
                found.append(f"node prefix has no write import: {entry}")
            continue
        if entry not in node_paths:
            found.append(f"node allow entry does not import a write: {entry}")
    return found


def _source_files(root: Path) -> Iterable[Path]:
    """Yield Python and script sources under ``root``.

    Args:
        root: Directory to walk. Skipped directory names are not entered.

    Returns:
        Files in sorted order.
    """
    found: list[Path] = []
    for path in root.rglob("*"):
        if any(part in _SKIP_DIRS for part in path.parts):
            continue
        if not path.is_file():
            continue
        if path.suffix == ".py" or path.suffix in _JS_SUFFIXES:
            found.append(path)
    return sorted(found)


def _scopes(tree: ast.AST) -> list[ast.AST]:
    """Return the module and every function, including nested ones.

    Args:
        tree: Parsed module.

    Returns:
        The module first, then each function node.
    """
    found = [tree]

    class Visitor(ast.NodeVisitor):
        """Collect function scopes."""

        def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
            found.append(node)
            self.generic_visit(node)

        def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
            found.append(node)
            self.generic_visit(node)

    Visitor().visit(tree)
    return found


def _calls(scope: ast.AST) -> list[ast.Call]:
    """Return calls directly in ``scope``, not in a nested function.

    Args:
        scope: A module or a function.

    Returns:
        Call nodes in source order.
    """
    found: list[ast.Call] = []

    class Visitor(ast.NodeVisitor):
        """Collect calls, stopping at a nested function."""

        def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
            if node is scope:
                self.generic_visit(node)

        def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
            if node is scope:
                self.generic_visit(node)

        def visit_Call(self, node: ast.Call) -> None:
            found.append(node)
            self.generic_visit(node)

    Visitor().visit(scope)
    return found


def _assignments(scope: ast.AST) -> dict[str, ast.expr]:
    """Return simple name assignments in ``scope``.

    Args:
        scope: A module or a function. Nested functions are not included.

    Returns:
        The last assignment for each name. Used to read ``os.open`` flags.
    """
    found: dict[str, ast.expr] = {}

    class Visitor(ast.NodeVisitor):
        """Collect ``name = expr`` assignments."""

        def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
            if node is scope:
                self.generic_visit(node)

        def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
            if node is scope:
                self.generic_visit(node)

        def visit_Assign(self, node: ast.Assign) -> None:
            if len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                found[node.targets[0].id] = node.value
            self.generic_visit(node)

        def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
            if isinstance(node.target, ast.Name) and node.value is not None:
                found[node.target.id] = node.value
            self.generic_visit(node)

    Visitor().visit(scope)
    return found


def _import_aliases(tree: ast.AST) -> dict[str, tuple[str, str]]:
    """Map a local name to ``(module, original)``.

    Args:
        tree: Parsed module.

    Returns:
        ``import os`` is ``("os", "")``. ``from shutil import copy2 as c``
        is ``("shutil", "copy2")``. ``import os.path as osp`` is
        ``("os.path", "")``.
    """
    found: dict[str, tuple[str, str]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                local = alias.asname or alias.name
                found[local] = (alias.name, "")
        elif isinstance(node, ast.ImportFrom) and node.module:
            for alias in node.names:
                local = alias.asname or alias.name
                found[local] = (node.module, alias.name)
    return found


def _python_call(
    call: ast.Call,
    relpath: str,
    aliases: dict[str, tuple[str, str]],
    assigns: dict[str, ast.expr],
) -> WriteSite | None:
    """Classify one call.

    Args:
        call: Call to inspect.
        relpath: Path recorded if it writes.
        aliases: Local import names.
        assigns: Assignments in the same scope.

    Returns:
        A site when the call writes. None when it does not.
    """
    func = call.func
    if isinstance(func, ast.Name):
        return _named_call(call, relpath, func.id, aliases, assigns)
    if isinstance(func, ast.Attribute):
        return _attribute_call(call, relpath, func, aliases, assigns)
    return None


def _named_call(
    call: ast.Call,
    relpath: str,
    name: str,
    aliases: dict[str, tuple[str, str]],
    assigns: dict[str, ast.expr],
) -> WriteSite | None:
    """Classify a call whose function is a bare name.

    Args:
        call: Call to inspect.
        relpath: Path recorded if it writes.
        name: The bare name.
        aliases: Local import names.
        assigns: Assignments in the same scope.

    Returns:
        A site when the name is ``open`` or an imported write. None otherwise.
    """
    if name in aliases:
        module, original = aliases[name]
        return _imported_name(call, relpath, module, original, assigns)
    if name == "open":
        return _open_site(call, relpath, "open")
    return None


def _imported_name(
    call: ast.Call,
    relpath: str,
    module: str,
    original: str,
    assigns: dict[str, ast.expr],
) -> WriteSite | None:
    """Classify a name imported from ``os``, ``shutil``, or ``tempfile``.

    Args:
        call: Call to inspect.
        relpath: Path recorded if it writes.
        module: Import module.
        original: Name in that module.
        assigns: Assignments in the same scope.

    Returns:
        A site when that import writes. None when it reads.
    """
    if module == "os" and original == "open":
        return _os_open_site(call, relpath, assigns)
    if module == "os" and original == "fdopen":
        return _open_site(call, relpath, "os.fdopen")
    if module == "os" and original == "write":
        return WriteSite(relpath, call.lineno, "os.write", True, "python")
    if module == "os" and original in _OS_META:
        return WriteSite(relpath, call.lineno, f"os.{original}", False, "python")
    if module == "shutil" and original in _SHUTIL_BYTE:
        return WriteSite(relpath, call.lineno, f"shutil.{original}", True, "python")
    if module == "shutil" and original == "rmtree":
        return WriteSite(relpath, call.lineno, "shutil.rmtree", False, "python")
    if module == "tempfile" and original == "NamedTemporaryFile":
        return _named_temporary_site(call, relpath)
    if module == "tempfile" and original in _TEMP_META:
        return WriteSite(relpath, call.lineno, f"tempfile.{original}", False, "python")
    if original == "open":
        return _open_site(call, relpath, "open")
    return None


def _attribute_call(
    call: ast.Call,
    relpath: str,
    func: ast.Attribute,
    aliases: dict[str, tuple[str, str]],
    assigns: dict[str, ast.expr],
) -> WriteSite | None:
    """Classify ``receiver.method(...)``.

    Args:
        call: Call to inspect.
        relpath: Path recorded if it writes.
        func: The attribute being called.
        aliases: Local import names.
        assigns: Assignments in the same scope.

    Returns:
        A site when the method writes. ``str.replace`` with two arguments
        is not a site. ``Path.replace`` with one argument is.
    """
    name = func.attr
    module = _module_name(func.value, aliases)
    if module == "os" and name == "open":
        return _os_open_site(call, relpath, assigns)
    if module == "os" and name == "fdopen":
        return _open_site(call, relpath, "os.fdopen")
    if module == "os" and name == "write":
        return WriteSite(relpath, call.lineno, "os.write", True, "python")
    if module == "os" and name in _OS_META:
        return WriteSite(relpath, call.lineno, f"os.{name}", False, "python")
    if module == "shutil" and name in _SHUTIL_BYTE:
        return WriteSite(relpath, call.lineno, f"shutil.{name}", True, "python")
    if module == "shutil" and name == "rmtree":
        return WriteSite(relpath, call.lineno, "shutil.rmtree", False, "python")
    if module == "tempfile" and name == "NamedTemporaryFile":
        return _named_temporary_site(call, relpath)
    if module == "tempfile" and name in _TEMP_META:
        return WriteSite(relpath, call.lineno, f"tempfile.{name}", False, "python")
    if name == "save" and _scope_imports_mutagen(func, aliases):
        return WriteSite(relpath, call.lineno, "mutagen.save", True, "python")
    if name in {"open", "fdopen"} and module != "os":
        return _open_site(call, relpath, name)
    if name == "write_bytes":
        return WriteSite(relpath, call.lineno, "write_bytes", True, "python")
    if name in _PATH_META:
        return WriteSite(relpath, call.lineno, name, False, "python")
    if name == "rename" and len(call.args) == 1 and not call.keywords:
        return WriteSite(relpath, call.lineno, "rename", False, "python")
    if name == "replace" and len(call.args) == 1 and not call.keywords:
        return WriteSite(relpath, call.lineno, "Path.replace", False, "python")
    return None


def _module_name(expr: ast.expr, aliases: dict[str, tuple[str, str]]) -> str:
    """Return the imported module a receiver refers to.

    Args:
        expr: Receiver expression.
        aliases: Local import names.

    Returns:
        ``os`` for ``os`` and for ``import os as operating``. An imported
        function is not a module. An unknown receiver is ``""``.
    """
    if isinstance(expr, ast.Name) and expr.id in aliases:
        module, original = aliases[expr.id]
        if original == "":
            return module.split(".", 1)[0]
    return ""


def _scope_imports_mutagen(
    func: ast.Attribute,
    aliases: dict[str, tuple[str, str]],
) -> bool:
    """Return whether this ``save`` is in a module that imports mutagen.

    Args:
        func: The ``save`` attribute. Unused except to keep the call site
            next to the check. The import map is module-wide.
        aliases: Local import names.

    Returns:
        True when any alias comes from ``mutagen`` or a ``mutagen.``
        submodule. A ``save`` in that module rewrites a tag container.
    """
    del func
    return any(module == "mutagen" or module.startswith("mutagen.") for module, _original in aliases.values())


def _named_temporary_site(call: ast.Call, relpath: str) -> WriteSite:
    """Return a site for ``NamedTemporaryFile``.

    Args:
        call: The constructor call.
        relpath: Path recorded on the site.

    Returns:
        A filesystem site. ``audio`` is true when the mode contains ``b``.
        The default mode is ``w+b``, so a call that omits ``mode`` can write
        bytes. An explicit text mode such as ``w`` is not audio.
    """
    chosen: ast.expr | None = None
    for keyword in call.keywords:
        if keyword.arg == "mode":
            chosen = keyword.value
            break
    if chosen is None and call.args:
        chosen = call.args[0]
    if chosen is None:
        mode: str | None | _DynamicMode = "w+b"
    else:
        mode = _mode_value(chosen)
        if mode is None:
            mode = _DYNAMIC
    if mode is _DYNAMIC:
        return WriteSite(
            relpath,
            call.lineno,
            "tempfile.NamedTemporaryFile(dynamic)",
            True,
            "python",
        )
    audio = isinstance(mode, str) and "b" in mode
    shown = mode if isinstance(mode, str) else "w+b"
    return WriteSite(
        relpath,
        call.lineno,
        f"tempfile.NamedTemporaryFile({shown!r})",
        audio,
        "python",
    )


def _open_site(call: ast.Call, relpath: str, api: str) -> WriteSite | None:
    """Return a site when an open mode writes.

    Args:
        call: ``open``, ``Path.open``, ``fdopen``, or ``wave.open``.
        relpath: Path recorded if it writes.
        api: Label stored on the site.

    Returns:
        None when the mode is missing or read-only. A binary write mode is
        ``audio``. A text write mode is filesystem only. A mode that is not
        a constant is treated as a binary write.
    """
    mode = _open_mode(call)
    if mode is None:
        return None
    if mode is _DYNAMIC:
        return WriteSite(relpath, call.lineno, f"{api}(dynamic)", True, "python")
    if not isinstance(mode, str) or not any(char in mode for char in "wax+"):
        return None
    audio = "b" in mode
    label = f"{api}({mode!r})"
    return WriteSite(relpath, call.lineno, label, audio, "python")


def _open_mode(call: ast.Call) -> str | None | _DynamicMode:
    """Return the mode string, None for a read default, or dynamic.

    Args:
        call: An open-shaped call.

    Returns:
        The mode. ``Path.open("wb")`` keeps the mode in the first argument.
        ``open(path, "wb")`` and ``wave.open(path, "wb")`` keep it in the
        second. A keyword ``mode`` wins over either position.
    """
    for keyword in call.keywords:
        if keyword.arg == "mode":
            return _mode_value(keyword.value)
    args = call.args
    if isinstance(call.func, ast.Name):
        if len(args) < 2:
            return None
        return _mode_value(args[1])
    if len(args) >= 2:
        return _mode_value(args[1])
    if len(args) == 1:
        value = _mode_value(args[0])
        if value is _DYNAMIC:
            return None
        return value
    return None


def _mode_value(expr: ast.expr) -> str | None | _DynamicMode:
    """Return a mode string when ``expr`` is one.

    Args:
        expr: A positional or keyword argument.

    Returns:
        The string when every character is a mode flag. Any other constant
        is None. A non-constant is dynamic.
    """
    if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
        if 1 <= len(expr.value) <= 4 and set(expr.value) <= _MODE_CHARS:
            return expr.value
        return None
    return _DYNAMIC


def _os_open_site(
    call: ast.Call,
    relpath: str,
    assigns: dict[str, ast.expr],
) -> WriteSite | None:
    """Return a site when ``os.open`` is not read-only.

    Args:
        call: ``os.open`` call.
        relpath: Path recorded if it writes.
        assigns: Assignments in the same scope, so ``flags = os.O_RDONLY``
            stays a read.

    Returns:
        None when every flag is a read-only flag. A write flag is a
        filesystem site and is not audio by itself; ``os.write`` on that
        descriptor is the byte write. An unresolved flag is a filesystem
        site so a new flag cannot hide.
    """
    if len(call.args) < 2:
        return WriteSite(relpath, call.lineno, "os.open(dynamic)", False, "python")
    flags, unresolved = _flag_names(call.args[1], assigns, 0)
    if unresolved or flags & _WRITE_FLAGS or not flags:
        return WriteSite(relpath, call.lineno, "os.open", False, "python")
    if flags <= _READ_FLAGS:
        return None
    return WriteSite(relpath, call.lineno, "os.open", False, "python")


def _flag_names(
    expr: ast.expr,
    assigns: dict[str, ast.expr],
    depth: int,
) -> tuple[set[str], bool]:
    """Return ``os`` flag names in ``expr`` and whether one did not resolve.

    Args:
        expr: Flag expression.
        assigns: Name assignments in the same scope.
        depth: Recursion depth. A loop stops as unresolved.

    Returns:
        The flag names, and True when a name or call could not be read.
        ``getattr(os, "O_BINARY", 0)`` contributes ``O_BINARY``.
    """
    if depth > 12:
        return set(), True
    if isinstance(expr, ast.Constant) and isinstance(expr.value, int):
        return set(), False
    if isinstance(expr, ast.Name):
        if expr.id not in assigns:
            return set(), True
        return _flag_names(assigns[expr.id], assigns, depth + 1)
    if (
        isinstance(expr, ast.Attribute)
        and isinstance(expr.value, ast.Name)
        and expr.value.id == "os"
    ):
        return {expr.attr}, False
    if isinstance(expr, ast.Call) and _is_getattr(expr):
        argument = expr.args[1]
        if isinstance(argument, ast.Constant) and isinstance(argument.value, str):
            return {argument.value}, False
        return set(), True
    if isinstance(expr, ast.BinOp) and isinstance(expr.op, ast.BitOr):
        left, left_open = _flag_names(expr.left, assigns, depth + 1)
        right, right_open = _flag_names(expr.right, assigns, depth + 1)
        return left | right, left_open or right_open
    return set(), True


def _is_getattr(call: ast.Call) -> bool:
    """Return whether ``call`` is ``getattr`` with a string name.

    Args:
        call: Call that might be ``getattr(os, "O_CLOEXEC", 0)``.

    Returns:
        True when the function is the name ``getattr`` and a name argument
        is present.
    """
    return (
        isinstance(call.func, ast.Name)
        and call.func.id == "getattr"
        and len(call.args) >= 2
    )


def _named_imports(body: str) -> list[str]:
    """Return the original names in an import brace list.

    Args:
        body: The clause between ``import`` and ``from``, including braces.

    Returns:
        ``writeFileSync`` for ``writeFileSync as write``. ``type`` imports
        are omitted.
    """
    inner = body.strip()
    if inner.startswith("{"):
        inner = inner[1:]
    if inner.endswith("}"):
        inner = inner[:-1]
    names: list[str] = []
    for part in inner.split(","):
        piece = part.strip()
        if not piece or piece.startswith("type "):
            continue
        piece = piece.removeprefix("type ").strip()
        original = piece.split(" as ", 1)[0].strip()
        if original.isidentifier():
            names.append(original)
    return names


def _mask_js(source: str) -> tuple[str, list[tuple[int, int]]]:
    """Blank comments and record string spans.

    Args:
        source: Script text.

    Returns:
        The source with comments replaced by spaces, and the ``[start, end)``
        spans of strings. Length and newlines stay so a match index is still
        the line. An import whose keyword sits inside a span is text, not a
        site. The module specifier's own quotes are a span too, and the
        ``import`` keyword is outside that span.
    """
    chars = list(source)
    spans: list[tuple[int, int]] = []
    index = 0
    length = len(chars)
    while index < length:
        char = chars[index]
        if char in {"'", '"', "`"}:
            end = _skip_js_string(chars, index, char)
            spans.append((index, end))
            index = end
            continue
        if char == "/" and index + 1 < length and chars[index + 1] == "/":
            while index < length and chars[index] != "\n":
                chars[index] = " "
                index += 1
            continue
        if char == "/" and index + 1 < length and chars[index + 1] == "*":
            chars[index] = " "
            chars[index + 1] = " "
            index += 2
            while index < length - 1 and not (
                chars[index] == "*" and chars[index + 1] == "/"
            ):
                if chars[index] != "\n":
                    chars[index] = " "
                index += 1
            if index < length:
                chars[index] = " "
            if index + 1 < length:
                chars[index + 1] = " "
                index += 2
            continue
        index += 1
    return "".join(chars), spans


def _in_span(index: int, spans: Sequence[tuple[int, int]]) -> bool:
    """Return whether ``index`` falls inside a recorded string.

    Args:
        index: Offset in the masked source.
        spans: ``[start, end)`` pairs from :func:`_mask_js`.

    Returns:
        True when ``index`` is inside one span.
    """
    return any(start <= index < end for start, end in spans)


def _skip_js_string(chars: list[str], index: int, quote: str) -> int:
    """Return the index just after a string that starts at ``index``.

    Args:
        chars: Source as a character list. The string is left intact.
        index: Index of the opening quote.
        quote: ``'``, ``"``, or a backtick.

    Returns:
        The index after the closing quote, or the length when it is missing.
        A backslash escapes the next character, including a quote.
    """
    index += 1
    length = len(chars)
    while index < length:
        if chars[index] == "\\":
            index += 2
            continue
        if chars[index] == quote:
            return index + 1
        index += 1
    return length


def _main(argv: Sequence[str]) -> int:
    """Print drift for this repository and return a process status.

    Args:
        argv: Unused. The repository is the directory of this file.

    Returns:
        ``0`` when the lists match the tree. ``1`` when they do not.
    """
    del argv
    problems = drift(Path(__file__).resolve().parent)
    for line in problems:
        print(line)
    if problems:
        print(f"{len(problems)} write-policy mismatches")
        return 1
    print("write policy matches the tree")
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv))
