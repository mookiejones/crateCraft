"""Build the synthetic fixture library a source run copies (issue #526).

``python3 scripts/make_dev_library.py`` writes ``.dev-library/master.sqlite``
in this checkout from the suite's schema (``tests/fixture.build_database``).
It does not open the live Serato library. ``--force`` replaces an existing
fixture. ``--out PATH`` writes somewhere else; point
``CRATECRAFT_FIXTURE_LIBRARY`` at that file to use it.
"""

from __future__ import annotations

import argparse
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _seed_placeholder(folder: Path) -> Path:
    """Create an empty SQLite file so importing the app has a fixture to copy.

    Args:
        folder: Temporary folder.

    Returns:
        The placeholder path.
    """
    path = folder / "master.sqlite"
    conn = sqlite3.connect(path)
    try:
        conn.execute("PRAGMA user_version = 0")
        conn.commit()
    finally:
        conn.close()
    return path


def main(argv: list[str] | None = None) -> int:
    """Write the fixture library.

    Args:
        argv: Arguments without the program name. None reads ``sys.argv``.

    Returns:
        0 when written, 1 when the file exists and ``--force`` was not given.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / ".dev-library" / "master.sqlite")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args(argv)
    out: Path = args.out.expanduser().absolute()
    if out.exists() and not args.force:
        print(f"{out} already exists. Pass --force to replace it.", file=sys.stderr)
        return 1
    with tempfile.TemporaryDirectory(prefix="cratecraft-make-dev-") as tmp:
        os.environ.pop("CRATECRAFT_ALLOW_REAL", None)
        os.environ.pop("SERATO_LIBRARY_ALLOW_REAL", None)
        os.environ["CRATECRAFT_FIXTURE_LIBRARY"] = str(_seed_placeholder(Path(tmp)))
        # The suite's builder imports the app; the stand-in above is what it copies.
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        import dev_library
        from tests.fixture import build_database

        if dev_library.is_real_library(out, Path(_live_master())):
            print("Refusing to write inside the real Serato library folder.", file=sys.stderr)
            return 1
        out.parent.mkdir(parents=True, exist_ok=True)
        staged = out.with_name(out.name + ".partial")
        staged.unlink(missing_ok=True)
        build_database(staged)
        os.replace(staged, out)
    print(f"Fixture library: {out}")
    return 0


def _live_master() -> str:
    """Return the usual ``master.sqlite`` path without opening it.

    Returns:
        ``library.LIVE_MASTER`` as text.
    """
    import library

    return str(library.LIVE_MASTER)


if __name__ == "__main__":
    raise SystemExit(main())
