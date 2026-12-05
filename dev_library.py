"""Open a copied fixture library in source runs unless the real one is opted in.

Issue #526. A source run is anything that is not a frozen PyInstaller
build: ``python3 server.py``, ``desktop.py`` from a checkout, each module's
CLI, and the test suite. In a source run the Serato library this process
reads is a fresh temporary copy of a fixture ``master.sqlite``, never the
live ``master.sqlite`` or ``~/Music/_Serato_``. A frozen build keeps
today's library discovery.

Opening the real library from a source run needs an explicit opt-in:
``CRATECRAFT_ALLOW_REAL=1`` in the environment, or ``--allow-real`` on the
command line. The flag is removed from ``sys.argv`` so a module CLI that
parses its own arguments does not see it. CI and cloud-agent runs do not
set either.

The fixture comes from ``CRATECRAFT_FIXTURE_LIBRARY`` (a ``master.sqlite``
file, or a folder that holds one). Without that variable it is
``.dev-library/master.sqlite`` in the checkout, which
``python3 scripts/make_dev_library.py`` builds from the suite's synthetic
schema. A missing fixture is a hard error. It does not fall through to the
real library.

The copy sits in a new temporary folder and is deleted when the process
exits. The fixture itself is only read. ``CRATECRAFT_HOME_SERATO`` points at
an empty temporary folder when it is not already set, so the older-library
reader does not open ``~/Music/_Serato_`` either.

This module does not import ``library``. ``library`` calls
:func:`startup_master` once while it loads.
"""

from __future__ import annotations

import atexit
import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

import app_env

OPT_IN = "ALLOW_REAL"
OPT_IN_FLAG = "--allow-real"
FIXTURE = "FIXTURE_LIBRARY"
HOME_SERATO = "HOME_SERATO"
ROOT = Path(__file__).resolve().parent
DEFAULT_FIXTURE = ROOT / ".dev-library" / "master.sqlite"
MAKE_COMMAND = "python3 scripts/make_dev_library.py"

REFUSED = (
    "This is a source run, so the real Serato library stays closed. "
    "Set CRATECRAFT_ALLOW_REAL=1 or pass --allow-real to open it."
)

_copy_dir: Path | None = None
_placeholder_dir: Path | None = None
_flag_seen = False


class FixtureMissing(SystemExit):
    """A source run has no fixture library to copy.

    It is a ``SystemExit`` so a CLI stops with the sentence and no
    traceback. It never falls through to the real library.
    """


def is_frozen() -> bool:
    """Return whether this process is a frozen release build.

    Returns:
        True inside a PyInstaller bundle. Those builds keep the usual
        library discovery.
    """
    return bool(getattr(sys, "frozen", False))


def _consume_flag(argv: list[str]) -> bool:
    """Remove ``--allow-real`` from ``argv`` and say whether it was there.

    Args:
        argv: Usually ``sys.argv``. Changed in place.

    Returns:
        True when the flag was present at least once.
    """
    found = False
    while OPT_IN_FLAG in argv[1:]:
        argv.remove(OPT_IN_FLAG)
        found = True
    return found


def opted_in(argv: list[str] | None = None) -> bool:
    """Return whether this source run may open the real Serato library.

    Args:
        argv: Arguments to check for ``--allow-real``. None uses
            ``sys.argv``, and the flag is removed from it.

    Returns:
        True when ``CRATECRAFT_ALLOW_REAL`` is ``1`` or the flag was
        passed. Any other value, including ``true`` or ``yes``, is not
        an opt-in.
    """
    global _flag_seen
    if _consume_flag(sys.argv if argv is None else argv):
        _flag_seen = True
    if _flag_seen:
        return True
    return (app_env.get(OPT_IN, "") or "").strip() == "1"


def guarded() -> bool:
    """Return whether this process must keep away from the real library.

    Returns:
        True in a source run without the opt-in.
    """
    return not is_frozen() and not opted_in()


def fixture_source() -> Path:
    """Return the fixture ``master.sqlite`` a source run copies.

    Returns:
        ``CRATECRAFT_FIXTURE_LIBRARY`` when set (a folder means its
        ``master.sqlite``), else :data:`DEFAULT_FIXTURE`. The path may
        not exist; :func:`startup_master` checks.
    """
    raw = (app_env.get(FIXTURE, "") or "").strip()
    if not raw:
        return DEFAULT_FIXTURE
    chosen = Path(raw).expanduser()
    if chosen.is_dir():
        return chosen / "master.sqlite"
    return chosen


def _same_or_inside(path: Path, folder: Path) -> bool:
    """Return whether ``path`` is ``folder`` or sits inside it.

    Args:
        path: Candidate.
        folder: Folder to compare with.

    Returns:
        True when the resolved path is that folder or under it. Case is
        folded on Windows and macOS, whose usual file systems ignore it.
    """
    try:
        left = path.resolve()
        right = folder.resolve()
    except OSError:
        left, right = path.absolute(), folder.absolute()
    if sys.platform in ("win32", "darwin"):
        left_text, right_text = str(left).casefold(), str(right).casefold()
        return left_text == right_text or left_text.startswith(right_text.rstrip("/\\") + os.sep)
    return left == right or right in left.parents


def is_real_library(path: Path, live_master: Path) -> bool:
    """Return whether ``path`` is the live Serato library folder or inside it.

    Args:
        path: File or folder about to be opened.
        live_master: The usual ``master.sqlite`` for this computer.

    Returns:
        True when ``path`` is that file, its folder, or anything inside
        that folder.
    """
    return _same_or_inside(Path(path), Path(live_master).parent)


def refuse_real(path: Path, live_master: Path) -> str | None:
    """Explain why a guarded run must not open ``path``.

    Args:
        path: Library file a caller wants to open.
        live_master: The usual ``master.sqlite``.

    Returns:
        A sentence when this run is guarded and ``path`` is the real
        library. None when it may be opened.
    """
    if not guarded() or not is_real_library(path, live_master):
        return None
    return REFUSED


def _cleanup() -> None:
    """Delete this process's fixture copy. Errors are ignored."""
    if _copy_dir is not None:
        shutil.rmtree(_copy_dir, ignore_errors=True)


def copy_fixture(source: Path) -> Path:
    """Copy a fixture library into a new temporary folder.

    Args:
        source: Fixture ``master.sqlite``. Its ``-wal`` is copied too
            when present. The fixture is only read.

    Returns:
        The copy, always named ``master.sqlite``.

    Raises:
        FixtureMissing: If ``source`` is not a regular file, or is a
            shortcut, or sits in the real Serato library folder.
    """
    global _copy_dir
    if source.is_symlink() or not source.is_file():
        raise FixtureMissing(
            f"No fixture library at {source}. Run {MAKE_COMMAND}, or set "
            f"CRATECRAFT_FIXTURE_LIBRARY to a copy. To open the real Serato library, "
            f"set CRATECRAFT_ALLOW_REAL=1 or pass {OPT_IN_FLAG}."
        )
    folder = Path(tempfile.mkdtemp(prefix="cratecraft-dev-library-"))
    if _copy_dir is None:
        atexit.register(_cleanup)
    else:
        shutil.rmtree(_copy_dir, ignore_errors=True)
    _copy_dir = folder
    target = folder / "master.sqlite"
    shutil.copyfile(source, target)
    wal = Path(str(source) + "-wal")
    if wal.is_file() and not wal.is_symlink():
        shutil.copyfile(wal, Path(str(target) + "-wal"))
    return target


def use_empty_fixture() -> Path | None:
    """Give a build script an empty fixture before it imports app modules.

    ``scripts/release_bundle.py`` and ``scripts/make_dev_library.py``
    import ``server`` or ``tests.fixture`` for constants and helpers. They
    never read a library, so an empty SQLite file stands in. This is not
    an opt-in: the real library stays closed.

    Returns:
        The empty file, or None when a fixture is already set, the run
        opted in, or the build is frozen.
    """
    global _placeholder_dir
    if not guarded() or (app_env.get(FIXTURE, "") or "").strip():
        return None
    folder = Path(tempfile.mkdtemp(prefix="cratecraft-empty-fixture-"))
    if _placeholder_dir is None:
        atexit.register(lambda: shutil.rmtree(folder, ignore_errors=True))
    _placeholder_dir = folder
    path = folder / "master.sqlite"
    conn = sqlite3.connect(path)
    try:
        conn.execute("PRAGMA user_version = 0")
        conn.commit()
    finally:
        conn.close()
    os.environ[app_env.name(FIXTURE)] = str(path)
    return path


def startup_master(live_master: Path) -> Path:
    """Choose the library file this process reads first.

    Args:
        live_master: The usual ``master.sqlite`` for this computer.

    Returns:
        ``live_master`` in a frozen build or with the opt-in. Otherwise a
        fresh copy of the fixture, and ``CRATECRAFT_HOME_SERATO`` points
        at an empty temporary folder when it was not set.

    Raises:
        FixtureMissing: In a guarded run with no fixture, or with a
            fixture inside the real Serato library folder.
    """
    if not guarded():
        return live_master
    source = fixture_source()
    if is_real_library(source, live_master):
        raise FixtureMissing(
            f"CRATECRAFT_FIXTURE_LIBRARY points into the real Serato library ({source}). "
            f"Copy it somewhere else first, or set CRATECRAFT_ALLOW_REAL=1."
        )
    copy = copy_fixture(source)
    if not (app_env.get(HOME_SERATO, "") or "").strip():
        empty = copy.parent / "_Serato_"
        empty.mkdir()
        os.environ[app_env.name(HOME_SERATO)] = str(empty)
    return copy
