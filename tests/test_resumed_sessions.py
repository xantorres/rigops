from __future__ import annotations

import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path

from rigops import corpus, rebuilds, starts, transcripts

SINCE = dt.datetime(2026, 8, 1, tzinfo=dt.timezone.utc)
UNTIL = dt.datetime(2026, 8, 8, tzinfo=dt.timezone.utc)


def _call(mid: str, request: str, minute: int, created: int = 50_000, session: str = "s1") -> dict:
    return {
        "type": "assistant", "sessionId": session, "requestId": request,
        "timestamp": f"2026-08-02T10:{minute:02d}:00Z",
        "message": {
            "id": mid, "model": "model-a",
            "content": [{"type": "tool_use", "id": f"t-{mid}", "name": "Bash", "input": {}}],
            "usage": {"input_tokens": 10, "cache_creation_input_tokens": created,
                      "cache_read_input_tokens": 0},
        },
    }


def _boundary(uuid: str, minute: int) -> dict:
    return {"type": "system", "subtype": "compact_boundary", "uuid": uuid,
            "timestamp": f"2026-08-02T10:{minute:02d}:00Z"}


def _said(uuid: str, minute: int, *items: dict) -> dict:
    return {"type": "user", "uuid": uuid, "timestamp": f"2026-08-02T10:{minute:02d}:30Z",
            "message": {"role": "user", "content": list(items)}}


CORRECTION = {"type": "text", "text": "no, that is wrong"}
DENIAL = {"type": "tool_result", "tool_use_id": "t-m1", "is_error": True,
          "content": "Permission to use Bash has been denied."}


class ResumedSessionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        history = [_said("p1", 0, CORRECTION), _call("m1", "r1", 0), _said("p2", 0, DENIAL),
                   _boundary("u1", 1), _call("m2", "r2", 2)]
        self._write("a.jsonl", history)
        self._write("b.jsonl", [*history, _call("m3", "r3", 3, session="s2")])

    def _write(self, name: str, rows: list) -> None:
        path = self.root / "-Users-alice-app" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(row) + "\n" for row in rows))

    def test_a_call_copied_into_a_second_transcript_counts_once(self):
        turns = corpus.scan(self.root, SINCE, UNTIL).turns

        self.assertEqual([(Path(t["path"]).name, t["session"]) for t in turns],
                         [("a.jsonl", "s1"), ("a.jsonl", "s1"), ("b.jsonl", "s2")])
        self.assertEqual(sum(len(t["tools"]) for t in turns), 3)
        self.assertEqual(len(transcripts.collect_turns(None, None, self.root)), 3)

    def test_a_copied_compaction_boundary_counts_once(self):
        self.assertEqual(corpus.scan(self.root, SINCE, UNTIL).compactions, 1)

    def test_a_copied_rebuild_counts_once(self):
        scanned = corpus.scan(self.root, SINCE, UNTIL)
        found, total = rebuilds.collect(SINCE, UNTIL, transcripts_dir=self.root)

        self.assertEqual((len(scanned.rebuilds), len(found)), (2, 2))
        spent = sum(transcripts.eit(t) for t in scanned.turns)
        self.assertEqual((scanned.rebuild_eit, total), (spent, spent))

    def test_a_copied_user_row_counts_once(self):
        expected = {"prompts": 1, "corrections": 1, "tool_errors": 1, "denials": 1,
                    "denials_headless": 1}

        scanned = corpus.scan(self.root, SINCE, UNTIL, headless_projects=("alice",))
        collected = transcripts.collect_friction(SINCE, UNTIL, self.root, ("alice",))

        self.assertEqual((scanned.friction, collected), (expected, expected))

    def test_a_copied_tool_use_counts_once(self):
        self.assertEqual(starts.count_calls(SINCE, UNTIL, self.root), {"Bash": 3})

    def test_the_same_message_id_under_another_request_is_another_call(self):
        self._write("c.jsonl", [_call("m1", "r9", 4)])

        self.assertEqual(len(corpus.scan(self.root, SINCE, UNTIL).turns), 4)


    def test_a_copy_that_sorts_first_under_a_new_session_owns_the_copied_calls(self):
        self._write("0.jsonl", [_said("p1", 0, CORRECTION),
                                _call("m1", "r1", 0, session="s3"),
                                _call("m2", "r2", 2, session="s3"),
                                _call("m4", "r4", 4, session="s3")])

        turns = corpus.scan(self.root, SINCE, UNTIL).turns

        self.assertEqual([(Path(t["path"]).name, t["session"]) for t in turns],
                         [("0.jsonl", "s3"), ("0.jsonl", "s3"), ("0.jsonl", "s3"),
                          ("b.jsonl", "s2")])
        self.assertEqual(starts.count_calls(SINCE, UNTIL, self.root), {"Bash": 4})

    def test_a_call_copied_into_a_subagent_transcript_stays_with_the_main_one(self):
        self._write("a/subagents/agent-1.jsonl",
                    [_call("m1", "r1", 0), _call("m5", "r5", 5)])

        turns = corpus.scan(self.root, SINCE, UNTIL).turns

        owners = [Path(t["path"]).name for t in turns]
        self.assertEqual((owners.count("a.jsonl"), owners.count("agent-1.jsonl")), (2, 1))
        self.assertEqual(starts.count_calls(SINCE, UNTIL, self.root), {"Bash": 4})


class PlaceholderReplyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        placeholder = _call("m2", "r2", 1, created=0)
        placeholder["message"]["model"] = "<synthetic>"
        placeholder["message"]["usage"]["input_tokens"] = 0
        path = self.root / "-Users-alice-app" / "a.jsonl"
        path.parent.mkdir(parents=True)
        rows = [_call("m1", "r1", 0), placeholder, _call("m3", "r3", 2)]
        path.write_text("".join(json.dumps(row) + "\n" for row in rows))

    def test_a_reply_the_harness_wrote_itself_is_not_a_turn(self):
        turns = corpus.scan(self.root, SINCE, UNTIL).turns

        self.assertEqual([t["model"] for t in turns], ["model-a", "model-a"])
        self.assertEqual(len(transcripts.collect_turns(None, None, self.root)), 2)

    def test_a_reply_the_harness_wrote_itself_is_not_the_call_before_a_rebuild(self):
        found, _ = rebuilds.collect(SINCE, UNTIL, transcripts_dir=self.root)

        self.assertEqual([(hit["lost"], hit["gap_s"], hit["model_change"]) for hit in found],
                         [(50_010, 120, False)])


class NoIdTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        call = _call("m1", "r1", 0)
        del call["requestId"], call["message"]["id"], call["message"]["content"][0]["id"]
        said = _said("p1", 1, CORRECTION)
        boundary = _boundary("u1", 2)
        del said["uuid"], boundary["uuid"]
        rows = [call, call, said, said, boundary, boundary]
        for name in ("a.jsonl", "b.jsonl"):
            path = self.root / "-Users-alice-app" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("".join(json.dumps(row) + "\n" for row in rows))

    def test_rows_without_any_id_are_all_counted(self):
        scanned = corpus.scan(self.root, SINCE, UNTIL)

        self.assertEqual(len(scanned.turns), 4)
        self.assertEqual(scanned.compactions, 4)
        self.assertEqual(scanned.friction["prompts"], 4)
        self.assertEqual(starts.count_calls(SINCE, UNTIL, self.root), {"Bash": 4})


class WronglyTypedIdTests(unittest.TestCase):
    def test_rows_whose_id_is_not_text_are_each_counted(self):
        with tempfile.TemporaryDirectory() as tmp:
            said, boundary = _said("p1", 1, CORRECTION), _boundary("u1", 2)
            said["uuid"], boundary["uuid"] = ["p1"], ["u1"]
            path = Path(tmp) / "-Users-alice-app" / "a.jsonl"
            path.parent.mkdir(parents=True)
            path.write_text("".join(json.dumps(row) + "\n" for row in (said, said, boundary)))

            scanned = corpus.scan(Path(tmp), SINCE, UNTIL)

        self.assertEqual((scanned.friction["prompts"], scanned.compactions), (2, 1))


class EmptyIdTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        calls = [_call("", "r1", minute) for minute in range(3)]
        for call in calls:
            call["message"]["content"][0]["id"] = ""
        rows = [*calls, _said("", 3, CORRECTION), _said("", 4, CORRECTION),
                _boundary("", 5), _boundary("", 6)]
        path = self.root / "-Users-alice-app" / "a.jsonl"
        path.parent.mkdir(parents=True)
        path.write_text("".join(json.dumps(row) + "\n" for row in rows))

    def test_rows_whose_id_is_empty_are_each_counted(self):
        scanned = corpus.scan(self.root, SINCE, UNTIL)

        self.assertEqual(len(scanned.turns), 3)
        self.assertEqual(len(scanned.rebuilds), 2)
        self.assertEqual(scanned.compactions, 2)
        self.assertEqual(scanned.friction["prompts"], 2)

    def test_tool_calls_whose_id_is_empty_are_each_counted(self):
        self.assertEqual(starts.count_calls(SINCE, UNTIL, self.root), {"Bash": 3})


if __name__ == "__main__":
    unittest.main()
