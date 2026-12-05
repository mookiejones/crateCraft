"""Source runs open a copied fixture library unless the real one is opted in (#526).

The cases point the "live" library at a temporary folder. They never open
the real Serato library. The fixture is a synthetic SQLite file.
"""

from __future__ import annotations

import hashlib
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import dev_library
import error_codes
import library
import setup_flow

ROOT = Path(__file__).resolve().parents[1]
_ENV_NAMES = (
    "CRATECRAFT_ALLOW_REAL",
    "SERATO_LIBRARY_ALLOW_REAL",
    "CRATECRAFT_FIXTURE_LIBRARY",
    "SERATO_LIBRARY_FIXTURE_LIBRARY",
    "CRATECRAFT_HOME_SERATO",
    "SERATO_LIBRARY_HOME_SERATO",
)


def _sqlite(path: Path, user_version: int = 7) -> Path:
    """Create a small SQLite file.

    Args:
        path: File to create. Parent folders are made.
        user_version: Header value, so a copy can be told apart.

    Returns:
        ``path``.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    try:
        conn.execute(f"PRAGMA user_version = {int(user_version)}")
        conn.execute("CREATE TABLE IF NOT EXISTS marker (value TEXT)")
        conn.execute("INSERT INTO marker VALUES ('fixture')")
        conn.commit()
    finally:
        conn.close()
    return path


def _sha(path: Path) -> str:
    """Hash a file.

    Args:
        path: File to read.

    Returns:
        SHA-256 hex digest.
    """
    return hashlib.sha256(path.read_bytes()).hexdigest()


class DevLibraryCase(unittest.TestCase):
    """Clear the opt-in, the fixture, and the flag memory for each case."""

    def setUp(self) -> None:
        """Save the environment and reset the module state."""
        self._saved = {name: os.environ.get(name) for name in _ENV_NAMES}
        for name in _ENV_NAMES:
            os.environ.pop(name, None)
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.live = self.root / "Real" / "Serato" / "Library" / "master.sqlite"
        _sqlite(self.live, 203)
        patcher = mock.patch.object(dev_library, "_flag_seen", False)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self) -> None:
        """Put the environment back and delete the temporary folder."""
        for name, value in self._saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        self._tmp.cleanup()


class DefaultIsAFixtureCopyTests(DevLibraryCase):
    def test_source_run_reads_a_fresh_copy_and_leaves_the_fixture_alone(self) -> None:
        """A source run without the opt-in returns a copy, not the live file.

        Returns:
            None. The test fails if the live path comes back, if the copy
            is the fixture itself, or if the fixture bytes or mtime change.
        """
        fixture = _sqlite(self.root / "fixture" / "master.sqlite", 11)
        os.environ["CRATECRAFT_FIXTURE_LIBRARY"] = str(fixture.parent)
        before, mtime = _sha(fixture), fixture.stat().st_mtime_ns
        with mock.patch.object(sys, "argv", ["server.py"]):
            chosen = dev_library.startup_master(self.live)
        self.addCleanup(dev_library._cleanup)
        self.assertNotEqual(chosen.resolve(), self.live.resolve())
        self.assertNotEqual(chosen.resolve(), fixture.resolve())
        self.assertEqual(chosen.name, "master.sqlite")
        self.assertEqual(_sha(chosen), before)
        self.assertEqual(_sha(fixture), before)
        self.assertEqual(fixture.stat().st_mtime_ns, mtime)
        home = Path(os.environ["CRATECRAFT_HOME_SERATO"])
        self.assertTrue(home.is_dir())
        self.assertEqual(list(home.iterdir()), [])
        self.assertEqual(home.parent, chosen.parent)

    def test_existing_home_serato_override_is_kept(self) -> None:
        """A caller's own older-library folder is not replaced.

        Returns:
            None. The test fails if the override is overwritten.
        """
        fixture = _sqlite(self.root / "fixture.sqlite")
        os.environ["CRATECRAFT_FIXTURE_LIBRARY"] = str(fixture)
        os.environ["CRATECRAFT_HOME_SERATO"] = str(self.root / "mine")
        with mock.patch.object(sys, "argv", ["gig_check.py"]):
            dev_library.startup_master(self.live)
        self.addCleanup(dev_library._cleanup)
        self.assertEqual(os.environ["CRATECRAFT_HOME_SERATO"], str(self.root / "mine"))

    def test_the_suite_itself_runs_guarded(self) -> None:
        """The test package clears the opt-in and supplies a fixture.

        Returns:
            None. The test fails if the suite could reach the real library.
        """
        self.assertIsNone(self._saved["CRATECRAFT_ALLOW_REAL"])
        self.assertIsNotNone(self._saved["CRATECRAFT_FIXTURE_LIBRARY"])
        self.assertTrue(dev_library.guarded())


class OptInTests(DevLibraryCase):
    def test_env_one_opens_the_real_library(self) -> None:
        """``CRATECRAFT_ALLOW_REAL=1`` returns the live path.

        Returns:
            None. The test fails if the opt-in is ignored.
        """
        os.environ["CRATECRAFT_ALLOW_REAL"] = "1"
        with mock.patch.object(sys, "argv", ["server.py"]):
            self.assertEqual(dev_library.startup_master(self.live), self.live)

    def test_other_values_are_not_an_opt_in(self) -> None:
        """Only ``1`` opts in. ``true``, ``yes``, ``0``, and blank do not.

        Returns:
            None. The test fails if a loose value opens the real library.
        """
        for value in ("true", "yes", "0", "", " "):
            with self.subTest(value=value):
                os.environ["CRATECRAFT_ALLOW_REAL"] = value
                with mock.patch.object(sys, "argv", ["server.py"]):
                    self.assertTrue(dev_library.guarded())

    def test_flag_opts_in_and_is_removed_from_argv(self) -> None:
        """``--allow-real`` opens the real library and is hidden from argparse.

        Returns:
            None. The test fails if the flag is ignored or left in argv.
        """
        argv = ["gig_check.py", "--allow-real", "--target", "unknown"]
        with mock.patch.object(sys, "argv", argv):
            self.assertEqual(dev_library.startup_master(self.live), self.live)
            self.assertEqual(sys.argv, ["gig_check.py", "--target", "unknown"])

    def test_flag_as_program_name_does_not_count(self) -> None:
        """Only an argument opts in, not argv[0].

        Returns:
            None. The test fails if argv[0] is treated as the flag.
        """
        self.assertFalse(dev_library.opted_in(["--allow-real"]))

    def test_frozen_build_keeps_library_discovery(self) -> None:
        """A PyInstaller build returns the live path without the opt-in.

        Returns:
            None. The test fails if a release build opens a fixture.
        """
        with mock.patch.object(sys, "frozen", True, create=True):
            self.assertFalse(dev_library.guarded())
            self.assertEqual(dev_library.startup_master(self.live), self.live)


class MissingFixtureTests(DevLibraryCase):
    def test_missing_fixture_is_a_hard_error(self) -> None:
        """No fixture stops the run. It does not fall through to the real file.

        Returns:
            None. The test fails if the live path is returned or nothing raises.
        """
        os.environ["CRATECRAFT_FIXTURE_LIBRARY"] = str(self.root / "nope" / "master.sqlite")
        with mock.patch.object(sys, "argv", ["server.py"]):
            with self.assertRaises(dev_library.FixtureMissing) as caught:
                dev_library.startup_master(self.live)
        self.assertIsInstance(caught.exception, SystemExit)
        self.assertIn("make_dev_library.py", str(caught.exception))
        self.assertIn("CRATECRAFT_ALLOW_REAL=1", str(caught.exception))

    def test_default_fixture_path_is_in_the_checkout(self) -> None:
        """Without the variable, the fixture is ``.dev-library/master.sqlite``.

        Returns:
            None. The test fails if the default points anywhere else.
        """
        self.assertEqual(dev_library.fixture_source(), ROOT / ".dev-library" / "master.sqlite")
        self.assertIn(".dev-library/", (ROOT / ".gitignore").read_text(encoding="utf-8"))

    def test_shortcut_fixture_is_refused(self) -> None:
        """A symlinked fixture is refused, so it cannot alias the real file.

        Returns:
            None. The test fails if a shortcut to the live file is copied.
        """
        link = self.root / "link.sqlite"
        try:
            link.symlink_to(self.live)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks are not available")
        os.environ["CRATECRAFT_FIXTURE_LIBRARY"] = str(link)
        with mock.patch.object(sys, "argv", ["server.py"]):
            with self.assertRaises(dev_library.FixtureMissing):
                dev_library.startup_master(self.live)

    def test_fixture_inside_the_real_folder_is_refused(self) -> None:
        """A fixture path inside the real Serato folder is refused.

        Returns:
            None. The test fails if the real folder is copied as a fixture.
        """
        os.environ["CRATECRAFT_FIXTURE_LIBRARY"] = str(self.live.parent)
        with mock.patch.object(sys, "argv", ["server.py"]):
            with self.assertRaises(dev_library.FixtureMissing):
                dev_library.startup_master(self.live)

    def test_import_without_a_fixture_exits_with_the_sentence(self) -> None:
        """``import library`` in a fresh process stops when the fixture is gone.

        Returns:
            None. The test fails if the process opens anything or exits 0.
        """
        env = {key: value for key, value in os.environ.items() if key not in _ENV_NAMES}
        env["CRATECRAFT_FIXTURE_LIBRARY"] = str(self.root / "missing.sqlite")
        completed = subprocess.run(
            [sys.executable, "-c", "import library; print(library.MASTER)"],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(completed.returncode, 0)
        self.assertEqual(completed.stdout, "")
        self.assertIn("No fixture library", completed.stderr)


class RealFolderRefusedTests(DevLibraryCase):
    def test_use_library_file_refuses_the_real_folder_until_opt_in(self) -> None:
        """Setup cannot point a guarded run at the real library.

        Returns:
            None. The test fails if the real file opens while guarded, or
            stays refused after the opt-in.
        """
        with mock.patch.object(library, "LIVE_MASTER", self.live), mock.patch.object(
            library, "MASTER", library.MASTER
        ), mock.patch.object(library, "is_serato_database", return_value=True):
            with self.assertRaises(library.LibraryError) as caught:
                library.use_library_file(self.live)
            self.assertEqual(caught.exception.status, 409)
            self.assertEqual(str(caught.exception.message), dev_library.REFUSED)
            self.assertEqual(error_codes.ERROR_CODES.get(dev_library.REFUSED), "real_library_guarded")
            os.environ["CRATECRAFT_ALLOW_REAL"] = "1"
            library.use_library_file(self.live)
            self.assertEqual(Path(library.MASTER), self.live.resolve())

    def test_remembered_library_is_not_opened_while_guarded(self) -> None:
        """A library remembered from an earlier launch stays closed.

        Returns:
            None. The test fails if the remembered file is read.
        """
        with mock.patch("app_config.load_remembered_library") as load:
            setup_flow.apply_remembered_library()
        load.assert_not_called()

    def test_real_folder_match_on_windows_and_macos_ignores_case(self) -> None:
        """A different-case path to the real folder is still the real folder.

        Returns:
            None. The test fails if case hides the real library on Windows
            or macOS, or if a sibling folder with a shared prefix matches.
        """
        upper = Path(str(self.live.parent).upper()) / "MASTER.SQLITE"
        sibling = Path(str(self.live.parent) + "-copy") / "master.sqlite"
        for platform in ("win32", "darwin"):
            with self.subTest(platform=platform), mock.patch.object(sys, "platform", platform):
                with mock.patch.object(Path, "resolve", lambda self, strict=False: Path(os.path.abspath(self))):
                    self.assertTrue(dev_library.is_real_library(upper, self.live))
                    self.assertFalse(dev_library.is_real_library(sibling, self.live))
        self.assertTrue(dev_library.is_real_library(self.live, self.live))
        self.assertFalse(dev_library.is_real_library(self.root / "elsewhere.sqlite", self.live))


class BuildScriptTests(DevLibraryCase):
    def test_empty_fixture_is_set_only_when_none_is_configured(self) -> None:
        """A build script gets an empty stand-in, never the real library.

        Returns:
            None. The test fails if a configured fixture is replaced, if the
            opt-in is ignored, or if the stand-in is not an empty library.
        """
        with mock.patch.object(sys, "argv", ["release_bundle.py"]):
            made = dev_library.use_empty_fixture()
            assert made is not None
            self.assertTrue(made.is_file())
            self.assertEqual(os.environ["CRATECRAFT_FIXTURE_LIBRARY"], str(made))
            self.assertIsNone(dev_library.use_empty_fixture())
            os.environ.pop("CRATECRAFT_FIXTURE_LIBRARY")
            os.environ["CRATECRAFT_ALLOW_REAL"] = "1"
            self.assertIsNone(dev_library.use_empty_fixture())
        self.assertNotIn("CRATECRAFT_FIXTURE_LIBRARY", os.environ)

    def test_release_bundle_runs_in_ci_without_a_fixture_or_opt_in(self) -> None:
        """``release_bundle.py check-tag`` works where CI runs it: no fixture, no opt-in.

        Returns:
            None. The test fails if the build tool stops on the fixture rule.
        """
        env = {key: value for key, value in os.environ.items() if key not in _ENV_NAMES}
        env["RELEASE_TAG"] = "v0.0.0"
        completed = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "release_bundle.py"), "check-tag"],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertNotIn("No fixture library", completed.stderr)


class CiDoesNotOptInTests(unittest.TestCase):
    def test_workflows_and_agent_configs_never_set_the_opt_in(self) -> None:
        """CI workflows and cloud-agent configs do not name the opt-in.

        Returns:
            None. The test fails if a workflow or agent config sets
            ``CRATECRAFT_ALLOW_REAL`` or passes ``--allow-real``.
        """
        roots = [ROOT / ".github", ROOT / ".grok", ROOT / ".cursor", ROOT / ".devcontainer"]
        checked = 0
        for folder in roots:
            if not folder.is_dir():
                continue
            for path in folder.rglob("*"):
                if not path.is_file():
                    continue
                try:
                    text = path.read_text(encoding="utf-8")
                except (UnicodeDecodeError, OSError):
                    continue
                checked += 1
                self.assertNotIn("ALLOW_REAL", text, path)
                self.assertNotIn("--allow-real", text, path)
        self.assertGreater(checked, 0)


if __name__ == "__main__":
    unittest.main()
