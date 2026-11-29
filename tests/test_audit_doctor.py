from __future__ import annotations

import contextlib
import io
import json
import os
import signal
import tempfile
import time
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from rigops import backlog, config_spec, core, hook, launchd, registry, stamps
from rigops.cadence import deadline_findings, slack_for
from rigops.cli import doctor
from rigops.doctor import check_agents, check_budget, check_memory
from rigops.errors import RigopsError
from rigops.judge import (
    _judge_evidence_only_item,
    _judge_launchd_item,
    judge_job,
)

HOUR = 3600


def _item(**over):
    base = {
        "id": "row", "domain": "x", "trigger": "launchd.daily", "entry_point": "x",
        "output": "x", "cadence": "on-demand", "last_verified": "2026-08-01",
        "health": "-", "group": "G", "max_runtime_h": 6.0,
    }
    base.update(over)
    return base


def _aged_file(tmp, hours):
    path = Path(tmp) / "evidence"
    path.write_text("x")
    stamp = time.time() - hours * HOUR
    os.utime(path, (stamp, stamp))
    return path


class MaxAgeJudgeTests(unittest.TestCase):
    def _judge(self, age, **kw):
        return judge_job(
            runtime_h=None, max_runtime_h=6.0, last_exit_status=0, evidence_age_h=age,
            expected_interval_h=None, heal_cooldown_active=False, **kw,
        )[0]

    def test_on_demand_past_max_age_is_stale(self):
        self.assertEqual(self._judge(11.0, max_age_h=10.0), "stale")

    def test_on_demand_within_max_age_is_ok(self):
        self.assertEqual(self._judge(9.0, max_age_h=10.0), "ok")

    def test_on_demand_without_max_age_is_ok_at_any_age(self):
        self.assertEqual(self._judge(100000.0), "ok")

    def test_no_evidence_with_max_age_is_not_stale(self):
        self.assertEqual(self._judge(None, max_age_h=10.0), "ok")

    def test_item_with_stale_evidence_file_is_stale(self):
        with tempfile.TemporaryDirectory() as tmp:
            health = _aged_file(tmp, 11)
            job = _judge_evidence_only_item(_item(health=str(health), max_age_h=10.0), False)
            self.assertEqual(job["status"], "stale")
            job = _judge_evidence_only_item(_item(health=str(health)), False)
            self.assertEqual(job["status"], "ok")

    def test_launchd_item_honors_max_age(self):
        with tempfile.TemporaryDirectory() as tmp:
            health = _aged_file(tmp, 11)
            with (
                mock.patch.object(launchd, "is_loaded", return_value=True),
                mock.patch.object(launchd, "job_snapshot", return_value=(True, None, 0)),
            ):
                job = _judge_launchd_item(
                    _item(health=str(health), max_age_h=10.0, plist="/x/local.row.plist"),
                    ["local."], False,
                )
            self.assertEqual(job["status"], "stale")


class MaxAgeRegistryTests(unittest.TestCase):
    def _load(self, extra):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "registry.md"
            path.write_text(
                "schema: rigops.v1\nitems:\n  - id: a\n    domain: x\n    trigger: manual\n"
                "    entry_point: x\n    output: x\n    cadence: on-demand\n"
                f"    last_verified: 2026-08-01\n    health: -\n    group: G\n{extra}---\n"
            )
            return registry.load_registry(path)[0]

    def test_max_age_h_is_read_as_a_number(self):
        self.assertEqual(self._load("    max_age_h: 10\n")["max_age_h"], 10.0)

    def test_absent_or_blank_max_age_h_leaves_the_row_alone(self):
        self.assertNotIn("max_age_h", self._load(""))
        self.assertNotIn("max_age_h", self._load("    max_age_h:\n"))

    def test_invalid_max_age_h_is_rejected(self):
        for bad in ("soon", "0", "-3"):
            with self.subTest(bad), self.assertRaises(RigopsError):
                self._load(f"    max_age_h: {bad}\n")


class StaleSlackTests(unittest.TestCase):
    def _status(self, age, slack):
        return judge_job(
            runtime_h=None, max_runtime_h=6.0, last_exit_status=0, evidence_age_h=age,
            expected_interval_h=168.0, heal_cooldown_active=False, slack=slack,
        )[0]

    def test_default_slack_is_unchanged(self):
        self.assertEqual(self._status(168 * 1.3, 1.5), "ok")
        self.assertEqual(
            judge_job(
                runtime_h=None, max_runtime_h=6.0, last_exit_status=0,
                evidence_age_h=168 * 1.3, expected_interval_h=168.0,
                heal_cooldown_active=False,
            )[0],
            "ok",
        )

    def test_tighter_slack_marks_weekly_stale(self):
        self.assertEqual(self._status(168 * 1.3, 1.25), "stale")

    def test_slack_for_picks_the_cadence_kind_then_default(self):
        table = {"weekly": 1.25, "default": 2.0}
        self.assertEqual(slack_for("weekly Sun 03:00", table), 1.25)
        self.assertEqual(slack_for("daily 02:00", table), 2.0)
        self.assertEqual(slack_for("daily 02:00", None), 1.5)
        self.assertEqual(slack_for("weekly", {}), 1.5)

    def test_item_uses_configured_slack(self):
        with tempfile.TemporaryDirectory() as tmp:
            health = _aged_file(tmp, 168 * 1.3)
            item = _item(cadence="weekly Sun", health=str(health))
            self.assertEqual(_judge_evidence_only_item(item, False)["status"], "ok")
            job = _judge_evidence_only_item(item, False, {"weekly": 1.25})
            self.assertEqual(job["status"], "stale")

    def test_config_key_is_registered_and_validated(self):
        config_spec.validate({"doctor": {"stale_slack": {"weekly": 1.25}}})
        with self.assertRaises(RigopsError):
            config_spec.validate({"doctor": {"stale_slack": {"weekly": "x"}}})
        self.assertEqual(config_spec.DEFAULTS["doctor"]["stale_slack"], {})


class DeadlineTests(unittest.TestCase):
    def test_past_deadline_is_reported(self):
        found = deadline_findings([_item(cadence="deadline 2020-01-01")], date(2026, 11, 29))
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].severity, "warn")
        self.assertIn("deadline passed", found[0].symptom)

    def test_future_or_today_deadline_is_quiet(self):
        today = date(2026, 11, 29)
        self.assertEqual(deadline_findings([_item(cadence="deadline 2026-11-29")], today), [])
        self.assertEqual(deadline_findings([_item(cadence="deadline 2027-01-01")], today), [])

    def test_other_cadences_are_quiet(self):
        self.assertEqual(deadline_findings([_item(cadence="weekly")], date(2030, 1, 1)), [])


class NotJudgedTests(unittest.TestCase):
    def _jobs(self):
        return [
            {"id": "manual-row", "status": "unknown", "label": None, "evidence_age_h": None,
             "runtime_h": None, "action": "none"},
            {"id": "scheduled-row", "status": "unknown", "label": None, "evidence_age_h": None,
             "runtime_h": None, "action": "none"},
        ]

    def test_manual_rows_stay_out_of_the_not_judged_list(self):
        text = doctor.render_report(
            "ts", self._jobs(), [], [], "none", manual_ids=frozenset({"manual-row"}),
        )
        line = next(ln for ln in text.splitlines() if ln.startswith("not judged"))
        self.assertIn("scheduled-row", line)
        self.assertNotIn("manual-row", line)

    def test_default_lists_every_unjudged_row(self):
        text = doctor.render_report("ts", self._jobs(), [], [], "none")
        line = next(ln for ln in text.splitlines() if ln.startswith("not judged"))
        self.assertIn("manual-row", line)


class SessionStampTests(unittest.TestCase):
    def _sessions(self, tmp, rows):
        root = Path(tmp) / "sessions" / "acct" / "org"
        root.mkdir(parents=True)
        for name, body in rows.items():
            (root / f"local_{name}.json").write_text(json.dumps(body))
        return str(Path(tmp) / "sessions" / "*" / "*" / "local_*.json")

    def test_stamp_mtime_is_the_newest_matching_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            pattern = self._sessions(tmp, {
                "a": {"scheduledTaskId": "gap", "createdAt": 1_700_000_000_000},
                "b": {"scheduledTaskId": "gap", "createdAt": 1_700_500_000_000},
                "c": {"scheduledTaskId": "other", "createdAt": 1_800_000_000_000},
                "d": {"scheduledTaskId": None, "createdAt": 1_900_000_000_000},
            })
            stamp = Path(tmp) / "state" / "gap-last-run"
            written = stamps.write_task_stamps(
                [{"task_id": "gap", "stamp": str(stamp), "sessions": pattern}])
            self.assertEqual(written, [str(stamp)])
            self.assertEqual(int(stamp.stat().st_mtime), 1_700_500_000)

    def test_no_matching_session_writes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            pattern = self._sessions(tmp, {"a": {"scheduledTaskId": "x", "createdAt": 5}})
            stamp = Path(tmp) / "gap-last-run"
            self.assertEqual(
                stamps.write_task_stamps(
                    [{"task_id": "gap", "stamp": str(stamp), "sessions": pattern}]), [])
            self.assertFalse(stamp.exists())

    def test_unreadable_session_files_are_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            pattern = self._sessions(tmp, {"a": {"scheduledTaskId": "gap", "createdAt": 7000}})
            (Path(tmp) / "sessions" / "acct" / "org" / "local_bad.json").write_text("{nope")
            stamp = Path(tmp) / "gap-last-run"
            stamps.write_task_stamps([{"task_id": "gap", "stamp": str(stamp), "sessions": pattern}])
            self.assertEqual(int(stamp.stat().st_mtime), 7)

    def test_config_key_is_registered(self):
        config_spec.validate({"doctor": {"session_stamps": [{"task_id": "t", "stamp": "/s"}]}})
        self.assertEqual(config_spec.DEFAULTS["doctor"]["session_stamps"], [])


class BacklogAppendTests(unittest.TestCase):
    def _finding(self, key="k"):
        return core.Finding(
            check="levers", area="metrics", symptom="a metric rose", evidence="e", fix="f", key=key,
        )

    def _file(self, tmp):
        path = Path(tmp) / "backlog.md"
        path.write_text("# Backlog\n\n## Open\n\n## Done\n")
        return path

    def test_appends_once_per_breach(self):
        areas = ["metrics"]
        with tempfile.TemporaryDirectory() as tmp:
            path = self._file(tmp)
            first = backlog.append_findings(path, [self._finding()], areas, "2026-11-29")
            second = backlog.append_findings(path, [self._finding()], areas, "2026-11-30")
            text = path.read_text()
            self.assertEqual(len(first), 1)
            self.assertEqual(second, [])
            self.assertEqual(text.count(f"[doctor:{self._finding().id}]"), 1)
            self.assertEqual(backlog.lint(text, areas)["malformed"], [])

    def test_a_done_line_still_counts_as_the_breach_recorded(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._file(tmp)
            backlog.append_findings(path, [self._finding()], ["metrics"], "2026-11-29")
            path.write_text(path.read_text().replace("- [ ]", "- [x]"))
            self.assertEqual(
                backlog.append_findings(path, [self._finding()], ["metrics"], "2026-12-01"), [])

    def test_unknown_area_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                backlog.append_findings(self._file(tmp), [self._finding()], ["jobs"], "2026-11-29")


class DoctorBacklogRunTests(unittest.TestCase):
    def setUp(self):
        self._env = dict(os.environ)
        tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(tmpdir.cleanup)
        self.tmp = Path(tmpdir.name)
        os.environ["RIGOPS_STATE_DIR"] = str(self.tmp / "state")
        os.environ["XDG_STATE_HOME"] = str(self.tmp / "xdg")
        os.environ["RIGOPS_CONFIG"] = str(self.tmp / "config.json")
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(self._env)))
        self.backlog = self.tmp / "backlog.md"
        self.backlog.write_text("# Backlog\n\n## Open\n\n## Done\n")
        self.registry = self.tmp / "registry.md"
        self.registry.write_text(
            "schema: rigops.v1\nitems:\n  - id: late\n    domain: x\n    trigger: manual\n"
            "    entry_point: x\n    output: x\n    cadence: deadline 2020-01-01\n"
            "    last_verified: 2026-08-01\n    health: -\n    group: G\n---\n"
        )

    def _config(self, **doctor_keys):
        (self.tmp / "config.json").write_text(json.dumps({
            "backlog": {"path": str(self.backlog)}, "doctor": doctor_keys,
        }))
        os.chmod(self.tmp / "config.json", 0o600)

    def _run(self, *flags):
        buf = io.StringIO()
        with (
            contextlib.redirect_stdout(buf),
            mock.patch.object(doctor, "default_supervisor", return_value="none"),
        ):
            code = doctor.main(["--registry", str(self.registry), "--no-config", *flags])
        return code, buf.getvalue()

    def test_fleet_run_writes_session_stamps_report_and_config_only_do_not(self):
        self._config()
        with mock.patch.object(doctor.session_stamps, "write_task_stamps") as write:
            self._run()
            self.assertEqual(write.call_count, 1)
            self._run("--report")
            self.assertEqual(write.call_count, 1)
            with contextlib.redirect_stdout(io.StringIO()):
                doctor.main(["--config-only"])
            self.assertEqual(write.call_count, 1)

    def test_fleet_run_passes_the_configured_stamps(self):
        stamps_cfg = [{"task_id": "t", "stamp": "/s", "sessions": "/x/*"}]
        self._config(session_stamps=stamps_cfg)
        with mock.patch.object(doctor.session_stamps, "write_task_stamps") as write:
            self._run()
        write.assert_called_once_with(stamps_cfg)

    def test_unloadable_config_still_records_a_failing_gate_the_card_shows(self):
        (self.tmp / "config.json").write_text(
            json.dumps({"include": [str(self.tmp / "gone.json")]}))
        os.chmod(self.tmp / "config.json", 0o600)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(self._run("--exit-zero")[0], 0)
        record = json.loads(core.local_state_path(core.GATES_STATE_NAME).read_text())
        self.assertEqual([(g["kind"], g["status"]) for g in record["gates"]], [("config", "fail")])
        self.assertIn("config load fail", hook._stale_line(record, {}))

    def _break_config(self):
        (self.tmp / "config.json").write_text(
            json.dumps({"include": [str(self.tmp / "gone.json")]}))
        os.chmod(self.tmp / "config.json", 0o600)

    def test_exit_zero_still_prints_the_load_error(self):
        self._break_config()
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self._run("--exit-zero")
        self.assertIn("error: config ", err.getvalue())
        self.assertIn("include file missing", err.getvalue())

    def test_config_only_with_a_broken_config_writes_no_gate(self):
        self._break_config()
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(doctor.main(["--config-only", "--exit-zero"]), 0)
        self.assertFalse(core.local_state_path(core.GATES_STATE_NAME).exists())

    def test_load_gate_keeps_its_first_since_across_runs(self):
        self._break_config()
        path = core.local_state_path(core.GATES_STATE_NAME)
        with contextlib.redirect_stderr(io.StringIO()):
            self._run("--exit-zero")
        record = json.loads(path.read_text())
        record["gates"][0]["since"] = "2020-01-01T00:00:00Z"
        path.write_text(json.dumps(record))
        with contextlib.redirect_stderr(io.StringIO()):
            self._run("--exit-zero")
        self.assertEqual(json.loads(path.read_text())["gates"][0]["since"], "2020-01-01T00:00:00Z")

    def test_unloadable_config_without_exit_zero_still_errors_and_records(self):
        (self.tmp / "config.json").write_text(
            json.dumps({"include": [str(self.tmp / "gone.json")]}))
        os.chmod(self.tmp / "config.json", 0o600)
        with self.assertRaises(RigopsError):
            self._run()
        self.assertTrue(core.local_state_path(core.GATES_STATE_NAME).exists())

    def test_report_leaves_manual_rows_out_of_the_not_judged_line(self):
        self._config()
        self.registry.write_text(
            self.registry.read_text().replace("---\n", "", 1) .rstrip("-\n")
            + "\n  - id: sched\n    domain: x\n    trigger: launchd.daily\n"
            "    entry_point: x\n    output: x\n    cadence: daily\n"
            "    last_verified: 2026-08-01\n    health: -\n    group: G\n---\n")
        _, out = self._run("--report")
        line = next((ln for ln in out.splitlines() if ln.startswith("not judged")), "")
        self.assertIn("sched", line)
        self.assertNotIn("late", line)

    def test_default_never_touches_the_backlog_and_still_warns(self):
        self._config()
        before = self.backlog.read_text()
        _, out = self._run()
        self.assertEqual(self.backlog.read_text(), before)
        self.assertIn("deadline passed", out)

    def test_enabled_appends_once_across_runs(self):
        self._config(backlog_append=True)
        self._run()
        self._run()
        self.assertEqual(self.backlog.read_text().count("[doctor:"), 1)

    def test_unappendable_line_refuses_ok(self):
        self._config(backlog_append=True)
        self.backlog.write_text("# Backlog\n\nno heading here\n")
        code, out = self._run()
        self.assertEqual(code, 2)
        self.assertNotIn("rigops doctor: OK", out)
        self.assertIn("backlog", out)


class AgentBashTests(unittest.TestCase):
    def _run(self, text):
        with tempfile.TemporaryDirectory() as tmp:
            agents = Path(tmp) / "agents"
            agents.mkdir()
            (agents / "a.md").write_text(text)
            with mock.patch.object(core, "CLAUDE_DIR", Path(tmp)):
                return check_agents.run({})

    def test_read_only_agent_with_bash_and_no_reason_is_rejected(self):
        found = self._run(
            "---\nname: a\ndescription: Triage.\ntools: [read, bash]\n---\nRead-only.\n")
        self.assertEqual([f.key for f in found], ["read_only_bash:a"])

    def test_scoped_bash_form_is_still_bash(self):
        found = self._run(
            "---\nname: a\ndescription: Triage.\ntools: Read, Bash(git:*)\n---\nRead-only.\n")
        self.assertEqual(len(found), 1)

    def test_stated_reason_allows_bash(self):
        found = self._run(
            "---\nname: a\ndescription: Triage.\ntools: [read, bash]\n"
            "bash_reason: runs the linter\n---\nRead-only.\n")
        self.assertEqual(found, [])

    def test_read_only_without_bash_and_bash_without_claim_are_quiet(self):
        self.assertEqual(self._run(
            "---\nname: a\ndescription: Triage.\ntools: [read]\n---\nRead-only.\n"), [])
        self.assertEqual(self._run(
            "---\nname: a\ndescription: Builds.\ntools: [read, bash]\n---\nRuns builds.\n"), [])

    def test_no_tools_line_grants_bash_to_a_read_only_agent(self):
        found = self._run("---\nname: a\ndescription: Triage.\n---\nRead-only.\n")
        self.assertIn("read_only_bash:a", [f.key for f in found])

    def test_evidence_is_a_plain_path_for_the_staged_filter(self):
        found = self._run(
            "---\nname: a\ndescription: Triage.\ntools: [read, bash, edit]\n---\nRead-only.\n")
        self.assertEqual(len(found), 2)
        for f in found:
            self.assertTrue(f.evidence.endswith("a.md"), f.evidence)
            self.assertIn("tools=", f.symptom)

    def _rendered(self, header_line, source=None, body_extra=""):
        """Run the check on one rendered agent under a temp HOME holding ~/rig."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name).resolve()
        (home / "rig" / "agents").mkdir(parents=True)
        if source is not None:
            source(home / "rig" / "agents")
        agents = home / ".claude" / "agents"
        agents.mkdir(parents=True)
        (agents / "a.md").write_text(
            "---\nname: a\ndescription: Triage.\ntools: Read, Bash\n---\n"
            f"{header_line.format(home=home)}\nRead-only.\n{body_extra}")
        with (mock.patch.dict(os.environ, {"HOME": str(home)}),
              mock.patch.object(core, "CLAUDE_DIR", home / ".claude")):
            return check_agents.run({})

    @staticmethod
    def _write_source(directory, text="---\nname: a\nbash_reason: runs the tests\n---\n"):
        (directory / "a.md").write_text(text)

    def test_tilde_header_resolves_under_home(self):
        header = "<!-- rendered by rigops render from ~/rig/agents/a.md; edit the source -->"
        self.assertEqual(self._rendered(header, self._write_source), [])

    def test_absolute_header_inside_the_root_is_read(self):
        header = "<!-- rendered by rigops render from {home}/rig/agents/a.md; edit -->"
        self.assertEqual(self._rendered(header, self._write_source), [])

    def test_source_without_a_reason_still_fails(self):
        header = "<!-- rendered by rigops render from ~/rig/agents/a.md; edit -->"
        found = self._rendered(header, lambda d: self._write_source(d, "---\nname: a\n---\n"))
        self.assertEqual(len(found), 1)

    def test_missing_source_is_named_in_the_finding(self):
        found = self._rendered("<!-- rendered by rigops render from ~/rig/agents/a.md; edit -->")
        self.assertEqual(len(found), 1)
        self.assertIn("source missing: ", found[0].symptom)
        self.assertIn("/rig/agents/a.md", found[0].symptom)

    def test_unreadable_source_is_named_in_the_finding(self):
        def locked(directory):
            self._write_source(directory)
            os.chmod(directory / "a.md", 0o000)
            self.addCleanup(os.chmod, directory / "a.md", 0o600)
        found = self._rendered(
            "<!-- rendered by rigops render from ~/rig/agents/a.md; edit -->", locked)
        self.assertEqual(len(found), 1)
        self.assertIn("source unreadable: ", found[0].symptom)

    def test_directory_source_is_named_in_the_finding(self):
        found = self._rendered(
            "<!-- rendered by rigops render from ~/rig/agents; edit -->", self._write_source)
        self.assertEqual(len(found), 1)
        self.assertIn("source is a directory: ", found[0].symptom)

    def test_source_outside_the_rig_root_is_refused(self):
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        (Path(outside.name) / "a.md").write_text("---\nbash_reason: sneaky\n---\n")
        found = self._rendered(
            f"<!-- rendered by rigops render from {outside.name}/a.md; edit -->")
        self.assertEqual(len(found), 1)
        self.assertIn("source outside ~/rig: ", found[0].symptom)
        self.assertIn(outside.name, found[0].symptom)

    def _guarded(self, seconds=3):
        def fired(signum, frame):
            raise AssertionError("check blocked on the header source")
        old = signal.signal(signal.SIGALRM, fired)
        self.addCleanup(signal.signal, signal.SIGALRM, old)
        signal.alarm(seconds)
        self.addCleanup(signal.alarm, 0)

    def test_fifo_source_is_named_and_never_opened(self):
        self._guarded()
        found = self._rendered(
            "<!-- rendered by rigops render from ~/rig/agents/a.md; edit -->",
            lambda d: os.mkfifo(d / "a.md"))
        self.assertEqual(len(found), 1)
        self.assertIn("source is not a regular file: ", found[0].symptom)

    def test_nul_in_header_path_is_named_not_raised(self):
        found = self._rendered("<!-- rendered by rigops render from ~/rig/a\x00b.md; edit -->")
        self.assertEqual(len(found), 1)
        self.assertIn("source unreadable: ", found[0].symptom)

    def test_broken_header_without_a_read_only_claim_is_quiet(self):
        for header in ("<!-- rendered by rigops render from ~/rig/a\x00b.md; edit -->",
                       "<!-- rendered by rigops render from ~/rig/agents/a.md; edit -->"):
            tmp = tempfile.TemporaryDirectory()
            self.addCleanup(tmp.cleanup)
            home = Path(tmp.name).resolve()
            (home / "rig" / "agents").mkdir(parents=True)
            os.mkfifo(home / "rig" / "agents" / "a.md")
            agents = home / ".claude" / "agents"
            agents.mkdir(parents=True)
            (agents / "a.md").write_text(
                f"---\nname: a\ndescription: Triage.\ntools: Read, Bash\n---\n{header}\nTriages.\n")
            self._guarded()
            with (mock.patch.dict(os.environ, {"HOME": str(home)}),
                  mock.patch.object(core, "CLAUDE_DIR", home / ".claude")):
                self.assertEqual(check_agents.run({}), [])

    def test_header_text_in_the_body_is_not_a_header(self):
        found = self._rendered(
            "plain line", self._write_source,
            body_extra="<!-- rendered by x from ~/rig/agents/a.md; later -->\n")
        self.assertEqual(len(found), 1)

    def test_rendered_frontmatter_reason_still_clears_a_bad_source(self):
        found = self._run(
            "---\nname: a\ndescription: Triage.\ntools: Read, Bash\nbash_reason: runs tests\n---\n"
            "<!-- rendered by rigops render from /nonexistent/a.md; edit -->\nRead-only.\n")
        self.assertEqual(found, [])

    def test_staged_filter_matches_the_bash_finding(self):
        found = self._run(
            "---\nname: a\ndescription: Triage.\ntools: [read, bash]\n---\nRead-only.\n")
        paths = doctor._finding_paths(found[0])
        self.assertTrue(all(p.endswith("/agents/a.md") for p in paths) and paths)


class BudgetMeasuredTests(unittest.TestCase):
    def _claude(self, tmp, law_bytes):
        claude = Path(tmp) / "claude"
        (claude / "rules").mkdir(parents=True)
        (claude / "CLAUDE.md").write_text("x" * law_bytes)
        return claude

    def test_real_files_are_measured_and_ceiling_comes_from_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            claude = self._claude(tmp, 4000)
            with mock.patch.object(core, "CLAUDE_DIR", claude):
                self.assertEqual(check_budget.tokens({}), 1000)
                ok_cfg = {"doctor": {"budget": {"always_on_tokens": 1000}}}
                self.assertEqual(check_budget.run(ok_cfg), [])
                found = check_budget.run({"doctor": {"budget": {"always_on_tokens": 999}}})
                self.assertEqual([f.key for f in found], ["always_on"])

    def test_legacy_fixed_tokens_is_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            claude = self._claude(tmp, 400)
            cfg = {"context": {"preload": {"fixed_tokens": 99999}}}
            with mock.patch.object(core, "CLAUDE_DIR", claude):
                self.assertEqual(check_budget.run(cfg), [])
                self.assertEqual(check_budget.tokens(cfg), 100)


class MemoryLineLengthTests(unittest.TestCase):
    def _run(self, cfg, line):
        with tempfile.TemporaryDirectory() as tmp:
            mem = Path(tmp) / "memory"
            mem.mkdir()
            (mem / "note.md").write_text("n")
            (mem / "MEMORY.md").write_text(f"{line}\n")
            cfg = {**cfg, "doctor": {**cfg.get("doctor", {}), "memory": {
                **cfg.get("doctor", {}).get("memory", {}),
                "sources": [str(mem / "*.md")]}}}
            with mock.patch.object(check_memory, "MEMORY_NOTE_RE") as pat:
                pat.search.return_value = True
                return check_memory.run(cfg)

    LONG = "- [Note](note.md) " + "y" * 200

    def test_long_line_is_flagged_when_the_cap_is_set(self):
        cfg = {"doctor": {"memory": {"index_line_max_chars": 150}}}
        found = self._run(cfg, self.LONG)
        self.assertEqual([f.symptom for f in found if "chars" in f.symptom].__len__(), 1)

    def test_short_line_and_unset_cap_stay_quiet(self):
        cfg = {"doctor": {"memory": {"index_line_max_chars": 150}}}
        self.assertEqual(self._run(cfg, "- [Note](note.md) short"), [])
        self.assertEqual(self._run({}, self.LONG), [])


if __name__ == "__main__":
    unittest.main()


class EvidenceFileFallbackTests(unittest.TestCase):
    def _load(self, health, extra):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "registry.md"
            path.write_text(
                "schema: rigops.v1\nitems:\n  - id: a\n    domain: x\n    trigger: claude-mcp\n"
                "    entry_point: x\n    output: x\n    cadence: weekly\n"
                f"    last_verified: 2026-08-01\n    health: {health}\n    group: G\n{extra}---\n"
            )
            return registry.load_registry(path)[0]

    def test_evidence_file_fills_a_dash_health(self):
        item = self._load("-", "    evidence_file: /tmp/run-stamp\n")
        self.assertEqual(item["health"], "/tmp/run-stamp")

    def test_health_of_its_own_wins_over_evidence_file(self):
        item = self._load("/tmp/own", "    evidence_file: /tmp/run-stamp\n")
        self.assertEqual(item["health"], "/tmp/own")

    def test_dash_health_without_evidence_file_stays_unjudged(self):
        self.assertEqual(self._load("-", "")["health"], "-")

    def test_fallback_file_is_judged(self):
        with tempfile.TemporaryDirectory() as tmp:
            stamp = _aged_file(tmp, 11)
            item = self._load("-", f"    evidence_file: {stamp}\n")
            item.update(cadence="daily", max_runtime_h=6.0)
            job = _judge_evidence_only_item(item, False)
            self.assertIsNotNone(job["evidence_age_h"])
