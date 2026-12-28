"""OneLibrary research note (#542).

The note is research only. These checks keep it linked and keep the code from
quietly growing a OneLibrary writer before real captures exist.
"""

from __future__ import annotations

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NOTE = ROOT / "docs" / "onelibrary.md"
READ_ONLY_MENTIONS = {
    "stale_stick.py",
    "stick_health.py",
    "stick_rekordbox.py",
    "usb_playlist_drift.py",
    "stick_import.py",
    # Byte-copies an existing stick file. Does not encrypt or invent rows.
    "stick_clone.py",
}


class OneLibraryNoteTests(unittest.TestCase):
    def test_note_names_layout_refusals_and_blockers(self) -> None:
        text = NOTE.read_text(encoding="utf-8")
        for heading in ("## Layout as reported", "## What crateCraft could write later", "## What crateCraft refuses", "## Blocked on"):
            self.assertIn(heading, text)
        self.assertIn("PIONEER/rekordbox/exportLibrary.db", text)
        self.assertIn("SQLCipher 4", text)
        self.assertIn("crateCraft does not write OneLibrary today", text)

    def test_note_is_linked_and_kept_out_of_the_user_guide(self) -> None:
        agents = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("`docs/onelibrary.md`", agents)
        self.assertEqual(agents, (ROOT / "CLAUDE.md").read_text(encoding="utf-8"))
        self.assertIn("`docs/onelibrary.md`", (ROOT / "docs" / "architecture.md").read_text(encoding="utf-8"))
        excluded = (ROOT / "docs" / "mkdocs.yml").read_text(encoding="utf-8").split("exclude_docs: |", 1)[1].split("\n\n", 1)[0]
        self.assertIn("  onelibrary.md", excluded.splitlines())

    def test_no_python_module_writes_onelibrary(self) -> None:
        offenders = []
        for path in ROOT.glob("*.py"):
            text = path.read_text(encoding="utf-8")
            if "sqlcipher" in text.lower():
                offenders.append(path.name)
            # Read-only checks may name the file. stick_clone.py may copy
            # an existing file byte for byte. Nothing else may touch it.
            if "exportLibrary.db" in text and path.name not in READ_ONLY_MENTIONS:
                offenders.append(path.name)
        self.assertEqual(offenders, [])
        requirements = (ROOT / "requirements.txt").read_text(encoding="utf-8").lower()
        self.assertNotIn("sqlcipher", requirements)


if __name__ == "__main__":
    unittest.main()
