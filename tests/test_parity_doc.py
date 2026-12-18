"""Internal feature matrix (#531).

The note orders work after gig readiness. It stays out of the DJ site.
"""

from __future__ import annotations

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NOTE = ROOT / "docs" / "PARITY.md"


class ParityDocTests(unittest.TestCase):
    def test_matrix_orders_gig_readiness_before_open_rows(self) -> None:
        text = NOTE.read_text(encoding="utf-8")
        work_order, matrix = text.split("## Matrix", 1)
        self.assertIn("gig readiness", work_order)
        self.assertIn("v2.1", work_order)
        self.assertIn("| Feature | crateCraft status | Issue |", matrix)
        for issue in ("#402", "#403", "#413"):
            self.assertIn(issue, matrix)
        self.assertNotIn("cole-hackman", text)
        self.assertNotIn("GPL-3.0", text)

    def test_matrix_is_linked_and_kept_out_of_the_user_guide(self) -> None:
        agents = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("`docs/PARITY.md`", agents)
        self.assertEqual(agents, (ROOT / "CLAUDE.md").read_text(encoding="utf-8"))
        self.assertIn(
            "`docs/PARITY.md`",
            (ROOT / "docs" / "architecture.md").read_text(encoding="utf-8"),
        )
        self.assertIn(
            "`docs/PARITY.md`",
            (ROOT / "docs" / "serato-library-tools.md").read_text(encoding="utf-8"),
        )
        excluded = (
            (ROOT / "docs" / "mkdocs.yml")
            .read_text(encoding="utf-8")
            .split("exclude_docs: |", 1)[1]
            .split("\n\n", 1)[0]
        )
        self.assertIn("  PARITY.md", excluded.splitlines())
        nav = (ROOT / "docs" / "mkdocs.yml").read_text(encoding="utf-8").split("nav:", 1)[1]
        self.assertNotIn("PARITY.md", nav)


if __name__ == "__main__":
    unittest.main()
