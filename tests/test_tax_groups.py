from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from rigops import starts

from tests.support import cli_argv, no_external_sources
from tests.test_starts import (
    BUILTIN_TOOLS,
    call_row,
    entry_row,
    make_tree,
    shape_row,
    write_session,
)


class GroupsViewTests(unittest.TestCase):
    def setUp(self):
        no_external_sources(self)

    def _run(self, root: Path, *args) -> subprocess.CompletedProcess:
        env = {**os.environ, "RIGOPS_CONFIG": str(root / "absent.json")}
        return subprocess.run(
            [*cli_argv("tax"), "--dir", str(root), *args],
            env=env, capture_output=True, text=True,
        )

    def test_every_loaded_group_listed_with_lifetime_and_recent_calls(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_tree(tmp)
            result = self._run(root, "--groups", "--since", "2026-08-10", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        rows = {r["group"]: r for r in payload["groups"]}
        self.assertEqual(set(rows), {"builtin", "mcp__acme-docs"})
        self.assertEqual((rows["builtin"]["calls"], rows["builtin"]["calls_recent"]), (3, 2))
        self.assertEqual((rows["mcp__acme-docs"]["calls"], rows["mcp__acme-docs"]["calls_recent"]),
                         (1, 1))
        self.assertEqual(rows["mcp__acme-docs"]["tools"], 2)
        self.assertGreater(rows["mcp__acme-docs"]["chars_p50"], 0)

    def test_called_group_that_never_loaded_still_listed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_session(root, "-Users-alice-app", "s1", [
                entry_row("cli", "2026-08-12T09:00:00Z"),
                shape_row("s1", "2026-08-12T09:00:01Z", BUILTIN_TOOLS),
                call_row("s1", "2026-08-12T09:05:00Z", "mcp__ghost__ping", "Read"),
            ])
            result = self._run(root, "--groups", "--since", "2026-08-10", "--json")
        rows = {r["group"]: r for r in json.loads(result.stdout)["groups"]}
        self.assertEqual(rows["mcp__ghost"]["starts"], 0)
        self.assertEqual(rows["mcp__ghost"]["calls"], 1)

    def test_text_view_prints_one_row_per_group(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_tree(tmp)
            result = self._run(root, "--groups", "--since", "2026-08-10")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("mcp__acme-docs", result.stdout)
        self.assertIn("builtin", result.stdout)
        self.assertIn("calls", result.stdout)

    def test_group_report_is_pure(self):
        found = []
        report = starts.group_report(found, starts.Counter(), starts.Counter())
        self.assertEqual(report, [])


if __name__ == "__main__":
    unittest.main()
