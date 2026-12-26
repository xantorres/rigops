from __future__ import annotations

import copy
import json
import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path

from rigops import config as rigops_config
from rigops import ledger_row, levers

from tests.test_ledger import (
    FIXTURE_FIXED_TAX,
    FIXTURE_TRANSCRIPTS,
    ROW_DATE,
    EnvIsolatedTestCase,
    _run_ledger,
)

GOLDEN_DIR = Path(__file__).resolve().parent / "fixtures" / "ledger"


class GoldenRowTests(EnvIsolatedTestCase):
    def setUp(self):
        super().setUp()
        self._tz = os.environ.get("TZ")
        os.environ["TZ"] = "UTC"
        time.tzset()
        self.addCleanup(self._restore_tz)

    def _restore_tz(self):
        if self._tz is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = self._tz
        time.tzset()

    def test_full_row_matches_golden_file(self):
        # Changing a released column's value means bumping ROW_VERSION; a new column does not.
        home = Path.home()
        shutil.copytree(FIXTURE_TRANSCRIPTS, home / "transcripts", dirs_exist_ok=True)
        shutil.copytree(FIXTURE_FIXED_TAX, home / "fixed_tax", dirs_exist_ok=True)
        cfg = {
            "transcripts_dir": "~/transcripts",
            "ledger": {"watch_projects": {"beta": "proj-beta"}},
            "fixed_tax": {
                "paths": ["~/fixed_tax/explicit.md"],
                "globs": ["~/fixed_tax/globbed/*.md"],
            },
        }
        row = levers.build_row(ROW_DATE, "golden", cfg=cfg)
        golden = GOLDEN_DIR / f"golden-row-v{ledger_row.ROW_VERSION}.json"
        self.assertEqual(row, json.loads(golden.read_text()))


class ComparabilityTests(unittest.TestCase):
    def test_v0_vs_v1_marks_redefined_metrics_not_comparable(self):
        old = {"date": "2026-08-08", "turns": 10, "corrections": 2, "denials": 1}
        new = {"version": 1, "date": "2026-08-15", "turns": 12, "corrections": 5, "denials": 3}
        deltas = levers.compute_deltas(old, new)
        for key in ("corrections", "denials"):
            self.assertFalse(deltas[key]["comparable"])
            self.assertIsNone(deltas[key]["delta"])
            self.assertIsNone(deltas[key]["pct"])
            self.assertEqual(deltas[key]["new"], new[key])
        self.assertTrue(deltas["turns"]["comparable"])
        self.assertEqual(deltas["turns"]["delta"], 2)
        self.assertNotIn("version", deltas)

    def test_denials_headless_is_not_comparable_across_v0_v1(self):
        old = {"date": "2026-08-08", "denials_headless": 1}
        new = {"version": 1, "date": "2026-08-15", "denials_headless": 3}
        self.assertFalse(ledger_row.comparable("denials_headless", old, new))

    def test_same_version_rows_stay_comparable(self):
        old = {"version": 1, "date": "a", "corrections": 2}
        new = {"version": 1, "date": "b", "corrections": 5}
        self.assertTrue(levers.compute_deltas(old, new)["corrections"]["comparable"])


class CountingChangeTests(unittest.TestCase):
    OLD = {"version": 1, "date": "2026-08-08", "metric_defs": {"corrections": 2},
           "turns": 61, "eit_total": 61000, "turn1_beta": 900, "opus_pct": 80.0,
           "corrections": 4, "fixed_tax_b": 500, "cave_score": 60}

    def _new(self, date: str, turns: int) -> dict:
        return {**self.OLD, "date": date, "turns": turns, "eit_total": turns * 1000,
                "fixed_tax_b": 600, "cave_score": 66,
                "metric_defs": dict(ledger_row.METRIC_DEFS)}

    def test_a_row_that_counted_copies_twice_has_no_trend_against_a_new_one(self):
        deltas = levers.compute_deltas(self.OLD, self._new("2026-08-15", 31))

        for key in ("turns", "eit_total", "turn1_beta", "opus_pct", "corrections"):
            self.assertEqual(
                (key, deltas[key]["comparable"], deltas[key]["delta"], deltas[key]["pct"]),
                (key, False, None, None))

    def test_columns_not_counted_from_transcripts_keep_their_trend(self):
        deltas = levers.compute_deltas(self.OLD, self._new("2026-08-15", 31))

        self.assertEqual(deltas["fixed_tax_b"],
                         {"old": 500, "new": 600, "delta": 100, "pct": 20.0, "comparable": True})
        self.assertEqual(deltas["cave_score"],
                         {"old": 60, "new": 66, "delta": 6, "pct": 10.0, "comparable": True})

    def test_two_new_rows_compare(self):
        deltas = levers.compute_deltas(self._new("2026-08-15", 40), self._new("2026-08-22", 30))

        self.assertEqual(deltas["turns"],
                         {"old": 40, "new": 30, "delta": -10, "pct": -25.0, "comparable": True})


class FingerprintTests(EnvIsolatedTestCase):
    def _tax_cfg(self, *paths: Path) -> dict:
        return {"fixed_tax": {"paths": [str(p) for p in paths], "globs": []}}

    def _row(self, cfg: dict) -> dict:
        cfg = {"transcripts_dir": str(FIXTURE_TRANSCRIPTS), **cfg}
        return levers.build_row(ROW_DATE, "", cfg=cfg)

    def test_equal_size_content_change_flips_sha_not_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "always.md"
            f.write_text("alpha")
            before = self._row(self._tax_cfg(f))
            f.write_text("omega")
            after = self._row(self._tax_cfg(f))
        self.assertEqual(before["fixed_tax_b"], after["fixed_tax_b"])
        self.assertNotEqual(before["fixed_tax_sha"], after["fixed_tax_sha"])
        self.assertEqual(len(before["fixed_tax_sha"]), 16)

    def test_no_entries_gives_none_sha(self):
        self.assertIsNone(self._row(self._tax_cfg())["fixed_tax_sha"])

    def test_config_sha_tracks_ledger_section_only(self):
        base = {"ledger": {"watch_projects": {"beta": "proj-beta"}}}
        sha = ledger_row.config_sha(base)
        self.assertEqual(len(sha), 16)
        self.assertNotEqual(sha, ledger_row.config_sha({"ledger": {"watch_projects": {}}}))
        self.assertEqual(sha, ledger_row.config_sha({**base, "reaper": {"orphan_sweep": True}}))

    def test_unset_list_prices_leave_the_config_sha_alone(self):
        without = copy.deepcopy(rigops_config.DEFAULTS)
        without["ledger"].pop("list_prices", None)

        self.assertEqual(
            ledger_row.config_sha(copy.deepcopy(rigops_config.DEFAULTS)),
            ledger_row.config_sha(without),
        )

    def test_states(self):
        a, b = {"fixed_tax_sha": "x"}, {"fixed_tax_sha": "y"}
        self.assertEqual(ledger_row.fingerprint_state(a, b, "fixed_tax_sha"), "changed")
        self.assertEqual(ledger_row.fingerprint_state(a, a, "fixed_tax_sha"), "unchanged")
        self.assertEqual(ledger_row.fingerprint_state({}, a, "fixed_tax_sha"), "unknown")
        self.assertEqual(
            ledger_row.fingerprint_state({"fixed_tax_sha": None}, a, "fixed_tax_sha"), "unknown"
        )


class DiffOutputTests(EnvIsolatedTestCase):
    def _diff(self, rows: list, *args: str):
        with tempfile.TemporaryDirectory() as tmp:
            env = {**os.environ, "RIGOPS_CONFIG": str(Path(tmp) / "c.json"),
                   "RIGOPS_STATE_DIR": str(Path(tmp) / "state")}
            ledger = Path(tmp) / "state" / "ledger.jsonl"
            ledger.parent.mkdir(parents=True)
            ledger.write_text("".join(json.dumps(row) + "\n" for row in rows))
            return _run_ledger(["diff", *args], env)

    def test_text_reports_changed_files_and_not_comparable(self):
        rows = [
            {"date": "2026-08-08", "turns": 1, "corrections": 2,
             "fixed_tax_b": 5, "fixed_tax_sha": "aaaa", "config_sha": "cccc"},
            {"version": 1, "date": "2026-08-15", "turns": 2, "corrections": 4,
             "fixed_tax_b": 5, "fixed_tax_sha": "bbbb", "config_sha": "cccc"},
        ]
        out = self._diff(rows).stdout
        self.assertIn("always-loaded files: changed", out)
        self.assertIn("measurement config: unchanged", out)
        self.assertIn("not comparable", next(ln for ln in out.splitlines() if "corrections" in ln))

    def test_text_shows_no_percentage_for_a_column_whose_counting_changed(self):
        rows = [
            {"version": 1, "date": "2026-08-08", "turns": 61, "fixed_tax_b": 500,
             "metric_defs": {"corrections": 2}},
            {"version": 1, "date": "2026-08-15", "turns": 31, "fixed_tax_b": 600,
             "metric_defs": dict(ledger_row.METRIC_DEFS)},
        ]
        lines = self._diff(rows).stdout.splitlines()
        turns = next(ln for ln in lines if ln.split()[:1] == ["turns"])
        tax = next(ln for ln in lines if "fixed" in ln)
        self.assertIn("not comparable", turns)
        self.assertNotIn("%", turns)
        self.assertIn("+20.0%", tax)

    def test_unknown_when_old_row_lacks_fields(self):
        rows = [{"date": "2026-08-08", "turns": 1},
                {"version": 1, "date": "2026-08-15", "turns": 2, "fixed_tax_sha": "b"}]
        out = self._diff(rows).stdout
        self.assertIn("always-loaded files: unknown", out)
        self.assertIn("measurement config: unknown", out)

    def test_json_payload_adds_fingerprints(self):
        payload = json.loads(self._diff(
            [{"date": "2026-08-08", "turns": 1}, {"date": "2026-08-15", "turns": 2}], "--json"
        ).stdout)
        self.assertEqual(payload["fingerprints"],
                         {"always_loaded_files": "unknown", "measurement_config": "unknown"})
        self.assertIn("comparable", payload["deltas"]["turns"])

    def test_json_early_payload_has_fingerprints(self):
        payload = json.loads(self._diff([{"date": "2026-08-08"}], "--json").stdout)
        self.assertEqual(payload["fingerprints"]["measurement_config"], "unknown")


if __name__ == "__main__":
    unittest.main()
