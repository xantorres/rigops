from __future__ import annotations

import shlex
import sys
import unittest
from datetime import date, timedelta

from rigops import check_tags, hook
from rigops.cli import doctor

from tests.test_config_spec import CliCase

TODAY = date(2026, 12, 2)


def _tag(match, cls="decision", until="2026-12-20", **extra):
    return {"class": cls, "match": match, "owner": "me", "until": until,
            "reason": "known", **extra}


def _check(lines, tags, **extra):
    script = f"import sys\nfor l in {lines!r}: print(l)\nsys.exit(3)"
    command = f"{shlex.quote(sys.executable)} -c {shlex.quote(script)}"
    return {"name": "loose-ends", "command": command,
            "warn_exit": 3, "fail_exit": 9, "timeout_s": 5, "tags": tags, **extra}


class TagSemanticsTests(unittest.TestCase):
    def run_check(self, lines, tags, **extra):
        return doctor.run_custom_check(_check(lines, tags, **extra), today=TODAY)

    def test_all_lines_covered_is_warn_with_class(self):
        result = self.run_check(["a 1", "b 2"], [_tag(r"a \d"), _tag(r"b \d", cls="history")])
        self.assertEqual(result["status"], "warn")
        self.assertEqual(result["class"], "decision")
        self.assertEqual(
            result["detail"], "DECISION owner=me until=2026-12-20: known (+1 more lines)")

    def test_single_covered_line_has_no_suffix(self):
        result = self.run_check(["a 1"], [_tag(r"a \d")])
        self.assertEqual(result["detail"], "DECISION owner=me until=2026-12-20: known")

    def test_uncovered_line_among_covered_keeps_status_and_names_the_defect(self):
        result = self.run_check(["a 1", "real defect"], [_tag(r"a \d")])
        self.assertEqual(result["status"], "warn")
        self.assertNotIn("class", result)
        self.assertEqual(result["detail"], "real defect (+1 tagged)")

    def test_uncovered_line_keeps_fail_status(self):
        cfg = _check(["a 1", "real defect"], [_tag(r"a \d")])
        cfg["fail_exit"], cfg["warn_exit"] = 3, None
        result = doctor.run_custom_check(cfg, today=TODAY)
        self.assertEqual(result["status"], "fail")
        self.assertEqual(result["detail"], "real defect (+1 tagged)")

    def test_expired_tag_is_uncovered_with_prefix(self):
        result = self.run_check(["a 1"], [_tag(r"a \d", until="2026-12-01")])
        self.assertEqual(result["status"], "warn")
        self.assertNotIn("class", result)
        self.assertEqual(result["detail"], "expired DECISION tag (until 2026-12-01): a 1")

    def test_tag_expiring_today_is_still_active(self):
        result = self.run_check(["a 1"], [_tag(r"a \d", until="2026-12-02")])
        self.assertEqual(result["class"], "decision")

    def test_until_beyond_horizon_is_invalid(self):
        far = (TODAY + timedelta(days=check_tags.TAG_MAX_DAYS + 1)).isoformat()
        result = self.run_check(["a 1"], [_tag(r"a \d", until=far)])
        self.assertNotIn("class", result)
        self.assertEqual(result["detail"], "invalid tag: a 1")

    def test_until_at_horizon_is_valid(self):
        edge = (TODAY + timedelta(days=check_tags.TAG_MAX_DAYS)).isoformat()
        result = self.run_check(["a 1"], [_tag(r"a \d", until=edge)])
        self.assertEqual(result["class"], "decision")

    def test_no_stdout_is_never_covered(self):
        result = self.run_check([], [_tag(r".*")])
        self.assertEqual(result["status"], "warn")
        self.assertEqual(result["detail"], "exit 3")

    def test_regex_must_fullmatch(self):
        result = self.run_check(["a 1 extra"], [_tag(r"a \d")])
        self.assertNotIn("class", result)

    def test_ok_exit_ignores_tags(self):
        cfg = {"name": "t", "command": f"{shlex.quote(sys.executable)} -c pass", "timeout_s": 5,
               "tags": [_tag(r".*")]}
        result = doctor.run_custom_check(cfg, today=TODAY)
        self.assertEqual(result, {"name": "t", "status": "ok", "detail": "exit 0"})

    def test_timeout_is_fail_and_ignores_tags(self):
        result = doctor.run_custom_check(
            {"name": "slow", "command": "sleep 5", "timeout_s": 0.1, "fail_exit": 1,
             "tags": [_tag(r".*")]},
            today=TODAY)
        self.assertEqual(result["status"], "fail")
        self.assertEqual(result["detail"], "timed out after 0.1s")


class TagProblemTests(unittest.TestCase):
    def test_each_defect_is_named(self):
        cases = {
            "class": _tag("x", cls="bogus"),
            "owner": {**_tag("x"), "owner": ""},
            "reason": {k: v for k, v in _tag("x").items() if k != "reason"},
            "until": _tag("x", until="soon"),
            "days": _tag("x", until="2027-12-01"),
            "regex": _tag("("),
        }
        for label, tag in cases.items():
            with self.subTest(label):
                self.assertIsNotNone(check_tags.tag_problem(tag, TODAY))
        self.assertIsNone(check_tags.tag_problem(_tag("x"), TODAY))


class RenderingTests(unittest.TestCase):
    def test_report_table_shows_class_and_plain_status_otherwise(self):
        checks = [
            {"name": "loose-ends", "status": "warn", "class": "decision", "detail": "d"},
            {"name": "plain", "status": "warn", "detail": "d"},
        ]
        text = doctor.render_report("2026-12-02T00:00:00Z", [], checks, [], "none")
        row = next(ln for ln in text.splitlines() if ln.startswith("loose-ends"))
        self.assertIn("decision", row)
        self.assertNotIn("warn", row)
        self.assertIn("warn", next(ln for ln in text.splitlines() if ln.startswith("plain")))

    def test_gate_entry_carries_class_and_card_shows_it(self):
        checks = [{"name": "loose-ends", "status": "warn", "class": "history", "detail": "d"}]
        gates = doctor._check_gate_entries(checks)
        self.assertEqual(gates[0]["class"], "history")
        record = {"gates": gates, "ts": None}
        line = hook._stale_line(record, {})
        self.assertEqual(line, "stale: loose-ends history (rigops doctor --report)")

    def test_card_keeps_plain_status(self):
        record = {"gates": [{"kind": "check", "name": "p", "status": "fail"}], "ts": None}
        self.assertEqual(hook._stale_line(record, {}), "stale: p fail (rigops doctor --report)")


class ConfigCheckTests(CliCase):
    def cfg(self, tag):
        return {"doctor": {"checks": {"custom": [{"name": "c", "command": "true", "tags": [tag]}]}}}

    def test_valid_tag_passes_without_unknown_key(self):
        until = (date.today() + timedelta(days=5)).isoformat()
        proc = self.run_cmd(["config", "check"], self.cfg(_tag("x", until=until)))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNotIn("unknown", proc.stderr)

    def test_invalid_tags_are_flagged(self):
        far = (date.today() + timedelta(days=90)).isoformat()
        for label, tag in {
            "class": _tag("x", cls="bogus", until=far),
            "owner": {**_tag("x"), "owner": " "},
            "until": _tag("x", until="nope"),
            "horizon": _tag("x", until=far),
            "regex": _tag("(", until=far),
        }.items():
            with self.subTest(label):
                proc = self.run_cmd(["config", "check"], self.cfg(tag))
                self.assertEqual(proc.returncode, 1, proc.stderr)
                self.assertIn("custom check 'c' tags[0]", proc.stderr)


if __name__ == "__main__":
    unittest.main()
