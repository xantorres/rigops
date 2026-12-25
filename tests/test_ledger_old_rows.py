from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.support import RIGOPS, path_with_failing_sources

RELEASED_ROW = Path(__file__).parent / "fixtures" / "ledger" / "released-row-v1.json"
OLD_ROW = {**json.loads(RELEASED_ROW.read_text()), "date": "2026-08-01", "label": "old"}
OLD_ROWS = [OLD_ROW, {**OLD_ROW, "date": "2026-08-08",
                      "eit_per_turn": OLD_ROW["eit_per_turn"] + 100}]
OLD_MARKDOWN = (
    "# Token ledger\n\n| date | label | turns | sessions | tool err/100 |\n"
    "|---|---|---|---|---|\n| 2026-08-01 | old | 100 | 4 | 2.5 |\n"
)


class OldLedgerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        self.state = home / "state"
        self.state.mkdir()
        (home / "projects").mkdir()
        config = home / "config.json"
        config.write_text(json.dumps({"transcripts_dir": str(home / "projects")}))
        (self.state / "ledger.jsonl").write_text(
            "".join(json.dumps(row) + "\n" for row in OLD_ROWS))
        (self.state / "ledger.md").write_text(OLD_MARKDOWN)
        self.env = {**os.environ, "HOME": str(home), "RIGOPS_STATE_DIR": str(self.state),
                    "RIGOPS_CONFIG": str(config),
                    "PATH": path_with_failing_sources(os.environ["PATH"])}

    def run_ledger(self, *args: str) -> str:
        proc = subprocess.run(
            [*RIGOPS, "ledger", *args], capture_output=True, text=True, check=False,
            env=self.env, stdin=subprocess.DEVNULL, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc.stdout

    def test_rows_written_before_the_outcome_columns_load_and_show(self):
        shown = json.loads(self.run_ledger("write", "--show", "--json"))

        self.assertEqual((shown["rows"], shown["skipped"]), (OLD_ROWS, 0))
        self.assertEqual(self.run_ledger("write", "--show"), OLD_MARKDOWN)

    def test_old_rows_diff(self):
        diff = json.loads(self.run_ledger("diff", "--json"))

        self.assertEqual(diff["skipped"], 0)
        self.assertEqual(diff["deltas"]["eit_per_turn"]["delta"], 100)
        self.assertNotIn("list_usd", diff["deltas"])

    def test_a_new_row_beside_old_ones_leaves_their_new_columns_blank(self):
        ledger = self.state / "ledger.jsonl"
        before = ledger.read_bytes()

        self.run_ledger("write", "--at", "2026-08-15")

        after = ledger.read_bytes()
        self.assertTrue(after.startswith(before))
        self.assertGreater(len(after), len(before))
        table = self.run_ledger("write", "--show").splitlines()
        (old,) = [line for line in table if line.startswith("| 2026-08-01 ")]
        self.assertTrue(old.endswith("| - | - | - | - | - |"), old)
        self.assertEqual(self.run_ledger("diff").splitlines()[0],
                         "ledger diff: 2026-08-08 -> 2026-08-15")


if __name__ == "__main__":
    unittest.main()
