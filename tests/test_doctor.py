from __future__ import annotations

import contextlib
import io
import json
import os
import shlex
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from rigops import core, guard_state, launchd
from rigops import notify as rigops_notify
from rigops.cli import doctor

REPO_ROOT = Path(__file__).resolve().parent.parent
def pin_launchd_supervisor(case: unittest.TestCase) -> None:
    # The heal tests mock launchd; the default supervisor follows the host platform.
    patcher = mock.patch.object(doctor, "default_supervisor", return_value="launchd")
    patcher.start()
    case.addCleanup(patcher.stop)

HUNG_ITEM = """\
  - id: job-hung
    domain: x
    trigger: launchd.daily
    entry_point: x
    output: x
    cadence: daily 02:00
    last_verified: 2026-08-01
    health: -
    group: AUTOMATED-LAUNCHD
    plist: /fake/local.job-hung.plist
    max_runtime_h: 1
"""

FAILING_ITEM = """\
  - id: job-failing
    domain: x
    trigger: launchd.daily
    entry_point: x
    output: x
    cadence: on-demand
    last_verified: 2026-08-01
    health: -
    group: AUTOMATED-LAUNCHD
    plist: /fake/local.job-failing.plist
"""

OK_ITEM = """\
  - id: job-ok
    domain: x
    trigger: launchd.daily
    entry_point: x
    output: x
    cadence: on-demand
    last_verified: 2026-08-01
    health: -
    group: AUTOMATED-LAUNCHD
    plist: /fake/local.job-ok.plist
"""

UNRELATED_PLIST_ITEM = """\
  - id: job-hung
    domain: x
    trigger: launchd.daily
    entry_point: x
    output: x
    cadence: daily 02:00
    last_verified: 2026-08-01
    health: -
    group: AUTOMATED-LAUNCHD
    plist: /fake/com.unrelated.daemon.plist
    max_runtime_h: 1
"""


NO_LABEL_ITEM = """\
  - id: job-nolabel
    domain: x
    trigger: launchd.daily
    entry_point: x
    output: x
    cadence: daily 02:00
    last_verified: 2026-08-01
    health: -
    group: AUTOMATED-LAUNCHD
"""


def _write_registry(tmp: str, *item_texts: str) -> Path:
    path = Path(tmp) / "registry.md"
    path.write_text("schema: rigops.v1\nitems:\n" + "".join(item_texts) + "---\n")
    return path


def _run_doctor(args: list) -> tuple:
    """Run the fleet half only.

    These tests isolate the state dir and the config but not HOME, so the config
    checks would read the real instruction surface and let an unrelated finding
    decide the exit code. The config checks have their own suite.
    """
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = doctor.main(list(args) + ["--no-config"])
    return code, buf.getvalue()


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


class SaveJsonConcurrencyTests(unittest.TestCase):
    def test_two_runs_saving_one_state_file_both_finish(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "doctor" / "kicked.json"
            _second_writer_lands_mid_write(
                lambda: doctor._save_json(path, {"run": "first"}),
                lambda: doctor._save_json(path, {"run": "second"}),
            )
            self.assertEqual(json.loads(path.read_text()), {"run": "first"})
            self.assertEqual([p.name for p in path.parent.iterdir()], ["kicked.json"])


class CheckSelectionTests(unittest.TestCase):
    def test_unknown_check_name_is_rejected_rather_than_selecting_nothing(self):
        """A typo must not filter every check out and then report a clean rig."""
        with contextlib.redirect_stderr(io.StringIO()) as err:
            with self.assertRaises(SystemExit) as raised:
                doctor.main(["--config-only", "--check", "pointrs"])
        self.assertEqual(raised.exception.code, 2)
        self.assertIn("invalid choice", err.getvalue())


class EnvIsolatedTestCase(unittest.TestCase):
    def setUp(self):
        pin_launchd_supervisor(self)
        self._env = dict(os.environ)
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp = self._tmpdir.name
        os.environ["RIGOPS_STATE_DIR"] = str(Path(self.tmp) / "state")
        os.environ["RIGOPS_CONFIG"] = str(Path(self.tmp) / "config.json")
        # local_state_path (the gates record) reads XDG_STATE_HOME, not
        # RIGOPS_STATE_DIR, by design: it must stay off a shared state dir.
        os.environ["XDG_STATE_HOME"] = str(Path(self.tmp) / "xdg-state")

    def tearDown(self):
        self._tmpdir.cleanup()
        os.environ.clear()
        os.environ.update(self._env)


class ReportOnlyDefaultTests(EnvIsolatedTestCase):
    def test_hung_job_not_killed_without_heal_flag(self):
        registry_path = _write_registry(self.tmp, HUNG_ITEM)
        with (
            mock.patch.object(launchd, "is_loaded", return_value=True),
            mock.patch.object(launchd, "job_snapshot", return_value=(True, 4242, None)),
            mock.patch.object(launchd, "runtime_hours", return_value=2.5),
            mock.patch.object(launchd, "terminate_process_group") as m_term,
            mock.patch.object(launchd, "kickstart") as m_kick,
        ):
            code, out = _run_doctor(["--json", "--registry", str(registry_path)])
        m_term.assert_not_called()
        m_kick.assert_not_called()
        payload = json.loads(out)
        self.assertEqual(payload["jobs"][0]["status"], "hung")
        self.assertEqual(payload["jobs"][0]["action"], "kill")
        self.assertGreaterEqual(payload["fail_count"], 1)
        self.assertEqual(code, 1)

    def test_failing_job_not_kickstarted_without_heal_flag(self):
        registry_path = _write_registry(self.tmp, FAILING_ITEM)
        with (
            mock.patch.object(launchd, "is_loaded", return_value=True),
            mock.patch.object(launchd, "job_snapshot", return_value=(True, None, 1)),
            mock.patch.object(launchd, "kickstart") as m_kick,
        ):
            code, out = _run_doctor(["--json", "--registry", str(registry_path)])
        m_kick.assert_not_called()
        payload = json.loads(out)
        self.assertEqual(payload["jobs"][0]["status"], "failing")
        self.assertGreaterEqual(payload["fail_count"], 1)
        self.assertEqual(code, 1)


class HealFlagTests(EnvIsolatedTestCase):
    def test_heal_kills_hung_job(self):
        registry_path = _write_registry(self.tmp, HUNG_ITEM)
        with (
            mock.patch.object(launchd, "is_loaded", return_value=True),
            mock.patch.object(launchd, "job_snapshot", return_value=(True, 4242, None)),
            mock.patch.object(launchd, "runtime_hours", return_value=2.5),
            mock.patch.object(launchd, "job_pid", return_value=4242),
            mock.patch.object(launchd, "terminate_process_group", return_value=[]) as m_term,
        ):
            code, out = _run_doctor(["--heal", "--json", "--registry", str(registry_path)])
        m_term.assert_called_once_with(4242, 5)
        payload = json.loads(out)
        self.assertIn("terminated hung job job-hung", " ".join(payload["healed"]))
        self.assertGreaterEqual(payload["fail_count"], 1)
        self.assertEqual(code, 1)

    def _heal_stamps_path(self) -> Path:
        return Path(self.tmp) / "state" / "doctor" / "heal-stamps.json"

    def _heal_hung_job(self, outcome):
        registry_path = _write_registry(self.tmp, HUNG_ITEM)
        with (
            mock.patch.object(launchd, "is_loaded", return_value=True),
            mock.patch.object(launchd, "job_snapshot", return_value=(True, 4242, None)),
            mock.patch.object(launchd, "runtime_hours", return_value=2.5),
            mock.patch.object(launchd, "job_pid", return_value=4242),
            mock.patch.object(launchd, "terminate_process_group", return_value=outcome),
        ):
            _, out = _run_doctor(["--heal", "--json", "--registry", str(registry_path)])
        return json.loads(out)["healed"]

    def test_heal_names_the_processes_that_outlived_the_kill(self):
        self.assertEqual(
            self._heal_hung_job([4243, 4244]),
            ["hung job job-hung (pid 4242) not fully stopped, still running: 4243, 4244"],
        )
        stamps = guard_state.unwrap(json.loads(self._heal_stamps_path().read_text()))[0]
        self.assertEqual(set(stamps), {"job-hung", doctor.KILL_PREFIX + "job-hung"})

    def test_heal_says_when_a_hung_job_was_not_signalled(self):
        self.assertEqual(
            self._heal_hung_job(None), ["could not signal hung job job-hung (pid 4242)"])
        self.assertFalse(self._heal_stamps_path().exists())

    def test_heal_kickstarts_failing_job(self):
        registry_path = _write_registry(self.tmp, FAILING_ITEM)
        with (
            mock.patch.object(launchd, "is_loaded", return_value=True),
            mock.patch.object(launchd, "job_snapshot", return_value=(True, None, 1)),
            mock.patch.object(launchd, "kickstart", return_value=True) as m_kick,
        ):
            code, out = _run_doctor(["--heal", "--json", "--registry", str(registry_path)])
        m_kick.assert_called_once_with("local.job-failing")
        payload = json.loads(out)
        self.assertEqual(payload["jobs"][0]["action"], "kickstart")
        self.assertGreaterEqual(payload["fail_count"], 1)
        self.assertEqual(code, 1)


class SupervisorNoneTests(EnvIsolatedTestCase):
    def test_skips_launchd_entirely(self):
        evidence = Path(self.tmp) / "fresh.log"
        evidence.write_text("ok\n")
        item = OK_ITEM.replace("health: -", f"health: {evidence}")
        registry_path = _write_registry(self.tmp, item)

        def _fail(*a, **k):
            raise AssertionError("launchd must not be called in --supervisor none")

        with (
            mock.patch.object(launchd, "job_pid", side_effect=_fail),
            mock.patch.object(launchd, "is_loaded", side_effect=_fail),
            mock.patch.object(launchd, "last_exit_status", side_effect=_fail),
            mock.patch.object(launchd, "job_snapshot", side_effect=_fail),
            mock.patch.object(launchd, "runtime_hours", side_effect=_fail),
            mock.patch.object(launchd, "kickstart", side_effect=_fail),
            mock.patch.object(launchd, "terminate_process_group", side_effect=_fail),
        ):
            code, out = _run_doctor(
                ["--heal", "--json", "--supervisor", "none", "--registry", str(registry_path)]
            )
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload["jobs"][0]["status"], "ok")


class EvidenceFallbackTests(EnvIsolatedTestCase):
    def _judge_without_a_label(self, item_text: str) -> dict:
        registry_path = _write_registry(self.tmp, item_text)

        def _fail(*a, **k):
            raise AssertionError("an unresolved label must not reach launchctl")

        with (
            mock.patch.object(launchd, "is_loaded", return_value=False),
            mock.patch.object(launchd, "job_snapshot", side_effect=_fail),
        ):
            code, out = _run_doctor(["--json", "--registry", str(registry_path)])
        self.assertEqual(code, 0)
        return json.loads(out)["jobs"][0]

    def _item_with_evidence(self, age_h: float) -> str:
        evidence = Path(self.tmp) / "evidence.log"
        evidence.write_text("ran\n")
        mtime = time.time() - age_h * 3600
        os.utime(evidence, (mtime, mtime))
        return NO_LABEL_ITEM.replace("health: -", f"health: {evidence}")

    def test_fresh_evidence_judges_ok(self):
        job = self._judge_without_a_label(self._item_with_evidence(1))
        self.assertEqual(job["status"], "ok")
        self.assertIsNone(job["label"])

    def test_evidence_past_the_cadence_judges_stale(self):
        job = self._judge_without_a_label(self._item_with_evidence(40))
        self.assertEqual(job["status"], "stale")
        self.assertEqual(job["action"], "none")
        self.assertIsNone(job["label"])

    def test_no_label_and_no_evidence_stays_unknown(self):
        job = self._judge_without_a_label(NO_LABEL_ITEM)
        self.assertEqual(job["status"], "unknown")
        self.assertEqual(job["action"], "none")
        self.assertIsNone(job["label"])
        self.assertIsNone(job["evidence_age_h"])


class UnjudgedFooterTests(EnvIsolatedTestCase):
    def _mixed_registry(self) -> Path:
        second = NO_LABEL_ITEM.replace("job-nolabel", "job-nolabel-2")
        return _write_registry(self.tmp, OK_ITEM, NO_LABEL_ITEM, second)

    def _run(self, extra_args: list) -> str:
        registry_path = self._mixed_registry()
        with (
            mock.patch.object(launchd, "is_loaded", side_effect=lambda c: c == "local.job-ok"),
            mock.patch.object(launchd, "job_snapshot", return_value=(True, None, 0)),
        ):
            code, out = _run_doctor(extra_args + ["--registry", str(registry_path)])
        self.assertEqual(code, 0)
        return out

    def test_report_collapses_unjudged_items_into_one_footer_line(self):
        out = self._run(["--report"])
        footer = "not judged (no launchd label, no evidence): job-nolabel, job-nolabel-2"
        self.assertIn(footer, out)
        table = out.split("== jobs ==")[1].split("not judged")[0]
        self.assertIn("job-ok", table)
        self.assertNotIn("job-nolabel", table)

    def test_json_still_carries_every_item(self):
        payload = json.loads(self._run(["--json"]))
        self.assertEqual(
            [j["id"] for j in payload["jobs"]], ["job-ok", "job-nolabel", "job-nolabel-2"]
        )


class CadenceParsingTests(unittest.TestCase):
    def test_monthly_beats_the_manual_keyword(self):
        self.assertEqual(doctor.cadence_interval_hours("manual, expected at least monthly"), 720)

    def test_quarterly_is_staleness_checkable(self):
        self.assertEqual(doctor.cadence_interval_hours("quarterly 1st 10:00"), 2184)

    def test_daily_time_beats_a_manual_kickstart_note(self):
        self.assertEqual(doctor.cadence_interval_hours("daily 08:30 (manual kickstart ok)"), 24)

    def test_weekly_with_a_day_and_time(self):
        self.assertEqual(doctor.cadence_interval_hours("weekly Mon 07:45"), 168)

    def test_cadences_without_an_expected_interval(self):
        for cadence in ("on-demand", "event", "always-on"):
            with self.subTest(cadence=cadence):
                self.assertIsNone(doctor.cadence_interval_hours(cadence))


class CustomCheckTests(unittest.TestCase):
    def test_exit_code_maps_to_warn(self):
        result = doctor.run_custom_check({
            "name": "t", "command": f"{sys.executable} -c 'import sys; sys.exit(3)'",
            "warn_exit": 3, "fail_exit": 9, "timeout_s": 5,
        })
        self.assertEqual(result["status"], "warn")

    def test_exit_code_maps_to_fail(self):
        result = doctor.run_custom_check({
            "name": "t", "command": f"{sys.executable} -c 'import sys; sys.exit(9)'",
            "warn_exit": 3, "fail_exit": 9, "timeout_s": 5,
        })
        self.assertEqual(result["status"], "fail")

    def test_zero_exit_is_ok(self):
        result = doctor.run_custom_check({
            "name": "t", "command": f"{sys.executable} -c 'pass'", "timeout_s": 5,
        })
        self.assertEqual(result["status"], "ok")

    def test_result_has_no_realm_and_a_configured_realm_is_ignored(self):
        result = doctor.run_custom_check({
            "name": "t", "command": f"{sys.executable} -c 'import sys; sys.exit(9)'",
            "fail_exit": 9, "timeout_s": 5, "realm": "client",
        })
        self.assertEqual(result["status"], "fail")
        self.assertNotIn("realm", result)

    def test_fail_detail_is_first_nonempty_stdout_line(self):
        cmd = (f"{sys.executable} -c 'import sys; print(); print(\"first line\"); "
               "print(\"second\"); sys.exit(9)'")
        result = doctor.run_custom_check({
            "name": "t", "command": cmd, "fail_exit": 9, "timeout_s": 5,
        })
        self.assertEqual(result["status"], "fail")
        self.assertEqual(result["detail"], "first line")

    def test_fail_detail_falls_back_to_exit_text_with_no_stdout(self):
        result = doctor.run_custom_check({
            "name": "t", "command": f"{sys.executable} -c 'import sys; sys.exit(9)'",
            "fail_exit": 9, "timeout_s": 5,
        })
        self.assertEqual(result["detail"], "exit 9")

    def test_warn_detail_uses_stdout_line_too(self):
        cmd = f"{sys.executable} -c 'print(\"low disk\"); import sys; sys.exit(3)'"
        result = doctor.run_custom_check({
            "name": "t", "command": cmd, "warn_exit": 3, "timeout_s": 5,
        })
        self.assertEqual(result["status"], "warn")
        self.assertEqual(result["detail"], "low disk")

    def test_fail_detail_truncated_to_200_chars(self):
        cmd = f"{sys.executable} -c 'print(\"x\" * 300); import sys; sys.exit(9)'"
        result = doctor.run_custom_check({
            "name": "t", "command": cmd, "fail_exit": 9, "timeout_s": 5,
        })
        self.assertEqual(len(result["detail"]), 200)


class DiskFreeCheckTests(unittest.TestCase):
    def test_below_fail_threshold(self):
        result = doctor.run_disk_free_check({"path": "/", "warn_gb": 10**9, "fail_gb": 10**9})
        self.assertEqual(result["status"], "fail")

    def test_below_warn_threshold_only(self):
        result = doctor.run_disk_free_check({"path": "/", "warn_gb": 10**9, "fail_gb": -1})
        self.assertEqual(result["status"], "warn")

    def test_above_both_thresholds(self):
        result = doctor.run_disk_free_check({"path": "/", "warn_gb": -1, "fail_gb": -1})
        self.assertEqual(result["status"], "ok")

    def test_tilde_path_expands_but_detail_keeps_configured_string(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"HOME": tmp}):
                result = doctor.run_disk_free_check({"path": "~", "warn_gb": -1, "fail_gb": -1})
        self.assertEqual(result["status"], "ok")
        self.assertTrue(result["detail"].endswith("free on ~"))

    def test_missing_path_detail_keeps_configured_string(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"HOME": tmp}):
                result = doctor.run_disk_free_check(
                    {"path": "~/rigops-test-missing-dir", "warn_gb": -1, "fail_gb": -1}
                )
        self.assertEqual(result["status"], "fail")
        self.assertIn("~/rigops-test-missing-dir", result["detail"])
        self.assertNotIn(tmp + "/", result["detail"])


class SummaryLineTests(unittest.TestCase):
    TS = "2026-11-15T05:00:00Z"

    def test_counts_failing_checks_and_config_findings_not_only_jobs(self):
        jobs = [{"id": "a", "status": "ok"}, {"id": "b", "status": "stale"}]
        checks = [{"name": "drill", "status": "fail"}, {"name": "probe", "status": "fail"},
                  {"name": "slow", "status": "warn"}]
        findings = [core.Finding(check="pointers", area="rigops", symptom="s", evidence="e",
                                 fix="f")]
        gates = [
            {"kind": "job", "name": "b", "status": "stale", "since": "2026-11-01T00:00:00Z"},
            {"kind": "check", "name": "drill", "status": "fail", "since": "2026-11-10T04:00:00Z"},
            {"kind": "check", "name": "probe", "status": "fail", "since": self.TS},
            {"kind": "check", "name": "slow", "status": "warn", "since": self.TS},
            {"kind": "config", "name": "pointers", "status": "fail",
             "since": "2026-11-14T02:00:00Z"},
        ]
        self.assertEqual(doctor.render_summary(jobs, checks, findings, gates, self.TS), (
            "rigops doctor: 2 failing checks, 1 failing config finding (2 jobs checked)\n"
            "red for: drill 5d, probe 0h, pointers 1d\n"
        ))

    def test_a_since_that_does_not_parse_or_lies_ahead_reads_safely(self):
        self.assertEqual(doctor._red_for("yesterday", self.TS), "?")
        self.assertEqual(doctor._red_for("2026-11-16T05:00:00Z", self.TS), "0h")

    def test_ok_when_only_warnings_and_stale_jobs_remain(self):
        gates = [{"kind": "check", "name": "slow", "status": "warn", "since": self.TS}]
        out = doctor.render_summary([{"id": "b", "status": "stale"}],
                                    [{"name": "slow", "status": "warn"}], [], gates, self.TS)
        self.assertEqual(out, "rigops doctor: OK (1 jobs checked)\n")


class GatesRecordTests(EnvIsolatedTestCase):
    def _gates_record(self) -> dict:
        """The record with each gate's `since` checked for shape and set aside."""
        record = json.loads(core.local_state_path("doctor/gates.json").read_text())
        for gate in record["gates"]:
            self.assertRegex(gate.pop("since"), r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
        return record

    def _run_failing_probe(self, previous_gates: list) -> tuple:
        registry_path = _write_registry(self.tmp, OK_ITEM)
        Path(os.environ["RIGOPS_CONFIG"]).write_text(json.dumps({"doctor": {"checks": {"custom": [
            {"name": "probe", "command": f"{sys.executable} -c 'import sys; sys.exit(1)'",
             "fail_exit": 1},
        ]}}}))
        path = core.local_state_path("doctor/gates.json")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"version": 1, "ts": "2026-08-01T00:00:00Z",
                                    "gates": previous_gates}))
        with (
            mock.patch.object(launchd, "is_loaded", return_value=True),
            mock.patch.object(launchd, "job_snapshot", return_value=(True, None, 0)),
        ):
            _, out = _run_doctor(["--registry", str(registry_path)])
        return json.loads(path.read_text()), out

    def test_a_gate_still_red_keeps_the_since_of_its_first_red_run(self):
        earlier = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 3 * 86400 - 60))
        record, out = self._run_failing_probe([
            {"kind": "check", "name": "probe", "status": "fail", "since": earlier},
            {"kind": "check", "name": "cleared", "status": "fail", "since": earlier},
        ])
        self.assertEqual([(g["name"], g["since"]) for g in record["gates"]], [("probe", earlier)])
        self.assertEqual(out.splitlines()[:2], [
            "rigops doctor: 1 failing check (1 jobs checked)", "red for: probe 3d",
        ])

    def test_a_gate_that_turns_red_from_stale_or_warn_starts_at_this_run(self):
        record, out = self._run_failing_probe([
            {"kind": "check", "name": "probe", "status": "warn", "since": "2026-08-01T00:00:00Z"},
        ])
        self.assertEqual(record["gates"][0]["since"], record["ts"])
        self.assertIn("red for: probe 0h", out)

    def test_a_gate_missing_from_the_previous_record_starts_at_this_run(self):
        record, out = self._run_failing_probe([
            {"kind": "job", "name": "probe", "status": "failing", "since": "2026-08-01T00:00:00Z"},
        ])
        self.assertEqual(record["gates"][0]["since"], record["ts"])
        self.assertIn("red for: probe 0h", out)

    def test_written_even_when_everything_is_ok(self):
        registry_path = _write_registry(self.tmp, OK_ITEM)
        with (
            mock.patch.object(launchd, "is_loaded", return_value=True),
            mock.patch.object(launchd, "job_snapshot", return_value=(True, None, 0)),
        ):
            code, _ = _run_doctor(["--registry", str(registry_path)])
        self.assertEqual(code, 0)
        record = self._gates_record()
        self.assertEqual(record["version"], 1)
        self.assertEqual(record["gates"], [])
        self.assertRegex(record["ts"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

    def test_failing_job_is_recorded_with_empty_detail(self):
        registry_path = _write_registry(self.tmp, FAILING_ITEM)
        with (
            mock.patch.object(launchd, "is_loaded", return_value=True),
            mock.patch.object(launchd, "job_snapshot", return_value=(True, None, 1)),
        ):
            _run_doctor(["--registry", str(registry_path)])
        self.assertEqual(self._gates_record()["gates"], [
            {"kind": "job", "name": "job-failing", "status": "failing",
             "detail": ""},
        ])

    def test_stale_job_is_recorded(self):
        evidence = Path(self.tmp) / "evidence.log"
        evidence.write_text("ran\n")
        mtime = time.time() - 40 * 3600
        os.utime(evidence, (mtime, mtime))
        stale_item = NO_LABEL_ITEM.replace("health: -", f"health: {evidence}")
        registry_path = _write_registry(self.tmp, stale_item)
        with (
            mock.patch.object(launchd, "is_loaded", return_value=False),
        ):
            _run_doctor(["--registry", str(registry_path)])
        self.assertEqual(self._gates_record()["gates"], [
            {"kind": "job", "name": "job-nolabel", "status": "stale",
             "detail": ""},
        ])

    def test_custom_check_gate_ignores_a_configured_realm(self):
        registry_path = _write_registry(self.tmp, OK_ITEM)
        Path(os.environ["RIGOPS_CONFIG"]).write_text(json.dumps({"doctor": {"checks": {"custom": [
            {"name": "probe", "command": f"{sys.executable} -c 'import sys; sys.exit(1)'",
             "fail_exit": 1, "realm": "client"},
        ]}}}))
        with (
            mock.patch.object(launchd, "is_loaded", return_value=True),
            mock.patch.object(launchd, "job_snapshot", return_value=(True, None, 0)),
        ):
            _run_doctor(["--registry", str(registry_path)])
        self.assertEqual(self._gates_record()["gates"], [
            {"kind": "check", "name": "probe", "status": "fail",
             "detail": "exit 1"},
        ])

    def test_ok_custom_check_is_not_a_gate(self):
        registry_path = _write_registry(self.tmp, OK_ITEM)
        Path(os.environ["RIGOPS_CONFIG"]).write_text(json.dumps({"doctor": {"checks": {"custom": [
            {"name": "probe", "command": f"{sys.executable} -c 'pass'"},
        ]}}}))
        with (
            mock.patch.object(launchd, "is_loaded", return_value=True),
            mock.patch.object(launchd, "job_snapshot", return_value=(True, None, 0)),
        ):
            _run_doctor(["--registry", str(registry_path)])
        self.assertEqual(self._gates_record()["gates"], [])

    def _run_with_config_findings(self, registry_path, findings) -> None:
        with (
            mock.patch.object(launchd, "is_loaded", return_value=True),
            mock.patch.object(launchd, "job_snapshot", return_value=(True, None, 0)),
            mock.patch.object(doctor.config_checks, "run_checks", return_value=findings),
        ):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                doctor.main(["--registry", str(registry_path)])

    def test_config_findings_for_one_check_collapse_into_one_failing_gate(self):
        registry_path = _write_registry(self.tmp, OK_ITEM)
        findings = [
            core.Finding(check="pointers", area="rigops", symptom="s1", evidence="e1", fix="f1"),
            core.Finding(check="pointers", area="rigops", symptom="s2", evidence="e2", fix="f2",
                         severity="warn"),
        ]
        self._run_with_config_findings(registry_path, findings)
        self.assertEqual(self._gates_record()["gates"], [
            {"kind": "config", "name": "pointers", "status": "fail",
             "detail": "2 findings"},
        ])

    def test_config_gate_is_warn_when_every_finding_is_a_warning(self):
        registry_path = _write_registry(self.tmp, OK_ITEM)
        findings = [core.Finding(check="levers", area="rigops", symptom="s", evidence="e",
                                  fix="f", severity="warn")]
        self._run_with_config_findings(registry_path, findings)
        self.assertEqual(self._gates_record()["gates"], [
            {"kind": "config", "name": "levers", "status": "warn",
             "detail": "1 findings"},
        ])

    def test_unwritable_state_dir_warns_instead_of_failing_the_run(self):
        registry_path = _write_registry(self.tmp, OK_ITEM)
        # XDG_STATE_HOME as a plain file: local_state_path's own mkdir raises OSError.
        Path(os.environ["XDG_STATE_HOME"]).write_text("not a directory")
        with (
            mock.patch.object(launchd, "is_loaded", return_value=True),
            mock.patch.object(launchd, "job_snapshot", return_value=(True, None, 0)),
        ):
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                code, out = _run_doctor(["--registry", str(registry_path)])
        self.assertEqual(code, 0)
        self.assertIn("OK", out)
        self.assertIn("warning:", err.getvalue())


class EventsJsonlTests(EnvIsolatedTestCase):
    def test_event_appended_per_run(self):
        registry_path = _write_registry(self.tmp, OK_ITEM)
        with (
            mock.patch.object(launchd, "is_loaded", return_value=True),
            mock.patch.object(launchd, "job_snapshot", return_value=(True, None, 0)),
        ):
            _run_doctor(["--json", "--registry", str(registry_path)])
        events_path = Path(self.tmp) / "state" / "doctor" / "events.jsonl"
        lines = events_path.read_text().splitlines()
        self.assertEqual(len(lines), 1)
        event = json.loads(lines[0])
        self.assertEqual(
            set(event),
            {"version", "ts", "jobs_checked", "fail_count", "stale_count", "healed", "failing",
         "notified"},
        )
        self.assertEqual(event["jobs_checked"], 1)
        self.assertEqual(event["fail_count"], 0)


class NotifyCommandTests(EnvIsolatedTestCase):
    def _notify(self, command: str) -> str:
        return doctor._notify(command, Path(self.tmp) / "report.txt")

    def test_clean_exit_and_no_command_are_silent(self):
        self.assertEqual(self._notify("true"), "")
        self.assertEqual(self._notify(""), "")

    def test_nonzero_exit_is_reported_with_its_code(self):
        self.assertEqual(self._notify("sh -c 'exit 3' notify"), "notify command exited 3")

    def test_missing_command_is_reported_as_exit_127(self):
        self.assertEqual(
            self._notify("rigops-no-such-notifier"), "notify command exited 127"
        )

    def test_timeout_and_oserror_are_reported(self):
        cases = (
            (subprocess.TimeoutExpired("notify", 60), "notify command timed out after 60s"),
            (OSError("boom"), "notify command failed: boom"),
        )
        for error, message in cases:
            with self.subTest(error=type(error).__name__):
                with mock.patch.object(doctor.procgroup, "run_group", side_effect=error):
                    self.assertEqual(self._notify("anything"), message)

    def test_failing_notify_command_lands_an_event_after_the_run_event(self):
        registry_path = _write_registry(self.tmp, FAILING_ITEM)
        (Path(self.tmp) / "config.json").write_text(
            json.dumps({"doctor": {"notify_command": "sh -c 'exit 3' notify"}})
        )
        with (
            mock.patch.object(launchd, "is_loaded", return_value=True),
            mock.patch.object(launchd, "job_snapshot", return_value=(True, None, 1)),
        ):
            code, _ = _run_doctor(["--json", "--registry", str(registry_path)])
        self.assertEqual(code, 1)
        events_path = Path(self.tmp) / "state" / "doctor" / "events.jsonl"
        events = [json.loads(line) for line in events_path.read_text().splitlines()]
        self.assertEqual(
            [event.get("event") for event in events], [None, "notify command exited 3"]
        )


SHARED_LABEL_ITEMS = "".join(
    FAILING_ITEM.replace("/fake/local.job-failing.plist", "/fake/local.shared.plist").replace(
        "job-failing", job_id
    )
    for job_id in ("job-a", "job-b")
)


class NotifyDedupeTests(EnvIsolatedTestCase):
    def setUp(self):
        super().setUp()
        self.sink = Path(self.tmp) / "sink.txt"
        (Path(self.tmp) / "config.json").write_text(json.dumps(
            {"doctor": {"notify_command": f"sh -c 'echo x >> {self.sink}' notify"}}
        ))
        self.notified_path = Path(self.tmp) / "state" / "doctor" / "notified.json"

    def _run(
        self, *items: str, exit_code: int = 1, heal: bool = False, kick_ok: bool = True,
    ) -> dict:
        registry_path = _write_registry(self.tmp, *items)
        flags = ["--exit-zero", *(["--heal"] if heal else [])]
        with (
            mock.patch.object(launchd, "is_loaded", return_value=True),
            mock.patch.object(launchd, "job_snapshot", return_value=(True, None, exit_code)),
            mock.patch.object(launchd, "kickstart", return_value=kick_ok),
        ):
            code, out = _run_doctor([*flags, "--json", "--registry", str(registry_path)])
        self.assertEqual(code, 0)
        return json.loads(out)

    def _age_stamps(self, hours: float) -> None:
        stamps = guard_state.unwrap(json.loads(self.notified_path.read_text()))[0]
        aged = {
            k: {f: v - hours * 3600 for f, v in e.items()}
            for k, e in stamps.items() if k != rigops_notify.PAGES_KEY
        }
        self.notified_path.write_text(json.dumps(aged))

    def _sent(self) -> int:
        return len(self.sink.read_text().splitlines()) if self.sink.exists() else 0

    def test_standing_failure_notifies_once(self):
        for _ in range(3):
            self._run(FAILING_ITEM)
        self.assertEqual(self._sent(), 1)

    def test_new_failure_notifies_on_first_sight(self):
        other = FAILING_ITEM.replace("job-failing", "job-other").replace(
            "local.job-failing", "local.job-other"
        )
        self._run(FAILING_ITEM)
        self._run(FAILING_ITEM)
        self.assertEqual(self._sent(), 1)
        self._run(FAILING_ITEM, other)
        self.assertEqual(self._sent(), 2)

    def test_failure_notifies_again_after_24h(self):
        self._run(FAILING_ITEM)
        self._age_stamps(25)
        self._run(FAILING_ITEM)
        self.assertEqual(self._sent(), 2)

    def test_failure_that_flaps_inside_recovery_is_one_finding(self):
        self._run(FAILING_ITEM)
        self._run(FAILING_ITEM, exit_code=0)
        self._run(FAILING_ITEM)
        self._run(FAILING_ITEM, exit_code=0)
        self._run(FAILING_ITEM)
        self.assertEqual(self._sent(), 1)

    def test_failure_that_stayed_clear_pages_again_when_it_returns(self):
        self._run(FAILING_ITEM)
        self._run(FAILING_ITEM, exit_code=0)
        self._age_stamps(7)
        self._run(FAILING_ITEM)
        self.assertEqual(self._sent(), 2)

    def test_new_finding_pages_while_a_flapping_one_is_suppressed(self):
        other = FAILING_ITEM.replace("job-failing", "job-other").replace(
            "local.job-failing", "local.job-other"
        )
        self._run(FAILING_ITEM)
        self._run(FAILING_ITEM, exit_code=0)
        self._run(FAILING_ITEM, other)
        self.assertEqual(self._sent(), 2)
        events_path = Path(self.tmp) / "state" / "doctor" / "events.jsonl"
        last = json.loads(events_path.read_text().splitlines()[-1])
        self.assertIn("job:job-other:failing", last["notified"])
        self._run(FAILING_ITEM, other)
        last = json.loads(events_path.read_text().splitlines()[-1])
        self.assertEqual(last["notified"], [])
        self.assertNotIn("held", last)

    def test_job_the_doctor_just_kicked_does_not_page(self):
        out = self._run(FAILING_ITEM, heal=True)
        self.assertEqual(len(out["healed"]), 1)
        self.assertEqual(self._sent(), 0)

    def test_kicked_job_that_keeps_failing_pages_next_run(self):
        self._run(FAILING_ITEM, heal=True)
        self.assertEqual(self._sent(), 0)
        self._run(FAILING_ITEM, heal=True)
        self.assertEqual(self._sent(), 1)

    def test_failed_kick_still_pages(self):
        self._run(FAILING_ITEM, heal=True, kick_ok=False)
        self.assertEqual(self._sent(), 1)

    def test_report_only_run_pages_a_failure(self):
        self._run(FAILING_ITEM)
        self.assertEqual(self._sent(), 1)

    def test_legacy_float_stamps_still_dedupe(self):
        now = time.time()
        due, out, _ = rigops_notify.notify_due({"k": now - 3600}, {"k"}, now)
        self.assertFalse(due)
        self.assertEqual(out["k"]["sent"], now - 3600)

    def test_event_records_the_notified_keys(self):
        self._run(FAILING_ITEM)
        self._run(FAILING_ITEM)
        events_path = Path(self.tmp) / "state" / "doctor" / "events.jsonl"
        events = [json.loads(line) for line in events_path.read_text().splitlines()]
        self.assertEqual(events[0]["notified"], ["job:job-failing:failing"])
        self.assertEqual(events[1]["notified"], [])

    def test_failed_send_is_retried_next_run(self):
        (Path(self.tmp) / "config.json").write_text(
            json.dumps({"doctor": {"notify_command": "sh -c 'exit 3' notify"}})
        )
        self._run(FAILING_ITEM)
        self.assertFalse(self.notified_path.exists())
        (Path(self.tmp) / "config.json").write_text(json.dumps(
            {"doctor": {"notify_command": f"sh -c 'echo x >> {self.sink}' notify"}}
        ))
        self._run(FAILING_ITEM)
        self.assertEqual(self._sent(), 1)

    def test_corrupt_notified_file_still_notifies(self):
        self.notified_path.parent.mkdir(parents=True, exist_ok=True)
        self.notified_path.write_text("{not json")
        self._run(FAILING_ITEM)
        self.assertEqual(self._sent(), 1)

    def test_check_timeout_fails_a_check_that_can_fail(self):
        result = doctor.run_custom_check(
            {"name": "slow", "command": "sleep 5", "timeout_s": 0.1, "fail_exit": 1}
        )
        self.assertEqual(result["status"], "fail")
        self.assertIn("timed out", result["detail"])

    def test_check_timeout_warns_a_warn_only_check(self):
        result = doctor.run_custom_check(
            {"name": "slow", "command": "sleep 5", "timeout_s": 0.1, "warn_exit": 1}
        )
        self.assertEqual(result["status"], "warn")


class SharedLabelKickTests(EnvIsolatedTestCase):
    def test_jobs_sharing_a_label_get_one_kick(self):
        registry_path = _write_registry(self.tmp, SHARED_LABEL_ITEMS)
        with (
            mock.patch.object(launchd, "is_loaded", return_value=True),
            mock.patch.object(launchd, "job_snapshot", return_value=(True, None, 1)),
            mock.patch.object(launchd, "kickstart", return_value=True) as m_kick,
        ):
            _, out = _run_doctor(["--heal", "--json", "--registry", str(registry_path)])
        m_kick.assert_called_once_with("local.shared")
        self.assertEqual(len(json.loads(out)["healed"]), 1)
        stamps = guard_state.unwrap(json.loads(
            (Path(self.tmp) / "state" / "doctor" / "heal-stamps.json").read_text()))[0]
        self.assertEqual(set(stamps), {"job-a", "job-b"})


class CausePolicyTests(EnvIsolatedTestCase):
    def setUp(self):
        super().setUp()
        self.state = Path(self.tmp) / "state" / "doctor"
        self.log = Path(self.tmp) / "job.err.log"
        plist = Path(self.tmp) / "local.job-failing.plist"
        import plistlib
        plist.write_bytes(plistlib.dumps({"StandardErrorPath": str(self.log)}))
        self.registry = _write_registry(
            self.tmp, FAILING_ITEM.replace("/fake/local.job-failing.plist", str(plist))
        )

    def _config(self, policy, **doctor_extra):
        doctor_cfg = {"cause_policy": policy, **doctor_extra}
        Path(os.environ["RIGOPS_CONFIG"]).write_text(json.dumps({"doctor": doctor_cfg}))

    def _run(self, exit_status=1):
        with (
            mock.patch.object(launchd, "is_loaded", return_value=True),
            mock.patch.object(launchd, "job_snapshot", return_value=(True, None, exit_status)),
            mock.patch.object(launchd, "kickstart", return_value=True) as m_kick,
        ):
            _, out = _run_doctor(["--heal", "--json", "--registry", str(self.registry)])
        return json.loads(out), m_kick

    def _log(self, name):
        self.log.write_text((REPO_ROOT / "tests" / "fixtures" / "cause" / name).read_text())

    def _holds(self):
        return guard_state.unwrap(json.loads((self.state / "holds.json").read_text()))[0]

    def _events(self):
        return [json.loads(x) for x in (self.state / "events.jsonl").read_text().splitlines()]

    def test_off_ignores_the_log(self):
        self._log("auth.txt")
        payload, m_kick = self._run()
        m_kick.assert_called_once()
        self.assertNotIn("cause", payload["jobs"][0])
        self.assertFalse((self.state / "holds.json").exists())
        self.assertNotIn("would", self._events()[0])

    def test_shadow_changes_nothing_and_records_would(self):
        self._config("shadow")
        self._log("auth.txt")
        payload, m_kick = self._run()
        m_kick.assert_called_once()
        self.assertEqual(payload["jobs"][0]["action"], "kickstart")
        [entry] = self._events()[0]["would"]
        self.assertEqual(
            {k: entry[k] for k in ("id", "cause", "action", "would", "exit")},
            {"id": "job-failing", "cause": "auth", "action": "kickstart", "would": "hold",
             "exit": 1},
        )

    def test_on_holds_an_auth_failure(self):
        self._config("on")
        self._log("auth.txt")
        payload, m_kick = self._run()
        m_kick.assert_not_called()
        self.assertEqual(payload["jobs"][0]["action"], "hold")
        self.assertEqual(self._holds()["job-failing"]["cause"], "auth")
        self.assertEqual(payload["healed"], [])

    def test_on_never_kicks_a_deterministic_failure(self):
        self._config("on")
        self._log("deterministic.txt")
        payload, m_kick = self._run()
        m_kick.assert_not_called()
        self.assertEqual(payload["jobs"][0]["action"], "notify")

    def test_on_unknown_cause_keeps_current_behaviour(self):
        self._config("on")
        self._log("unknown.txt")
        _, m_kick = self._run()
        m_kick.assert_called_once()

    def test_on_releases_one_kick_after_the_retry_interval(self):
        self._config("on")
        self._log("auth.txt")
        self.state.mkdir(parents=True)
        (self.state / "holds.json").write_text(json.dumps({"job-failing": {
            "cause": "auth", "since": time.time() - 8 * 3600,
            "last_try": time.time() - 7 * 3600, "releases": [],
        }}))
        _, m_kick = self._run()
        m_kick.assert_called_once()

    def test_on_failing_probe_keeps_the_hold(self):
        self._config("on", cause_probe_command="sh -c 'exit 1' probe")
        self._log("auth.txt")
        self.state.mkdir(parents=True)
        (self.state / "holds.json").write_text(json.dumps({"job-failing": {
            "cause": "auth", "since": time.time() - 8 * 3600,
            "last_try": time.time() - 7 * 3600, "releases": [],
        }}))
        _, m_kick = self._run()
        m_kick.assert_not_called()

    def _dns_probe(self, host):
        code = f"import socket; socket.getaddrinfo({host!r}, 443)"
        return shlex.join([sys.executable, "-c", code])

    def test_network_hold_is_released_by_the_probe_once_dns_resolves(self):
        self._config("on", cause_probe_command=self._dns_probe("host.invalid"))
        self._log("network-dns.txt")
        _, m_kick = self._run()
        m_kick.assert_not_called()
        _, m_kick = self._run()
        m_kick.assert_not_called()
        self.assertEqual(self._holds()["job-failing"]["releases"], [])
        self._config("on", cause_probe_command=self._dns_probe("localhost"))
        payload, m_kick = self._run()
        m_kick.assert_called_once()
        self.assertEqual(len(payload["healed"]), 1)
        self.assertEqual(len(self._holds()["job-failing"]["releases"]), 1)

    def test_shadow_with_a_probe_configured_holds_and_kicks_as_before(self):
        self._config("shadow", cause_probe_command=self._dns_probe("localhost"))
        self._log("network-dns.txt")
        self._seed_hold(cause="network", since_h=3, try_h=0.5)
        payload, m_kick = self._run()
        m_kick.assert_called_once()
        self.assertEqual(self._events()[0]["would"][0]["would"], "hold")

    def test_stale_log_is_not_this_runs_cause(self):
        self._config("on")
        self._log("auth.txt")
        old = time.time() - 3 * 86400
        os.utime(self.log, (old, old))
        _, m_kick = self._run()
        m_kick.assert_called_once()

    def test_hold_clears_when_the_job_recovers(self):
        self._config("on")
        self._log("auth.txt")
        self._run()
        self.assertIn("job-failing", self._holds())
        self._run(exit_status=0)
        self.assertEqual(self._holds(), {})

    def _seed_hold(self, cause="auth", since_h=8, try_h=7):
        self.state.mkdir(parents=True, exist_ok=True)
        (self.state / "holds.json").write_text(json.dumps({"job-failing": {
            "cause": cause, "since": time.time() - since_h * 3600,
            "last_try": time.time() - try_h * 3600, "releases": [],
        }}))

    def test_live_run_keeps_the_hold(self):
        self._config("on")
        self._seed_hold()
        with (
            mock.patch.object(launchd, "is_loaded", return_value=True),
            mock.patch.object(launchd, "job_snapshot", return_value=(True, 4242, 1)),
            mock.patch.object(launchd, "runtime_hours", return_value=0.5),
        ):
            _run_doctor(["--heal", "--json", "--registry", str(self.registry)])
        self.assertIn("job-failing", self._holds())

    def test_release_kicks_through_the_heal_cooldown(self):
        self._config("on")
        self._log("auth.txt")
        self._seed_hold()
        stamp = {"job-failing": time.time() - 7 * 3600}
        (self.state / "heal-stamps.json").write_text(json.dumps(stamp))
        payload, m_kick = self._run()
        m_kick.assert_called_once()
        self.assertEqual(payload["jobs"][0]["action"], "kickstart")

    def test_run_without_heal_does_not_spend_the_release(self):
        self._config("on")
        self._log("auth.txt")
        self._seed_hold()
        before = self._holds()
        with (
            mock.patch.object(launchd, "is_loaded", return_value=True),
            mock.patch.object(launchd, "job_snapshot", return_value=(True, None, 1)),
        ):
            _run_doctor(["--json", "--registry", str(self.registry)])
        self.assertEqual(self._holds(), before)

    def test_failed_kick_does_not_spend_the_release(self):
        self._config("on")
        self._log("auth.txt")
        self._seed_hold()
        before = self._holds()["job-failing"]["last_try"]
        with (
            mock.patch.object(launchd, "is_loaded", return_value=True),
            mock.patch.object(launchd, "job_snapshot", return_value=(True, None, 1)),
            mock.patch.object(launchd, "kickstart", return_value=False),
        ):
            _run_doctor(["--heal", "--json", "--registry", str(self.registry)])
        self.assertEqual(self._holds()["job-failing"]["last_try"], before)

    def test_shadow_never_runs_the_probe(self):
        marker = Path(self.tmp) / "probe-ran"
        self._config("shadow", cause_probe_command=f"touch {marker}")
        self._log("auth.txt")
        self._seed_hold()
        self._run()
        self.assertFalse(marker.exists())

    def test_malformed_hold_entries_do_not_stop_the_supervisor(self):
        self._config("shadow")
        self._log("unknown.txt")
        self.state.mkdir(parents=True, exist_ok=True)
        (self.state / "holds.json").write_text(json.dumps({"job-failing": "garbage"}))
        _, m_kick = self._run()
        m_kick.assert_called_once()
        (self.state / "holds.json").write_bytes(b"\xff\xfe")
        (self.state / "heal-stamps.json").unlink()
        _, m_kick = self._run()
        m_kick.assert_not_called()

    def test_release_tick_inside_quiet_period_does_not_page(self):
        job = {"id": "j", "status": "failing", "cause": "quota", "action": "kickstart"}
        holds = {"j": {"cause": "quota", "since": 0.0}}
        self.assertEqual(rigops_notify.notify_keys([job], [], holds, 5 * 3600), set())

    def test_quiet_hold_does_not_page_until_24h(self):
        job = {"id": "j", "status": "failing", "cause": "quota", "action": "hold"}
        holds = {"j": {"cause": "quota", "since": 100.0}}
        self.assertEqual(rigops_notify.notify_keys([job], [], holds, 100.0 + 3600), set())
        self.assertEqual(
            rigops_notify.notify_keys([job], [], holds, 100.0 + 25 * 3600), {"job:j:failing"}
        )

    def test_auth_hold_pages_at_once(self):
        job = {"id": "j", "status": "failing", "cause": "auth", "action": "hold"}
        holds = {"j": {"cause": "auth", "since": 100.0}}
        self.assertEqual(rigops_notify.notify_keys([job], [], holds, 101.0), {"job:j:failing"})


class StaleCountTests(EnvIsolatedTestCase):
    def _stale_registry(self) -> Path:
        evidence = Path(self.tmp) / "evidence.log"
        evidence.write_text("ran\n")
        mtime = time.time() - 40 * 3600
        os.utime(evidence, (mtime, mtime))
        stale_item = NO_LABEL_ITEM.replace("health: -", f"health: {evidence}")
        return _write_registry(self.tmp, OK_ITEM, stale_item)

    def _run(self) -> dict:
        registry_path = self._stale_registry()
        with (
            mock.patch.object(launchd, "is_loaded", side_effect=lambda c: c == "local.job-ok"),
            mock.patch.object(launchd, "job_snapshot", return_value=(True, None, 0)),
        ):
            code, out = _run_doctor(["--json", "--registry", str(registry_path)])
        self.assertEqual(code, 0)
        return json.loads(out)

    def test_json_payload_counts_the_stale_row(self):
        payload = self._run()
        self.assertEqual(payload["stale_count"], 1)
        self.assertEqual(payload["fail_count"], 0)

    def test_event_records_the_stale_count(self):
        self._run()
        events_path = Path(self.tmp) / "state" / "doctor" / "events.jsonl"
        event = json.loads(events_path.read_text().splitlines()[0])
        self.assertEqual(event["stale_count"], 1)
        self.assertEqual(event["fail_count"], 0)


class HealCooldownTests(EnvIsolatedTestCase):
    def _seed_heal_stamp(self, job_id: str, age_s: float) -> None:
        stamps_path = Path(self.tmp) / "state" / "doctor" / "heal-stamps.json"
        stamps_path.parent.mkdir(parents=True, exist_ok=True)
        stamps_path.write_text(json.dumps({job_id: time.time() - age_s}))

    def test_recent_heal_stamp_suppresses_kickstart(self):
        self._seed_heal_stamp("job-failing", 60)  # 1 minute ago, well under 12h default
        registry_path = _write_registry(self.tmp, FAILING_ITEM)
        with (
            mock.patch.object(launchd, "is_loaded", return_value=True),
            mock.patch.object(launchd, "job_snapshot", return_value=(True, None, 1)),
            mock.patch.object(launchd, "kickstart") as m_kick,
        ):
            code, out = _run_doctor(["--heal", "--json", "--registry", str(registry_path)])
        m_kick.assert_not_called()
        payload = json.loads(out)
        self.assertEqual(payload["jobs"][0]["action"], "notify")
        self.assertGreaterEqual(payload["fail_count"], 1)
        self.assertEqual(code, 1)

    def test_expired_heal_stamp_allows_kickstart(self):
        self._seed_heal_stamp("job-failing", 13 * 3600)  # past the 12h default cooldown
        registry_path = _write_registry(self.tmp, FAILING_ITEM)
        with (
            mock.patch.object(launchd, "is_loaded", return_value=True),
            mock.patch.object(launchd, "job_snapshot", return_value=(True, None, 1)),
            mock.patch.object(launchd, "kickstart", return_value=True) as m_kick,
        ):
            code, out = _run_doctor(["--heal", "--json", "--registry", str(registry_path)])
        m_kick.assert_called_once_with("local.job-failing")
        payload = json.loads(out)
        self.assertEqual(payload["jobs"][0]["action"], "kickstart")
        self.assertGreaterEqual(payload["fail_count"], 1)
        self.assertEqual(code, 1)


class ListFlagTests(EnvIsolatedTestCase):
    def test_list_renders_items_without_touching_launchd(self):
        registry_path = _write_registry(self.tmp, HUNG_ITEM, FAILING_ITEM, OK_ITEM)

        def _fail(*a, **k):
            raise AssertionError("--list must not judge job health")

        with mock.patch.object(launchd, "job_pid", side_effect=_fail):
            code, out = _run_doctor(["--list", "--json", "--registry", str(registry_path)])
        self.assertEqual(code, 0)
        items = json.loads(out)["items"]
        self.assertEqual([it["id"] for it in items], ["job-hung", "job-failing", "job-ok"])


class LabelPrefixGateTests(EnvIsolatedTestCase):
    def test_plist_label_not_prefix_matched_is_never_signalled(self):
        registry_path = _write_registry(self.tmp, UNRELATED_PLIST_ITEM)
        with (
            mock.patch.object(launchd, "is_loaded", return_value=True),
            mock.patch.object(launchd, "job_snapshot") as m_snap,
            mock.patch.object(launchd, "terminate_process_group") as m_term,
            mock.patch.object(launchd, "kickstart") as m_kick,
        ):
            code, out = _run_doctor(["--heal", "--json", "--registry", str(registry_path)])
        m_snap.assert_not_called()
        m_term.assert_not_called()
        m_kick.assert_not_called()
        payload = json.loads(out)
        self.assertEqual(payload["jobs"][0]["status"], "unknown")
        self.assertEqual(payload["jobs"][0]["action"], "none")
        self.assertEqual(code, 0)


class SelfPidExclusionTests(EnvIsolatedTestCase):
    def test_resolved_pid_matching_self_is_reported_ok_and_not_signalled(self):
        registry_path = _write_registry(self.tmp, HUNG_ITEM)
        own_pid = os.getpid()
        with (
            mock.patch.object(launchd, "is_loaded", return_value=True),
            mock.patch.object(launchd, "job_snapshot", return_value=(True, own_pid, None)),
            mock.patch.object(launchd, "runtime_hours", return_value=999.0),
            mock.patch.object(launchd, "terminate_process_group") as m_term,
        ):
            code, out = _run_doctor(["--heal", "--json", "--registry", str(registry_path)])
        m_term.assert_not_called()
        payload = json.loads(out)
        self.assertEqual(payload["jobs"][0]["status"], "ok")
        self.assertEqual(payload["jobs"][0]["action"], "none")
        self.assertEqual(code, 0)


class PidChangedRaceTests(EnvIsolatedTestCase):
    def test_pid_changed_before_kill_skips_and_records_event(self):
        registry_path = _write_registry(self.tmp, HUNG_ITEM)
        with (
            mock.patch.object(launchd, "is_loaded", return_value=True),
            mock.patch.object(launchd, "job_snapshot", return_value=(True, 4242, None)),
            mock.patch.object(launchd, "runtime_hours", return_value=2.5),
            mock.patch.object(launchd, "job_pid", return_value=9999),
            mock.patch.object(launchd, "terminate_process_group") as m_term,
        ):
            code, out = _run_doctor(["--heal", "--json", "--registry", str(registry_path)])
        m_term.assert_not_called()
        payload = json.loads(out)
        self.assertIn("pid changed", " ".join(payload["healed"]))
        self.assertGreaterEqual(payload["fail_count"], 1)
        self.assertEqual(code, 1)


class CheckFailReportingTests(EnvIsolatedTestCase):
    def test_failing_custom_check_is_reported_and_exits_1(self):
        registry_path = _write_registry(self.tmp, OK_ITEM)
        config_path = Path(self.tmp) / "config.json"
        config_path.write_text(json.dumps({
            "doctor": {"checks": {"custom": [{
                "name": "disk", "command": f"{sys.executable} -c 'import sys; sys.exit(1)'",
                "fail_exit": 1,
            }]}},
        }))
        with (
            mock.patch.object(launchd, "is_loaded", return_value=True),
            mock.patch.object(launchd, "job_snapshot", return_value=(True, None, 0)),
        ):
            code, out = _run_doctor(["--json", "--registry", str(registry_path)])
        payload = json.loads(out)
        self.assertEqual(payload["fail_count"], 0)
        self.assertEqual(payload["checks"][0]["status"], "fail")
        self.assertEqual(code, 1)


class WarningSeverityTests(unittest.TestCase):
    """A warning is reported alongside failures but never decides the exit code."""

    def _finding(self, severity):
        return doctor.rigops_core.Finding(
            check="levers", area="metrics", symptom=f"{severity} symptom", evidence="e",
            fix="f", key=severity, severity=severity,
        )

    def _run(self, findings, argv):
        buf = io.StringIO()
        with mock.patch.object(doctor.rigops_config, "load", return_value={}), \
             mock.patch.object(doctor.config_checks, "run_checks", return_value=findings), \
             contextlib.redirect_stdout(buf):
            code = doctor.main(argv)
        return code, buf.getvalue()

    def test_warning_alone_is_reported_and_exits_zero(self):
        code, out = self._run([self._finding("warn")], ["--config-only"])
        self.assertEqual(code, 0)
        self.assertIn("config checks: 0 findings", out)
        self.assertIn("warnings: 1", out)
        self.assertIn("warn symptom", out)

    def test_failure_beside_a_warning_still_fails(self):
        code, out = self._run([self._finding("warn"), self._finding("fail")], ["--config-only"])
        self.assertEqual(code, 1)
        self.assertIn("config checks: 1 findings", out)

    def test_exit_zero_keeps_the_output_and_returns_zero_on_a_failing_finding(self):
        findings = [self._finding("fail")]
        plain_code, plain_out = self._run(findings, ["--config-only"])
        code, out = self._run(findings, ["--config-only", "--exit-zero"])
        self.assertEqual((plain_code, code), (1, 0))
        self.assertEqual(out, plain_out)

    def test_exit_zero_with_no_failing_finding_returns_zero(self):
        code, _ = self._run([self._finding("warn")], ["--config-only", "--exit-zero"])
        self.assertEqual(code, 0)

    def test_json_carries_the_severity(self):
        code, out = self._run([self._finding("warn")], ["--config-only", "--json"])
        self.assertEqual(code, 0)
        self.assertEqual([f["severity"] for f in json.loads(out)["findings"]], ["warn"])


class ConfigOnlyStagedTests(unittest.TestCase):
    """--staged asserts the commit is sound, not that the whole tree is quiet."""

    GOOD = "nothing to point at\n"
    BROKEN = "see /opt/nonexistent-doctor-staged/missing-file.txt\n"

    def _repo(self, tmp):
        root = Path(tmp) / "notes"
        root.mkdir()
        for argv in (
            ("init", "-q", "-b", "main"),
            ("config", "user.email", "t@example.com"),
            ("config", "user.name", "t"),
        ):
            subprocess.run(
                ["git", "-C", str(root), *argv], check=True, capture_output=True,
            )
        return root

    def _git(self, root, *argv):
        subprocess.run(["git", "-C", str(root), *argv], check=True, capture_output=True)

    def _run(self, root, argv):
        cfg = {"doctor": {"pointers": {
            "sources": [str(root / "*.md")],
            "ignore_prefixes": ["/this-prefix-matches-nothing-doctor-test"],
        }}}
        buf = io.StringIO()
        cwd = os.getcwd()
        os.chdir(root)
        try:
            with mock.patch.object(doctor.rigops_config, "load", return_value=cfg), \
                 contextlib.redirect_stdout(buf):
                code = doctor.main(argv)
        finally:
            os.chdir(cwd)
        return code, buf.getvalue()

    def test_unstaged_breakage_elsewhere_does_not_block_the_commit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._repo(tmp)
            (root / "in-flight.md").write_text(self.BROKEN)
            code, out = self._run(root, ["--config-only", "--staged", "--check", "pointers"])
        self.assertEqual(code, 0)
        self.assertIn("0 findings", out)

    def test_staged_fix_is_judged_on_the_index_not_the_working_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._repo(tmp)
            plan = root / "plan.md"
            plan.write_text(self.BROKEN)
            self._git(root, "add", "plan.md")
            self._git(root, "commit", "-q", "-m", "broken plan", "--no-verify")
            plan.write_text(self.GOOD)
            self._git(root, "add", "plan.md")
            plan.write_text(self.BROKEN)
            staged_code, staged_out = self._run(
                root, ["--config-only", "--staged", "--check", "pointers"],
            )
            live_code, _ = self._run(root, ["--config-only", "--check", "pointers"])
        self.assertEqual((staged_code, live_code), (0, 1))
        self.assertIn("0 findings", staged_out)

    def test_staged_defect_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._repo(tmp)
            (root / "plan.md").write_text(self.BROKEN)
            self._git(root, "add", "plan.md")
            code, out = self._run(root, ["--config-only", "--staged", "--check", "pointers"])
        self.assertEqual(code, 1)
        self.assertIn("does not resolve", out)

    def test_staged_outside_config_only_is_refused(self):
        with self.assertRaises(SystemExit):
            with contextlib.redirect_stderr(io.StringIO()):
                doctor.main(["--report", "--staged"])


if __name__ == "__main__":
    unittest.main()


class EvidenceGlobTests(EnvIsolatedTestCase):
    def _touch(self, name: str, age_h: float) -> Path:
        path = Path(self.tmp) / name
        path.write_text("x")
        mtime = time.time() - age_h * 3600
        os.utime(path, (mtime, mtime))
        return path

    def test_glob_picks_the_newest_match(self):
        self._touch("doctor-1.txt", 50)
        newest = self._touch("doctor-2.txt", 2)
        self._touch("coverage-1.txt", 0)
        path, mtime = doctor.newest_evidence_mtime(f"{self.tmp}/doctor-*.txt")
        self.assertEqual(path, newest)
        self.assertAlmostEqual((time.time() - mtime) / 3600, 2, delta=0.1)

    def test_glob_without_a_match_is_no_evidence(self):
        self.assertEqual(doctor.newest_evidence_mtime(f"{self.tmp}/doctor-*.txt"), (None, None))

    def test_glob_combines_with_braces_and_trailing_note(self):
        self._touch("a-1.log", 5)
        newest = self._touch("b-1.err", 1)
        path, _ = doctor.newest_evidence_mtime(f"{self.tmp}/{{a,b}}-*.* (weekly)")
        self.assertEqual(path, newest)

    def test_unmatched_glob_row_is_unknown_never_ok(self):
        job = doctor._judge_evidence_only_item(
            {"id": "j", "cadence": "weekly", "health": f"{self.tmp}/doctor-*.txt",
             "max_runtime_h": 1}, False)
        self.assertEqual(job["status"], "unknown")
        self.assertIsNone(job["evidence_age_h"])


class CorruptHealStateTests(EnvIsolatedTestCase):
    def setUp(self):
        super().setUp()
        self.dir = Path(self.tmp) / "state" / "doctor"
        self.dir.mkdir(parents=True)

    def _config(self, policy):
        config = {"doctor": {"cause_policy": policy}}
        Path(os.environ["RIGOPS_CONFIG"]).write_text(json.dumps(config))

    def _asides(self, name):
        return sorted(p for p in self.dir.glob(name + ".*") if p.suffix != ".tmp")

    def _events(self):
        return [json.loads(line) for line in (self.dir / "events.jsonl").read_text().splitlines()]

    def _run(self, args, item=FAILING_ITEM, snapshot=(True, None, 1)):
        registry_path = _write_registry(self.tmp, item)
        with (
            mock.patch.object(launchd, "is_loaded", return_value=True),
            mock.patch.object(launchd, "job_snapshot", return_value=snapshot),
            mock.patch.object(launchd, "kickstart", return_value=True) as m_kick,
            mock.patch.object(launchd, "runtime_hours", return_value=2.5),
            mock.patch.object(launchd, "job_pid", return_value=4242),
            mock.patch.object(launchd, "terminate_process_group", return_value=[]) as m_term,
        ):
            code, out = _run_doctor(args + ["--json", "--registry", str(registry_path)])
        return code, json.loads(out), m_kick, m_term

    def _finding_for(self, payload, name):
        hits = [f for f in payload["findings"] if name in f["evidence"] or name in f["symptom"]]
        self.assertEqual(len(hits), 1, payload["findings"])
        self.assertEqual(hits[0]["severity"], "fail")
        return hits[0]

    def test_heal_with_corrupt_stamps_kicks_nothing_and_moves_the_file_aside(self):
        (self.dir / "heal-stamps.json").write_bytes(b"{not json")
        code, payload, m_kick, _ = self._run(["--heal"])
        m_kick.assert_not_called()
        self.assertEqual(code, 2)
        self.assertFalse((self.dir / "heal-stamps.json").exists())
        (aside,) = self._asides("heal-stamps.json")
        self.assertEqual(aside.read_bytes(), b"{not json")
        self._finding_for(payload, "heal-stamps.json")
        self.assertTrue(any("heal-stamps.json" in str(e.get("event", "")) for e in self._events()))

    def test_heal_with_valid_stamps_still_kicks(self):
        (self.dir / "heal-stamps.json").write_text(json.dumps({"other": time.time()}))
        _, payload, m_kick, _ = self._run(["--heal"])
        m_kick.assert_called_once_with("local.job-failing")
        self.assertEqual(payload["findings"], [])

    def test_heal_with_corrupt_holds_kicks_nothing_and_writes_no_fresh_holds(self):
        self._config("on")
        (self.dir / "holds.json").write_bytes(b"[]")
        _, payload, m_kick, _ = self._run(["--heal"])
        m_kick.assert_not_called()
        self.assertFalse((self.dir / "holds.json").exists())
        (aside,) = self._asides("holds.json")
        self.assertEqual(aside.read_bytes(), b"[]")
        self._finding_for(payload, "holds.json")

    def test_plain_run_with_corrupt_stamps_reports_and_leaves_the_file(self):
        (self.dir / "heal-stamps.json").write_bytes(b"\xff\xfe")
        code, payload, m_kick, _ = self._run([])
        self.assertEqual(code, 2)
        m_kick.assert_not_called()
        self.assertEqual((self.dir / "heal-stamps.json").read_bytes(), b"\xff\xfe")
        self.assertEqual(self._asides("heal-stamps.json"), [])
        self._finding_for(payload, "heal-stamps.json")

    def test_heal_still_kills_a_hung_job_with_corrupt_stamps(self):
        (self.dir / "heal-stamps.json").write_bytes(b"{not json")
        _, payload, m_kick, m_term = self._run(
            ["--heal"], item=HUNG_ITEM, snapshot=(True, 4242, None)
        )
        m_term.assert_called_once_with(4242, 5)
        m_kick.assert_not_called()
        self.assertIn("terminated hung job job-hung", " ".join(payload["healed"]))

    def test_exit_zero_does_not_soften_a_guard_state_exit_and_prints_the_same(self):
        (self.dir / "heal-stamps.json").write_bytes(b"{not json")
        plain_code, plain, _, _ = self._run([])
        code, flagged, _, _ = self._run(["--exit-zero"])
        self.assertEqual((plain_code, code), (2, 2))
        for payload in (plain, flagged):
            payload.pop("ts", None)
        self.assertEqual(flagged, plain)

    def test_string_stamp_does_not_crash_a_plain_run(self):
        (self.dir / "heal-stamps.json").write_text(json.dumps({"job-failing": "yesterday"}))
        code, payload, _, _ = self._run([])
        self.assertEqual(code, 2)
        self._finding_for(payload, "heal-stamps.json")

    def test_out_of_range_stamp_is_corrupt_state_not_a_crash(self):
        (self.dir / "heal-stamps.json").write_bytes(b'{"job-failing": 1' + b"0" * 400 + b"}")
        code, payload, m_kick, _ = self._run(["--heal"])
        m_kick.assert_not_called()
        self.assertEqual(code, 2)
        self.assertFalse((self.dir / "heal-stamps.json").exists())
        self._finding_for(payload, "heal-stamps.json")

    def test_failed_move_still_kicks_nothing_and_says_the_file_stays(self):
        (self.dir / "heal-stamps.json").write_bytes(b"{not json")
        with mock.patch("os.rename", side_effect=OSError("denied")):
            _, payload, m_kick, _ = self._run(["--heal"])
        m_kick.assert_not_called()
        self.assertEqual((self.dir / "heal-stamps.json").read_bytes(), b"{not json")
        self.assertIn("still in place", self._finding_for(payload, "heal-stamps.json")["fix"])
