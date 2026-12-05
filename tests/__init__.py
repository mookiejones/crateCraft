"""Tests for the Serato library page.

The suite never opens the live Serato database. Each library test points
library.MASTER at a temporary file. Settings and logs are pointed at a
temporary directory so a run does not read or write the machine's
crateCraft config. The older-library folder (``~/Music/_Serato_``) is
pointed at an empty temporary folder too.
"""

from __future__ import annotations

import atexit
import os
import plistlib
import shutil
import sqlite3
import tempfile
from pathlib import Path

_ISOLATION = Path(tempfile.mkdtemp(prefix="serato-library-tests-"))
os.environ["CRATECRAFT_CONFIG_DIR"] = str(_ISOLATION / "config")
os.environ["CRATECRAFT_LOG_DIR"] = str(_ISOLATION / "logs")
# An empty stand-in for ~/Music/_Serato_, so an older library on the host is not read.
os.environ["CRATECRAFT_HOME_SERATO"] = str(_ISOLATION / "_Serato_")
# A known Serato 4 build so writes are allowed. An unknown version blocks.
_VERSION_PLIST = _ISOLATION / "SeratoVersion.plist"
with _VERSION_PLIST.open("wb") as _handle:
    plistlib.dump(
        {"CFBundleShortVersionString": "4.1.0", "CFBundleVersion": "4.1.0.1"},
        _handle,
    )
os.environ["CRATECRAFT_APP_INFO"] = str(_VERSION_PLIST)
# A source run copies a fixture library instead of opening the live one
# (#526). The suite's fixture is an empty SQLite file; each library test
# then points library.MASTER at its own temporary database. The opt-in is
# cleared so a developer shell that set it cannot reach the suite.
os.environ.pop("CRATECRAFT_ALLOW_REAL", None)
os.environ.pop("SERATO_LIBRARY_ALLOW_REAL", None)
_FIXTURE_LIBRARY = _ISOLATION / "fixture-library" / "master.sqlite"
_FIXTURE_LIBRARY.parent.mkdir()
_seed = sqlite3.connect(_FIXTURE_LIBRARY)
try:
    _seed.execute("PRAGMA user_version = 0")
    _seed.execute("CREATE TABLE IF NOT EXISTS serato (revision INTEGER)")
    _seed.commit()
finally:
    _seed.close()
os.environ["CRATECRAFT_FIXTURE_LIBRARY"] = str(_FIXTURE_LIBRARY)


def _cleanup_isolation() -> None:
    """Close the log file, then delete the temporary settings directory.

    A rotating handler keeps the log open. Windows refuses to remove
    that file until the handler is closed. Errors during cleanup are
    ignored so a test failure is not replaced by a cleanup error.
    """
    try:
        import app_log

        app_log.close_files()
    except Exception:
        pass
    shutil.rmtree(_ISOLATION, True)


atexit.register(_cleanup_isolation)
