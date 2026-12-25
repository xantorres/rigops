"""`rigops hooks --retries`: was a denied tool call followed by one that went through?"""
from __future__ import annotations

import contextlib
import datetime as dt
import io
import json
import tempfile
import unittest
from pathlib import Path

from rigops import hookretry
from rigops.cli import hooks as hooks_cli

SINCE = dt.datetime(2026, 3, 1, tzinfo=dt.timezone.utc)
UNTIL = dt.datetime(2026, 3, 31, tzinfo=dt.timezone.utc)
WINDOW = ("--since", "2026-03-01T00:00:00Z", "--until", "2026-03-31T00:00:00Z")
DAY = "2026-03-02T"
DENIED = "curl https://example.com/ABC-123"
GUARD_KEYS = {"guard", "denials", "matched", "retried", "retried_pct", "repeated"}


def deny(clock, guard="net_guard", session="s1", tool="Bash", **extra):
    return {"ts": f"{DAY}{clock}Z", "event": "PreToolUse", "tool": tool, "branch": guard,
            "ms": 1.5, "session_id": session, "decision": "deny", **extra}


def call(mid, clock, call_id, command=DENIED, tool="Bash", tool_input=None):
    tool_input = {"command": command} if tool_input is None else tool_input
    return _assistant(mid, clock, [
        {"type": "tool_use", "id": call_id, "name": tool, "input": tool_input}])


def say(mid, clock):
    return _assistant(mid, clock, [{"type": "text", "text": "noted"}])


def _assistant(mid, clock, content):
    return {"type": "assistant", "timestamp": f"{DAY}{clock}Z", "sessionId": "s1",
            "message": {"id": mid, "content": content}}


def result(clock, call_id, error=False):
    return {"type": "user", "timestamp": f"{DAY}{clock}Z", "sessionId": "s1",
            "message": {"content": [
                {"type": "tool_result", "tool_use_id": call_id, "is_error": error,
                 "content": "refused" if error else "done"}]}}


def refused(mid="m1", call_id="c1", command=DENIED, clock="10:00:00.200", **kwargs):
    """A call logged just after 10:00:00 and its refusal."""
    return [call(mid, clock, call_id, command, **kwargs), result("10:00:01", call_id, error=True)]


def went_through(mid, clock, call_id, command, **kwargs):
    return [call(mid, clock, call_id, command, **kwargs), result(clock, call_id)]


class _Fixture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.logs = Path(tmp.name) / "logs"
        self.transcripts = Path(tmp.name) / "transcripts"
        self.transcripts.mkdir()

    def hooks(self, *rows):
        self.logs.mkdir(exist_ok=True)
        (self.logs / "hooks.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))

    def transcript(self, rows, name="proj-a/s1.jsonl"):
        path = self.transcripts / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(r) + "\n" for r in rows))

    def retries(self):
        return hookretry.retries(self.logs, SINCE, UNTIL, self.transcripts)

    def only_guard(self):
        guards = self.retries()["guards"]
        self.assertEqual(len(guards), 1)
        return guards[0]

    def after_one_denial(self, *later):
        """One denial at 10:00:00 matched to its refused call, then the given rows."""
        self.hooks(deny("10:00:00"))
        self.transcript([*refused(), *later])
        return self.only_guard()


class FollowUpTests(_Fixture):
    def test_a_success_of_the_same_program_in_the_next_turn_is_a_retry(self):
        guard = self.after_one_denial(
            *went_through("m2", "10:00:05", "c2", "curl https://example.com/other"))

        self.assertEqual(guard, {"guard": "net_guard", "denials": 1, "matched": 1, "retried": 1,
                                 "retried_pct": 100.0, "repeated": 0})

    def test_the_identical_command_going_through_is_also_a_repeat(self):
        guard = self.after_one_denial(*went_through("m2", "10:00:05", "c2", DENIED))

        self.assertEqual((guard["retried"], guard["repeated"]), (1, 1))

    def test_spacing_does_not_make_a_command_different(self):
        guard = self.after_one_denial(
            *went_through("m2", "10:00:05", "c2", "curl   https://example.com/ABC-123 "))

        self.assertEqual(guard["repeated"], 1)

    def test_another_program_going_through_is_not_a_retry(self):
        guard = self.after_one_denial(*went_through("m2", "10:00:05", "c2", "git status"))

        self.assertEqual((guard["retried"], guard["retried_pct"]), (0, 0.0))

    def test_the_same_program_failing_again_is_not_a_retry(self):
        guard = self.after_one_denial(
            call("m2", "10:00:05", "c2", "curl https://example.com/other"),
            result("10:00:06", "c2", error=True))

        self.assertEqual(guard["retried"], 0)

    def test_a_call_that_never_got_a_result_is_not_a_retry(self):
        guard = self.after_one_denial(call("m2", "10:00:05", "c2", DENIED))

        self.assertEqual((guard["retried"], guard["repeated"]), (0, 0))

    def test_the_third_following_turn_still_counts(self):
        guard = self.after_one_denial(
            say("m2", "10:00:05"), say("m3", "10:00:06"),
            *went_through("m4", "10:00:07", "c4", DENIED))

        self.assertEqual(guard["retried"], 1)

    def test_the_fourth_following_turn_is_too_late(self):
        guard = self.after_one_denial(
            say("m2", "10:00:05"), say("m3", "10:00:06"), say("m4", "10:00:07"),
            *went_through("m5", "10:00:08", "c5", DENIED))

        self.assertEqual((guard["retried"], guard["repeated"]), (0, 0))

    def test_lines_of_one_message_are_one_turn(self):
        # m2 spans two lines; counted as two turns, m4 would be the fourth and too late.
        guard = self.after_one_denial(
            say("m2", "10:00:05"), say("m2", "10:00:05.500"), say("m3", "10:00:06"),
            *went_through("m4", "10:00:07", "c4", DENIED))

        self.assertEqual(guard["retried"], 1)

    def test_a_success_in_the_denied_turn_itself_does_not_count(self):
        self.hooks(deny("10:00:00"))
        self.transcript([
            *refused(), *went_through("m1", "10:00:00.300", "c1b", "curl https://example.com/b")])

        self.assertEqual(self.only_guard()["retried"], 0)

    def test_other_tools_are_classed_by_tool_name(self):
        self.hooks(deny("10:00:00", tool="Read"))
        self.transcript([
            *refused(tool="Read", tool_input={"file_path": "/home/alice/web-app/.env"}),
            *went_through("m2", "10:00:05", "c2", None, tool="Read",
                          tool_input={"file_path": "/home/alice/web-app/README.md"}),
        ])

        guard = self.only_guard()
        self.assertEqual((guard["matched"], guard["retried"], guard["repeated"]), (1, 1, 0))

    def test_another_tool_going_through_is_not_a_retry(self):
        self.hooks(deny("10:00:00", tool="Read"))
        self.transcript([
            *refused(tool="Read", tool_input={"file_path": "/home/alice/web-app/.env"}),
            *went_through("m2", "10:00:05", "c2", "cat /home/alice/web-app/.env"),
        ])

        self.assertEqual(self.only_guard()["retried"], 0)


class MatchingTests(_Fixture):
    def test_a_denial_without_a_transcript_is_unmatched(self):
        self.hooks(deny("10:00:00", session="gone"))

        report = self.retries()

        self.assertEqual(report["guards"], [{
            "guard": "net_guard", "denials": 1, "matched": 0, "retried": 0, "retried_pct": None,
            "repeated": 0}])
        self.assertEqual((report["matched"], report["unmatched"]), (0, 1))

    def test_a_refused_call_half_a_minute_before_the_denial_is_matched(self):
        self.hooks(deny("10:00:30"))
        self.transcript(refused())

        self.assertEqual(self.only_guard()["matched"], 1)

    def test_a_refused_call_ten_minutes_before_the_denial_is_not_matched(self):
        self.hooks(deny("10:10:00"))
        self.transcript(refused())

        self.assertEqual(self.only_guard()["matched"], 0)

    def test_a_call_logged_after_the_denial_is_not_matched(self):
        self.hooks(deny("09:59:00"))
        self.transcript(refused())

        self.assertEqual(self.only_guard()["matched"], 0)

    def test_a_refused_call_two_minutes_before_the_denial_is_matched(self):
        self.hooks(deny("10:02:00"))
        self.transcript(refused(clock="10:00:00"))

        self.assertEqual(self.only_guard()["matched"], 1)

    def test_a_refused_call_a_second_more_than_two_minutes_before_is_not_matched(self):
        self.hooks(deny("10:02:01"))
        self.transcript(refused(clock="10:00:00"))

        self.assertEqual(self.only_guard()["matched"], 0)

    def test_a_call_logged_two_seconds_after_the_denial_is_matched(self):
        self.hooks(deny("09:59:58"))
        self.transcript(refused(clock="10:00:00"))

        self.assertEqual(self.only_guard()["matched"], 1)

    def test_a_call_logged_three_seconds_after_the_denial_is_not_matched(self):
        self.hooks(deny("09:59:57"))
        self.transcript(refused(clock="10:00:00"))

        self.assertEqual(self.only_guard()["matched"], 0)

    def test_of_two_refused_calls_the_one_nearest_the_denial_is_matched(self):
        self.hooks(deny("10:00:00"))
        self.transcript([
            call("m0", "09:59:30", "c0", "git push"), result("09:59:31", "c0", error=True),
            *refused(),
            *went_through("m2", "10:00:05", "c2", "git status")])

        guard = self.only_guard()
        self.assertEqual((guard["matched"], guard["retried"]), (1, 0))

    def test_a_call_that_went_through_is_not_matched(self):
        self.hooks(deny("10:00:00"))
        self.transcript(went_through("m1", "10:00:00.200", "c1", DENIED))

        self.assertEqual(self.only_guard()["matched"], 0)

    def test_a_call_of_another_tool_is_not_matched(self):
        self.hooks(deny("10:00:00", tool="Read"))
        self.transcript(refused())

        self.assertEqual(self.only_guard()["matched"], 0)

    def test_each_refused_call_answers_one_denial(self):
        self.hooks(deny("10:00:00"), deny("10:00:00"))
        self.transcript(refused())

        guard = self.only_guard()
        self.assertEqual((guard["denials"], guard["matched"]), (2, 1))

    def test_two_denials_match_two_refused_calls(self):
        self.hooks(deny("10:00:00"), deny("10:00:00"))
        self.transcript([
            *refused(), *refused("m1", "c1b", "curl https://example.com/b", "10:00:00.400")])

        self.assertEqual(self.only_guard()["matched"], 2)

    def test_a_call_made_by_a_subagent_is_matched(self):
        self.hooks(deny("10:00:00"))
        self.transcript([say("m0", "09:59:00")])
        self.transcript(
            [*refused(), *went_through("m2", "10:00:05", "c2", DENIED)],
            name="proj-a/s1/subagents/agent-x.jsonl")

        guard = self.only_guard()
        self.assertEqual((guard["matched"], guard["retried"]), (1, 1))

    def test_a_retry_in_another_transcript_of_the_session_does_not_count(self):
        self.hooks(deny("10:00:00"))
        self.transcript(refused())
        self.transcript(went_through("m2", "10:00:05", "c2", DENIED),
                        name="proj-a/s1/subagents/agent-x.jsonl")

        self.assertEqual(self.only_guard()["retried"], 0)

    def test_only_tool_denials_are_followed(self):
        self.hooks(
            deny("10:00:00", guard="stop_gate", event="Stop", decision="block"),
            deny("10:00:00", guard="path_guard", decision="rewrite"),
            deny("10:00:00", guard="quiet_guard", decision="allow"))
        self.transcript(refused())

        self.assertEqual(self.retries(), {"turns": 3, "matched": 0, "unmatched": 0, "guards": []})

    def test_denials_outside_the_window_are_left_out(self):
        self.hooks({**deny("10:00:00"), "ts": "2026-04-02T10:00:00Z"})

        self.assertEqual(self.retries()["guards"], [])

    def test_a_missing_log_reports_nothing(self):
        self.assertEqual(self.retries(), {"turns": 3, "matched": 0, "unmatched": 0, "guards": []})

    def test_unreadable_transcript_lines_are_skipped(self):
        self.hooks(deny("10:00:00"))
        path = self.transcripts / "proj-a" / "s1.jsonl"
        path.parent.mkdir(parents=True)
        rows = [*refused(), *went_through("m2", "10:00:05", "c2", DENIED)]
        junk = [
            '{"type": "assistant", torn',
            '["assistant"]',
            "[" * 200_000 + '"assistant"',
            '{"type": "assistant", "message": "tool_result"}',
            json.dumps({"type": "assistant", "message": {"id": ["m"], "content": [
                {"type": "tool_use", "id": ["c"], "name": "Bash", "input": {}}]}}),
            json.dumps({"type": "user", "message": {"content": [
                {"type": "tool_result", "tool_use_id": ["c"], "is_error": True}]}}),
        ]
        path.write_text("".join(line + "\n" for line in junk)
                        + "".join(json.dumps(r) + "\n" for r in rows))

        guard = self.only_guard()
        self.assertEqual((guard["matched"], guard["retried"]), (1, 1))

    def test_a_transcript_that_cannot_be_opened_matches_nothing(self):
        self.hooks(deny("10:00:00"))
        (self.transcripts / "proj-a" / "s1.jsonl").mkdir(parents=True)

        self.assertEqual(self.only_guard()["matched"], 0)


class ReportTests(_Fixture):
    def sample(self):
        """a_guard: two denials, one retried. b_guard: three, two matched, one repeated."""
        self.hooks(
            deny("10:00:00", guard="a_guard"),
            deny("11:00:00", guard="a_guard"),
            deny("12:00:00", guard="b_guard"),
            deny("13:00:00", guard="b_guard"),
            deny("14:00:00", guard="b_guard", session="gone"))
        self.transcript([
            *refused("m1", "c1"),
            *went_through("m2", "10:00:05", "c2", "curl https://example.com/other"),
            call("m3", "11:00:00.200", "c3", "gh pr view acme-org/web-app#1"),
            result("11:00:01", "c3", error=True),
            call("m4", "12:00:00.200", "c4", "cat /home/alice/notes.txt"),
            result("12:00:01", "c4", error=True),
            *went_through("m5", "12:00:05", "c5", "cat /home/alice/notes.txt"),
            call("m6", "13:00:00.200", "c6", "git push"),
            result("13:00:01", "c6", error=True),
        ])

    def test_guards_are_reported_apart_most_denials_first(self):
        self.sample()

        report = self.retries()

        self.assertEqual(report["guards"], [
            {"guard": "b_guard", "denials": 3, "matched": 2, "retried": 1, "retried_pct": 50.0,
             "repeated": 1},
            {"guard": "a_guard", "denials": 2, "matched": 2, "retried": 1, "retried_pct": 50.0,
             "repeated": 0},
        ])
        self.assertEqual((report["turns"], report["matched"], report["unmatched"]), (3, 4, 1))

    def test_report_holds_counts_and_guard_names_only(self):
        self.sample()

        report = self.retries()

        self.assertEqual(set(report), {"turns", "matched", "unmatched", "guards"})
        self.assertEqual({key for guard in report["guards"] for key in guard}, GUARD_KEYS)

    def run_cmd(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = hooks_cli.main([
                "--log-dir", str(self.logs), "--transcripts-dir", str(self.transcripts),
                *WINDOW, *args])
        return code, out.getvalue()

    def test_json_carries_the_retries_only_when_asked(self):
        self.sample()

        _, plain = self.run_cmd("--json")
        code, asked = self.run_cmd("--json", "--retries")

        self.assertEqual(code, 0)
        self.assertNotIn("retries", json.loads(plain))
        self.assertEqual(json.loads(asked)["retries"], self.retries())

    def test_the_table_gains_a_block_per_guard_with_denials(self):
        self.sample()

        code, out = self.run_cmd("--retries")

        lines = out.splitlines()
        self.assertEqual(code, 0)
        self.assertIn("denials followed by a success within 3 turns: "
                      "4 of 5 matched to a transcript call", lines)
        tail = [line.split() for line in lines[lines.index(
            "denials followed by a success within 3 turns: "
            "4 of 5 matched to a transcript call") + 1:]]
        self.assertEqual(tail[0], ["guard", "denials", "matched", "retried", "share", "repeated"])
        self.assertIn(["b_guard", "3", "2", "1", "50.0%", "1"], tail)
        self.assertIn(["a_guard", "2", "2", "1", "50.0%", "0"], tail)

    def test_a_guard_with_nothing_matched_shows_no_share(self):
        self.hooks(deny("10:00:00", session="gone"))

        _, out = self.run_cmd("--retries")

        self.assertIn(["net_guard", "1", "0", "0", "-", "0"],
                      [line.split() for line in out.splitlines()])

    def test_the_command_text_is_never_printed(self):
        self.sample()

        for args in (("--retries",), ("--retries", "--json")):
            _, out = self.run_cmd(*args)
            for marker in ("ABC-123", "example.com", "/home/alice", "acme-org", "curl", "cat ",
                           "git", "Bash"):
                self.assertNotIn(marker, out)

    def test_without_the_flag_no_retry_block_is_printed(self):
        self.sample()

        _, out = self.run_cmd()

        self.assertNotIn("followed by a success", out)


class CommandClassTests(unittest.TestCase):
    def same(self, one, other):
        return (hookretry.command_class("Bash", {"command": one})
                == hookretry.command_class("Bash", {"command": other}))

    def test_a_shell_command_is_classed_by_its_program(self):
        self.assertTrue(self.same("git push origin main", "git status"))
        self.assertFalse(self.same("git push origin main", "curl https://example.com"))

    def test_leading_variable_assignments_are_skipped(self):
        self.assertTrue(self.same("TOKEN=abc DEBUG=1 git push", "git log"))

    def test_a_leading_change_of_directory_is_skipped(self):
        self.assertTrue(self.same("cd /home/alice/web-app && git push", "git log"))
        self.assertFalse(self.same("cd /home/alice/web-app && git push", "cd /home/alice"))

    def test_the_directory_of_the_program_is_ignored(self):
        self.assertTrue(self.same("/usr/bin/git push", "git log"))

    def test_any_other_tool_is_its_own_class(self):
        self.assertEqual(hookretry.command_class("Read", {"file_path": "/home/alice/a"}),
                         hookretry.command_class("Read", {"file_path": "/home/alice/b"}))
        self.assertNotEqual(hookretry.command_class("Read", {}),
                            hookretry.command_class("Write", {}))

    def test_a_shell_call_without_a_command_does_not_class_as_a_program(self):
        self.assertNotEqual(hookretry.command_class("Bash", {}),
                            hookretry.command_class("Bash", {"command": "git status"}))
        self.assertEqual(hookretry.command_class("Bash", None),
                         hookretry.command_class("Bash", {"command": "  "}))


if __name__ == "__main__":
    unittest.main()
