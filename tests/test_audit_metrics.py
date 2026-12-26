from __future__ import annotations

import contextlib
import datetime as dt
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from rigops import ledger_row, levers, starts, state, transcripts
from rigops.cli import ledger as ledger_cli
from rigops.doctor import check_levers

from tests.support import no_external_sources

FIXTURE_TRANSCRIPTS = Path(__file__).resolve().parent / "fixtures" / "transcripts"


class FixedTaxRecomputeTests(unittest.TestCase):
    def setUp(self):
        self._env = dict(os.environ)
        no_external_sources(self)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)

    def _write(self, at: str) -> None:
        argv = ["rigops-ledger", "write", "--at", at]
        with mock.patch.object(sys, "argv", argv), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(ledger_cli.main(), 0)

    def test_two_rows_with_changed_file_sizes_differ(self):
        with tempfile.TemporaryDirectory() as tmp:
            tax_file = Path(tmp) / "always.md"
            tax_file.write_text("a" * 100)
            os.environ["RIGOPS_STATE_DIR"] = str(Path(tmp) / "state")
            os.environ["RIGOPS_CONFIG"] = str(Path(tmp) / "config.json")
            Path(os.environ["RIGOPS_CONFIG"]).write_text(json.dumps({
                "transcripts_dir": str(FIXTURE_TRANSCRIPTS),
                "fixed_tax": {"paths": [str(tax_file)], "globs": []},
            }))
            self._write("2026-08-08")
            tax_file.write_text("a" * 250)
            self._write("2026-08-15")
            rows = state.read_jsonl(Path(tmp) / "state" / "ledger.jsonl")
        self.assertEqual([r["fixed_tax_b"] for r in rows], [100, 250])


def _start(tool_chars: int, subagent=False) -> dict:
    return {"tools": 5, "tool_chars": tool_chars, "subagent": subagent}


class ToolCharsLeverTests(unittest.TestCase):
    def test_ledger_fields_carry_the_median_as_tool_chars_p50(self):
        fields = starts.ledger_fields([_start(40_000), _start(60_000), _start(90_000, True)])
        self.assertEqual(fields["tool_chars_p50"], 50_000)
        self.assertIsNone(starts.ledger_fields([])["tool_chars_p50"])

    def test_floor_and_ceiling_warn_in_doctor(self):
        rules = {"tool_chars_p50": {"min": 1000, "max": 60_000}}
        ledger = Path("/tmp/ledger.jsonl")
        today = dt.date(2026, 11, 30)

        def keys(value):
            rows = [{"date": "2026-11-29", "tool_chars_p50": value}]
            return [f.key for f in check_levers.judge(rows, [], rules, today, ledger)]

        self.assertEqual(keys(67_300), ["tool_chars_p50:max"])
        self.assertEqual(keys(200), ["tool_chars_p50:min"])
        self.assertEqual(keys(48_000), [])

    def test_built_in_floor_and_ceiling_need_no_config(self):
        ledger = Path("/tmp/ledger.jsonl")
        today = dt.date(2026, 11, 30)
        rules, builtin = check_levers.effective_rules({})

        def keys(value):
            rows = [{"date": "2026-11-29", "tool_chars_p50": value}]
            found = check_levers.judge(rows, [], rules, today, ledger, builtin=builtin)
            return [f.key for f in found]

        self.assertEqual(keys(67_300), [])
        self.assertEqual(keys(80_500), ["tool_chars_p50:max"])
        self.assertEqual(keys(200), ["tool_chars_p50:min"])
        self.assertEqual(keys(48_000), [])


def _user_line(text: str, ts="2026-09-08T10:00:00Z") -> str:
    return json.dumps({"type": "user", "timestamp": ts, "sessionId": "s",
                       "message": {"role": "user", "content": [{"type": "text", "text": text}]}})


def _corrections(text: str) -> int:
    acc = transcripts.new_friction()
    transcripts.friction_in_file("/t/proj/s.jsonl", "/t", None, None, [_user_line(text)], acc)
    return acc["corrections"]


class CorrectionWindowTests(unittest.TestCase):
    def test_correction_on_the_second_line_counts(self):
        self.assertEqual(_corrections("The build looks fine.\nno, use the other file instead"), 1)

    def test_correction_on_the_third_nonblank_line_counts(self):
        self.assertEqual(_corrections("First point.\n\nSecond point.\nwrong, redo it"), 1)

    def test_correction_on_the_fourth_line_does_not_count(self):
        self.assertEqual(_corrections("a\nb\nc\nno, not this"), 0)

    def test_one_message_counts_once(self):
        self.assertEqual(_corrections("no, stop\nno, wrong"), 1)

    def test_plain_prose_is_not_a_correction(self):
        self.assertEqual(_corrections("Add a test.\nNote the case.\nThanks."), 0)

    def test_row_version_marks_the_redefinition(self):
        old = {"version": 1, "date": "2026-11-23", "corrections": 9}
        new = {"version": 1, "date": "2026-11-30", "corrections": 20,
               "metric_defs": dict(corrections=ledger_row.METRIC_DEFS["corrections"])}
        self.assertEqual(ledger_row.METRIC_DEFS["corrections"], 2)
        self.assertFalse(ledger_row.comparable("corrections", old, new))
        self.assertTrue(ledger_row.comparable("denials", old, new))
        self.assertTrue(ledger_row.comparable("corrections", new, dict(new, date="2026-12-07")))
        self.assertFalse(levers.compute_deltas(old, new)["corrections"]["comparable"])

    def test_built_row_names_the_correction_definition(self):
        with tempfile.TemporaryDirectory() as tmp:
            row = levers.build_row(dt.date(2026, 8, 15), "", cfg={"transcripts_dir": tmp},
                                   transcripts_dir=tmp)
        self.assertEqual(row["metric_defs"]["corrections"], 2)


if __name__ == "__main__":
    unittest.main()
