from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from rigops import probes as probe

REPO_ROOT = Path(__file__).resolve().parent.parent


def suite(hits_expected: int, total: int = 5, negatives=None, target=0.8) -> dict:
    return {
        "version": 1, "target_precision": target, "min_probes_per_realm": 5,
        "probes": [
            {"id": i, "realm": "alpha", "question": f"question {i}", "expect": f"~/docs/n{i}.md"}
            for i in range(total)
        ],
        "negatives": negatives or [],
    }


def searcher_hitting(n_hits: int):
    """A search that answers the first n_hits probes correctly and the rest with a wrong path."""
    def search(query, cwd=None, scopes=("all",), top=3):
        i = int(query.split()[-1])
        path = f"~/docs/n{i}.md" if i < n_hits else "~/docs/elsewhere.md"
        return [{"path": path, "realm": "alpha"}]
    return search


class ScoringTests(unittest.TestCase):
    def test_precision_at_target_passes(self):
        outcome = probe.run(suite(4), searcher_hitting(4))
        self.assertEqual(outcome["by_realm"]["alpha"]["precision_at_3"], 0.8)
        self.assertTrue(outcome["pass"])

    def test_precision_below_target_fails(self):
        outcome = probe.run(suite(3), searcher_hitting(3))
        self.assertEqual(outcome["by_realm"]["alpha"]["precision_at_3"], 0.6)
        self.assertFalse(outcome["pass"])
        self.assertEqual(len(outcome["misses"]), 2)

    def test_a_thin_realm_fails_the_gate(self):
        outcome = probe.run(suite(2, total=2), searcher_hitting(2))
        self.assertEqual(outcome["thin_realms"], ["alpha"])
        self.assertFalse(outcome["pass"])

    def test_a_directory_expectation_matches_files_under_it(self):
        self.assertTrue(probe.is_hit("~/docs/01-fiscal", ["~/docs/01-fiscal/es/2025.md"]))
        self.assertFalse(probe.is_hit("~/docs/01-fiscal", ["~/docs/01-fiscal-old/x.md"]))

    def test_negative_leaking_the_forbidden_realm_fails(self):
        negatives = [{"id": "N1", "cwd": "~/docs", "query": "q", "forbid_realm": "beta"}]

        def leaky(query, cwd=None, scopes=None, top=3):
            if query.startswith("question"):
                return searcher_hitting(5)(query, cwd, scopes, top)
            return [{"path": "~/x.md", "realm": "beta"}]

        outcome = probe.run(suite(5, negatives=negatives), leaky)
        self.assertFalse(outcome["negatives"][0]["pass"])
        self.assertFalse(outcome["pass"])


class LoadTests(unittest.TestCase):
    def test_the_shipped_spec_shape_loads(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "spec.json"
            path.write_text(json.dumps(suite(5)))
            spec = probe.load(str(path))
        self.assertEqual(len(spec["probes"]), 5)

    def test_missing_spec_is_an_error_not_a_pass(self):
        with self.assertRaises(probe.ProbeError):
            probe.load("/nonexistent/spec.json")


def fake_retrieval(bin_dir: Path, answer_path: str) -> None:
    script = bin_dir / "rigops-retrieval"
    script.write_text(
        "#!/bin/sh\n"
        f"printf '%s' '{json.dumps({'hits': [{'path': answer_path, 'realm': 'alpha'}]})}'\n"
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR)


class CheckCommandTests(unittest.TestCase):
    def _run(self, spec: dict, answer: str) -> subprocess.CompletedProcess:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            (tmp_path / "bin").mkdir()
            fake_retrieval(tmp_path / "bin", answer)
            spec_path = tmp_path / "spec.json"
            spec_path.write_text(json.dumps(spec))
            env = {**os.environ, "PYTHONPATH": str(REPO_ROOT / "lib"),
                   "PATH": f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}"}
            return subprocess.run(
                [sys.executable, "-m", "rigops.probes", str(spec_path)],
                env=env, capture_output=True, text=True, check=False,
            )

    def test_exit_one_below_target_precision(self):
        result = self._run(suite(0), "~/docs/elsewhere.md")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("fail", result.stdout.splitlines()[0])

    def test_exit_zero_when_every_probe_hits(self):
        spec = suite(5)
        spec["probes"] = [{**p, "expect": "~/docs/answer.md"} for p in spec["probes"]]
        result = self._run(spec, "~/docs/answer.md")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("pass", result.stdout.splitlines()[0])

    def test_exit_two_when_the_spec_is_missing(self):
        env = {**os.environ, "PYTHONPATH": str(REPO_ROOT / "lib")}
        result = subprocess.run(
            [sys.executable, "-m", "rigops.probes", "/nonexistent.json"],
            env=env, capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, 2)


if __name__ == "__main__":
    unittest.main()
