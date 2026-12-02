"""CI guard for filesystem writes and for audio, GEOB, and beatgrid writes.

The cases parse source text. They do not open a library and they do not
write a file. ``drift`` reads the repository tree.
"""

from __future__ import annotations

import unittest
from pathlib import Path

import write_policy

ROOT = Path(__file__).resolve().parents[1]


def _prefixes(rows: tuple[tuple[str, str], ...]) -> tuple[str, ...]:
    """Return the directory entries in an allowlist.

    Args:
        rows: Allow rows from ``write_policy``.

    Returns:
        Paths that end with ``/``, in list order.
    """
    return tuple(path for path, _reason in rows if path.endswith("/"))


class WritePolicyTests(unittest.TestCase):
    """The allowlists match the tree, and a new write outside them fails."""

    def test_tree_matches_the_allowlists(self) -> None:
        """A module outside the lists, or a stale entry, fails the suite.

        Returns:
            None. The test fails with the mismatch sentences.
        """
        self.assertEqual(write_policy.drift(ROOT), [])

    def test_directory_exceptions_stay_narrow(self) -> None:
        """Only tests, scripts, and e2e are directory-wide exceptions.

        Returns:
            None. The test fails if ``src/`` or another prefix is added.
        """
        self.assertEqual(_prefixes(write_policy.FILESYSTEM_ALLOW), ("scripts/", "tests/"))
        self.assertEqual(_prefixes(write_policy.AUDIO_ALLOW), ("scripts/", "tests/"))
        self.assertEqual(_prefixes(write_policy.JS_WRITE_ALLOW), ("e2e/", "scripts/"))

    def test_audio_entries_are_also_filesystem_entries(self) -> None:
        """A module that may write audio bytes is also allowed to write files.

        Returns:
            None. The test fails if the audio list names a file the
            filesystem list does not.
        """
        filesystem = {path for path, _reason in write_policy.FILESYSTEM_ALLOW}
        for path, _reason in write_policy.AUDIO_ALLOW:
            self.assertIn(path, filesystem)

    def test_entries_exist_and_are_unique(self) -> None:
        """Each exact file exists, reasons are set, and paths are not repeated.

        Returns:
            None. The test fails if an entry is missing, blank, or duplicated.
        """
        lists = (
            write_policy.FILESYSTEM_ALLOW,
            write_policy.AUDIO_ALLOW,
            write_policy.JS_WRITE_ALLOW,
        )
        for rows in lists:
            paths = [path for path, _reason in rows]
            self.assertEqual(paths, list(dict.fromkeys(paths)))
            exact = [path for path in paths if not path.endswith("/")]
            self.assertEqual(exact, sorted(exact))
            for path, reason in rows:
                self.assertNotIn("\\", path)
                self.assertTrue(reason.strip())
                self.assertFalse(path.startswith("/"))
                target = ROOT / path
                if path.endswith("/"):
                    self.assertTrue(target.is_dir(), path)
                else:
                    self.assertTrue(target.is_file(), path)

    def test_read_only_open_is_not_a_write(self) -> None:
        """``open`` and ``Path.open`` in read mode are quiet.

        Returns:
            None. The test fails if a read is reported as a write.
        """
        source = (
            "def read(path):\n"
            "    handle = open(path, 'rb')\n"
            "    return path.open('rb')\n"
        )
        self.assertEqual(write_policy.scan_python(source, "fresh.py"), [])

    def test_text_that_mentions_a_beatgrid_is_not_audio(self) -> None:
        """A text report may name a beatgrid without becoming an audio write.

        Returns:
            None. The test fails if ``write_text`` is classified as audio.
        """
        source = (
            "def report(path):\n"
            "    path.write_text('Serato BeatGrid stays put\\n')\n"
        )
        sites = write_policy.scan_python(source, "fresh.py")
        self.assertEqual(len(sites), 1)
        self.assertEqual(sites[0].api, "write_text")
        self.assertFalse(sites[0].audio)

    def test_binary_open_can_write_audio_bytes(self) -> None:
        """``Path.open('wb')`` is an audio-capable write.

        Returns:
            None. The test fails if a binary open is ignored or treated as text.
        """
        source = (
            "def rewrite(path, payload):\n"
            "    path.open('wb').write(payload)\n"
            "    label = 'Serato Markers2'\n"
        )
        sites = write_policy.scan_python(source, "fresh.py")
        self.assertEqual([site.api for site in sites], ["open('wb')"])
        self.assertTrue(sites[0].audio)

    def test_string_replace_is_not_a_filesystem_write(self) -> None:
        """``str.replace`` with two arguments is not ``Path.replace``.

        Returns:
            None. The test fails if a spelling rewrite is reported as a write.
        """
        source = "def clean(name):\n    return name.replace('Hip Hop', 'Hip-Hop')\n"
        self.assertEqual(write_policy.scan_python(source, "fresh.py"), [])

    def test_path_replace_is_a_filesystem_write(self) -> None:
        """``Path.replace`` with one argument publishes a file.

        Returns:
            None. The test fails if that publish is ignored or called audio.
        """
        source = "def publish(src, dest):\n    src.replace(dest)\n"
        sites = write_policy.scan_python(source, "fresh.py")
        self.assertEqual(len(sites), 1)
        self.assertEqual(sites[0].api, "Path.replace")
        self.assertFalse(sites[0].audio)

    def test_readonly_os_open_is_quiet(self) -> None:
        """``O_RDONLY`` plus the usual extra flags is not a write.

        Returns:
            None. The test fails if a read-only descriptor is reported.
        """
        source = (
            "import os\n"
            "def read(path):\n"
            "    flags = os.O_RDONLY | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_CLOEXEC', 0)\n"
            "    return os.open(path, flags)\n"
        )
        self.assertEqual(write_policy.scan_python(source, "fresh.py"), [])

    def test_unresolved_os_open_is_a_write(self) -> None:
        """A flag the scanner cannot read is a filesystem write.

        Returns:
            None. The test fails if an unknown flag is treated as read-only.
        """
        source = (
            "import os\n"
            "def open_at(path, flags):\n"
            "    return os.open(path, flags)\n"
        )
        sites = write_policy.scan_python(source, "fresh.py")
        self.assertEqual([(site.api, site.audio) for site in sites], [("os.open", False)])

    def test_os_write_is_audio_and_the_open_is_not(self) -> None:
        """``os.write`` can carry audio bytes. ``O_WRONLY`` alone does not.

        Returns:
            None. The test fails if either call is classified the other way.
        """
        source = (
            "import os\n"
            "def write(path, data):\n"
            "    fd = os.open(path, os.O_WRONLY | os.O_CREAT, 0o644)\n"
            "    os.write(fd, data)\n"
        )
        sites = {site.api: site.audio for site in write_policy.scan_python(source, "fresh.py")}
        self.assertEqual(sites, {"os.open": False, "os.write": True})

    def test_mutagen_save_is_an_audio_write(self) -> None:
        """``tag.save`` after a mutagen import rewrites the tag container.

        Returns:
            None. The test fails if that save is ignored.
        """
        source = (
            "def save(path):\n"
            "    from mutagen.id3 import ID3\n"
            "    tag = ID3(path)\n"
            "    tag.save(str(path))\n"
        )
        sites = write_policy.scan_python(source, "fresh.py")
        self.assertTrue(any(site.api == "mutagen.save" and site.audio for site in sites))

    def test_text_temp_file_is_not_audio(self) -> None:
        """An XML export opened as text is a filesystem write only.

        Returns:
            None. The test fails if ``mode='w'`` is treated as audio bytes.
        """
        source = (
            "import tempfile\n"
            "def export(folder):\n"
            "    return tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=folder)\n"
        )
        sites = write_policy.scan_python(source, "fresh.py")
        self.assertEqual(len(sites), 1)
        self.assertFalse(sites[0].audio)
        self.assertIn("'w'", sites[0].api)

    def test_default_temp_file_can_write_bytes(self) -> None:
        """``NamedTemporaryFile`` defaults to ``w+b``.

        Returns:
            None. The test fails if a omitted mode is treated as text.
        """
        source = (
            "import tempfile\n"
            "def spool():\n"
            "    return tempfile.NamedTemporaryFile(suffix='.sqlite', delete=False)\n"
        )
        sites = write_policy.scan_python(source, "fresh.py")
        self.assertEqual(len(sites), 1)
        self.assertTrue(sites[0].audio)

    def test_sqlite_connect_is_not_a_filesystem_write(self) -> None:
        """Database edits stay on the ``safe_write`` runtime path.

        Returns:
            None. The test fails if ``sqlite3.connect`` is a write site.
        """
        source = (
            "import sqlite3\n"
            "def open_db(path):\n"
            "    return sqlite3.connect(path)\n"
        )
        self.assertEqual(write_policy.scan_python(source, "fresh.py"), [])

    def test_imported_remove_and_copy_are_writes(self) -> None:
        """``from os import remove`` and ``shutil.copy2`` are not missed.

        Returns:
            None. The test fails if an imported write name is ignored.
        """
        source = (
            "from os import remove\n"
            "import shutil\n"
            "def publish(src, dest):\n"
            "    shutil.copy2(src, dest)\n"
            "    remove(src)\n"
        )
        sites = write_policy.scan_python(source, "fresh.py")
        self.assertEqual(
            [(site.api, site.audio) for site in sites],
            [("shutil.copy2", True), ("os.remove", False)],
        )

    def test_node_read_is_quiet(self) -> None:
        """``readFileSync`` is not a write import.

        Returns:
            None. The test fails if a read import fails the page.
        """
        source = 'import { readFileSync } from "node:fs";\n'
        self.assertEqual(write_policy.scan_javascript(source, "src/app.ts"), [])

    def test_node_write_import_is_audio_capable(self) -> None:
        """A named write import fails outside ``scripts/`` and ``e2e/``.

        Returns:
            None. The test fails if ``writeFileSync`` is ignored, or if a
            read in the same import is reported with it.
        """
        source = (
            "import {\n"
            "  readFileSync,\n"
            "  writeFileSync,\n"
            "} from 'node:fs';\n"
        )
        sites = write_policy.scan_javascript(source, "src/pages/Nope.tsx")
        self.assertEqual([site.api for site in sites], ["import writeFileSync"])
        self.assertTrue(sites[0].audio)
        self.assertFalse(write_policy.allowed(sites[0].path, write_policy.JS_WRITE_ALLOW))
        self.assertTrue(
            write_policy.allowed("scripts/build_frontend.mjs", write_policy.JS_WRITE_ALLOW)
        )

    def test_node_namespace_import_can_write(self) -> None:
        """``import * as fs`` can call every write in the module.

        Returns:
            None. The test fails if a namespace import is treated as a read.
        """
        source = 'import * as fs from "node:fs";\n'
        sites = write_policy.scan_javascript(source, "src/app.ts")
        self.assertEqual(len(sites), 1)
        self.assertTrue(sites[0].audio)

    def test_dynamic_import_of_fs_can_write(self) -> None:
        """``import("node:fs")`` is a write, the same as a static import.

        Returns:
            None. The test fails if a dynamic import is ignored.
        """
        source = 'const fs = await import("node:fs");\n'
        sites = write_policy.scan_javascript(source, "src/app.ts")
        self.assertEqual([site.api for site in sites], ["import() node:fs"])
        self.assertTrue(sites[0].audio)

    def test_node_comment_and_string_are_not_imports(self) -> None:
        """An import mentioned in a comment or a string is not a write.

        Returns:
            None. The test fails if commentary is enforced as code.
        """
        source = (
            'const sample = "import { writeFileSync } from \\"node:fs\\"";\n'
            '// import { mkdirSync } from "node:fs";\n'
            'import { readFileSync } from "node:fs";\n'
        )
        self.assertEqual(write_policy.scan_javascript(source, "src/app.ts"), [])

    def test_dropping_tags_from_the_audio_list_fails(self) -> None:
        """``tags.py`` is detected, so removing it from the audio list fails.

        Returns:
            None. The test fails if the tree scan misses ``tags.py``.
        """
        narrowed = tuple(row for row in write_policy.AUDIO_ALLOW if row[0] != "tags.py")
        problems = write_policy.drift(ROOT, audio=narrowed)
        self.assertTrue(
            any(line.startswith("audio write outside the list: tags.py:") for line in problems)
        )

    def test_dropping_safe_write_from_the_filesystem_list_fails(self) -> None:
        """``safe_write.py`` is detected, so removing it from the file list fails.

        Returns:
            None. The test fails if the tree scan misses ``safe_write.py``.
        """
        narrowed = tuple(
            row for row in write_policy.FILESYSTEM_ALLOW if row[0] != "safe_write.py"
        )
        problems = write_policy.drift(ROOT, filesystem=narrowed)
        self.assertTrue(
            any(
                line.startswith("filesystem write outside the list: safe_write.py:")
                for line in problems
            )
        )

    def test_a_stale_filesystem_entry_fails(self) -> None:
        """An allow entry that does not write is a mismatch.

        Returns:
            None. The test fails if an unused name stays green.
        """
        extra = (*write_policy.FILESYSTEM_ALLOW, ("missing.py", "not a writer"))
        problems = write_policy.drift(ROOT, filesystem=extra)
        self.assertIn("filesystem allow entry does not write: missing.py", problems)
