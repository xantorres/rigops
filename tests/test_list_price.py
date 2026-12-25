from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from rigops import cost
from rigops.errors import RigopsError

from tests.support import RIGOPS

RATES = {"input": 4, "cache_write": 5, "cache_write_1h": 8, "cache_read": 0.2, "output": 20}


def _turn(model: str, **tokens: int) -> dict:
    return {"model": model, "input": 0, "cache_creation": 0, "cache_write_1h": 0,
            "cache_read": 0, "output": 0, **tokens}


class ListPriceTests(unittest.TestCase):
    def test_no_price_table_gives_no_value(self):
        self.assertEqual(
            cost.list_price_fields([_turn("model-a", input=1_000_000)], {}),
            {"list_usd": None, "list_usd_unpriced_eit_pct": None},
        )

    def test_each_usage_class_is_charged_at_its_rate_per_million_tokens(self):
        turn = _turn("model-a-1", input=1_000_000, cache_creation=1_000_000,
                     cache_write_1h=400_000, cache_read=2_000_000, output=100_000)

        fields = cost.list_price_fields([turn], {"model-a": RATES})

        # 4 input + 3 five-minute writes + 3.2 one-hour writes + 0.4 reads + 2 output.
        self.assertEqual(fields, {"list_usd": 12.6, "list_usd_unpriced_eit_pct": 0.0})

    def test_the_longest_matching_model_key_sets_the_rate(self):
        dear = {**RATES, "input": 10}
        turn = _turn("vendor-model-a-mini", input=1_000_000)

        fields = cost.list_price_fields([turn], {"model-a": RATES, "model-a-mini": dear})

        self.assertEqual(fields["list_usd"], 10.0)

    def test_a_model_without_a_rate_is_left_out_and_its_share_reported(self):
        turns = [_turn("model-a", input=1_000_000), _turn("model-b", input=3_000_000)]

        fields = cost.list_price_fields(turns, {"model-a": RATES})

        self.assertEqual(fields, {"list_usd": 4.0, "list_usd_unpriced_eit_pct": 75.0})

    def test_a_rate_missing_a_usage_class_is_rejected(self):
        with self.assertRaisesRegex(RigopsError, "ledger.list_prices.model-a: missing output"):
            rate = {usage: price for usage, price in RATES.items() if usage != "output"}
            cost.list_price_fields([_turn("model-a")], {"model-a": rate})

    def test_config_check_rejects_the_rate_that_pricing_rejects(self):
        rate = {usage: price for usage, price in RATES.items() if usage != "output"}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(json.dumps({"ledger": {"list_prices": {"model-a": rate}}}))
            proc = subprocess.run(
                [*RIGOPS, "config", "check"], capture_output=True, text=True, check=False,
                env={**os.environ, "RIGOPS_CONFIG": str(path)}, stdin=subprocess.DEVNULL,
                timeout=60)

        self.assertEqual(proc.returncode, 1, proc.stdout)
        self.assertIn("error: config key ledger.list_prices.model-a: missing output", proc.stderr)


if __name__ == "__main__":
    unittest.main()
