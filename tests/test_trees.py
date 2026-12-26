from __future__ import annotations

import datetime as dt
import json
import unittest
from pathlib import Path

from rigops import levers, trees

from tests.support import no_external_sources

FIXTURE_TRANSCRIPTS = Path(__file__).resolve().parent / "fixtures" / "transcripts"
OPUS_RATES = {"input": 4, "cache_write": 5, "cache_write_1h": 8, "cache_read": 0.2, "output": 20}

T0 = dt.datetime(2026, 9, 8, 10, 0, tzinfo=dt.timezone.utc)


def _turn(session: str, tokens: int, sub: str | None = None, minute: int = 0,
          agent: str | None = None) -> dict:
    return {
        "session": session, "path": _path(session, sub), "ts": T0 + dt.timedelta(minutes=minute),
        "input": tokens, "cache_creation": 0, "cache_read": 0, "agent": agent,
    }


def _path(session: str, sub: str | None = None) -> str:
    return f"/t/proj/{session}/subagents/{sub}.jsonl" if sub else f"/t/proj/{session}.jsonl"


def _read_at(session: str, file: str, minute: int, sub: str | None = None) -> trees.Read:
    return trees.Read(T0 + dt.timedelta(minutes=minute), _path(session, sub), session, file)


class TreeFieldsTests(unittest.TestCase):
    def test_empty_window_has_no_values(self):
        self.assertEqual(
            trees.tree_fields([]), {"tree_top10_eit_pct": None, "tree_launches_p90": None}
        )

    def test_top10_share_counts_a_session_with_its_subagents_as_one_tree(self):
        big = [_turn("s-big", 500), _turn("s-big", 1500, sub="agent-a")]
        small = [_turn(f"s-{i}", 100) for i in range(11)]

        fields = trees.tree_fields(big + small)

        # 2000 for the big tree plus nine of the 100-token trees, over 3100.
        self.assertEqual(fields["tree_top10_eit_pct"], 93.5)

    def test_launches_p90_is_over_trees_that_launched_a_subagent(self):
        turns = [_turn("s-none", 100)]
        for n in range(1, 12):
            turns += [_turn(f"s-{n}", 10, sub=f"agent-{k}") for k in range(n)]
            turns.append(_turn(f"s-{n}", 10, sub="agent-0", minute=1))

        self.assertEqual(trees.tree_fields(turns)["tree_launches_p90"], 10)

    def test_launches_p90_is_empty_when_nothing_was_launched(self):
        self.assertIsNone(trees.tree_fields([_turn("s-1", 100)])["tree_launches_p90"])


class RereadFieldsTests(unittest.TestCase):
    def test_no_launch_that_read_files_gives_no_value(self):
        turns = [_turn("s-1", 10), _turn("s-1", 10, sub="agent-a", minute=1)]

        self.assertEqual(
            trees.reread_fields(turns, [_read_at("s-1", "/repo/a.py", 2)]),
            {"subagent_reread_pct": None, "subagent_reread_pct_by_agent": {}},
        )

    def test_counts_launches_whose_files_the_parent_reads_afterwards(self):
        turns = [
            _turn("s-1", 10, minute=0),
            _turn("s-1", 10, sub="agent-a", minute=1, agent="scout"),
            _turn("s-1", 10, sub="agent-b", minute=1, agent="scout"),
            _turn("s-1", 10, sub="agent-c", minute=1, agent="worker"),
            _turn("s-1", 10, sub="agent-d", minute=1, agent="worker"),
            _turn("s-1", 10, minute=5),
            _turn("s-2", 10, minute=6),
        ]
        reads = [
            _read_at("s-1", "/repo/early.py", 0),
            _read_at("s-1", "/repo/a.py", 1, sub="agent-a"),
            _read_at("s-1", "/repo/early.py", 1, sub="agent-b"),
            _read_at("s-1", "/repo/c.py", 1, sub="agent-c"),
            _read_at("s-1", "/repo/a.py", 5),
            _read_at("s-2", "/repo/c.py", 6),
        ]

        fields = trees.reread_fields(turns, reads)

        # Three launches read files; only agent-a's file comes back in its own parent.
        self.assertEqual(fields["subagent_reread_pct"], 33.3)
        self.assertEqual(
            fields["subagent_reread_pct_by_agent"], {"scout": 50.0, "worker": 0.0}
        )

    def test_parent_read_before_the_launch_ended_is_not_a_reread(self):
        turns = [
            _turn("s-1", 10, sub="agent-a", minute=1, agent="scout"),
            _turn("s-1", 10, minute=2),
            _turn("s-1", 10, sub="agent-a", minute=3, agent="scout"),
        ]
        reads = [
            _read_at("s-1", "/repo/a.py", 1, sub="agent-a"),
            _read_at("s-1", "/repo/a.py", 2),
        ]

        self.assertEqual(trees.reread_fields(turns, reads)["subagent_reread_pct"], 0.0)


def _line(minute: int, blocks: list, kind: str = "assistant") -> str:
    stamp = (T0 + dt.timedelta(minutes=minute)).isoformat()
    return json.dumps({
        "type": kind, "timestamp": stamp, "sessionId": "s-1", "message": {"content": blocks},
    })


def _read(file: str) -> dict:
    return {"type": "tool_use", "name": "Read", "input": {"file_path": file}}


class ReadsInFileTests(unittest.TestCase):
    PATH = "/t/proj/s-1.jsonl"

    def _files(self, lines: list, since_minute: int = 0, until_minute: int = 60) -> list:
        since, until = (T0 + dt.timedelta(minutes=m) for m in (since_minute, until_minute))
        return [r.file for r in trees.reads_in_file(self.PATH, since, until, lines)]

    def test_lists_the_files_read_calls_named(self):
        lines = [
            _line(0, [_read("/repo/a.py")]),
            _line(1, [_read("/repo/b.py"),
                      {"type": "tool_use", "name": "Bash", "input": {"command": "cat file_path"}}]),
            _line(2, [{"type": "text", "text": "no file_path here"}]),
        ]

        self.assertEqual(self._files(lines), ["/repo/a.py", "/repo/b.py"])

    def test_a_read_call_whose_input_is_not_an_object_is_skipped(self):
        lines = [
            _line(0, [dict(type="tool_use", name="Read", input="file_path")]),
            _line(1, [_read("/repo/b.py")]),
        ]

        self.assertEqual(self._files(lines), ["/repo/b.py"])

    def test_a_line_whose_message_is_not_an_object_is_skipped(self):
        stamp = T0.isoformat()
        lines = [
            json.dumps(dict(type="assistant", timestamp=stamp, message="file_path")),
            json.dumps(dict(type="assistant", timestamp=stamp, sessionId=["s-1"],
                            message=dict(content=[_read("/repo/a.py")]))),
            _line(1, [_read("/repo/b.py")]),
        ]

        self.assertEqual(self._files(lines), ["/repo/b.py"])

    def test_each_read_carries_its_time_transcript_and_session(self):
        found = trees.reads_in_file(
            self.PATH, T0, T0 + dt.timedelta(hours=1), [_line(3, [_read("/repo/a.py")])]
        )

        self.assertEqual(
            found, [trees.Read(T0 + dt.timedelta(minutes=3), self.PATH, "s-1", "/repo/a.py")]
        )

    def test_reads_outside_the_window_are_left_out(self):
        lines = [_line(m, [_read(f"/repo/{m}.py")]) for m in (0, 5, 10)]

        self.assertEqual(self._files(lines, since_minute=5, until_minute=10), ["/repo/5.py"])

    def test_tool_results_and_broken_lines_are_skipped(self):
        lines = [
            _line(0, [_read("/repo/a.py")], kind="user"),
            '{"file_path": broken',
            _line(1, [_read("/repo/b.py")]),
        ]

        self.assertEqual(self._files(lines), ["/repo/b.py"])


class LedgerRowTests(unittest.TestCase):
    def setUp(self):
        no_external_sources(self)

    def _row(self, ledger_cfg: dict) -> dict:
        cfg = {"transcripts_dir": str(FIXTURE_TRANSCRIPTS), "fixed_tax": {"paths": [], "globs": []},
               "ledger": {"watch_projects": {}, **ledger_cfg}}
        return levers.build_row(
            dt.date(2026, 8, 15), "", cfg=cfg, transcripts_dir=FIXTURE_TRANSCRIPTS
        )

    def test_row_carries_tree_compaction_and_reread_columns(self):
        row = self._row({})

        # Two sessions in the window; one of them launched the single subagent.
        self.assertEqual(row["tree_top10_eit_pct"], 100.0)
        self.assertEqual(row["tree_launches_p90"], 1)
        # Three main-thread tool calls (Read, Write, Agent) and no compaction.
        self.assertEqual(row["compactions_per_1k_calls"], 0.0)
        self.assertIsNone(row["subagent_reread_pct"])
        self.assertIsNone(row["list_usd"])

    def test_row_prices_the_window_when_rates_are_configured(self):
        row = self._row({"list_prices": {"opus": OPUS_RATES}})

        # Opus turns: 312,000 input and 101 output tokens. The other 2,225 of 314,225 EIT
        # belong to models without a rate.
        self.assertEqual(row["list_usd"], 1.25)
        self.assertEqual(row["list_usd_unpriced_eit_pct"], 0.7)

    def test_markdown_table_shows_the_new_columns(self):
        keys = [key for key, _ in levers.md_columns({})]

        for key in ("tree_top10_eit_pct", "tree_launches_p90", "compactions_per_1k_calls",
                    "subagent_reread_pct", "list_usd"):
            self.assertIn(key, keys)


if __name__ == "__main__":
    unittest.main()
