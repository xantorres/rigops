"""Score retrieval against labelled questions instead of against impressions.

A probe is a question plus the path that answers it; it is a hit when that path is in
the top three of an all-scope search. A negative probe searches from one realm's working
directory and fails when a row from the forbidden realm comes back. Run as
``python -m rigops.probes [SPEC]`` (SPEC, else RIGOPS_PROBES, else the default suite):
exit 1 when any realm falls below ``target_precision``, 2 when the suite or search is
unusable, so a doctor custom check can gate on it.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

DEFAULT_SPEC = "~/rig/eval/retrieval-probes.json"
TARGET_PRECISION = 0.8
MIN_PROBES_PER_REALM = 5
SEARCH_COMMAND = "rigops-retrieval"
SEARCH_TIMEOUT_S = 60


class ProbeError(Exception):
    pass


def _expand(value) -> str:
    return os.path.expanduser(str(value))


def load(path=None) -> dict:
    target = Path(_expand(path or os.environ.get("RIGOPS_PROBES") or DEFAULT_SPEC))
    try:
        data = json.loads(target.read_text())
    except (OSError, ValueError) as exc:
        raise ProbeError(f"probe suite {target} is not readable JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ProbeError(f"probe suite {target} is not a JSON object")
    for key in ("probes", "negatives"):
        items = data.get(key, [])
        if not isinstance(items, list) or not all(isinstance(i, dict) for i in items):
            raise ProbeError(f"probe suite {target}: `{key}` is not a list of objects")
    return data


def is_hit(expect, paths) -> bool:
    """A probe may accept several paths: a split document keeps its router."""
    wanted = expect if isinstance(expect, (list, tuple)) else [expect]
    for item in wanted:
        target = _expand(item).rstrip("/")
        for path in paths:
            got = _expand(path)
            if got == target or got.startswith(target + "/"):
                return True
    return False


def cli_search(query, cwd=None, scopes=("all",), top=3) -> list:
    """Hits as ``{path, realm}`` from the installed search command."""
    exe = shutil.which(SEARCH_COMMAND)
    if exe is None:
        raise ProbeError(f"`{SEARCH_COMMAND}` is not on PATH")
    argv = [exe, "search", "--format", "json", "--no-log", "--top", str(top)]
    for scope in scopes or ():
        argv += ["--scope", scope]
    if cwd:
        argv += ["--cwd", _expand(cwd)]
    argv += query.split()
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=SEARCH_TIMEOUT_S,
                              check=False)
        payload = json.loads(done.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        raise ProbeError(f"search failed for {query!r}: {exc}") from exc
    if done.returncode != 0 or not isinstance(payload, dict):
        raise ProbeError(f"search failed for {query!r}: exit {done.returncode}")
    return [h for h in payload.get("hits") or [] if isinstance(h, dict)]


def run(spec: dict, search=cli_search, top=3) -> dict:
    by_realm: dict = {}
    misses = []
    for probe in spec.get("probes", []):
        realm = probe.get("realm", "?")
        hits = search(probe["question"], cwd=probe.get("cwd", "~"), scopes=("all",), top=top)
        paths = [h.get("path", "") for h in hits[:top]]
        hit = is_hit(probe["expect"], paths)
        bucket = by_realm.setdefault(realm, {"n": 0, "hits": 0})
        bucket["n"] += 1
        bucket["hits"] += 1 if hit else 0
        if not hit:
            misses.append({"id": probe.get("id"), "realm": realm, "expect": probe["expect"],
                           "got": paths})
    for bucket in by_realm.values():
        bucket["precision_at_3"] = round(bucket["hits"] / bucket["n"], 3)

    negatives = []
    for probe in spec.get("negatives", []):
        hits = search(probe["query"], cwd=probe["cwd"], scopes=None, top=10)
        forbidden = probe.get("forbid_realm")
        leaked = [h for h in hits if forbidden and h.get("realm") == forbidden]
        negatives.append({"id": probe.get("id"), "cwd": probe["cwd"], "rows": len(hits),
                          "leaked": len(leaked), "pass": not leaked})

    target = spec.get("target_precision", TARGET_PRECISION)
    minimum = spec.get("min_probes_per_realm", MIN_PROBES_PER_REALM)
    thin = sorted(r for r, b in by_realm.items() if b["n"] < minimum)
    below = sorted(r for r, b in by_realm.items() if b["precision_at_3"] < target)
    ok = bool(by_realm) and not thin and not below and all(n["pass"] for n in negatives)
    return {"by_realm": by_realm, "misses": misses, "negatives": negatives,
            "target_precision": target, "thin_realms": thin, "below_target": below, "pass": ok}


def report(outcome: dict) -> str:
    problems = [f"{r} under {outcome['target_precision']}" for r in outcome["below_target"]]
    problems += [f"{r} has too few probes" for r in outcome["thin_realms"]]
    problems += [f"negative {n['id']} leaked" for n in outcome["negatives"] if not n["pass"]]
    if not outcome["by_realm"]:
        problems.append("no probes ran")
    lines = ["probes pass" if outcome["pass"] else "probes fail: " + "; ".join(problems)]
    for realm in sorted(outcome["by_realm"]):
        b = outcome["by_realm"][realm]
        lines.append(f"{realm:22s} {b['hits']}/{b['n']}  precision_at_3 {b['precision_at_3']}")
    for n in outcome["negatives"]:
        lines.append(f"negative {n['id']}  {n['cwd']}  rows={n['rows']}  "
                     f"{'pass' if n['pass'] else 'LEAK'}")
    for miss in outcome["misses"]:
        lines.append(f"miss #{miss['id']} [{miss['realm']}] {miss['expect']} not in top 3: "
                     f"{miss['got']}")
    return "\n".join(lines)


def main(argv=None) -> int:
    args = sys.argv[1:] if argv is None else argv
    try:
        outcome = run(load(args[0] if args else None))
    except ProbeError as exc:
        print(f"error: {exc}")
        return 2
    print(report(outcome))
    return 0 if outcome["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
