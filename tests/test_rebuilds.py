from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from rigops import levers, rebuilds

from tests.support import cli_argv, no_external_sources

UTC = dt.timezone.utc
BASE = dt.datetime(2026, 8, 12, 9, 0, tzinfo=UTC)


def at(minutes: float) -> str:
    return (BASE + dt.timedelta(minutes=minutes)).isoformat().replace("+00:00", "Z")


def turn(mid: str, minutes: float, created: int, read: int, model: str = "model-a",
         version: str = "1.0.0") -> dict:
    return {
        "type": "assistant", "sessionId": "sess-1", "timestamp": at(minutes),
        "version": version,
        "message": {"id": mid, "model": model, "content": [],
                    "usage": {"input_tokens": 10, "cache_creation_input_tokens": created,
                              "cache_read_input_tokens": read}},
    }


def request(minutes: float, shape: str) -> dict:
    return {"type": "api-request", "timestamp": at(minutes), "shapeHash": shape}


COMPACT = {"type": "system", "subtype": "compact_boundary", "compactMetadata": {}}


def write(root: Path, rows: list, name: str = "sess-1", sub: str = "") -> None:
    path = root / "-Users-alice-app" / sub / f"{name}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))


def session_rows() -> list:
    return [
        request(0, "h1"), turn("m1", 0, 50_000, 0),
        turn("m2", 1, 30_000, 50_000),
        turn("m2", 1, 30_000, 50_000),
        turn("m3", 2, 82_000, 0, model="model-b"),
        COMPACT, turn("m4", 3, 20_000, 5_000, model="model-b"),
        request(130, "h2"), turn("m5", 130, 25_000, 0, model="model-b", version="1.1.0"),
        turn("m6", 150, 25_000, 0, model="model-b", version="1.1.0"),
    ]


class ScanTests(unittest.TestCase):
    def setUp(self):
        no_external_sources(self)
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        write(self.root, session_rows())

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_row_with_bytes_that_are_not_utf8_does_not_stop_the_scan(self):
        path = self.root / "-Users-alice-app" / "sess-1.jsonl"
        path.write_bytes(b'{"type": "attachment", "note": "caf\xe9"}\n' + path.read_bytes())
        found, _ = rebuilds.collect(None, None, transcripts_dir=self.root)
        self.assertEqual(len(found), 4)

    def test_an_assistant_line_with_a_field_of_the_wrong_type_is_skipped(self):
        path = self.root / "-Users-alice-app" / "sess-1.jsonl"
        rows = path.read_text()
        usage = dict(input_tokens=1, cache_creation_input_tokens=90_000)
        wrong = dict(
            message_is_text=dict(message="usage"),
            usage_is_text=dict(message=dict(id="m9", usage="x")),
            token_count_is_text=dict(message=dict(id="m9", usage=dict(usage, input_tokens="1"))),
            message_id_is_a_list=dict(message=dict(id=["m9"], usage=usage)),
            timestamp_is_a_number=dict(timestamp=5, message=dict(id="m9", usage=usage)),
        )
        for name, fields in wrong.items():
            with self.subTest(name):
                row = dict(type="assistant", sessionId="sess-1", timestamp=at(151)) | fields
                path.write_text(rows + json.dumps(row) + "\n")
                found, _ = rebuilds.collect(None, None, transcripts_dir=self.root)
                self.assertEqual(len(found), 4)

    def test_each_rebuild_gets_its_class(self):
        found, _ = rebuilds.collect(None, None, transcripts_dir=self.root)
        self.assertEqual([h["class"] for h in found], ["quick", "compaction", "idle", "other"])

    def test_a_large_tool_result_on_a_warm_cache_is_not_a_rebuild(self):
        found, _ = rebuilds.collect(None, None, transcripts_dir=self.root)
        self.assertNotIn(BASE + dt.timedelta(minutes=1), [h["ts"] for h in found])
        self.assertEqual(len(found), 4)

    def test_context_around_each_rebuild(self):
        found, _ = rebuilds.collect(None, None, transcripts_dir=self.root)
        quick, compaction, idle, _ = found
        self.assertTrue(quick["model_change"])
        self.assertFalse(compaction["model_change"])
        self.assertIn("system:compact_boundary", compaction["before"])
        self.assertTrue(idle["version_change"])
        self.assertTrue(idle["shape_change"])
        self.assertEqual(idle["project"], "-Users-alice-app")

    def test_streamed_duplicates_count_once_and_subagents_are_skipped(self):
        write(self.root, [turn("s1", 0, 50_000, 0), turn("s2", 1, 60_000, 0)],
              name="agent-1", sub="sess-1/subagents")
        found, total = rebuilds.collect(None, None, transcripts_dir=self.root)
        self.assertEqual(len(found), 4)
        usage = [(50_000, 0), (30_000, 50_000), (82_000, 0), (20_000, 5_000), (25_000, 0),
                 (25_000, 0)]
        self.assertAlmostEqual(total, sum(10 + 1.25 * c + 0.1 * r for c, r in usage))

    def test_window_counts_only_turns_inside_it(self):
        since = BASE + dt.timedelta(minutes=100)
        found, _ = rebuilds.collect(since, None, transcripts_dir=self.root)
        self.assertEqual([h["class"] for h in found], ["idle", "other"])

    def test_shares_and_ledger_fields(self):
        found, total = rebuilds.collect(None, None, transcripts_dir=self.root)
        fields = rebuilds.ledger_fields(found, total)
        parts = sum(fields[f"rebuild_{c}_eit_pct"] for c in rebuilds.CLASSES)
        self.assertAlmostEqual(parts, fields["rebuild_eit_pct"], delta=0.2)
        self.assertEqual(rebuilds.ledger_fields([], 0)["rebuild_eit_pct"], None)
        summary = rebuilds.summarize(found, total)
        self.assertEqual(summary["classes"]["quick"]["model_change"], 1)

    def test_compactions_per_thousand_tool_calls(self):
        self.assertEqual(rebuilds.compaction_rate(2, 400), {"compactions_per_1k_calls": 5.0})
        self.assertEqual(rebuilds.compaction_rate(2, 0), {"compactions_per_1k_calls": None})

    def test_build_row_records_the_share(self):
        cfg = {"transcripts_dir": str(self.root), "ledger": {"watch_projects": {}},
               "fixed_tax": {"paths": [], "globs": []}}
        row = levers.build_row(dt.date(2026, 8, 15), "", cfg=cfg, transcripts_dir=self.root)
        self.assertGreater(row["rebuild_eit_pct"], 0)
        self.assertIn("rebuild_compaction_eit_pct", row)


def boundary(minutes: float) -> dict:
    return {**COMPACT, "timestamp": at(minutes)}


def tool_turn(mid: str, minutes: float, created: int, read: int) -> dict:
    row = turn(mid, minutes, created, read)
    call = {"type": "tool_use", "id": f"t-{mid}", "name": "Read", "input": {}}
    row["message"]["content"] = [call]
    return row


class CompactionCountTests(unittest.TestCase):
    def setUp(self):
        no_external_sources(self)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def _count(self, rows: list, since=None, until=None, sub: str = "") -> int:
        write(self.root, rows, sub=sub)
        path = self.root / "-Users-alice-app" / sub / "sess-1.jsonl"
        return rebuilds.compactions_in_file(str(path), since, until, path.read_text().splitlines())

    def test_a_boundary_counts_when_the_next_turn_still_reads_from_cache(self):
        rows = [turn("m1", 0, 50_000, 0), boundary(1), turn("m2", 2, 1_000, 45_000)]

        self.assertEqual(self._count(rows), 1)
        self.assertEqual(rebuilds.collect(None, None, transcripts_dir=self.root)[0], [])

    def test_a_boundary_with_no_turn_before_it_counts(self):
        self.assertEqual(self._count([boundary(0), turn("m1", 1, 20_000, 0)]), 1)

    def test_boundaries_outside_the_window_are_left_out(self):
        rows = [boundary(0), boundary(5), boundary(10)]
        since, until = BASE + dt.timedelta(minutes=5), BASE + dt.timedelta(minutes=10)

        self.assertEqual(self._count(rows, since, until), 1)

    def test_subagent_transcripts_are_skipped(self):
        self.assertEqual(self._count([boundary(0)], sub="sess-1/subagents"), 0)

    def test_a_row_that_only_carries_the_marker_text_is_not_a_compaction(self):
        prompt = {"type": "user", "timestamp": at(0), "label": "compact_boundary"}

        self.assertEqual(self._count([prompt, "not json"]), 0)

    def test_a_boundary_without_a_time_zone_is_skipped(self):
        naive = {**COMPACT, "timestamp": "2026-08-10T10:00:00"}

        self.assertEqual(self._count([naive, boundary(1)], BASE - dt.timedelta(days=1)), 1)

    def test_build_row_counts_boundaries_per_thousand_tool_calls(self):
        write(self.root, [tool_turn("m1", 0, 50_000, 0), boundary(1),
                          tool_turn("m2", 2, 1_000, 45_000)])
        cfg = {"transcripts_dir": str(self.root), "ledger": {"watch_projects": {}},
               "fixed_tax": {"paths": [], "globs": []}}

        row = levers.build_row(dt.date(2026, 8, 15), "", cfg=cfg, transcripts_dir=self.root)

        # One compaction over two main-thread tool calls.
        self.assertEqual(row["compactions_per_1k_calls"], 500.0)


class EitRebuildsCliTests(unittest.TestCase):
    def test_json_and_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root, session_rows())
            env = {**os.environ, "RIGOPS_CONFIG": str(root / "absent.json")}
            base = [*cli_argv("eit"), "--rebuilds", "--dir", str(root),
                    "--since", "2026-08-01"]
            as_json = subprocess.run([*base, "--json"], env=env, capture_output=True, text=True)
            text = subprocess.run(base, env=env, capture_output=True, text=True)
        self.assertEqual(as_json.returncode, 0, as_json.stderr)
        payload = json.loads(as_json.stdout)
        self.assertEqual(payload["count"], 4)
        self.assertEqual(sorted(payload["classes"]), sorted(rebuilds.CLASSES))
        self.assertIn("cache rebuilds since 2026-08-01: 4 turns", text.stdout)
        self.assertIn("compaction", text.stdout)


if __name__ == "__main__":
    unittest.main()
