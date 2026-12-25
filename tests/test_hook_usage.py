"""`rigops hooks --usage`: which skills and subagent types a window used."""
from __future__ import annotations

import contextlib
import datetime as dt
import io
import itertools
import json
import tempfile
import unittest
from pathlib import Path

from rigops import usage
from rigops.cli import hooks as hooks_cli

SINCE = dt.datetime(2026, 3, 1, tzinfo=dt.timezone.utc)
UNTIL = dt.datetime(2026, 3, 31, tzinfo=dt.timezone.utc)
WINDOW = ("--since", "2026-03-01T00:00:00Z", "--until", "2026-03-31T00:00:00Z")
IN = "2026-03-02T10:00:00Z"
BEFORE = "2026-02-27T10:00:00Z"
AFTER = "2026-04-02T10:00:00Z"
SKILL_KEYS = {"skill", "invocations", "reads"}
AGENT_KEYS = {"agent", "dispatches", "tier", "launches", "model", "launch_eit_p50"}
_call_ids = itertools.count(1)


def turn(mid, *calls, ts=IN, tokens=0, cache_creation=0, cache_read=0, model="claude-sonnet-4"):
    return {
        "type": "assistant", "timestamp": ts, "sessionId": "s1",
        "message": {
            "id": mid, "model": model,
            "usage": {"input_tokens": tokens, "cache_creation_input_tokens": cache_creation,
                      "cache_read_input_tokens": cache_read, "output_tokens": 0},
            "content": list(calls),
        },
    }


def _call(name, tool_input):
    return {"type": "tool_use", "id": f"call-{next(_call_ids)}", "name": name,
            "input": tool_input}


def invoke(skill, **extra):
    return _call("Skill", {"skill": skill, **extra})


def read(file_path):
    return _call("Read", {"file_path": file_path})


def dispatch(agent, tier="sonnet", ts=IN, **extra):
    return {"ts": ts, "session_id": "s1", "agent": agent, "tier": tier, **extra}


class _Fixture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.logs = Path(tmp.name) / "logs"
        self.transcripts = Path(tmp.name) / "transcripts"
        self.transcripts.mkdir()
        self.launched = 0

    def session(self, *rows, name="proj-a/s1.jsonl"):
        path = self.transcripts / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join((r if isinstance(r, str) else json.dumps(r)) + "\n" for r in rows))
        return path

    def launch(self, kind, *rows):
        """One subagent transcript of the given type; no sidecar when the type is None."""
        self.launched += 1
        path = self.session(*rows, name=f"proj-a/s1/subagents/agent-{self.launched}.jsonl")
        if kind is not None:
            path.with_name(path.stem + ".meta.json").write_text(json.dumps({"agentType": kind}))

    def dispatches(self, *rows):
        self.logs.mkdir(exist_ok=True)
        (self.logs / "dispatch.jsonl").write_text(
            "".join((r if isinstance(r, str) else json.dumps(r)) + "\n" for r in rows))

    def report(self):
        return usage.report(self.logs, SINCE, UNTIL, self.transcripts)

    def skills(self):
        return {row["skill"]: (row["invocations"], row["reads"]) for row in self.report()["skills"]}

    def agent(self, name):
        return next(row for row in self.report()["agents"] if row["agent"] == name)


class SkillTests(_Fixture):
    def test_a_skill_call_is_an_invocation_of_the_skill_it_names(self):
        self.session(turn("m1", invoke("deploy")), turn("m2", invoke("deploy")),
                     turn("m3", invoke("triage")))

        self.assertEqual(self.skills(), {"deploy": (2, 0), "triage": (1, 0)})

    def test_a_read_of_its_skill_file_is_a_read_of_the_skill(self):
        self.session(turn("m1", read("/home/alice/skills/deploy/SKILL.md")))

        self.assertEqual(self.skills(), {"deploy": (0, 1)})

    def test_invocations_and_reads_of_one_skill_share_a_row(self):
        self.session(turn("m1", invoke("deploy"), read("/home/alice/skills/deploy/SKILL.md")))

        self.assertEqual(self.report()["skills"],
                         [{"skill": "deploy", "invocations": 1, "reads": 1}])

    def test_a_plugin_prefix_is_dropped_so_both_counts_meet(self):
        self.session(turn("m1", invoke("acme:deploy"),
                          read("/home/alice/plugins/acme/1.2.0/skills/deploy/SKILL.md")))

        self.assertEqual(self.skills(), {"deploy": (1, 1)})

    def test_calls_made_by_subagents_are_counted(self):
        self.session(turn("m1", invoke("deploy")))
        self.launch("explorer", turn("m1", read("/home/alice/skills/deploy/SKILL.md")),
                    turn("m2", read("/home/alice/skills/deploy/SKILL.md")))

        self.assertEqual(self.skills(), {"deploy": (1, 2)})

    def test_a_call_copied_into_a_resumed_session_is_counted_once(self):
        earlier = turn("m1", invoke("deploy"), read("/home/alice/skills/deploy/SKILL.md"))
        self.session(earlier)
        self.session(earlier, turn("m2", invoke("deploy")), name="proj-a/s2.jsonl")

        self.assertEqual(self.skills(), {"deploy": (2, 1)})

    def test_calls_that_carry_no_id_are_each_counted(self):
        bare = {"type": "tool_use", "name": "Skill", "input": {"skill": "deploy"}}
        odd = {**bare, "id": ["call-0"]}
        self.session(turn("m1", bare, bare, odd, odd))

        self.assertEqual(self.skills(), {"deploy": (4, 0)})

    def test_a_read_of_any_other_file_is_not_a_skill_read(self):
        self.session(turn("m1", read("/home/alice/skills/deploy/README.md"),
                          read("/home/alice/skills/deploy/OLD-SKILL.md"),
                          read("SKILL.md")))

        self.assertEqual(self.report()["skills"], [])

    def test_a_skill_file_outside_a_skills_directory_is_not_counted(self):
        self.session(turn("m1", read("/home/alice/web-app/SKILL.md"), read("./SKILL.md"),
                          read("skills/SKILL.md"), read("/home/alice/skills/a/b/SKILL.md")))

        self.assertEqual(self.report()["skills"], [])

    def test_calls_outside_the_window_are_left_out(self):
        self.session(turn("m1", invoke("deploy"), ts=BEFORE), turn("m2", invoke("deploy")),
                     turn("m3", invoke("deploy"), ts=AFTER))

        self.assertEqual(self.skills(), {"deploy": (1, 0)})

    def test_only_tool_calls_count_not_text_that_mentions_them(self):
        quoted = {"type": "user", "timestamp": IN, "message": {"content": [
            {"type": "tool_result", "tool_use_id": "c",
             "content": json.dumps(invoke("deploy"))}]}}
        self.session(quoted, turn("m1", {"type": "text", "text": '"Skill" deploy SKILL.md'}))

        self.assertEqual(self.report()["skills"], [])

    def test_a_call_that_names_no_skill_is_skipped(self):
        self.session(turn("m1", invoke(""), invoke(None), invoke(["deploy"]),
                          _call("Skill", None), _call("Read", None)))

        self.assertEqual(self.report()["skills"], [])

    def test_unreadable_lines_are_skipped(self):
        self.session('{"type": "assistant", "Skill" torn', '["Skill"]', "[" * 200_000 + '"Skill"',
                     '{"type": "assistant", "message": "Skill"}',
                     {**turn("m0", invoke("deploy")), "timestamp": "Skill o\'clock"},
                     turn("m1", invoke("deploy")))

        self.assertEqual(self.skills(), {"deploy": (1, 0)})

    def test_most_invoked_first_then_most_read_then_by_name(self):
        self.session(
            turn("m1", invoke("b-skill"), invoke("b-skill"), invoke("c-skill"), invoke("a-skill")),
            turn("m2", read("/home/alice/skills/c-skill/SKILL.md"),
                 read("/home/alice/skills/d-skill/SKILL.md")))

        self.assertEqual([row["skill"] for row in self.report()["skills"]],
                         ["b-skill", "c-skill", "a-skill", "d-skill"])


class AgentTests(_Fixture):
    def test_a_subagent_transcript_is_one_launch_of_its_type(self):
        self.launch("explorer", turn("m1", tokens=100))
        self.launch("explorer", turn("m1", tokens=100), turn("m2", tokens=100))
        self.launch("builder", turn("m1", tokens=100))

        self.assertEqual(self.agent("explorer")["launches"], 2)
        self.assertEqual(self.agent("builder")["launches"], 1)

    def test_tokens_are_the_median_effective_input_per_launch(self):
        # 100 + 1.25 * 80 + 0.1 * 1000 = 300; 100 + 300 = 400; 1000.
        self.launch("explorer", turn("m1", tokens=100, cache_creation=80, cache_read=1000))
        self.launch("explorer", turn("m1", tokens=100), turn("m2", tokens=300))
        self.launch("explorer", turn("m1", tokens=1000))

        self.assertEqual(self.agent("explorer")["launch_eit_p50"], 400)

    def test_an_even_number_of_launches_takes_the_middle_of_the_two(self):
        self.launch("explorer", turn("m1", tokens=300))
        self.launch("explorer", turn("m1", tokens=500))

        self.assertEqual(self.agent("explorer")["launch_eit_p50"], 400)

    def test_model_is_the_family_that_carried_most_of_the_types_tokens(self):
        self.launch("explorer", turn("m1", tokens=100, model="claude-sonnet-4"),
                    turn("m2", tokens=100, model="claude-sonnet-4"))
        self.launch("explorer", turn("m1", tokens=500, model="claude-opus-4"))

        self.assertEqual(self.agent("explorer")["model"], "opus")

    def test_a_launch_the_reader_cannot_parse_is_left_out(self):
        self.launch("explorer", turn("m1", tokens=100))
        self.launch("explorer", turn("m1", tokens=100, ts="2026-03-02T10:00:00"))
        self.launch("explorer", {**turn("m1", tokens=100), "message": "torn"})
        self.launch("explorer", turn("m1", tokens="many"))
        self.launch("explorer", "[" * 200_000)

        self.assertEqual(self.agent("explorer")["launches"], 1)

    def test_a_line_with_wrong_types_does_not_drop_the_rest_of_its_launch(self):
        def bad(**message):
            row = turn("m-bad", tokens=900)
            row["message"].update(message)
            return row

        self.launch(
            "explorer", turn("m1", tokens=100), {**turn("m2"), "message": "torn"},
            bad(id=["m"]), bad(model=7), bad(content=7), bad(usage="many"),
            bad(usage={"input_tokens": "many"}), bad(usage={"cache_creation": 7}),
            bad(content=[{"type": "text", "text": 7}]), {**bad(), "requestId": ["r"]},
            {**bad(), "sessionId": ["s"]}, {**bad(), "timestamp": 7},
            turn("m3", tokens=200))

        explorer = self.agent("explorer")
        self.assertEqual((explorer["launches"], explorer["launch_eit_p50"]), (1, 300))

    def test_a_main_session_is_not_a_launch(self):
        self.session(turn("m1", tokens=100))

        self.assertEqual(self.report()["agents"], [])

    def test_only_turns_inside_the_window_count(self):
        self.launch("explorer", turn("m1", tokens=900, ts=BEFORE), turn("m2", tokens=100))
        self.launch("explorer", turn("m1", tokens=900, ts=BEFORE))
        self.launch("explorer", turn("m1", tokens=900, ts=AFTER))

        explorer = self.agent("explorer")
        self.assertEqual((explorer["launches"], explorer["launch_eit_p50"]), (1, 100))

    def test_a_launch_without_a_sidecar_is_of_unknown_type(self):
        self.launch(None, turn("m1", tokens=100))

        self.assertEqual(self.agent("unknown")["launches"], 1)

    def test_dispatch_rows_are_counted_with_the_tier_most_asked_for(self):
        self.dispatches(dispatch("explorer", "sonnet"), dispatch("explorer", "opus"),
                        dispatch("explorer", "opus"), dispatch("builder", "haiku"))

        explorer = self.agent("explorer")
        self.assertEqual((explorer["dispatches"], explorer["tier"]), (3, "opus"))
        self.assertEqual(self.agent("builder")["tier"], "haiku")

    def test_an_older_row_names_its_tier_as_model(self):
        self.dispatches({"ts": IN, "session_id": "s1", "agent": "explorer", "model": "haiku"})

        self.assertEqual(self.agent("explorer")["tier"], "haiku")

    def test_dispatch_rows_outside_the_window_are_left_out(self):
        self.dispatches(dispatch("explorer", ts=BEFORE), dispatch("explorer"),
                        dispatch("explorer", ts=AFTER))

        self.assertEqual(self.agent("explorer")["dispatches"], 1)

    def test_unreadable_dispatch_rows_are_skipped(self):
        self.dispatches('{"agent": "explorer", torn', "[1]", dispatch(""), dispatch(None),
                        dispatch(["explorer"]), dispatch("explorer", ts="noon"),
                        dispatch("explorer", ts="2026-03-02T10:00:00"), dispatch("explorer"))

        self.assertEqual([(row["agent"], row["dispatches"]) for row in self.report()["agents"]],
                         [("explorer", 1)])

    def test_a_type_only_dispatched_has_no_launch_figures(self):
        self.dispatches(dispatch("explorer", "opus"))

        self.assertEqual(self.report()["agents"], [{
            "agent": "explorer", "dispatches": 1, "tier": "opus", "launches": 0, "model": None,
            "launch_eit_p50": None}])

    def test_a_type_only_launched_has_no_dispatch_figures(self):
        self.launch("explorer", turn("m1", tokens=100))

        self.assertEqual(self.report()["agents"], [{
            "agent": "explorer", "dispatches": 0, "tier": None, "launches": 1, "model": "sonnet",
            "launch_eit_p50": 100}])

    def test_no_dispatch_log_and_no_transcripts_report_nothing(self):
        self.assertEqual(self.report(), {"skills": [], "agents": []})

    def test_most_launched_first_then_most_dispatched_then_by_name(self):
        self.launch("b-agent", turn("m1", tokens=100))
        self.launch("b-agent", turn("m1", tokens=100))
        self.launch("c-agent", turn("m1", tokens=100))
        self.dispatches(dispatch("d-agent"), dispatch("d-agent"), dispatch("a-agent"),
                        dispatch("e-agent"))

        self.assertEqual([row["agent"] for row in self.report()["agents"]],
                         ["b-agent", "c-agent", "d-agent", "a-agent", "e-agent"])


class CommandTests(_Fixture):
    def sample(self):
        self.session(turn("m1", invoke("deploy", args="ship ABC-123 to example.com"),
                          read("/home/alice/skills/deploy/SKILL.md"),
                          _call("Agent", {"subagent_type": "explorer",
                                          "prompt": "look at acme-org/web-app#1"})))
        self.launch("explorer", turn("m1", tokens=300), turn("m2", tokens=200))
        self.dispatches(dispatch("explorer", "sonnet", prompt="look at acme-org/web-app#1"))

    def run_cmd(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = hooks_cli.main([
                "--log-dir", str(self.logs), "--transcripts-dir", str(self.transcripts),
                *WINDOW, *args])
        return code, out.getvalue()

    def test_json_carries_the_usage_only_when_asked(self):
        self.sample()

        _, plain = self.run_cmd("--json")
        code, asked = self.run_cmd("--json", "--usage")

        self.assertEqual(code, 0)
        self.assertNotIn("usage", json.loads(plain))
        self.assertEqual(json.loads(asked)["usage"], {
            "skills": [{"skill": "deploy", "invocations": 1, "reads": 1}],
            "agents": [{"agent": "explorer", "dispatches": 1, "tier": "sonnet", "launches": 1,
                        "model": "sonnet", "launch_eit_p50": 500}],
        })

    def test_rows_hold_names_and_counts_only(self):
        self.sample()

        report = self.report()

        self.assertEqual({key for row in report["skills"] for key in row}, SKILL_KEYS)
        self.assertEqual({key for row in report["agents"] for key in row}, AGENT_KEYS)

    def test_the_text_gains_a_skill_table_and_an_agent_table(self):
        self.sample()

        code, out = self.run_cmd("--usage")

        cells = [line.split() for line in out.splitlines()]
        self.assertEqual(code, 0)
        self.assertIn(["skill", "invocations", "reads"], cells)
        self.assertIn(["deploy", "1", "1"], cells)
        self.assertIn(["agent", "dispatches", "tier", "launches", "model", "eit/launch", "p50"],
                      cells)
        self.assertIn(["explorer", "1", "sonnet", "1", "sonnet", "500"], cells)

    def test_a_missing_figure_prints_as_a_dash(self):
        self.dispatches(dispatch("explorer", "opus"))
        self.launch("builder", turn("m1", tokens=100))

        _, out = self.run_cmd("--usage")

        cells = [line.split() for line in out.splitlines()]
        self.assertIn(["explorer", "1", "opus", "0", "-", "-"], cells)
        self.assertIn(["builder", "0", "-", "1", "sonnet", "100"], cells)

    def test_usage_prints_without_a_hook_log(self):
        self.sample()

        _, out = self.run_cmd("--usage")

        self.assertIn(f"no hook log in {self.logs}", out.splitlines())
        self.assertIn(["deploy", "1", "1"], [line.split() for line in out.splitlines()])

    def test_an_empty_window_says_so(self):
        _, out = self.run_cmd("--usage")

        self.assertIn("no skill use in the window", out.splitlines())
        self.assertIn("no subagent use in the window", out.splitlines())

    def test_arguments_and_prompts_are_never_printed(self):
        self.sample()

        for args in (("--usage",), ("--usage", "--json")):
            _, out = self.run_cmd(*args)
            for marker in ("ABC-123", "example.com", "/home/alice", "acme-org", "ship",
                           "look at", "SKILL.md"):
                self.assertNotIn(marker, out.replace(str(self.logs), ""))

    def test_names_with_a_lone_surrogate_still_print_as_text(self):
        self.session(turn("m1", invoke("odd\ud800skill")))
        self.launch("odd\ud800agent", turn("m1", tokens=100))
        raw = io.BytesIO()
        out = io.TextIOWrapper(raw, encoding="utf-8")

        with contextlib.redirect_stdout(out):
            code = hooks_cli.main([
                "--log-dir", str(self.logs), "--transcripts-dir", str(self.transcripts),
                *WINDOW, "--usage"])
        out.flush()

        self.assertEqual(code, 0)
        printed = raw.getvalue().decode()
        self.assertIn("odd\\ud800skill", printed)
        self.assertIn("odd\\ud800agent", printed)

    def test_without_the_flag_no_usage_is_printed(self):
        self.sample()

        _, out = self.run_cmd()

        self.assertNotIn("deploy", out)
        self.assertNotIn("explorer", out)


if __name__ == "__main__":
    unittest.main()
