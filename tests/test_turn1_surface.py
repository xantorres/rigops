"""A ledger row records a typical session start per surface."""
from __future__ import annotations

import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path

from rigops import levers, starts

from tests.support import no_external_sources

DAY = dt.date(2026, 9, 10)
P50_KEYS = ("turn1_p50_desktop", "turn1_p50_cli", "turn1_p50_headless")


def first(surface, tokens=0, cache_creation=0, cache_read=0):
    return {"surface": surface, "input": tokens, "cache_creation": cache_creation,
            "cache_read": cache_read}


def _line(msg_id, ts, session, entrypoint, tokens):
    return {
        "type": "assistant", "timestamp": ts, "sessionId": session, "entrypoint": entrypoint,
        "message": {
            "id": msg_id, "model": "claude-opus-4",
            "usage": {"input_tokens": tokens, "cache_creation_input_tokens": 0,
                      "cache_read_input_tokens": 0, "output_tokens": 0},
            "content": [],
        },
    }


def _write(path: Path, rows) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))


class Turn1FieldsTests(unittest.TestCase):
    def test_each_surface_gets_the_median_first_turn_context(self):
        fields = starts.turn1_fields([
            first("desktop", 50_000), first("desktop", 60_000), first("desktop", 70_000),
            first("cli", 30_000), first("cli", 32_000),
            first("headless", 26_000),
        ])

        self.assertEqual([fields[key] for key in P50_KEYS], [60_000, 31_000, 26_000])
        self.assertEqual(fields["turn1_sessions_by_surface"],
                         {"desktop": 3, "cli": 2, "headless": 1})

    def test_context_is_input_plus_cache_creation_plus_cache_read(self):
        fields = starts.turn1_fields([first("cli", 10, 20_000, 30_000)])

        self.assertEqual(fields["turn1_p50_cli"], 50_010)

    def test_a_session_that_started_with_no_context_is_left_out(self):
        fields = starts.turn1_fields(
            [first("desktop", 0), first("desktop", 60_000), first("desktop", 62_000)])

        self.assertEqual(fields["turn1_p50_desktop"], 61_000)
        self.assertEqual(fields["turn1_sessions_by_surface"]["desktop"], 2)

    def test_a_surface_without_sessions_is_empty(self):
        fields = starts.turn1_fields([first("desktop", 60_000)])

        self.assertEqual((fields["turn1_p50_cli"], fields["turn1_p50_headless"]), (None, None))
        self.assertEqual(fields["turn1_sessions_by_surface"],
                         {"desktop": 1, "cli": 0, "headless": 0})

    def test_other_surfaces_feed_no_column(self):
        fields = starts.turn1_fields([first("unknown", 99_000), first("vscode", 88_000)])

        self.assertEqual(set(fields), {*P50_KEYS, "turn1_sessions_by_surface"})
        self.assertEqual([fields[key] for key in P50_KEYS], [None, None, None])


class LedgerRowTests(unittest.TestCase):
    def setUp(self):
        no_external_sources(self)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "transcripts"
        project = self.root / "proj-a"
        _write(project / "desk-1.jsonl", [
            _line("a1", "2026-09-08T10:00:00Z", "desk-1", "claude-desktop", 61_000),
            _line("a2", "2026-09-08T10:05:00Z", "desk-1", "claude-desktop", 90_000),
        ])
        _write(project / "desk-1" / "subagents" / "agent-x.jsonl", [
            _line("x1", "2026-09-08T09:59:00Z", "desk-1", "claude-desktop", 5_000),
        ])
        _write(project / "desk-0.jsonl", [
            _line("b1", "2026-09-08T11:00:00Z", "desk-0", "claude-desktop", 0),
            _line("b2", "2026-09-08T11:05:00Z", "desk-0", "claude-desktop", 80_000),
        ])
        _write(project / "old-1.jsonl", [
            _line("c1", "2026-08-20T10:00:00Z", "old-1", "claude-desktop", 10_000),
            _line("c2", "2026-09-08T12:00:00Z", "old-1", "claude-desktop", 200_000),
        ])
        _write(project / "cli-1.jsonl", [
            _line("d1", "2026-09-08T10:00:00Z", "cli-1", "cli", 31_000),
        ])
        _write(project / "head-1.jsonl", [
            _line("e1", "2026-09-08T10:00:00Z", "head-1", "sdk-cli", 26_000),
        ])

    def row(self) -> dict:
        cfg = {"transcripts_dir": str(self.root), "fixed_tax": {"paths": [], "globs": []},
               "ledger": {"watch_projects": {}}}
        return levers.build_row(DAY, "", cfg=cfg, transcripts_dir=self.root)

    def test_row_carries_turn_1_per_surface_from_sessions_started_in_the_window(self):
        row = self.row()

        # desk-0 started on a turn with no context and old-1 started before the window, so
        # desk-1's first main-thread turn is the only desktop start.
        self.assertEqual([row[key] for key in P50_KEYS], [61_000, 31_000, 26_000])
        self.assertEqual(row["turn1_sessions_by_surface"],
                         {"desktop": 1, "cli": 1, "headless": 1})

    def test_markdown_table_shows_a_column_per_surface_after_the_overall_turn_1(self):
        columns = levers.md_columns({})
        keys = [key for key, _ in columns]

        at = keys.index("turn1_p50")
        self.assertEqual(tuple(keys[at + 1:at + 4]), P50_KEYS)
        self.assertEqual([label for key, label in columns if key in P50_KEYS],
                         ["desktop turn-1 p50", "cli turn-1 p50", "headless turn-1 p50"])

    def test_markdown_row_renders_the_surface_columns_in_thousands(self):
        table = levers.render_markdown([self.row()], {})

        header, _, cells = (
            [cell.strip() for cell in line.strip("|").split("|")]
            for line in table.splitlines() if line.startswith("|"))
        shown = dict(zip(header, cells))
        self.assertEqual(
            (shown["desktop turn-1 p50"], shown["cli turn-1 p50"], shown["headless turn-1 p50"]),
            ("61.0k", "31.0k", "26.0k"))


if __name__ == "__main__":
    unittest.main()
