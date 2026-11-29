from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from rigops import levers

from tests.support import cli_argv, no_external_sources

DAY = dt.date(2026, 9, 10)


def _turn(msg_id, ts, session, model, tokens):
    return {
        "type": "assistant", "timestamp": ts, "sessionId": session,
        "message": {
            "id": msg_id, "model": model,
            "usage": {"input_tokens": tokens, "cache_creation_input_tokens": 0,
                      "cache_read_input_tokens": 0, "output_tokens": 1},
            "content": [],
        },
    }


def _write(path: Path, rows) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))


def build_fixture(root: Path) -> None:
    sess = root / "proj-a" / "sess-1"
    _write(root / "proj-a" / "sess-1.jsonl", [
        _turn("m1", "2026-09-08T10:00:00Z", "sess-1", "claude-opus-4", 1000),
    ])
    subs = sess / "subagents"
    for name, agent, model, tokens in (
        ("agent-a1", "verifier", "claude-opus-4", 4000),
        ("agent-a2", "verifier", "claude-opus-4", 2000),
        ("agent-b1", "sonnet-worker", "claude-sonnet-4", 3000),
        ("agent-c1", "scout", "claude-haiku-4", 500),
    ):
        _write(subs / f"{name}.jsonl", [_turn(f"{name}-m", "2026-09-08T10:05:00Z", "sess-1",
                                              model, tokens)])
        (subs / f"{name}.meta.json").write_text(json.dumps({"agentType": agent}))
    _write(subs / "agent-d1.jsonl", [_turn("d1", "2026-09-08T10:06:00Z", "sess-1",
                                           "claude-sonnet-4", 100)])


def run_eit(root: Path, *args) -> dict:
    env = {**os.environ, "RIGOPS_STATE_DIR": str(root / "state"),
           "RIGOPS_CONFIG": str(root / "config.json")}
    proc = subprocess.run(
        [*cli_argv("eit"), "--dir", str(root / "transcripts"), "--since", "2026-09-01",
         "--until", "2026-09-10", "--json", *args],
        env=env, capture_output=True, text=True, check=False,
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


class SubagentAgentSplitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        build_fixture(self.root / "transcripts")
        no_external_sources(self)

    def test_split_names_agent_type_and_model_family(self):
        report = run_eit(self.root, "--subagents", "--by", "agent")
        groups = {g["key"]: g for g in report["top_groups"]}
        self.assertEqual(set(groups), {"verifier", "sonnet-worker", "scout", "unknown"})
        self.assertEqual(groups["verifier"]["turns"], 2)
        self.assertEqual(groups["verifier"]["eit_by_model"], {"opus": 6000.0})
        self.assertEqual(groups["sonnet-worker"]["eit_by_model"], {"sonnet": 3000.0})

    def test_subagents_flag_excludes_main_turns(self):
        report = run_eit(self.root, "--subagents", "--by", "agent")
        self.assertEqual(report["turns"], 5)

    def test_split_sums_to_ledger_subagent_cheap_share(self):
        report = run_eit(self.root, "--subagents", "--by", "agent")
        total = sum(g["eit"] for g in report["top_groups"])
        cheap = sum(
            v for g in report["top_groups"] for fam, v in g["eit_by_model"].items()
            if fam in levers.CHEAP_MODELS
        )
        self.assertEqual(total, report["eit_total"])
        row = levers.build_row(DAY, "", cfg={"transcripts_dir": str(self.root / "transcripts")},
                               transcripts_dir=self.root / "transcripts")
        self.assertEqual(round(cheap / total * 100, 1), row["subagent_cheap_eit_pct"])
        self.assertEqual(report["cheap_eit_pct"], row["subagent_cheap_eit_pct"])

    def test_by_agent_without_flag_labels_main_turns(self):
        report = run_eit(self.root, "--by", "agent")
        keys = {g["key"] for g in report["top_groups"]}
        self.assertIn("main", keys)


if __name__ == "__main__":
    unittest.main()
