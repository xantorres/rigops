from __future__ import annotations

import copy
import json
import os
from pathlib import Path

from rigops import config_spec
from rigops.errors import RigopsError

DEFAULTS = config_spec.DEFAULTS
UNNAMED_CUSTOM_CHECK = "custom"


def config_path() -> Path:
    env_path = os.environ.get("RIGOPS_CONFIG")
    if env_path:
        return expand(env_path)
    xdg = os.environ.get("XDG_CONFIG_HOME") or "~/.config"
    return expand(Path(xdg) / "rigops" / "config.json")


def require_private(*paths) -> None:
    """Refuse a file that exists and, symlinks followed, group or others can write.

    Config and registry name the commands rigops runs and the paths it deletes,
    so whoever can write them can run code as this user.
    """
    for path in paths:
        try:
            mode = os.stat(path).st_mode
        except OSError:
            continue
        if mode & 0o022:
            raise RigopsError(
                f"{path} is writable by group or others; refusing to run commands "
                f"from it (chmod go-w {path})"
            )


def _deep_merge(base, overlay):
    merged = dict(base)
    for key, value in overlay.items():
        if key in merged and isinstance(merged[key], dict) and isinstance(value, dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def _read_overlay(cfg_path: Path) -> dict:
    try:
        text = cfg_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise RigopsError(f"cannot read config {cfg_path}: {exc}") from exc
    try:
        overlay = json.loads(text)
    except json.JSONDecodeError as exc:
        raise RigopsError(f"invalid JSON in config {cfg_path}: {exc}") from exc
    if not isinstance(overlay, dict):
        raise RigopsError(f"config {cfg_path} must be a JSON object")
    return overlay


def _leaf_paths(node, prefix=""):
    for key, value in node.items():
        dotted = f"{prefix}{key}"
        if isinstance(value, dict):
            yield from _leaf_paths(value, f"{dotted}.")
        else:
            yield dotted


def _combine(base, extra, sources, extra_src, prefix=""):
    merged = dict(base)
    for key, value in extra.items():
        dotted = f"{prefix}{key}"
        if key not in merged:
            merged[key] = value
            leaves = _leaf_paths(value, f"{dotted}.") if isinstance(value, dict) else [dotted]
            for leaf in leaves:
                sources.setdefault(leaf, extra_src)
            continue
        have = merged[key]
        if isinstance(have, dict) and isinstance(value, dict):
            merged[key] = _combine(have, value, sources, extra_src, f"{dotted}.")
        elif isinstance(have, list) and isinstance(value, list):
            merged[key] = have + value
        elif have != value:
            first = sources.get(dotted, "an earlier file")
            raise RigopsError(f"config conflict on {dotted}: {first} and {extra_src} both set it")
    return merged


def _claim_check_names(owners: dict, path: Path, overlay: dict) -> None:
    doctor = overlay.get("doctor")
    checks = doctor.get("checks") if isinstance(doctor, dict) else None
    custom = checks.get("custom") if isinstance(checks, dict) else None
    for entry in custom if isinstance(custom, list) else []:
        if not isinstance(entry, dict):
            continue
        name = entry.get("name")
        if not isinstance(name, str):
            name = UNNAMED_CUSTOM_CHECK
        key = name.strip().casefold()
        if key in owners:
            raise RigopsError(
                f"config conflict on custom check {name!r}: "
                f"{owners[key]} and {path} both define it")
        owners[key] = path


def _with_includes(cfg_path: Path, overlay: dict) -> dict:
    owners: dict = {}
    _claim_check_names(owners, cfg_path, overlay)
    includes = overlay.get("include")
    if includes is None:
        return overlay
    if not isinstance(includes, list) or not all(isinstance(i, str) for i in includes):
        raise RigopsError(f"config {cfg_path}: include must be a list of paths")
    merged = {k: v for k, v in overlay.items() if k != "include"}
    sources = {leaf: cfg_path for leaf in _leaf_paths(merged)}
    seen = set()
    for entry in includes:
        inc_path = expand(entry)
        if not inc_path.is_absolute():
            inc_path = cfg_path.parent / inc_path
        if inc_path.resolve() in seen:
            raise RigopsError(f"config {cfg_path}: include {inc_path} is listed more than once")
        seen.add(inc_path.resolve())
        if not inc_path.exists():
            raise RigopsError(f"config {cfg_path}: include file missing: {inc_path}")
        require_private(inc_path)
        inc = _read_overlay(inc_path)
        if "include" in inc:
            raise RigopsError(f"config {inc_path}: nested include is not supported")
        _claim_check_names(owners, inc_path, inc)
        merged = _combine(merged, inc, sources, inc_path)
    merged["include"] = list(includes)
    return merged


def load(path=None) -> dict:
    cfg_path = Path(path) if path is not None else config_path()
    if not cfg_path.exists():
        return copy.deepcopy(DEFAULTS)
    overlay = _with_includes(cfg_path, _read_overlay(cfg_path))
    merged = _deep_merge(DEFAULTS, overlay)
    config_spec.validate(merged)
    return merged


def unknown_keys(cfg) -> list:
    return config_spec.audit(cfg)


def get(cfg, dotted, default=None):
    node = cfg
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            return default
        node = node[part]
    return node


def expand(p) -> Path:
    return Path(os.path.expanduser(os.path.expandvars(str(p))))
