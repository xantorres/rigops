from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from rigops import config
from rigops.errors import RigopsError


class DeepMergeTests(unittest.TestCase):
    def test_nested_override(self):
        merged = config._deep_merge({"a": {"b": 1, "c": 2}}, {"a": {"b": 99}})
        self.assertEqual(merged, {"a": {"b": 99, "c": 2}})

    def test_type_replace(self):
        merged = config._deep_merge({"a": {"b": 1}}, {"a": [1, 2]})
        self.assertEqual(merged, {"a": [1, 2]})

    def test_new_top_level_key_kept(self):
        merged = config._deep_merge({"a": 1}, {"z": 9})
        self.assertEqual(merged, {"a": 1, "z": 9})


class GetTests(unittest.TestCase):
    def test_hit(self):
        cfg = {"ledger": {"watch_projects": {"x": "y"}}}
        self.assertEqual(config.get(cfg, "ledger.watch_projects"), {"x": "y"})

    def test_miss_returns_default(self):
        cfg = {"ledger": {}}
        self.assertEqual(config.get(cfg, "ledger.nope", "fallback"), "fallback")

    def test_miss_no_default_is_none(self):
        self.assertIsNone(config.get({}, "missing.path"))


class ConfigPathEnvTests(unittest.TestCase):
    def setUp(self):
        self._env = dict(os.environ)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)

    def test_rigops_config_env_wins(self):
        os.environ["RIGOPS_CONFIG"] = "/tmp/example/config.json"
        os.environ.pop("XDG_CONFIG_HOME", None)
        self.assertEqual(config.config_path(), Path("/tmp/example/config.json"))

    def test_xdg_config_home_env(self):
        os.environ.pop("RIGOPS_CONFIG", None)
        os.environ["XDG_CONFIG_HOME"] = "/tmp/xdgconf"
        self.assertEqual(config.config_path(), Path("/tmp/xdgconf/rigops/config.json"))

    def test_default_falls_back_to_home_config(self):
        os.environ.pop("RIGOPS_CONFIG", None)
        os.environ.pop("XDG_CONFIG_HOME", None)
        with tempfile.TemporaryDirectory() as tmp_home:
            os.environ["HOME"] = tmp_home
            expected = Path(tmp_home) / ".config" / "rigops" / "config.json"
            self.assertEqual(config.config_path(), expected)


class LoadTests(unittest.TestCase):
    def test_missing_file_returns_defaults_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "nope.json"
            loaded = config.load(missing)
            self.assertEqual(loaded, config.DEFAULTS)
            loaded["ledger"]["watch_projects"]["x"] = "y"
            self.assertEqual(config.DEFAULTS["ledger"]["watch_projects"], {})

    def test_overlay_merges_over_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            cfg_path.write_text(json.dumps({"ledger": {"watch_projects": {"a": "b"}}}))
            loaded = config.load(cfg_path)
            self.assertEqual(loaded["ledger"]["watch_projects"], {"a": "b"})
            self.assertEqual(loaded["transcripts_dir"], config.DEFAULTS["transcripts_dir"])

    def test_context_defaults_present(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "nope.json"
            loaded = config.load(missing)
            self.assertEqual(loaded["context"]["nudge_tiers"], [250000, 350000, 500000])
            self.assertEqual(loaded["context"]["rearm_tokens"], 50000)

    def test_m6_defaults_present(self):
        with tempfile.TemporaryDirectory() as tmp:
            loaded = config.load(Path(tmp) / "nope.json")
            self.assertEqual(loaded["reaper"]["roots"], [])
            self.assertEqual(loaded["reaper"]["max_kills_per_tree"], 20)
            self.assertEqual(loaded["janitor"]["rules"], [])
            self.assertEqual(loaded["janitor"]["max_delete"], 200)
            self.assertIn("memory", loaded["backlog"]["areas"])

    def test_invalid_json_raises_typed_error_with_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            cfg_path.write_text("{not json")
            with self.assertRaises(RigopsError) as ctx:
                config.load(cfg_path)
            self.assertIn(str(cfg_path), str(ctx.exception))


class IncludeTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, name, data):
        path = self.dir / name
        path.write_text(json.dumps(data))
        return path

    def test_absent_include_unchanged(self):
        main = self.write("main.json", {"janitor": {"max_delete": 7}})
        loaded = config.load(main)
        self.assertEqual(loaded["janitor"]["max_delete"], 7)
        self.assertNotIn("include", loaded)

    def test_lists_concatenate_main_first(self):
        self.write("inc.json", {
            "janitor": {"rules": [{"name": "b"}]},
            "doctor": {"checks": {"custom": [{"name": "c2", "command": "true"}]}},
        })
        main = self.write("main.json", {
            "include": [str(self.dir / "inc.json")],
            "janitor": {"rules": [{"name": "a"}]},
            "doctor": {"checks": {"custom": [{"name": "c1", "command": "true"}]}},
        })
        loaded = config.load(main)
        self.assertEqual([r["name"] for r in loaded["janitor"]["rules"]], ["a", "b"])
        self.assertEqual([c["name"] for c in loaded["doctor"]["checks"]["custom"]], ["c1", "c2"])

    def test_dicts_merge_across_files(self):
        self.write("inc.json", {"ledger": {"watch_projects": {"b": "2"}}})
        main = self.write("main.json", {
            "include": [str(self.dir / "inc.json")],
            "ledger": {"watch_projects": {"a": "1"}},
        })
        self.assertEqual(config.load(main)["ledger"]["watch_projects"], {"a": "1", "b": "2"})

    def test_scalar_conflict_names_both_files(self):
        inc = self.write("inc.json", {"janitor": {"max_delete": 9}})
        main = self.write("main.json", {"include": [str(inc)], "janitor": {"max_delete": 7}})
        with self.assertRaises(RigopsError) as ctx:
            config.load(main)
        msg = str(ctx.exception)
        self.assertIn(str(main), msg)
        self.assertIn(str(inc), msg)
        self.assertIn("janitor.max_delete", msg)

    def test_missing_include_is_error(self):
        gone = self.dir / "gone.json"
        main = self.write("main.json", {"include": [str(gone)]})
        with self.assertRaises(RigopsError) as ctx:
            config.load(main)
        self.assertIn(str(gone), str(ctx.exception))

    def test_relative_include_resolves_beside_the_main_file(self):
        self.write("inc.json", {"janitor": {"max_delete": 13}})
        main = self.write("main.json", {"include": ["inc.json"]})
        elsewhere = tempfile.TemporaryDirectory()
        self.addCleanup(elsewhere.cleanup)
        before = os.getcwd()
        os.chdir(elsewhere.name)
        try:
            self.assertEqual(config.load(main)["janitor"]["max_delete"], 13)
        finally:
            os.chdir(before)

    def test_same_include_twice_is_error(self):
        self.write("inc.json", {"janitor": {"rules": [{"name": "b"}]}})
        main = self.write("main.json", {"include": [str(self.dir / "inc.json"), "./inc.json"]})
        with self.assertRaises(RigopsError) as ctx:
            config.load(main)
        self.assertIn("more than once", str(ctx.exception))

    def _custom(self, *names):
        return {"doctor": {"checks": {"custom": [{"name": n, "command": "true"} for n in names]}}}

    def test_custom_check_name_in_two_files_is_error(self):
        inc = self.write("inc.json", self._custom("x"))
        main = self.write("main.json", {"include": [str(inc)], **self._custom("x")})
        with self.assertRaises(RigopsError) as ctx:
            config.load(main)
        msg = str(ctx.exception)
        self.assertIn("'x'", msg)
        self.assertIn(str(main), msg)
        self.assertIn(str(inc), msg)

    def test_custom_check_name_twice_in_one_file_is_error(self):
        main = self.write("main.json", self._custom("x", "x"))
        with self.assertRaises(RigopsError) as ctx:
            config.load(main)
        self.assertIn("'x'", str(ctx.exception))
        self.assertIn(str(main), str(ctx.exception))

    def test_custom_check_name_twice_across_two_includes_is_error(self):
        self.write("a.json", self._custom("x"))
        self.write("b.json", self._custom("x"))
        main = self.write("main.json", {"include": ["a.json", "b.json"]})
        with self.assertRaises(RigopsError) as ctx:
            config.load(main)
        self.assertIn("a.json", str(ctx.exception))
        self.assertIn("b.json", str(ctx.exception))

    def test_custom_check_names_differing_by_case_or_space_conflict(self):
        inc = self.write("inc.json", self._custom("A "))
        main = self.write("main.json", {"include": [str(inc)], **self._custom("a")})
        with self.assertRaises(RigopsError) as ctx:
            config.load(main)
        msg = str(ctx.exception)
        self.assertIn("'A '", msg)
        self.assertIn(str(main), msg)
        self.assertIn(str(inc), msg)

    def test_two_unnamed_custom_checks_conflict(self):
        inc = self.write("inc.json", {"doctor": {"checks": {"custom": [{"command": "true"}]}}})
        main = self.write("main.json", {
            "include": [str(inc)],
            "doctor": {"checks": {"custom": [{"command": "true"}]}},
        })
        with self.assertRaises(RigopsError) as ctx:
            config.load(main)
        self.assertIn(str(main), str(ctx.exception))
        self.assertIn(str(inc), str(ctx.exception))

    def test_one_unnamed_and_one_named_custom_check_load_together(self):
        inc = self.write("inc.json", self._custom("other"))
        main = self.write("main.json", {
            "include": [str(inc)],
            "doctor": {"checks": {"custom": [{"command": "true"}]}},
        })
        self.assertEqual(len(config.load(main)["doctor"]["checks"]["custom"]), 2)

    def test_unique_custom_check_names_load_together(self):
        inc = self.write("inc.json", self._custom("y", "z"))
        main = self.write("main.json", {"include": [str(inc)], **self._custom("x")})
        loaded = config.load(main)
        self.assertEqual(
            [c["name"] for c in loaded["doctor"]["checks"]["custom"]], ["x", "y", "z"])

    def test_tilde_expanded(self):
        home = os.environ.get("HOME")
        os.environ["HOME"] = str(self.dir)
        try:
            self.write("inc.json", {"janitor": {"max_delete": 11}})
            main = self.write("main.json", {"include": ["~/inc.json"]})
            self.assertEqual(config.load(main)["janitor"]["max_delete"], 11)
        finally:
            os.environ["HOME"] = home

    def test_nested_include_rejected(self):
        inner = self.write("inner.json", {})
        inc = self.write("inc.json", {"include": [str(inner)]})
        main = self.write("main.json", {"include": [str(inc)]})
        with self.assertRaises(RigopsError):
            config.load(main)

    def test_include_must_be_string_list(self):
        main = self.write("main.json", {"include": "x.json"})
        with self.assertRaises(RigopsError):
            config.load(main)

    def test_group_writable_include_refused(self):
        inc = self.write("inc.json", {})
        os.chmod(inc, 0o664)
        main = self.write("main.json", {"include": [str(inc)]})
        with self.assertRaises(RigopsError):
            config.load(main)

    def test_included_file_unknown_key_audited(self):
        inc = self.write("inc.json", {"nope_key": 1})
        main = self.write("main.json", {"include": [str(inc)]})
        self.assertIn("nope_key", [k for k, _ in config.unknown_keys(config.load(main))])
        self.assertNotIn("include", [k for k, _ in config.unknown_keys(config.load(main))])


class ExpandTests(unittest.TestCase):
    def test_expanduser_and_expandvars(self):
        os.environ["RIGOPS_TEST_VAR"] = "value"
        result = config.expand("$RIGOPS_TEST_VAR/sub")
        self.assertEqual(result, Path("value/sub"))


if __name__ == "__main__":
    unittest.main()
