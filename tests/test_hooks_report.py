"""`rigops hooks` counts what each guard did, from the hook decision log."""
from __future__ import annotations

import contextlib
import datetime as dt
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from rigops import cli, hooklog
from rigops.cli import hooks as hooks_cli

SINCE = dt.datetime(2026, 3, 1, tzinfo=dt.timezone.utc)
UNTIL = dt.datetime(2026, 3, 31, tzinfo=dt.timezone.utc)
WINDOW = ("--since", "2026-03-01T00:00:00Z", "--until", "2026-03-31T00:00:00Z")
GUARD_KEYS = {"guard", "fires", "denials", "blocks", "rewrites", "denial_pct"}
REPORT_KEYS = {"since", "until", "rows", "skipped", "denials", "blocks", "rewrites", "guards"}


def row(ts, guard, decision=None, event="PreToolUse", **extra):
    out = {"ts": ts, "event": event, "tool": "Bash", "branch": guard, "ms": 1.5,
           "session_id": "s1"}
    if decision is not None:
        out["decision"] = decision
    return {**out, **extra}


def write_log(path: Path, rows) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(
        (r if isinstance(r, str) else json.dumps(r)) + "\n" for r in rows))


class _LogDir(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name) / "logs"

    def report(self, rows=None):
        if rows is not None:
            write_log(self.dir / "hooks.jsonl", rows)
        return hooklog.report(self.dir, SINCE, UNTIL)

    @staticmethod
    def guard(report, name):
        return next(g for g in report["guards"] if g["guard"] == name)


class GuardCountTests(_LogDir):
    def test_every_row_naming_a_guard_is_a_fire(self):
        report = self.report([
            row("2026-03-02T10:00:00Z", "path_guard", "allow"),
            row("2026-03-02T10:01:00Z", "path_guard", "deny"),
            row("2026-03-02T10:02:00Z", "path_guard"),
            row("2026-03-02T10:03:00Z", "net_guard", "log"),
        ])

        self.assertEqual(self.guard(report, "path_guard")["fires"], 3)
        self.assertEqual(self.guard(report, "net_guard")["fires"], 1)
        self.assertEqual(report["rows"], 4)

    def test_deny_and_block_before_a_tool_call_are_denials(self):
        report = self.report([
            row("2026-03-02T10:00:00Z", "path_guard", "deny"),
            row("2026-03-02T10:01:00Z", "path_guard", "block"),
            row("2026-03-02T10:02:00Z", "path_guard", "allow"),
        ])

        guard = self.guard(report, "path_guard")
        self.assertEqual((guard["denials"], guard["blocks"]), (2, 0))

    def test_a_refusal_on_another_event_is_a_block_not_a_denial(self):
        report = self.report([
            row("2026-03-02T10:00:00Z", "stop_gate", "block", event="Stop"),
            row("2026-03-02T10:01:00Z", "stop_gate", "deny", event="Stop"),
        ])

        guard = self.guard(report, "stop_gate")
        self.assertEqual((guard["denials"], guard["blocks"]), (0, 2))
        self.assertEqual((report["denials"], report["blocks"]), (0, 2))

    def test_rewrite_decisions_count_as_rewrites(self):
        report = self.report([
            row("2026-03-02T10:00:00Z", "path_guard", "rewrite"),
            row("2026-03-02T10:01:00Z", "path_guard", "rewrite"),
            row("2026-03-02T10:02:00Z", "path_guard", "deny"),
        ])

        guard = self.guard(report, "path_guard")
        self.assertEqual((guard["rewrites"], guard["denials"]), (2, 1))

    def test_the_window_includes_its_start_and_excludes_its_end(self):
        report = self.report([
            row("2026-02-28T23:59:59Z", "path_guard", "deny"),
            row("2026-03-01T00:00:00Z", "path_guard", "deny"),
            row("2026-03-30T23:59:59Z", "path_guard", "deny"),
            row("2026-03-31T00:00:00Z", "path_guard", "deny"),
        ])

        self.assertEqual((report["rows"], report["denials"], report["skipped"]), (2, 2, 0))

    def test_dated_rotations_are_read_and_other_files_are_not(self):
        denied = row("2026-03-05T10:00:00Z", "path_guard", "deny")
        write_log(self.dir / "hooks.jsonl", [denied])
        write_log(self.dir / "hooks.jsonl.2026-03-08", [denied, denied])
        for other in ("dispatch.jsonl", "hooks.jsonl.lock", "hooks.jsonl.bak", "hooks.json"):
            write_log(self.dir / other, [denied])

        self.assertEqual(self.report()["denials"], 3)

    def test_unreadable_rows_are_counted_not_raised(self):
        good = row("2026-03-02T10:00:00Z", "path_guard", "deny")
        no_ts = {k: v for k, v in good.items() if k != "ts"}
        no_guard = {k: v for k, v in good.items() if k != "branch"}
        report = self.report([
            good,
            '{"ts": "2026-03-02T10:00:00Z", "branch": "path_gu',
            "[1, 2]",
            {**good, "ts": "soon"},
            no_ts,
            {**good, "ts": "2026-03-02T10:00:00"},
            no_guard,
            {**good, "branch": ""},
            "[" * 200_000,
        ])

        self.assertEqual((report["rows"], report["skipped"]), (1, 8))

    def test_a_decision_that_is_not_text_is_no_decision(self):
        report = self.report([
            row("2026-03-02T10:00:00Z", "path_guard", ["deny"]),
            row("2026-03-02T10:01:00Z", "path_guard", {"deny": True}),
        ])

        guard = self.guard(report, "path_guard")
        self.assertEqual((guard["fires"], guard["denials"], guard["rewrites"]), (2, 0, 0))

    def test_a_row_outside_the_window_is_not_a_skipped_row(self):
        no_guard = {"ts": "2026-03-02T10:00:00Z", "event": "PreToolUse"}
        report = self.report([
            {**no_guard, "ts": "2026-02-27T10:00:00Z"},
            {**no_guard, "ts": "2026-04-02T10:00:00Z"},
            no_guard,
        ])

        self.assertEqual((report["rows"], report["skipped"]), (0, 1))

    @unittest.skipIf(os.geteuid() == 0, "root lists any directory")
    def test_a_directory_that_cannot_be_listed_is_an_empty_report(self):
        write_log(self.dir / "hooks.jsonl", [row("2026-03-02T10:00:00Z", "path_guard", "deny")])
        self.dir.chmod(0)
        self.addCleanup(self.dir.chmod, 0o700)

        self.assertEqual(self.report()["rows"], 0)

    def test_totals_add_up_across_guards(self):
        report = self.report(
            [row("2026-03-02T10:00:00Z", "path_guard", "deny")] * 3
            + [row("2026-03-02T10:00:00Z", "path_guard", "rewrite")]
            + [row("2026-03-02T10:00:00Z", "net_guard", "deny")]
            + [row("2026-03-02T10:00:00Z", "stop_gate", "block", event="Stop")] * 2
        )

        self.assertEqual(
            (report["denials"], report["blocks"], report["rewrites"]), (4, 2, 1))

    def test_each_guard_carries_its_share_of_all_denials(self):
        report = self.report(
            [row("2026-03-02T10:00:00Z", "path_guard", "deny")] * 3
            + [row("2026-03-02T10:00:00Z", "net_guard", "deny")]
            + [row("2026-03-02T10:00:00Z", "quiet_guard", "allow")]
        )

        shares = {g["guard"]: g["denial_pct"] for g in report["guards"]}
        self.assertEqual(shares, {"path_guard": 75.0, "net_guard": 25.0, "quiet_guard": 0.0})

    def test_the_share_is_zero_when_nothing_was_denied(self):
        report = self.report([row("2026-03-02T10:00:00Z", "quiet_guard", "allow")])

        self.assertEqual(self.guard(report, "quiet_guard")["denial_pct"], 0.0)

    def test_guards_come_most_denials_first_then_most_fires_then_by_name(self):
        ts = "2026-03-02T10:00:00Z"
        report = self.report([
            row(ts, "b_guard", "allow"),
            row(ts, "a_guard", "allow"),
            row(ts, "c_guard", "allow"), row(ts, "c_guard", "allow"),
            row(ts, "d_guard", "deny"),
            row(ts, "e_guard", "deny"), row(ts, "e_guard", "deny"),
        ])

        self.assertEqual([g["guard"] for g in report["guards"]],
                         ["e_guard", "d_guard", "c_guard", "a_guard", "b_guard"])

    def test_a_missing_directory_is_an_empty_report(self):
        report = hooklog.report(self.dir / "absent", SINCE, UNTIL)

        self.assertEqual((report["rows"], report["denials"], report["guards"]), (0, 0, []))

    def test_the_report_names_its_window_and_nothing_beyond_the_counts(self):
        report = self.report([row("2026-03-02T10:00:00Z", "path_guard", "deny")])

        self.assertEqual((report["since"], report["until"]),
                         ("2026-03-01T00:00:00Z", "2026-03-31T00:00:00Z"))
        self.assertEqual(set(report), REPORT_KEYS)
        self.assertEqual(set(report["guards"][0]), GUARD_KEYS)


class HooksCommandTests(_LogDir):
    def run_cmd(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = hooks_cli.main(["--log-dir", str(self.dir), *args])
        return code, out.getvalue()

    def sample(self):
        write_log(self.dir / "hooks.jsonl", [
            row("2026-03-02T10:00:00Z", "path_guard", "deny",
                command="curl https://example.com/ABC-123", cwd="/home/alice/web-app"),
            row("2026-03-02T10:01:00Z", "path_guard", "deny"),
            row("2026-03-02T10:02:00Z", "path_guard", "rewrite"),
            row("2026-03-02T10:03:00Z", "stop_gate", "block", event="Stop"),
        ])

    def test_json_is_one_versioned_object_with_the_counts(self):
        self.sample()

        code, out = self.run_cmd(*WINDOW, "--json")

        payload = json.loads(out)
        self.assertEqual(code, 0)
        self.assertEqual(payload["version"], 1)
        self.assertEqual(set(payload), REPORT_KEYS | {"version"})
        self.assertEqual(payload["guards"][0], {
            "guard": "path_guard", "fires": 3, "denials": 2, "blocks": 0, "rewrites": 1,
            "denial_pct": 100.0,
        })

    def test_the_table_has_the_totals_and_a_line_per_guard(self):
        self.sample()

        code, out = self.run_cmd(*WINDOW)

        lines = out.splitlines()
        self.assertEqual(code, 0)
        self.assertEqual(
            lines[0],
            "hook decisions 2026-03-01T00:00:00Z to 2026-03-31T00:00:00Z: "
            "4 rows, denials 2, blocks 1, rewrites 1")
        self.assertEqual(lines[1].split(),
                         ["guard", "fires", "denials", "share", "blocks", "rewrites"])
        cells = [line.split() for line in lines[3:]]
        self.assertEqual(cells, [
            ["path_guard", "3", "2", "100.0%", "0", "1"],
            ["stop_gate", "1", "0", "0.0%", "1", "0"],
        ])

    def test_only_counts_guard_names_and_dates_are_printed(self):
        self.sample()

        for form in ((), ("--json",)):
            with self.subTest(form=form):
                _, out = self.run_cmd(*WINDOW, *form)

                for marker in ("ABC-123", "example.com", "/home/alice", "curl", "Bash"):
                    self.assertNotIn(marker, out)

    def test_skipped_rows_are_reported(self):
        write_log(self.dir / "hooks.jsonl", [
            row("2026-03-02T10:00:00Z", "path_guard", "deny"), "{torn", "{torn"])

        _, out = self.run_cmd(*WINDOW)

        self.assertIn("unreadable rows skipped: 2", out.splitlines())

    def test_no_log_says_so_and_exits_0(self):
        code, out = self.run_cmd(*WINDOW)

        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines(), [f"no hook log in {self.dir}"])

    def test_no_log_is_still_a_versioned_object_as_json(self):
        code, out = self.run_cmd(*WINDOW, "--json")

        self.assertEqual(code, 0)
        self.assertEqual((json.loads(out)["version"], json.loads(out)["guards"]), (1, []))

    def test_the_default_window_is_the_last_30_days(self):
        now = dt.datetime.now(dt.timezone.utc)
        stamp = "%Y-%m-%dT%H:%M:%SZ"
        write_log(self.dir / "hooks.jsonl", [
            row((now - dt.timedelta(days=29)).strftime(stamp), "path_guard", "deny"),
            row((now - dt.timedelta(days=31)).strftime(stamp), "path_guard", "deny"),
        ])

        _, out = self.run_cmd("--json")

        self.assertEqual(json.loads(out)["denials"], 1)

    def test_the_default_directory_is_the_xdg_state_root_even_with_a_state_override(self):
        home = self.dir.parent
        write_log(home / "xdg" / "rigops" / "hooks.jsonl",
                  [row("2026-03-02T10:00:00Z", "path_guard", "deny")])
        env = {"XDG_STATE_HOME": str(home / "xdg"), "RIGOPS_STATE_DIR": str(home / "state")}
        out = io.StringIO()

        with mock.patch.dict(os.environ, env), contextlib.redirect_stdout(out):
            hooks_cli.main([*WINDOW, "--json"])

        self.assertEqual(json.loads(out.getvalue())["denials"], 1)

    def test_a_transcripts_directory_that_does_not_exist_exits_2(self):
        missing = self.dir.parent / "nowhere"
        for flag in ("--retries", "--usage"):
            err = io.StringIO()
            with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                code = hooks_cli.main(["--log-dir", str(self.dir), flag,
                                       "--transcripts-dir", str(missing)])

            self.assertEqual(code, 2, flag)
            self.assertIn(str(missing), err.getvalue())

    def test_a_missing_transcripts_directory_is_ignored_when_nothing_reads_it(self):
        self.sample()

        code, out = self.run_cmd(*WINDOW, "--transcripts-dir", str(self.dir.parent / "nowhere"))

        self.assertEqual(code, 0)
        self.assertIn("path_guard", out)

    def test_a_guard_name_with_a_lone_surrogate_still_prints_as_text(self):
        write_log(self.dir / "hooks.jsonl",
                  [row("2026-03-02T10:00:00Z", "odd\ud800guard", "deny")])
        projects = self.dir.parent / "projects"
        projects.mkdir()
        raw = io.BytesIO()
        out = io.TextIOWrapper(raw, encoding="utf-8")

        with contextlib.redirect_stdout(out):
            code = hooks_cli.main(["--log-dir", str(self.dir), *WINDOW, "--retries",
                                   "--transcripts-dir", str(projects)])
        out.flush()

        self.assertEqual(code, 0)
        self.assertEqual(raw.getvalue().decode().count("odd\\ud800guard"), 2)

    def test_an_unreadable_since_exits_2(self):
        err = io.StringIO()

        with contextlib.redirect_stderr(err):
            code = cli.main(["hooks", "--log-dir", str(self.dir), "--since", "garbage"])

        self.assertEqual(code, 2)
        self.assertIn("garbage", err.getvalue())


if __name__ == "__main__":
    unittest.main()
