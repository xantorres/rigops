from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.support import RIGOPS, path_with_failing_sources

OLD_ROW = {
    "version": 1, "metric_defs": {"corrections": 2}, "date": "2026-08-01", "label": "old",
    "window": {"since": "2026-07-25T00:00:00+00:00", "until": "2026-08-01T00:00:00+00:00",
               "days": 7},
    "turns": 100, "window_empty": False, "lines_seen": 200, "lines_parsed": 200, "sessions": 4,
    "eit_total": 500000, "eit_per_turn": 5000, "eit_per_turn_30d": 5000, "out_per_turn": 300,
    "text_per_prompt": 120, "ctx_p50": 60000, "ctx_mean": 61000, "over300k_pct": 0.0,
    "cache_hit_pct": 92.5, "turn1_p10": 20000, "turn1_p50": 24000, "agent_per_100": 4.5,
    "cheap_model_eit_pct": 10.0, "subagent_cheap_eit_pct": 50.0,
    "eit_pct_by_model": {"opus": 90.0, "sonnet": 10.0}, "denials": 1, "denials_headless": 0,
    "corrections": 4, "tier3_breaches": 0, "tool_err_per_100": 2.5, "cost_by_surface": {},
    "fixed_tax_b": 12000, "rebuild_eit_pct": 0.0, "sources": {"ccusage": None},
}
OLD_ROWS = [OLD_ROW, {**OLD_ROW, "date": "2026-08-08", "eit_per_turn": 5100}]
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
        self.run_ledger("write", "--at", "2026-08-15")

        table = self.run_ledger("write", "--show").splitlines()
        (old,) = [line for line in table if line.startswith("| 2026-08-01 ")]
        self.assertTrue(old.endswith("| - | - | - | - | - |"), old)
        self.assertEqual(self.run_ledger("diff").splitlines()[0],
                         "ledger diff: 2026-08-08 -> 2026-08-15")


if __name__ == "__main__":
    unittest.main()
