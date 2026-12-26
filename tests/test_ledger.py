from __future__ import annotations

import contextlib
import datetime as dt
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from rigops import cost, levers, state
from rigops.cli import ledger as ledger_cli

from tests.support import cli_argv, no_external_sources, path_with_failing_sources

REPO_ROOT = Path(__file__).resolve().parent.parent
FIXTURE_TRANSCRIPTS = Path(__file__).resolve().parent / "fixtures" / "transcripts"
FIXTURE_FIXED_TAX = Path(__file__).resolve().parent / "fixtures" / "fixed_tax"

ROW_DATE = dt.date(2026, 8, 15)


def _cfg_dict() -> dict:
    return {
        "transcripts_dir": str(FIXTURE_TRANSCRIPTS),
        "ledger": {"watch_projects": {"beta": "proj-beta"}},
        "fixed_tax": {
            "paths": [str(FIXTURE_FIXED_TAX / "explicit.md")],
            "globs": [str(FIXTURE_FIXED_TAX / "globbed" / "*.md")],
        },
    }


class EnvIsolatedTestCase(unittest.TestCase):
    def setUp(self):
        self._env = dict(os.environ)
        no_external_sources(self)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)

    def _isolate_env(self, tmp: str) -> None:
        os.environ["RIGOPS_STATE_DIR"] = str(Path(tmp) / "state")
        os.environ["RIGOPS_CONFIG"] = str(Path(tmp) / "config.json")


class BuildRowTests(EnvIsolatedTestCase):
    def test_row_assembly_against_fixture(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._isolate_env(tmp)
            row = levers.build_row(
                ROW_DATE, "test-label", cfg=_cfg_dict(), transcripts_dir=FIXTURE_TRANSCRIPTS
            )

            # msg-1 (deduped) + msg-agent + msg-beta are main turns; the subagents/
            # file adds msg-sub and msg-big (a >300k-ctx turn) to the window total
            # but neither counts toward session/agent stats.
            self.assertEqual(row["turns"], 5)
            self.assertEqual(row["sessions"], 2)
            self.assertEqual(row["eit_per_turn"], 62845)
            self.assertEqual(row["ctx_p50"], 1700)
            self.assertEqual(row["out_per_turn"], 84)
            # 60 main-thread text chars over 3 prompts; subagent text never reaches a human.
            self.assertEqual(row["text_per_prompt"], 20)
            self.assertEqual(row["cache_hit_pct"], 0.2)
            self.assertEqual(row["over300k_pct"], 98.7)
            self.assertEqual(row["agent_per_100"], 33.33)
            self.assertEqual(row["cheap_model_eit_pct"], 0.7)
            # subagents/sub-a.jsonl has a sonnet turn (cheap) and an opus turn;
            # this share is over those two turns only, not the whole window.
            self.assertEqual(row["subagent_cheap_eit_pct"], 0.1)
            self.assertEqual(row["turn1_p10"], 710)
            self.assertEqual(row["turn1_p50"], 1150)
            self.assertEqual(row["turn1_beta"], 600)
            self.assertEqual(row["turn1_beta_p50"], 600)
            self.assertEqual(row["sessions_beta"], 1)
            self.assertEqual(row["denials"], 2)
            self.assertEqual(row["denials_headless"], 0)
            self.assertEqual(row["corrections"], 2)
            self.assertEqual(row["tier3_breaches"], 0)
            self.assertEqual(row["tool_err_per_100"], 100.0)

            explicit_size = (FIXTURE_FIXED_TAX / "explicit.md").stat().st_size
            plain_size = (FIXTURE_FIXED_TAX / "globbed" / "plain.md").stat().st_size
            self.assertEqual(row["fixed_tax_b"], explicit_size + plain_size)

    def test_subagent_cheap_eit_pct_none_without_subagent_turns(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._isolate_env(tmp)
            transcripts_dir = Path(tmp) / "transcripts"
            session_dir = transcripts_dir / "proj-solo"
            session_dir.mkdir(parents=True)
            (session_dir / "session-solo.jsonl").write_text(
                json.dumps({
                    "type": "assistant", "timestamp": "2026-08-11T12:00:00Z",
                    "sessionId": "sess-solo",
                    "message": {
                        "id": "msg-solo", "model": "fixture-model",
                        "usage": {
                            "input_tokens": 1000, "cache_creation_input_tokens": 0,
                            "cache_read_input_tokens": 0, "output_tokens": 10,
                        },
                        "content": [],
                    },
                }) + "\n"
            )
            cfg = {
                "transcripts_dir": str(transcripts_dir),
                "ledger": {"watch_projects": {}},
                "fixed_tax": {"paths": [], "globs": []},
            }
            row = levers.build_row(ROW_DATE, "", cfg=cfg, transcripts_dir=transcripts_dir)
            self.assertIsNone(row["subagent_cheap_eit_pct"])

    def test_empty_watch_projects_skips_per_project_columns(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._isolate_env(tmp)
            cfg = {
                "transcripts_dir": str(FIXTURE_TRANSCRIPTS),
                "ledger": {"watch_projects": {}},
                "fixed_tax": {"paths": [], "globs": []},
            }
            row = levers.build_row(ROW_DATE, "", cfg=cfg, transcripts_dir=FIXTURE_TRANSCRIPTS)
            self.assertNotIn("turn1_beta", row)
            self.assertIsNone(row["fixed_tax_b"])


def _run_ledger(args: list, env: dict) -> subprocess.CompletedProcess:
    return subprocess.run(
        [*cli_argv("ledger"), *args],
        env={**env, "PATH": path_with_failing_sources(env.get("PATH", ""))},
        capture_output=True, text=True, check=False,
    )


def _second_writer_lands_mid_write(first, second):
    """Run `first`, letting `second` write the same file between first's
    temp write and its swap into place, as a second concurrent run would."""
    real_replace = os.replace
    landed = []

    def replace(src, dst):
        if not landed:
            landed.append(True)
            second()
        return real_replace(src, dst)

    with mock.patch("os.replace", side_effect=replace):
        first()


class RewriteConcurrencyTests(unittest.TestCase):
    def test_two_runs_rewriting_one_ledger_both_finish(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ledger.jsonl"
            _second_writer_lands_mid_write(
                lambda: ledger_cli._rewrite_jsonl(path, [{"run": "first"}]),
                lambda: ledger_cli._rewrite_jsonl(path, [{"run": "second"}]),
            )
            self.assertEqual(state.read_jsonl(path), [{"run": "first"}])
            self.assertEqual([p.name for p in Path(tmp).iterdir()], ["ledger.jsonl"])


class LedgerWriteRaceTests(EnvIsolatedTestCase):
    """Two schedulers scanning the same week: the other one appends mid-scan."""

    def _write_while_other_writer_lands(self, tmp: str, *flags: str) -> tuple:
        self._isolate_env(tmp)
        Path(os.environ["RIGOPS_CONFIG"]).write_text(json.dumps(_cfg_dict()))
        jsonl_path = Path(tmp) / "state" / "ledger.jsonl"
        real_build_row = levers.build_row

        def build_row_while_other_appends(at, label, **kwargs):
            state.append_jsonl(jsonl_path, {"date": at.isoformat(), "label": "other"})
            return real_build_row(at, label, **kwargs)

        argv = ["rigops-ledger", "write", "--at", ROW_DATE.isoformat(), "--label", "late", *flags]
        out = io.StringIO()
        with mock.patch.object(levers, "build_row", build_row_while_other_appends), \
                mock.patch.object(sys, "argv", argv), contextlib.redirect_stdout(out):
            code = ledger_cli.main()
        return code, out.getvalue(), state.read_jsonl(jsonl_path)

    def test_refuses_a_row_that_landed_during_the_scan(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, out, rows = self._write_while_other_writer_lands(tmp)
            self.assertEqual(code, 0)
            self.assertIn("row exists, nothing appended", out)
            self.assertEqual([r["label"] for r in rows], ["other"])

    def test_force_replaces_a_row_that_landed_during_the_scan(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, _, rows = self._write_while_other_writer_lands(tmp, "--force")
            self.assertEqual(code, 0)
            self.assertEqual([r["label"] for r in rows], ["late"])
            md_path = Path(tmp) / "state" / "ledger.md"
            watch_projects = _cfg_dict()["ledger"]["watch_projects"]
            self.assertEqual(md_path.read_text(), levers.render_markdown(rows, watch_projects))


class LedgerCliTests(EnvIsolatedTestCase):
    def _env_for(self, tmp: str) -> dict:
        config_path = Path(tmp) / "config.json"
        config_path.write_text(json.dumps(_cfg_dict()))
        env = dict(os.environ)
        env["RIGOPS_CONFIG"] = str(config_path)
        env["RIGOPS_STATE_DIR"] = str(Path(tmp) / "state")
        return env

    def test_dry_run_writes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = self._env_for(tmp)
            result = _run_ledger(["--at", ROW_DATE.isoformat(), "--dry-run", "--json"], env)
            self.assertEqual(result.returncode, 0)
            self.assertEqual(json.loads(result.stdout)["row"]["text_per_prompt"], 20)
            self.assertFalse((Path(tmp) / "state" / "ledger.jsonl").exists())

    def test_rerun_noop_then_force_replace_and_md_matches_jsonl(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = self._env_for(tmp)
            jsonl_path = Path(tmp) / "state" / "ledger.jsonl"
            md_path = Path(tmp) / "state" / "ledger.md"

            first = _run_ledger(["--at", ROW_DATE.isoformat(), "--label", "first"], env)
            self.assertEqual(first.returncode, 0)
            rows = state.read_jsonl(jsonl_path)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["label"], "first")

            rerun = _run_ledger(["--at", ROW_DATE.isoformat(), "--label", "again"], env)
            self.assertEqual(rerun.returncode, 0)
            self.assertIn("row exists, nothing appended", rerun.stdout)
            rows = state.read_jsonl(jsonl_path)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["label"], "first")

            forced = _run_ledger(
                ["--at", ROW_DATE.isoformat(), "--label", "second", "--force"], env
            )
            self.assertEqual(forced.returncode, 0)
            rows = state.read_jsonl(jsonl_path)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["label"], "second")

            watch_projects = _cfg_dict()["ledger"]["watch_projects"]
            expected_md = levers.render_markdown(rows, watch_projects)
            self.assertEqual(md_path.read_text(), expected_md)

    def test_force_replace_middle_row_preserves_date_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = self._env_for(tmp)
            jsonl_path = Path(tmp) / "state" / "ledger.jsonl"
            md_path = Path(tmp) / "state" / "ledger.md"
            dates = ["2026-08-01", "2026-08-08", "2026-08-15"]
            for i, d in enumerate(dates):
                state.append_jsonl(
                    jsonl_path, {"date": d, "label": f"seed-{i}", "eit_per_turn": (i + 1) * 100}
                )

            forced = _run_ledger(["--at", "2026-08-08", "--label", "replaced", "--force"], env)
            self.assertEqual(forced.returncode, 0)

            rows = state.read_jsonl(jsonl_path)
            self.assertEqual([r["date"] for r in rows], dates)
            middle = next(r for r in rows if r["date"] == "2026-08-08")
            self.assertEqual(middle["label"], "replaced")

            watch_projects = _cfg_dict()["ledger"]["watch_projects"]
            self.assertEqual(md_path.read_text(), levers.render_markdown(rows, watch_projects))

            nxt = _run_ledger(["--at", "2026-08-22", "--label", "next"], env)
            self.assertEqual(nxt.returncode, 0)
            self.assertIn("vs 2026-08-15", nxt.stdout)

    def test_show_json_reflects_jsonl(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = self._env_for(tmp)
            _run_ledger(["--at", ROW_DATE.isoformat()], env)
            shown = _run_ledger(["--show", "--json"], env)
            self.assertEqual(shown.returncode, 0)
            rows = json.loads(shown.stdout)["rows"]
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["date"], ROW_DATE.isoformat())


class ComputeDeltasTests(unittest.TestCase):
    def test_delta_and_pct_math_including_negative(self):
        old = {
            "date": "2026-08-01", "label": "old", "window": {"since": "x"},
            "eit_per_turn": 1000, "turns": 50,
        }
        new = {
            "date": "2026-08-08", "label": "new", "window": {"since": "y"},
            "eit_per_turn": 1250, "turns": 40,
        }
        deltas = levers.compute_deltas(old, new)
        self.assertNotIn("date", deltas)
        self.assertNotIn("label", deltas)
        self.assertNotIn("window", deltas)
        self.assertEqual(
            deltas["eit_per_turn"],
                {"old": 1000, "new": 1250, "delta": 250, "pct": 25.0, "comparable": True}
        )
        self.assertEqual(deltas["turns"],
            {"old": 50, "new": 40, "delta": -10, "pct": -20.0, "comparable": True})

    def test_none_on_one_side_renders_null_delta_and_pct(self):
        old = {"date": "2026-08-01", "ctx_p50": None}
        new = {"date": "2026-08-08", "ctx_p50": 1500}
        deltas = levers.compute_deltas(old, new)
        self.assertEqual(deltas["ctx_p50"],
            {"old": None, "new": 1500, "delta": None, "pct": None, "comparable": True})

    def test_zero_baseline_skips_pct_but_keeps_delta(self):
        old = {"date": "2026-08-01", "over300k_pct": 0}
        new = {"date": "2026-08-08", "over300k_pct": 5}
        deltas = levers.compute_deltas(old, new)
        self.assertEqual(deltas["over300k_pct"],
            {"old": 0, "new": 5, "delta": 5, "pct": None, "comparable": True})

    def test_float_delta_rounds_to_one_decimal(self):
        old = {"date": "2026-08-01", "cache_hit_pct": 0.2}
        new = {"date": "2026-08-08", "cache_hit_pct": 0.7}
        self.assertEqual(repr(new["cache_hit_pct"] - old["cache_hit_pct"]), "0.49999999999999994")
        deltas = levers.compute_deltas(old, new)
        self.assertEqual(deltas["cache_hit_pct"]["delta"], 0.5)

    def test_key_only_in_new_row_is_union_none(self):
        old = {"date": "2026-08-01", "eit_per_turn": 1000}
        new = {"date": "2026-08-08", "eit_per_turn": 1250, "fixed_tax_b": 2048}
        deltas = levers.compute_deltas(old, new)
        self.assertEqual(
            deltas["fixed_tax_b"],
                {"old": None, "new": 2048, "delta": None, "pct": None, "comparable": True}
        )

    def test_nested_model_shares_become_per_model_columns(self):
        old = {"date": "2026-08-24", "eit_pct_by_model": {"opus": 61.0, "sonnet": 22.3}}
        new = {"date": "2026-08-31", "eit_pct_by_model": {"opus": 71.0, "sonnet": 17.3}}
        deltas = levers.compute_deltas(old, new)
        self.assertEqual(
            deltas["opus_pct"],
                {"old": 61.0, "new": 71.0, "delta": 10.0, "pct": 16.4, "comparable": True}
        )
        self.assertEqual(
            deltas["sonnet_pct"],
                {"old": 22.3, "new": 17.3, "delta": -5.0, "pct": -22.4, "comparable": True}
        )
        self.assertNotIn("eit_pct_by_model", deltas)

    def test_a_flat_model_pct_key_wins_over_the_nested_lift(self):
        row = {"date": "2026-08-31", "opus_pct": 61.0,
               "eit_pct_by_model": {"opus": 71.0, "sonnet": 17.3}}

        flat = levers.flatten_for_diff(row)

        self.assertEqual(flat["opus_pct"], 61.0)
        self.assertEqual(flat["sonnet_pct"], 17.3)

    def test_a_flat_cave_score_wins_over_the_nested_lift(self):
        row = {"date": "2026-08-31", "cave_score": 74,
               "sources": {"cave": {"cave_score": 80}}}

        self.assertEqual(levers.flatten_for_diff(row)["cave_score"], 74)

    def test_cave_score_read_from_nested_sources(self):
        old = {"date": "2026-08-24", "cave_score": 74}
        new = {"date": "2026-08-31", "sources": {"cave": {"cave_score": 80, "report_date": "x"}}}
        deltas = levers.compute_deltas(old, new)
        self.assertEqual(deltas["cave_score"],
            {"old": 74, "new": 80, "delta": 6, "pct": 8.1, "comparable": True})

    def test_empty_cave_source_leaves_cave_score_missing_instead_of_raising(self):
        old = {"date": "2026-08-24", "cave_score": 74}
        new = {"date": "2026-08-31", "sources": {"rtk": {"commands": 27173}, "cave": {}}}
        deltas = levers.compute_deltas(old, new)
        self.assertEqual(
            deltas["cave_score"],
                {"old": 74, "new": None, "delta": None, "pct": None, "comparable": True}
        )

    def test_snapshot_counters_stay_out_of_the_diff(self):
        old = {
            "date": "2026-08-24", "turns": 50,
            "rtk_commands": 3195, "rtk_saved_pct": 41.0, "rtk_saved_tokens": 900_000,
        }
        new = {
            "date": "2026-08-31", "turns": 60,
            "sources": {"rtk": {"commands": 27173, "saved_pct": 44.2, "snapshot": True}},
        }
        deltas = levers.compute_deltas(old, new)
        self.assertEqual([k for k in deltas if "rtk" in k or "saved" in k], [])
        self.assertIn("turns", deltas)

    def test_bool_value_never_becomes_a_column(self):
        old = {"date": "2026-08-24", "snapshot": False, "turns": 50}
        new = {"date": "2026-08-31", "snapshot": True, "turns": 60}
        deltas = levers.compute_deltas(old, new)
        self.assertNotIn("snapshot", deltas)


TIER3_CASES = [
    ("empty_turns", [], 500_000, 0),
    (
        "all_below_tier",
        [
            {"session": "s1", "input": 100_000, "cache_creation": 0, "cache_read": 0},
            {"session": "s2", "input": 200_000, "cache_creation": 0, "cache_read": 0},
        ],
        500_000,
        0,
    ),
    (
        "one_session_two_breach_turns_counts_once",
        [
            {"session": "s1", "input": 500_000, "cache_creation": 0, "cache_read": 0},
            {"session": "s1", "input": 600_000, "cache_creation": 0, "cache_read": 0},
            {"session": "s2", "input": 100_000, "cache_creation": 0, "cache_read": 0},
        ],
        500_000,
        1,
    ),
    (
        "tier_none_is_zero",
        [{"session": "s1", "input": 999_000, "cache_creation": 0, "cache_read": 0}],
        None,
        0,
    ),
]


def _usage_turn(surface, cache_read=0, cache_creation=0, output=0, cache_write_1h=0):
    return {"surface": surface, "input": 0, "cache_read": cache_read,
            "cache_creation": cache_creation, "cache_write_1h": cache_write_1h,
            "output": output}


class CostBySurfaceTests(unittest.TestCase):
    def test_shares_and_split(self):
        turns = [
            _usage_turn("desktop", cache_read=6000, output=40),
            _usage_turn("desktop", cache_creation=160),
            _usage_turn("cli", output=20),
        ]
        out = cost.by_surface(turns)
        self.assertEqual(list(out), ["desktop", "cli"])
        self.assertEqual(out["desktop"]["pct"], 90.9)
        self.assertEqual(out["desktop"]["cache_read_pct"], 60.0)
        self.assertEqual(out["desktop"]["cache_write_pct"], 20.0)
        self.assertEqual(out["cli"]["output_pct"], 100.0)

    def test_one_hour_cache_writes_cost_2x(self):
        mixed = _usage_turn("desktop", cache_creation=100, cache_write_1h=40)
        split = cost.split([mixed])
        self.assertEqual(split["cache_write"], 60 * 1.25 + 40 * 2.0)
        over = _usage_turn("desktop", cache_creation=10, cache_write_1h=50)
        capped = cost.split([over])
        self.assertEqual(capped["cache_write"], 20.0)

    def test_summary_line_does_not_compare_rows_counted_another_way(self):
        old = dict(date="2026-08-08", eit_per_turn=5000)
        row = dict(date="2026-08-15", eit_per_turn=10000, metric_defs=dict(counting=2))
        line = levers.summary_line(row, old, None, dict())
        self.assertIn("(vs 2026-08-08 not comparable)", line)

    def test_summary_line_compares_rows_counted_the_same_way(self):
        old = dict(date="2026-08-08", eit_per_turn=5000, metric_defs=dict(counting=2))
        row = dict(date="2026-08-15", eit_per_turn=10000, metric_defs=dict(counting=2))
        line = levers.summary_line(row, old, None, dict())
        self.assertIn("(vs 2026-08-08 +100%)", line)

    def test_summary_line_shows_surfaces(self):
        row = {
            "date": "2026-08-15", "turns": 1, "sessions": 1,
            "cost_by_surface": {
                "desktop": {"pct": 99.5, "cache_read_pct": 60.0,
                                   "cache_write_pct": 25.0, "output_pct": 15.0,
                                   "input_pct": 0.0},
                "cli": {"pct": 0.5, "cache_read_pct": 0.0, "cache_write_pct": 0.0,
                        "output_pct": 100.0, "input_pct": 0.0},
            },
        }
        line = levers.summary_line(row, None, None, {})
        self.assertIn("| desktop 99.5% cost (read 60.0% write 25.0% out 15.0%)", line)
        self.assertNotIn("| cli ", line)


class Tier3BreachSessionsTests(unittest.TestCase):
    def test_table(self):
        for name, turns, tier3, expected in TIER3_CASES:
            with self.subTest(name):
                self.assertEqual(levers.tier3_breach_sessions(turns, tier3), expected)


class LedgerNoteTests(EnvIsolatedTestCase):
    def _env_for(self, tmp: str) -> dict:
        env = dict(os.environ)
        env["RIGOPS_CONFIG"] = str(Path(tmp) / "config.json")
        env["RIGOPS_STATE_DIR"] = str(Path(tmp) / "state")
        return env

    def test_note_appends_expected_shape(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = self._env_for(tmp)
            result = _run_ledger(["note", "shipped delegation nudge", "--at", "2026-08-10"], env)
            self.assertEqual(result.returncode, 0)
            self.assertIn("2026-08-10", result.stdout)

            entries = state.read_jsonl(Path(tmp) / "state" / "interventions.jsonl")
            self.assertEqual(len(entries), 1)
            entry = entries[0]
            self.assertEqual(entry["date"], "2026-08-10")
            self.assertEqual(entry["text"], "shipped delegation nudge")
            dt.datetime.fromisoformat(entry["ts"])  # ISO-8601, raises on malformed

    def test_note_rejects_empty_or_whitespace_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = self._env_for(tmp)
            for bad_text in ["", "   "]:
                result = _run_ledger(["note", bad_text], env)
                self.assertEqual(result.returncode, 2)
            self.assertFalse((Path(tmp) / "state" / "interventions.jsonl").exists())

    def test_note_accept_records_the_lever(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = self._env_for(tmp)
            rules = {"doctor": {"levers": {"rules": {"out_per_turn": {"rise_pct": 15}}}}}
            (Path(tmp) / "config.json").write_text(json.dumps(rules))
            result = _run_ledger(
                ["note", "longer review replies", "--accept", "out_per_turn"], env,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("accepts out_per_turn", result.stdout)
            entries = state.read_jsonl(Path(tmp) / "state" / "interventions.jsonl")
            self.assertEqual(entries[0]["accept"], ["out_per_turn"])

    def test_note_accept_refuses_a_lever_with_no_rule(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = self._env_for(tmp)
            result = _run_ledger(["note", "typo", "--accept", "out_per_trun"], env)
            self.assertEqual(result.returncode, 2)
            self.assertIn("out_per_trun", result.stderr)
            self.assertFalse((Path(tmp) / "state" / "interventions.jsonl").exists())

    def test_note_accept_takes_a_built_in_lever_and_an_expanded_group(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = self._env_for(tmp)
            cfg = {"ledger": {"watch_projects": {"app": "-Users-alice-app"}}}
            (Path(tmp) / "config.json").write_text(json.dumps(cfg))
            result = _run_ledger(
                ["note", "bigger start", "--accept", "turn1_p50", "--accept", "turn1_app"], env,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            entries = state.read_jsonl(Path(tmp) / "state" / "interventions.jsonl")
            self.assertEqual(entries[0]["accept"], ["turn1_app", "turn1_p50"])

    def test_note_accept_refuses_a_lever_turned_off(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = self._env_for(tmp)
            cfg = {"doctor": {"levers": {"rules": {"turn1_p50": None}}}}
            (Path(tmp) / "config.json").write_text(json.dumps(cfg))
            result = _run_ledger(["note", "off", "--accept", "turn1_p50"], env)
            self.assertEqual(result.returncode, 2)

    def test_top_level_at_before_note_no_longer_shadows(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = self._env_for(tmp)
            result = _run_ledger(["--at", "2026-08-10", "note", "shadow-check"], env)
            self.assertEqual(result.returncode, 2)
            self.assertFalse((Path(tmp) / "state" / "interventions.jsonl").exists())


class LedgerDiffTests(EnvIsolatedTestCase):
    def _env_for(self, tmp: str) -> dict:
        env = dict(os.environ)
        env["RIGOPS_CONFIG"] = str(Path(tmp) / "config.json")
        env["RIGOPS_STATE_DIR"] = str(Path(tmp) / "state")
        return env

    def _seed_rows(self, tmp: str) -> Path:
        jsonl_path = Path(tmp) / "state" / "ledger.jsonl"
        state.append_jsonl(
            jsonl_path,
            {"date": "2026-08-01", "label": "base", "eit_per_turn": 1000, "ctx_p50": None},
        )
        state.append_jsonl(
            jsonl_path,
            {"date": "2026-08-08", "label": "mid", "eit_per_turn": 1200, "ctx_p50": 1600},
        )
        state.append_jsonl(
            jsonl_path,
            {"date": "2026-08-15", "label": "latest", "eit_per_turn": 900, "ctx_p50": 1400},
        )
        return jsonl_path

    def test_single_row_prints_message_and_exits_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = self._env_for(tmp)
            state.append_jsonl(
                Path(tmp) / "state" / "ledger.jsonl", {"date": "2026-08-15", "eit_per_turn": 900}
            )
            result = _run_ledger(["diff"], env)
            self.assertEqual(result.returncode, 0)
            self.assertIn("not enough ledger rows", result.stdout)

    def test_default_diff_pins_negative_delta_and_interventions_window(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = self._env_for(tmp)
            self._seed_rows(tmp)
            _run_ledger(["note", "before-window-note", "--at", "2026-08-07"], env)
            _run_ledger(["note", "baseline-day-note", "--at", "2026-08-08"], env)
            _run_ledger(["note", "mid-window-note", "--at", "2026-08-10"], env)
            _run_ledger(["note", "latest-day-note", "--at", "2026-08-15"], env)
            _run_ledger(["note", "after-window-note", "--at", "2026-08-16"], env)

            result = _run_ledger(["diff", "--json"], env)
            self.assertEqual(result.returncode, 0)
            payload = json.loads(result.stdout)
            self.assertEqual(payload["baseline"], "2026-08-08")
            self.assertEqual(payload["latest"], "2026-08-15")
            self.assertEqual(
                payload["deltas"]["eit_per_turn"],
                {"old": 1200, "new": 900, "delta": -300, "pct": -25.0, "comparable": True},
            )
            self.assertEqual(
                payload["deltas"]["ctx_p50"],
                {"old": 1600, "new": 1400, "delta": -200, "pct": -12.5, "comparable": True},
            )
            texts = [e["text"] for e in payload["interventions"]]
            self.assertEqual(texts, ["baseline-day-note", "mid-window-note"])

            text_result = _run_ledger(["diff"], env)
            self.assertIn("baseline-day-note", text_result.stdout)
            self.assertIn("mid-window-note", text_result.stdout)
            self.assertNotIn("before-window-note", text_result.stdout)
            self.assertNotIn("latest-day-note", text_result.stdout)
            self.assertNotIn("after-window-note", text_result.stdout)
            self.assertIn("Interventions in this window:", text_result.stdout)

    def test_none_on_one_side_renders_dash_in_text_and_null_in_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = self._env_for(tmp)
            self._seed_rows(tmp)
            result = _run_ledger(["diff", "--since", "2026-08-01", "--json"], env)
            self.assertEqual(result.returncode, 0)
            payload = json.loads(result.stdout)
            self.assertEqual(payload["baseline"], "2026-08-01")
            self.assertIsNone(payload["deltas"]["ctx_p50"]["old"])
            self.assertIsNone(payload["deltas"]["ctx_p50"]["delta"])
            self.assertIsNone(payload["deltas"]["ctx_p50"]["pct"])

            text_result = _run_ledger(["diff", "--since", "2026-08-01"], env)
            self.assertEqual(text_result.returncode, 0)
            self.assertNotIn("\u2014", text_result.stdout)
            ctx_line = next(
                ln for ln in text_result.stdout.splitlines() if ln.startswith("ctx_p50")
            )
            self.assertEqual(ctx_line.split(), ["ctx_p50", "-", "1.4k", "-", "-"])

    def test_since_equals_latest_date_exits_two(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = self._env_for(tmp)
            self._seed_rows(tmp)
            result = _run_ledger(["diff", "--since", "2026-08-15"], env)
            self.assertEqual(result.returncode, 2)
            self.assertIn("must select a baseline older than the latest row", result.stderr)

    def test_key_only_in_new_row_renders_dash_in_table_and_null_in_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = self._env_for(tmp)
            jsonl_path = Path(tmp) / "state" / "ledger.jsonl"
            state.append_jsonl(jsonl_path, {"date": "2026-08-01", "eit_per_turn": 1000})
            state.append_jsonl(
                jsonl_path, {"date": "2026-08-08", "eit_per_turn": 1200, "fixed_tax_b": 2048}
            )

            result = _run_ledger(["diff", "--json"], env)
            self.assertEqual(result.returncode, 0)
            payload = json.loads(result.stdout)
            self.assertEqual(
                payload["deltas"]["fixed_tax_b"],
                {"old": None, "new": 2048, "delta": None, "pct": None, "comparable": True},
            )

            text_result = _run_ledger(["diff"], env)
            tax_line = next(
                ln for ln in text_result.stdout.splitlines() if ln.startswith("fixed_tax_b")
            )
            self.assertEqual(tax_line.replace("2.0 KB", "2.0KB").split(), [
                "fixed_tax_b", "-", "2.0KB", "-", "-",
            ])

    def test_text_mode_pins_negative_pct_and_human_bytes_delta(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = self._env_for(tmp)
            jsonl_path = Path(tmp) / "state" / "ledger.jsonl"
            state.append_jsonl(
                jsonl_path,
                {"date": "2026-08-01", "eit_per_turn": 1200, "fixed_tax_b": 3 * 1024 * 1024},
            )
            state.append_jsonl(
                jsonl_path,
                {"date": "2026-08-08", "eit_per_turn": 900, "fixed_tax_b": 1 * 1024 * 1024},
            )

            result = _run_ledger(["diff"], env)
            self.assertEqual(result.returncode, 0)
            lines = result.stdout.splitlines()
            eit_line = next(ln for ln in lines if ln.startswith("eit_per_turn"))
            tax_line = next(ln for ln in lines if ln.startswith("fixed_tax_b"))
            self.assertEqual(
                eit_line.split(), ["eit_per_turn", "1.2k", "0.9k", "-0.3k", "-25.0%"]
            )
            self.assertEqual(
                tax_line.replace(" MB", "MB").split(),
                ["fixed_tax_b", "3.0MB", "1.0MB", "-2.0MB", "-66.7%"],
            )

    def test_top_level_json_before_diff_no_longer_shadows(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = self._env_for(tmp)
            self._seed_rows(tmp)
            result = _run_ledger(["--json", "diff"], env)
            self.assertEqual(result.returncode, 2)

    def test_since_picks_correct_baseline(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = self._env_for(tmp)
            self._seed_rows(tmp)
            result = _run_ledger(["diff", "--since", "2026-08-05", "--json"], env)
            self.assertEqual(result.returncode, 0)
            payload = json.loads(result.stdout)
            self.assertEqual(payload["baseline"], "2026-08-01")
            self.assertEqual(payload["latest"], "2026-08-15")

    def test_since_missing_baseline_exits_two(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = self._env_for(tmp)
            self._seed_rows(tmp)
            result = _run_ledger(["diff", "--since", "2025-01-01"], env)
            self.assertEqual(result.returncode, 2)
            self.assertIn("no ledger row on or before", result.stderr)

    def test_json_shape_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = self._env_for(tmp)
            self._seed_rows(tmp)
            result = _run_ledger(["diff", "--json"], env)
            payload = json.loads(result.stdout)
            self.assertEqual(
                set(payload),
                {"version", "skipped", "incomplete", "insufficient_data", "baseline", "latest",
                 "deltas", "interventions", "derived", "fingerprints"},
            )
            for delta in payload["deltas"].values():
                self.assertEqual(set(delta), {"old", "new", "delta", "pct", "comparable"})


def _git(repo: Path, *argv: str, env: dict | None = None) -> None:
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com",
         "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", *argv],
        check=True, capture_output=True, env=env,
    )


def _commit(repo: Path, name: str, subject: str, when: str) -> None:
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(subject + "\n")
    _git(repo, "add", "-f", name)
    env = {**os.environ, "GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when}
    _git(repo, "commit", "-q", "-m", subject, env=env)


class DerivedInterventionsTests(EnvIsolatedTestCase):
    def _setup(self, tmp: str, spec) -> dict:
        repo = Path(tmp) / "rig"
        repo.mkdir()
        _git(repo, "init", "-q")
        _commit(repo, "CLAUDE.md", "baseline-day edit", "2026-08-08T12:00:00+00:00")
        _commit(repo, "CLAUDE.md", "trim the always-loaded rules", "2026-08-10T12:00:00+00:00")
        _commit(repo, "README.md", "readme only", "2026-08-11T12:00:00+00:00")
        _commit(repo, "tools/settings.json", "drop a server", "2026-08-12T12:00:00+00:00")
        _commit(repo, "CLAUDE.md", "latest-day edit", "2026-08-15T12:00:00+00:00")
        _commit(repo, "CLAUDE.md", "after the window", "2026-08-16T12:00:00+00:00")
        cfg = {"ledger": {"derive_interventions": [spec(repo)]}}
        (Path(tmp) / "config.json").write_text(json.dumps(cfg))
        env = {**os.environ, "RIGOPS_CONFIG": str(Path(tmp) / "config.json"),
               "RIGOPS_STATE_DIR": str(Path(tmp) / "state"), "TZ": "UTC"}
        jsonl_path = Path(tmp) / "state" / "ledger.jsonl"
        state.append_jsonl(jsonl_path, {"date": "2026-08-08", "eit_per_turn": 1200})
        state.append_jsonl(jsonl_path, {"date": "2026-08-15", "eit_per_turn": 900})
        return env

    def test_commits_touching_always_loaded_files_show_beside_notes(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = self._setup(tmp, str)
            _run_ledger(["note", "manual-note", "--at", "2026-08-11"], env)
            payload = json.loads(_run_ledger(["diff", "--json"], env).stdout)
            self.assertEqual([e["text"] for e in payload["derived"]],
                             ["baseline-day edit", "trim the always-loaded rules", "drop a server"])
            self.assertEqual(payload["derived"][2]["files"], ["tools/settings.json"])
            self.assertEqual([e["text"] for e in payload["interventions"]], ["manual-note"])
            lines = _run_ledger(["diff"], env).stdout.splitlines()
            notes = lines[lines.index("Interventions in this window:") + 1:]
            self.assertEqual([ln.split("  ")[1] for ln in notes],
                             ["baseline-day edit", "trim the always-loaded rules", "manual-note",
                              "drop a server"])
            self.assertIn("[derived rig@", notes[0])
            self.assertNotIn("[derived", notes[2])

    def test_paths_narrow_what_counts(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = self._setup(tmp, lambda repo: {"repo": str(repo), "paths": ["README.md"]})
            payload = json.loads(_run_ledger(["diff", "--json"], env).stdout)
            self.assertEqual([e["text"] for e in payload["derived"]], ["readme only"])

    def test_a_missing_repo_warns_and_the_diff_still_prints(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = self._setup(tmp, lambda repo: str(repo.parent / "absent"))
            result = _run_ledger(["diff"], env)
            self.assertEqual(result.returncode, 0)
            self.assertIn("derived interventions skipped", result.stderr)
            self.assertIn("none recorded", result.stdout)


if __name__ == "__main__":
    unittest.main()
