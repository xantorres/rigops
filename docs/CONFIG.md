# Config

Every key rigops reads, its type, its default, and one focused example per block.

## Resolution

Config file path: `${RIGOPS_CONFIG:-${XDG_CONFIG_HOME:-~/.config}/rigops/config.json}`.

For any given setting, the mental model is CLI flag > config file value > built-in default. In practice this means: where a command exposes a matching flag (`rigops tax --dir` for `transcripts_dir`, `rigops doctor --registry` for `doctor.registry`, `rigops janitor --max-delete` for `janitor.max_delete`, `rigops reap --grace-days` for `reaper.grace_days`), that flag wins for that one run; otherwise the loaded config file's value wins; a key absent from the config file falls back to the built-in default. Config values are deep-merged onto the defaults, so a config file only needs to specify what it's overriding.

There is no generic "environment variable overrides any config key" layer. A small, fixed set of env vars exist, each with one specific job - see the table below.

A missing config file is not an error: every command runs on built-in defaults alone.

When you create the file, check that group and others cannot write it (`chmod go-w <path>`). A default umask of `0002`, as on Ubuntu, creates it group-writable; `rigops doctor` then exits `2` although `rigops config check` passes. See [File permissions](#file-permissions).

Commands:

- `rigops config get <dotted.key>` - prints the value at that dotted path in the merged config as compact JSON with sorted keys: strings are quoted, so `rigops config get transcripts_dir` prints `"~/.claude/projects"`. Exits `1` with nothing on stdout if the key isn't present anywhere in the merged config (including defaults).
- `rigops config path` - prints the resolved config file path (the file need not exist).
- `rigops config check` - loads and validates the config (prints the error to stderr and exits `2` on failure), then reports on stderr every unknown key at any depth, one line each, and every key that 0.10 read and 0.11 dropped as `removed in 0.11: <key> (<note>)`. Neither changes the exit code. It ends with `config: OK (<path>)`.

All paths anywhere in config accept `~` and `$VAR` expansion.

State directory (where `ledger.jsonl`, `ledger.md`, `interventions.jsonl`, `eval.jsonl`, and the `doctor`/`reap` logs live): `${RIGOPS_STATE_DIR:-${XDG_STATE_HOME:-~/.local/state}/rigops}`. rigops creates it `0700` and tightens a wider existing directory to `0700`. It must sit on a local disk: state is locked with `flock` and appended with `O_APPEND`, and neither is reliable on a network or synced filesystem. See [SAFETY.md](SAFETY.md#state-files).

### Env vars

| Var | Read by | Effect |
|---|---|---|
| `RIGOPS_CONFIG` | The CLI's config loader (every command) | Overrides the config file path entirely, skipping XDG resolution. |
| `RIGOPS_STATE_DIR` | The CLI's state helper (every command that touches the ledger or logs) | Overrides the state directory entirely. |
| `RIGOPS_RUN_DEADLINE_S` | `rigops reap` only | Wall-clock budget in seconds for one reap run across every configured repo (default 3600). Scanning stops at the deadline; whatever's left is picked up next run. |
| `RIGOPS_PROBES` | `python -m rigops.probes` only | Path to the labelled retrieval probe suite when no path argument is given (default `~/rig/eval/retrieval-probes.json`). The run searches through the `rigops-retrieval` command on `PATH` and exits `1` when a realm's precision at 3 is under the suite's `target_precision` (default 0.8), when a realm has fewer than `min_probes_per_realm` probes, or when a negative probe returns a row from its forbidden realm; `2` when the suite or the search is unusable. Wire it as a `doctor.checks.custom` entry with `fail_exit: 1`. |
| `RIGOPS_PLUGIN_VERSION` | `rigops hook session-start` only | Set by the plugin's hook script from its own `plugin.json`; not meant to be set by hand. When its major.minor differs from the CLI's, the session line adds a pointer to the upgrade steps. |

`XDG_CONFIG_HOME` and `XDG_STATE_HOME` feed the two resolution formulas above but aren't `RIGOPS_`-prefixed themselves.

## `transcripts_dir`

Root directory of Claude Code project transcripts. Type `string`, default `~/.claude/projects`. Everything that scans transcripts (`rigops ledger`, `rigops eit`, `rigops tax`) walks `<transcripts_dir>/*/*.jsonl` and `<transcripts_dir>/*/**/*.jsonl`. A `--dir` that names one project directory (it holds session files directly) walks that directory's `*.jsonl` and `**/*.jsonl` instead and keeps its project label.

```json
{"transcripts_dir": "~/.claude/projects"}
```

## `ledger.watch_projects`

Per-project turn-1 tracking on top of the fleet-wide ledger row. Type: object mapping a short column name to a substring.

- `watch_projects.<name>` (`string`) - a substring matched against each transcript's path *relative to `transcripts_dir`*. Any session whose transcript path contains the substring counts toward that project's `turn1_<name>` column (see [LEDGER.md](LEDGER.md)). Default: `{}` (no per-project columns).

```json
{"ledger": {"watch_projects": {"myapp": "projects/myapp"}}}
```

## `ledger.derive_interventions`

Git repositories whose commits `rigops ledger diff` lists as derived interventions, beside the manual notes. Type: array, default `[]` (none). Each entry is a repo path string, or `{repo, paths}`:

- `repo` (`string`) - the repository, `~` expanded.
- `paths` (`array<string>`) - git glob pathspecs, relative to the repo root, that count as always-loaded config. Default: `**/CLAUDE.md`, `**/AGENTS.md`, `**/settings.json`, `**/settings.local.json`, `**/.mcp.json`, `**/SKILL.md` and `rules/**`.

A commit counts when it is not a merge, touches at least one of those paths and its committer date (local time) falls inside the diff window. Derived entries are computed on every diff and never written to `interventions.jsonl`. A repo that is missing or not a git repository prints a warning on stderr and is skipped.

```json
{"ledger": {"derive_interventions": ["~/dotfiles", {"repo": "~/dotfiles-work", "paths": ["rules/**", "law/**"]}]}}
```

## `ledger` correction and denial patterns

Three keys tune what the `corrections` and `denials` metrics and `rigops mine` count. Each is an array of regular expressions (Python `re`), default `[]`. Every entry is compiled with `IGNORECASE`; a non-array, a non-string entry or an entry that does not compile stops the command with `error: ledger.<key>[<index>]: <reason>`.

- `extra_correction_patterns` - a human prompt counts as a correction when *one of its first three non-blank lines* is matched (`search`, anywhere in the line) by one of these, in addition to the built-in English rule (which anchors at the start of the line). `rigops mine` tests the first non-blank line only.
- `correction_exclude_patterns` - a line matched (`search`) by one of these never counts, whether the built-in rule or an extra pattern found it. Use it for lines the built-in leading-`no` rule misreads, such as Romance-language statements.
- `extra_denial_patterns` - an `is_error` tool result counts as a denial when its flattened text is matched (`search`) by one of these, in addition to the built-in set.

Changing any of them changes `config_sha`, so `rigops ledger diff` shows `measurement config: changed`. `tests/fixtures/corrections/es.json` is a worked example for a Spanish-speaking rig.

```json
{"ledger": {
  "extra_correction_patterns": ["^\\s*eso\\s+no\\b"],
  "correction_exclude_patterns": ["^\\s*no\\s+se\\b"],
  "extra_denial_patterns": ["checkout behind origin"]
}}
```

## `ledger.list_prices`

Rates behind the ledger's `list USD` column. Type: object, default unset (the column stays empty). Each key is a substring of a model name, and each value gives USD per million tokens for `input`, `cache_write` (5-minute writes), `cache_write_1h`, `cache_read` and `output`. A model takes the rate of the longest key its name contains; turns of a model with no key are left out and their EIT share is recorded as `list_usd_unpriced_eit_pct`. Every entry needs all five: `rigops config check` exits `1` on one that does not, and `rigops ledger write` exits `2`. rigops ships no rates: copy them from the provider's price page and update them when it changes. The figure is a list-price estimate that ignores discounts and tiered pricing, and is not a bill.

```json
{ "ledger": { "list_prices": { "model-a": { "input": 4, "cache_write": 5, "cache_write_1h": 8, "cache_read": 0.2, "output": 20 } } } }
```

## `ledger.week_reports`

A glob of weekly reports written by tools other than rigops. Type: string, default unset. No rigops command reads it. The `/rigops:week` ritual reads the matching file with the newest modification time and lists what it proposes beside its own findings. `rigops config get ledger.week_reports` exits `1` while the key is unset, and the ritual skips the read.

```json
{"ledger": {"week_reports": "~/reports/weekly-*.md"}}
```

## `fixed_tax`

Always-loaded config counted toward the "fixed tax" - bytes that reload on every turn no matter what the turn is about. Feeds the `fixed tax` ledger column and `rigops tax`.

- `paths` (`array<string>`, default `[]`) - explicit files, always counted. A path that doesn't resolve to a file prints a warning to stderr and is skipped, not fatal.
- `globs` (`array<string>`, default `[]`) - glob patterns (recursive `**` supported). A matched file is **excluded** when its own frontmatter (the leading `---`-delimited block) declares a top-level `paths:` key, which marks it as path-scoped rather than always loaded. A `globs:` key does not scope a file: no surface honours it, so a file with only `globs:` is counted. The same rule decides which rule files count toward `doctor.budget.always_on_tokens`.

```json
{"fixed_tax": {"paths": ["~/.claude/CLAUDE.md"], "globs": []}}
```

## `friction`

Scopes the ledger's interaction-friction columns (`denials`, `denials_headless`, `corrections`, `tier3_breaches`, `tool_err_per_100` - see [LEDGER.md](LEDGER.md)).

- `headless_projects` (`array<string>`, default `[]`) - substrings matched against each transcript's path *relative to `transcripts_dir`* (same semantics as `ledger.watch_projects`). A denial on a transcript path containing any of these substrings also counts toward `denials_headless`.

```json
{"friction": {"headless_projects": ["-Users-example-agent-runner"]}}
```

## `context`

Config for the plugin's `rigops hook` command and the statusline example (the `doctor` section below documents the gates record the hook reads).

- `nudge_tiers` (`array<int>`, minimum 3 items, default `[250000, 350000, 500000]`) - ascending token thresholds: low / heavy / critical.
- `rearm_tokens` (`int`, default `50000`) - token climb past the lowest tier required to re-fire the nudge after it's already fired once in a session.

`rigops hook <event>` is what the plugin's two hooks run: `session-start` prints one line of stale doctor gates (or one line saying the gate record is missing or unreadable), plus a second line when the plugin and CLI versions differ ([PLUGIN.md](PLUGIN.md)), and `user-prompt-submit` prints the context-size nudge. It always exits 0, prints at most 1000 bytes and reads the payload from stdin. Without these keys, or with invalid values, it uses the defaults shown here (250000 / 350000 / 500000, rearm 50000). The statusline example colours by the first two thresholds only, has no re-arm, and can only read config values when `jq` is present - see [../patterns/statusline.md](../patterns/statusline.md).

```json
{"context": {"nudge_tiers": [250000, 350000, 500000], "rearm_tokens": 50000}}
```

- `card.doctor_max_age_h` (`number`, default `2`) - a doctor gate record (see the `doctor` section below) older than this is a stale gate record to the session-start hook (`rigops hook`), which says so.

```json
{"context": {"card": {"doctor_max_age_h": 2}}}
```

## `doctor`

Config for `rigops doctor` (see [REGISTRY.md](REGISTRY.md) for the judgment model this drives).

- `registry` (`string`, default `~/.config/rigops/registry.md`) - path to the `rigops.v1` registry file. When the default path does not exist, doctor prints one `note:` line on stderr, treats the fleet as empty and runs the rest (config checks, gates record); `--list` prints an empty list. A missing `--registry PATH`, or a missing non-default `registry`, is still an error and exits `2`. While the key is left at its default, the path follows `$XDG_CONFIG_HOME` (`$XDG_CONFIG_HOME/rigops/registry.md`).
- `label_prefix` (`array<string>`, default `["local."]`) - launchd label prefixes tried, in order, to guess a registry item's label when it has no explicit `plist:`. A guess only counts when it's both currently loaded in launchd *and* starts with one of these prefixes. The pointer check also reads them: a prefix ending in a dot followed by a hyphenated name (`user.sync-job`) in a scanned file must be a loaded label, on top of the `com.` and `local.` labels it always checks.
- `kill_grace_s` (`number`, default `5`) - seconds between SIGTERM and SIGKILL for a hung job.
- `heal_cooldown_h` (`number`, default `12`) - hours a repeat auto-heal of the same job id is suppressed after healing it once; the action becomes `notify` instead of `kickstart` while cooling down.
- `stale_slack` (`object<number>`, default `{}`) - interval multiplier before a row counts as stale, by cadence kind: `weekly`, `monthly`, `quarterly`, `daily`, `default`. A missing kind falls back to `default`, then `1.5`. `{"weekly": 1.25}` marks a weekly row stale after 1.25 intervals.
- `session_stamps` (`array`, default `[]`) - each `{task_id, stamp, sessions}` writes the newest `createdAt` of the matching desktop-scheduler sessions onto the mtime of `stamp`, every fleet run except `--report`; `sessions` is a glob of the scheduler's session files. Point a registry row's `health` at `stamp`.
- `backlog_append` (`bool`, default `false`) - `true` appends each finding's proposed backlog line once, keyed on its `[doctor:<id>]` tag (a done line counts as recorded), and a line that cannot be written fails the run with a `backlog` error finding.
- `cause_policy` (`"off"|"shadow"|"on"`, default `"off"`) - classify each failing job from the tail of its plist log (auth, quota, network, deterministic, unknown) and act on the cause. The tail is the last 40 lines, cut to the current run where the log marks runs (a line starting `=====`, `[time] start:` or `[time] waiting:` opens one, `[time] exit N` closes one; a log without these is read whole); a job killed by SIGTERM or SIGKILL is always `unknown`. `shadow` changes nothing and writes what `on` would do as `would` in `events.jsonl`; `on` holds auth, quota and network failures instead of kicking them (retry every 6h, 4h and 1h, network at most 3 per day), never kicks a deterministic failure, and keeps today's behaviour for unknown. Quota and network holds page only after 24h. Hold state lives in `holds.json` beside `events.jsonl` (written by `--heal` runs, in `shadow` too; the probe runs only in `on` with `--heal`) and clears when the job stops failing. A released hold kicks through `heal_cooldown_h` but not through the cooldown of a kill (a kill also stamps `kill:<id>` in `heal-stamps.json`); its spacing (1h for network) and cap (3 per 24h) count every kick of the launchd label, so a sibling's kick or released hold holds it too, and a kick stamps every held id of its label. Each `would` entry carries `id`, `cause`, `action`, `would`, `exit`, `tail_sha` (first 12 hex of the sha256 of the log tail, never the tail, which can carry secrets; `e3b0c44298fc` is an empty tail) and `log` (the log read, home as `~`). Review the classification from `cause`, never from `would`: `would` is the action the hold clock allows at that moment, so the same `cause: network` reads `kickstart` or `hold` depending on it, and in `shadow` the probe never runs (DNS down at +2h: shadow says `kickstart`, `on` holds; DNS ok on the second pass: shadow says `hold`, `on` kicks). A review needs n>0 non-empty entries (an empty `would` proves nothing) and compares `cause` with the log only for jobs whose log carries timestamps; `ops.nightly` and `ops.weekly` logs are empty or absent and always classify `unknown`. `API Error: 529`, `ETIMEDOUT` and `ECONNREFUSED` classify as network while DNS still resolves, so the kick comes on the next pass; `529 overloaded_error` without the `API Error:` prefix classifies `unknown`, and no plist job log holds that bare form (checked 2026-11-04), so the pattern is not added.
- `cause_probe_command` (`string`, default `""`) - optional command, split like a shell line and run without one; exit 0 releases one kick, anything else keeps the hold. Auth and quota holds ask it at each retry interval; a network hold asks it on every run, so it lifts as soon as the probe passes (kicks at least 1h apart, 3 a day). Empty or whitespace-only means unset: the hold releases on the interval alone. A value that is not a string is ignored with a warning event. A probe that times out (120s), is missing or cannot be parsed keeps the hold and records a warning event; an unexpected exception also keeps it. The probe runs at most once per doctor run, whatever the number of held jobs. A DNS probe: `/usr/bin/python3 -c "import socket; socket.getaddrinfo('example.com', 443)"` exits 0 only when the name resolves.
- `checks.custom` (`array`, default `[]`) - each `{name, command, warn_exit, fail_exit, timeout_s}` runs `command` via `/bin/sh -c`, judged by exit code: a match on `fail_exit` → `fail`; else a match on `warn_exit` → `warn`; else exit `0` → `ok`; anything else → `warn` ("unexpected exit"). On a non-`ok` result, `detail` is the first non-empty line of the command's stdout (truncated to 200 chars), falling back to the exit-code text above when stdout has none. The command runs in its own process group, and a timeout kills the whole group and reports `fail` when `fail_exit` is set, else `warn`. Unknown keys on a check are ignored.
  - `tags` (`array`, optional) - known findings, each `{class, match, owner, until, reason}`: `class` is `decision`, `history` or `external`; `match` is a regex matched in full against each stripped stdout line; `until` is a `YYYY-MM-DD` date at most 30 days out. Tags apply only to a `warn` or `fail` result. When a live tag covers every line, the check reports `warn` with its class, shown in place of the status in the report and the session card. Otherwise the exit-code status stands and `detail` is the first uncovered line plus `(+N tagged)`. A tag past its `until` or malformed covers nothing, and `rigops config check` reports malformed tags as errors.
- `checks.disk_free` (`object` or `null`, default `null`) - `{path, warn_gb, fail_gb}`; `null` skips the check entirely. `warn_gb` defaults to `25`, `fail_gb` to `10` when the block is present but a key is omitted. `path` accepts `~` and `$VAR` expansion; the report's detail line keeps the configured string as written.
- `notify_command` (`string`, default `""`) - shell command run with the report path appended, when a job is failing/hung or a check fails under a key not yet sent, or one last sent 24 hours ago or more (sent keys live in `doctor/notified.json`; a failure that stays clear for 6 hours and returns is new again, one that flaps sooner is the same finding). A job the doctor kicked does not page, and neither does any other id on the launchd label it kicked, whatever its action: a key gets one silent kick per 7 days (`kicked.json`, kept across a recovery and across a failed send), and a further kick of it inside 7 days pages by the normal rules. If the kick did not work the next run sees it failing with its cooldown active and pages. A kill (a hung job) pages even past the daily ceiling, does not count against it and is never `held`; a kill that returns within 6h of clearing is the same finding, so it stays silent until its `sent` stamp is 24h old. For everything else at most 2 pages go out per local day, and checks share that ceiling with jobs, so checks alone can use it up and hold a job page: keys due beyond it stay unstamped, are recorded as `held` in the event and page the next day if still failing, so a page held by the ceiling is lost when the job is cured by a kick before then. The 7-day rule has a cost under the ceiling: a key cured by a kick every night pages about 6 nights in 7, and each such page spends a ceiling slot (replay: 12 more pages, and held passes rise from 1 to 9). A kicked.json written as a list by an older version migrates with the mark time set to now. The ceiling is soft against a notifier that delivers and then exits nonzero: the count is not saved on a failed send, so each retry can deliver again. A failure that returns within 6h of clearing, even with a different cause, keeps its key and stays silent until its `sent` stamp is 24h old. `RECOVERY_H=6` was swept with `python3 tools/replay-notify.py <events.jsonl> --until 2026-11-03T15:52 --recovery-h N` (a model, not a measurement: that window holds no check pages). Under the ceiling, 5h and 6h leave one day over 2 (2026-08-27, a kill, which the ceiling does not cap) and 3h and 4h leave two; 6h does not stand out there, only in delaying fewer passes (9, against 45, 88 and 119 at 5, 4 and 3h) and in the uncapped maximum (3 a day against 4). Empty disables notification. A custom check that times out is a warning and never notifies, unless it sets `fail_exit`: then the timeout is a failure and notifies like one. Runs regardless of `--heal` (see [SAFETY.md](SAFETY.md)).
- Pinning a tool version is a custom check, for example rtk: `{"name": "rtk-pin", "command": "test \"$(rtk --version)\" = \"rtk 0.42.4\"", "fail_exit": 1, "timeout_s": 10}`. The command exits 0 on the pinned output and 1 otherwise (a missing binary also exits nonzero, so it fails the same way). Under launchd, call the binary by absolute path.
- Gates record (not configurable) - every fleet run (not `--list`, not `--config-only`) writes the non-`ok` jobs, checks and config-finding groups to `${XDG_STATE_HOME:-~/.local/state}/rigops/doctor/gates.json` - this one path ignores `RIGOPS_STATE_DIR`, so it stays off a shared or synced state directory even when one is configured: `{"version": 1, "ts": "<UTC Z>", "gates": [{"kind": "job"|"check"|"config", "name": str, "status": str, "detail": str, "since": "<UTC Z>"}]}`. `since` is the `ts` of the run a gate first appeared in and carries over while the gate stays in the record; a gate that clears, or that a `--check` run leaves out, starts over. The default output's first line counts failing or hung jobs, failing checks and failing config findings (`OK` when there are none), and a `red for:` line gives each failing gate's age from `since`; `--report` adds a `red for` column to the jobs and checks tables. Written even when every gate is `ok` (`gates: []`), so its `ts` alone proves the doctor ran; the session-start hook (`rigops hook`) reads it for its stale line. A state directory that can't be created for this write logs a warning on stderr and never fails the run.
- `budget.always_on_tokens` (`int`, default `6000`) - ceiling for the instruction surface every session pays: the global instruction file, the rules with no `paths:` frontmatter, and the largest per-project memory index. A session loads one memory index, so the largest is the worst case. Tokens are bytes over four.
- `pointers.sources` / `pointers.skill_roots` / `pointers.agent_roots` (`array<string>`) - files to scan and roots to resolve skills and agents against. Same rule throughout: an entry you configured that no longer exists is a finding, a default that does not exist on this rig is not. `pointers.ignore_prefixes`, `pointers.ignore_segments`, `pointers.known_mcp`, `pointers.known_agents`, `pointers.known_skills` and `pointers.known_models` replace their defaults (an empty array is a deliberate override). Session transcripts under the transcripts root are skipped by shape, so the memory store beside them is still checked.
- `pointers.memory_roots` (`array<string>`, default `~/.claude`, `~/bin`, `~/.local/bin`) - memory notes (`~/.claude/projects/*/memory/*.md`, a default source) are scanned narrowly. A session recalls a note and acts on it, so a dead path in one misleads like a dead rule; a note is also a dated record, so it is held to the path rule alone, and only for paths under these roots. Another host's filesystem is a fact about that host, and a launchd label, model id, plugin, agent, skill or MCP server named in a note is history. A note recording that a path was retired names it without its root, so a root-anchored path in a note always claims the path exists.
- `levers.rules` (`object`, default `{}`) - lever regressions read from `ledger.jsonl`, keyed by ledger column. Each rule takes one or more of `max` (the newest row must not exceed it, for a lever whose right value is zero), `min` (the newest row must not fall below it, a floor), `rise_pct` and `drop_pct` (the newest row must not move further than this percentage, in the worse direction, from the median of up to four earlier weekly rows that `ledger diff` would compare with it). Rows closer together than the ledger's 7-day window count as one week, a band needs at least two earlier weekly rows before it judges anything, and a limit judges from the first row. Every finding is a warning: printed under `warnings`, never a nonzero exit. A deliberate change is recorded with `rigops ledger note "<why>" --accept <lever>`: rows on or before that note's date are not judged for that lever, and a band's baseline restarts at the accepted row. A missing or malformed ledger, a misspelt column and a malformed rule are warnings too, and so is a value on the newest row that is not a number (`<lever>:value`): the rule is not judged that week. Built-in rules apply on top: `turn1_p50`, `turn1_{group}` and `turn1_{group}_p50` rise 30%, `eit_per_turn` rise 20%, `cache_hit_pct` drop 3%, `fixed_tax_b` rise 10%, `start_tool_chars` rise 10%, `tool_chars_p50` min 1000 and max 80000, `rebuild_eit_pct` rise 30%, `main_default_model_pct` min 50, `corrections` rise 150%, `tool_err_per_100` rise 50%. `{group}` stands for every `ledger.watch_projects` key, in built-in and configured rule keys alike. A configured rule replaces the built-in one for its lever and `null` turns a lever off. A built-in rule whose column the ledger lacks, or whose value on the newest row is `null`, is skipped without a warning, and built-ins alone never report a missing, empty or stale ledger. Two warnings need no rule: `parse` when more than 1% of the newest row's transcript lines did not parse, and `no-turns` when its window held no turns. The tolerances sit just above the widest swing in the author's flat weeks: replaying a 21-row ledger with `python3 tools/replay-levers.py --defaults-only -v` fired on the weeks a session-start change landed and on none of the ten weeks before them. `start_tool_chars` is newer than that ledger; four weekly backfills moved 1% between flat weeks and 15% on the week the overall turn-1 p50 jumped. `rebuild_eit_pct` is newer too; nine weekly backfills sat between 7.6% and 11.5% until compaction rebuilds pushed one week to 16.1%, the only week a 30% rise fires on. `main_default_model_pct` is a floor, not a band: weekly backfills ran 97-98% while settings named one family and 8-30% every week after settings switched to another while sessions kept picking the old one. Set it to `null` when sessions choose their model on purpose. Replay your own ledger the same way before tightening one.
- `levers.defaults` (`bool`, default `true`) - `false` drops the built-in rules and judges only `levers.rules`.
- `levers.max_age_days` (`int`, default `10`) - warn when the newest ledger row is older than this.

```json
{
  "doctor": {
    "registry": "~/.config/rigops/registry.md",
    "label_prefix": ["local."],
    "kill_grace_s": 5,
    "heal_cooldown_h": 12,
    "checks": {
      "custom": [{"name": "backup-fresh", "command": "test -f ~/backups/latest", "fail_exit": 1, "timeout_s": 10}],
      "disk_free": null
    },
    "notify_command": ""
  }
}
```

## `reaper`

Config for `rigops reap` (see [SAFETY.md](SAFETY.md) for the kill/removal guards). For one run, `--root <dir>` scans that tree in place of `roots`, `--repo <path>` (repeatable) limits the worktree scan to the named repositories, while the orphan-daemon sweep still walks `--root` or `roots`. `--no-fetch` skips `git fetch`, so the merged check reads local refs only, and `--json` prints the report as JSON. `rigops reap --procs-only` runs only the dev-server and orphan-daemon sweeps, with no git work, and `--json` then adds `dev_servers`, `skipped_owned`, `kills` and `deadline_hit`; `rigops reap --min-age-s <n>` overrides `dev_server_min_age_s` for that run (`0` makes every unheld matching server stale). The dev-server sweep is experimental. With `--procs-only`, every `roots` entry must be absolute (exit 2 otherwise); a relative `--root` is resolved against the current directory.

- `roots` (`array<string>`, default `[]`) - trees scanned for repositories. A repository is any directory with a `.git` directory two levels under a root (a `group/repo` layout). With no roots configured and no `--root`, `rigops reap` prints one line to stderr naming the config path and exits 0 without scanning; `--repo` still works.
- `sessions_dir` (`string`, default `~/.claude/sessions`) - directory of live-session JSON files (`{"pid": N, "cwd": "..."}`). A worktree whose cwd is claimed by a live session (pid still alive) is never touched. A missing directory just disables this extra guard; it isn't an error.
- `grace_days` (`int`, default `14`) - an unmerged branch with no unpushed commits becomes reap-eligible once its tip commit is older than this. With `archive` on, it is also the number of days a tree must go without a commit, a checkout or an edit to a changed or untracked file before it is archived, and an unmerged clean tree waits for that as well.
- `archive` (`bool`, default `false`) - a tree kept only for its unsaved work (`needs-push`, `skip: dirty`, `skip: detached` on a local commit, or `skip: precious` past `grace_days`) is archived and removed instead, with the verdict `archive`; a merged tree whose only hold is a precious file is archived at once. Uncommitted and untracked files, minus `ignored_untracked_*` paths and gitignored files, become a snapshot commit on top of HEAD; the ref `refs/rigops/reaped/<date>/<branch or directory>` (`-2`, `-3` on a repeat) points at it; and each `precious` file that the primary checkout lacks or holds differently is copied to `<state dir>/reaped/<repo>/<date>/<name>/` (directories `0700`, files `0600`). The branch goes only through `git branch -d`, as for any removal. A tree with an ignored nested repository is never archived, and an archive that fails keeps its tree and makes the run exit `2`. The report prints the ref, the backups and a restore command; `--json` carries them as `archived`, and the precious file behind an archive as `precious_file`. List the refs with `git for-each-ref refs/rigops/reaped` and delete one with `git update-ref -d <ref>`. Anything but a JSON boolean exits 2 with an error naming the key.
- `max_kills_per_tree` (`int`, default `20`) - more matched processes than this in one orphan sweep or under one dev-server tree means the match isn't trusted: no signals sent. Removing a worktree signals nothing, whatever this is set to.
- `orphan_min_age_s` (`int`, default `172800`, 48h) - minimum runtime before a launchd-reparented, `node_modules`-rooted build daemon counts as orphaned rather than still doing real work.
- `orphan_sweep` (`bool`, default `false`) - the orphan-daemon sweep (see `orphan_min_age_s`) runs only when this is `true`; otherwise reap never looks for or signals orphans. Anything but a JSON boolean exits 2 with an error naming the key.
- `dev_server_sweep` (`bool`, default `false`) - `reap --procs-only` kills a stale dev server under `roots` (by cwd or a path in its command line): the top-most process of the current user whose command matches a pattern and that has run longer than `dev_server_min_age_s`, with its descendants. It is kept and reported as `SKIP-OWNED` when the server, an ancestor or a descendant has a controlling terminal (`terminal`), or while any live agent session in `sessions_dir` above it is active, that is not known to be idle longer than the same threshold (`session`); a real `--apply` stops when a session file cannot be read; a session is idle only when its file says `"status": "idle"` and has not changed for that long. A live session process and its ancestors are never selected, and protected trees and session processes are also exempt from the orphan sweep in `--procs-only`; any other live parent does not protect a server. `false` makes the sweep match nothing.
- `dev_server_min_age_s` (`int`, default `10800`, 3h) - runtime before a dev server counts as left behind.
- `dev_server_patterns` (`array<string>`, unset uses a built-in list) - regexes searched in a process command line; the built-in list covers dev and watch commands only, matched only when the tool is the program being run: `<tool> dev`, `mf-dev` or `serve` for rsbuild, rslib, rspack, vite, next, nuxt, astro, remix, storybook, wrangler and webpack; bare `vite`; `turbo [run] dev`; `npm`/`pnpm`/`yarn`/`bun` `[run] dev`, `dev:<name>` or `storybook`; `webpack-dev-server`; `nodemon`; `tsx watch`; `rsbuild-node`. `start`, `preview` and package-manager `serve` are not matched. Setting this key replaces the built-in list. A pattern that does not compile exits 2.
- `kill_grace_s` (`number`, default `5`) - SIGTERM-to-SIGKILL grace in the opt-in orphan and dev-server sweeps.
- `max_worktrees` (`int`, default `5`) - a repository left with more linked worktrees than this, once the run's removals and prunes land, is flagged: a `!` line in the report, `over_cap` and `worktrees_left` in its `--json` entry, and an `over_cap=` count in the log line. Nothing extra is removed. `0` turns the check off. Anything but a non-negative integer exits 2 with an error naming the key.
- `ignored_untracked_dirs` (`array<string>`, default `["node_modules", "dist", ".turbo"]`) / `ignored_untracked_prefixes` (`array<string>`, default `[]`) - an untracked path is treated as regenerated build output, never work in progress, when **any one** of its path segments is listed in `ignored_untracked_dirs` or starts with a listed prefix (`lib/rigops/reap.py` `is_ignored_untracked`).
- `precious` (`array<string>`, default `[".env*", "*.pem", "*.key", "*.p12", "*.pfx", "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519"]`) - file-name globs (matched on the file name, not the path). A merged, clean worktree that holds a gitignored file matching one of them is kept with the verdict `skip: precious`; the report, the `--apply --dry-run` output, the log and `--json` (`precious_file`) name the file. Paths under `node_modules`, `site-packages` and the `ignored_untracked_*` entries are not checked. `[]` makes no file name precious; an ignored nested git repository still keeps its tree.

```json
{
  "reaper": {
    "roots": ["~/projects"],
    "sessions_dir": "~/.claude/sessions",
    "grace_days": 14,
    "archive": false,
    "max_kills_per_tree": 20,
    "orphan_min_age_s": 172800,
    "orphan_sweep": false,
    "kill_grace_s": 5,
    "max_worktrees": 5,
    "ignored_untracked_dirs": ["node_modules", "dist", ".turbo"],
    "ignored_untracked_prefixes": [],
    "precious": [".env*", "*.pem", "*.key", "*.p12", "*.pfx", "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519"]
  }
}
```

## `janitor`

Config for `rigops janitor` (see [SAFETY.md](SAFETY.md) for the delete cap). `--json` prints the run report as JSON.

- `rules` (`array`, default `[]`) - applied in order. Each rule:
  - `name`, `path` (base file or directory), `glob` (default `*`; matched against entry **names** only - a pattern containing `/` matches nothing), `older_than_days`, `max_depth`. `older_than_days` ages a file by its mtime and a directory by the newest mtime of anything under it, so a directory holding one recent file is not old; an entry is never old when it, or anything under it, cannot be stat'd or listed. Age counts in seconds: `older_than_days: 1` matches anything over 24 hours old. `find -mtime +N` rounds down to whole days and matches only entries at least `N+1` days old, so port it as `older_than_days: N+1`.
  - `action`: `delete` (remove every match) · `truncate` (keep the last `keep_lines` lines of a file, default `500`; with `archive: true` the dropped head is first appended to `<file>.<YYYY-MM-DD>`, left for a `delete` rule to age out; a file modified in the last 60 seconds is skipped and reported, so a log still being written is not cut mid-line) · `keep_newest_n` (delete all but the newest `keep` matches by mtime, default `3`) · `report` (list matches, never act) · `command` (run `command` via `/bin/sh -c` with `timeout_s`, default `120`, under `--apply` only; it runs in its own process group and a timeout kills the whole group).
  - `dirs` (`bool`) - match directories instead of files. `only_empty` (`bool`) - with `dirs`, match only empty directories; one that gains an entry before removal is left in place and reported as an error.
- `watermarks` (`array`, default `[]`) - each `{name, path, max_files, max_kb, area}`; `path` is a glob: a directory match is judged by `max_files` and `max_kb`, a single-file match by `max_kb` only (`max_files` against a file is a configuration error and says so on stderr). A tripped watermark appends one deduplicated line to the backlog under `area` (default `"memory"`) - only under `--apply`.
- `max_delete` (`int`, default `200`) - total delete/`keep_newest_n` budget for the whole run. A directory candidate counts as one plus every file and directory under it. A rule whose match total would push the running count over the cap is skipped **whole**, never partially applied.

```json
{
  "janitor": {
    "rules": [
      {"name": "stale-spool", "path": "~/.local/state/myapp/spool", "glob": "*.json", "older_than_days": 7, "action": "delete"}
    ],
    "watermarks": [
      {"name": "auto-memory", "path": "~/.claude/projects/*/memory", "max_files": 60, "max_kb": 400, "area": "memory"}
    ],
    "max_delete": 200
  }
}
```

## `backlog`

Config for `rigops backlog`.

- `path` (`string`, default `~/.config/rigops/backlog.md`) - the backlog markdown file.
- `areas` (`array<string>`, default `["hooks", "skills", "memory", "permissions", "metrics", "repos", "docs", "jobs"]`) - allowed area tags in backlog lines.

```json
{
  "backlog": {
    "path": "~/.config/rigops/backlog.md",
    "areas": ["hooks", "skills", "memory", "permissions", "metrics", "repos", "docs", "jobs"]
  }
}
```

## `sources`

External CLIs mined for ledger row annotations, stored under `row.sources` in `ledger.jsonl` only - never as columns in `ledger.md` (see [LEDGER.md](LEDGER.md)).

- `ccusage` (default `{"argv": ["ccusage", "daily", "--json"], "timeout_s": 60}`) - probe-gated: `ccusage.probe()` is just `shutil.which("ccusage")`; if the binary isn't on PATH, the annotation is `null` and no subprocess is ever spawned. Context annotation only; spend accounting stays `ccusage`'s job, rigops never re-counts it.
- `custom` (`array`, default `[]`) - each `{name, argv, timeout_s}` runs an arbitrary JSON-emitting CLI, stored under its own `name`. `timeout_s` defaults to `30` if omitted. The name `ccusage` is reserved for the built-in adapter above; a custom entry reusing it is dropped before it runs. **Every entry here runs on every `rigops ledger write`, including `--dry-run`** (though not on `--show`, which never computes a row) - give them read-only commands.

A custom source stores the command's whole JSON output for the run, unparsed and not windowed to the row's week, and the summary line does not print its figures. Two examples, a token-reduction proxy's totals and a compression proxy's trailing 7 days:

```json
{
  "sources": {
    "custom": [
      {"name": "rtk", "argv": ["rtk", "gain", "--format", "json"], "timeout_s": 20},
      {"name": "caveman", "argv": ["caveman", "stats", "--json", "--days", "7"], "timeout_s": 20}
    ]
  }
}
```

Both tools report totals for their own span (all time, and the 7 days ending now), so a backdated `--at` row reads the current figures. An absent binary makes the entry `null`.

```json
{
  "sources": {
    "ccusage": {"argv": ["ccusage", "daily", "--json"], "timeout_s": 60},
    "custom": [{"name": "myprobe", "argv": ["mytool", "stats", "--json"], "timeout_s": 10}]
  }
}
```

## `authprobe`

Headless-credential probe: does the unattended `claude -p` credential still work, independent of an interactive login session. Normally wired into `doctor` via a `checks.custom` entry that runs `rigops authprobe`. `--json` prints the result as one JSON object.

- `enabled` (`bool`, default `false`) - ships off. Run with `--force` on the command line to bypass without touching config.
- `command` (`array<string>`, default `["claude", "-p", "reply with exactly: ok", "--max-turns", "1"]`) - argv run under a scrubbed environment.
- `expect` (`string`, default `"ok"`) - exact stdout expected on success.
- `timeout_s` (`number`, default `60`).
- `path` (`string`, default `/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin`) - `PATH` for the scrubbed probe environment (the probe otherwise inherits only `HOME`, `USER`, `SHELL=/bin/sh`, `TERM=dumb`, plus an optional injected token).
- `keychain_service` (`string`, default `""`) - macOS keychain service name holding a long-lived token, injected as `CLAUDE_CODE_OAUTH_TOKEN`. Empty (default) skips the keychain read entirely.

```json
{
  "authprobe": {
    "enabled": false,
    "command": ["claude", "-p", "reply with exactly: ok", "--max-turns", "1"],
    "expect": "ok",
    "timeout_s": 60,
    "path": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin",
    "keychain_service": ""
  }
}
```

## `eval`

Defaults for `rigops eval run` (see [EVAL.md](EVAL.md)). Each key has a matching flag, which wins for that one run.

- `cases_dir` (`string`, default `""`, flag `--cases`) - directory of case files, one JSON case per file.
- `system_file` (`string`, default `""`, flag `--system`) - system prompt sent before every case; empty sends none. Usually this is the file under test.
- `endpoint` (`string`, default `""`, flag `--endpoint`) - base URL of an OpenAI-compatible API, e.g. `http://127.0.0.1:1234/v1`; `/chat/completions` is appended unless the URL already ends with it. Credentials, a query or a fragment in the URL are refused; use `api_key_env`.
- `model` (`string`, default `""`, flag `--model`) - model id sent with every request.
- `api_key_env` (`string`, default `""`, flag `--api-key-env`) - name of the env var holding a bearer token. Empty sends no `Authorization` header. The token itself never lands in config or in `eval.jsonl`.

`cases_dir`, `endpoint` and `model` have no usable default: `rigops eval run` exits `2` naming whichever one neither the flag nor config supplied.

```json
{
  "eval": {
    "cases_dir": "~/projects/myapp/eval/cases",
    "system_file": "~/projects/myapp/prompts/system.md",
    "endpoint": "http://127.0.0.1:1234/v1",
    "model": "local-model",
    "api_key_env": ""
  }
}
```

## Validation

Every command loads the config through one validator driven by the key table below. A known key with the wrong type stops the command with exit `2` and one line naming the full path, for example `error: config key doctor.levers.max_age_days: expected integer, got string`. Array entries show as `path[i]`, entries of an open map as `path.name`.

- `integer` rejects JSON booleans; `number` accepts an integer or a float and rejects booleans.
- `object of X` is an open map: any name is allowed, each value must be `X`.
- `janitor.rules` entries are a tagged union on `action` (default `report`); an unknown action is an error.
- A key that is not in the table is never an error and never prints at run time. `rigops config check` lists it. `rigops doctor` prints one `info:` line naming the unknown keys, and `rigops doctor --json` carries them in `unknown_config_keys`. Neither is a finding and neither changes the exit code or the gates record.
- Keys inside open maps, and inside entries of `array of object` keys, are not audited.

### File permissions

rigops refuses to run commands from, or delete because of, a config file that group or others can write. The command exits `2` and names the file; the fix is `chmod go-w <path>`. The check follows symlinks and a missing file passes. It applies to `doctor` fleet runs and `--heal`, `janitor --apply`, `reap --apply`, `authprobe` and `ledger write` with `sources.custom` or a changed `sources.ccusage.argv` (including `--dry-run`, which still runs those commands). Under `doctor`, the registry named by `doctor.registry` or `--registry` gets the same check. `doctor --list`, `doctor --config-only`, a janitor dry run and a reap preview are not checked.

### Removed keys

These prefixes were read by 0.10 and are gone. They are never type-checked and print nothing anywhere except `rigops config check`, so a config that still carries them (for a 0.10 install sharing the file) behaves exactly as without them. `context.card.doctor_max_age_h` is still read.

| Prefix | Note |
|---|---|
| `context.preload` | the card left; nothing reads it |
| `context.card` | the card left; only context.card.doctor_max_age_h is still read, by the hook |
| `context.nudges_path` | the prompt nudge left |
| `context.prompt_nudge` | the prompt nudge left |
| `doctor.imports` | the imports check left |
| `doctor.plans` | the plans check left |
| `doctor.rtk` | the rtk check left; pin a version with a doctor.checks.custom entry |
| `render` | the render command left |
| `retrieval` | the retrieval subsystem left |
| `sources.rtk` | the rtk source is not built in; add a sources.custom entry |
| `sources.caveman` | the caveman source is not built in; add a sources.custom entry |

## Key reference

Every key the code reads. "none" means no built-in default: the key is absent until set.

| Key | Type | Default | What it does |
|---|---|---|---|
| `include` | array of string | none | Config files merged into this one (`~` expanded, relative paths resolve beside this file). Lists concatenate, nested objects merge, a differing scalar in two files is an error naming both, a missing file is an error, and an included file cannot include another. |
| `transcripts_dir` | string | `"~/.claude/projects"` | Root of the Claude Code project transcripts. |
| `ledger.watch_projects` | object of string | `{}` | Column name to transcript-path substring. |
| `ledger.derive_interventions` | array of string or object | `[]` | Repos whose commits count as interventions. |
| `ledger.extra_correction_patterns` | array of string | `[]` | Regexes that also count a prompt as a correction. |
| `ledger.correction_exclude_patterns` | array of string | `[]` | Regexes that stop a line counting as a correction. |
| `ledger.extra_denial_patterns` | array of string | `[]` | Regexes that also count a tool error as a denial. |
| `ledger.week_reports` | string | none | Glob of weekly reports written by other tools. |
| `ledger.list_prices` | object of object of number | none | Model-name substring to USD per million tokens, per usage class. |
| `fixed_tax.paths` | array of string | `[]` | Files always counted toward the fixed tax. |
| `fixed_tax.globs` | array of string | `[]` | Globs of always-loaded files counted toward the fixed tax. |
| `friction.headless_projects` | array of string | `[]` | Transcript-path substrings counted as headless. |
| `context.nudge_tiers` | array of integer | `[250000,350000,500000]` | Ascending token thresholds for the context nudge. |
| `context.rearm_tokens` | integer | `50000` | Token climb needed to re-fire the nudge. |
| `context.card.doctor_max_age_h` | number | `2` | Hours before a doctor gate record counts as stale. |
| `doctor.registry` | string | `"~/.config/rigops/registry.md"` | Path of the job registry file. |
| `doctor.label_prefix` | array of string | `["local."]` | launchd label prefixes tried for a registry item. |
| `doctor.kill_grace_s` | number | `5` | Seconds between SIGTERM and SIGKILL for a hung job. |
| `doctor.heal_cooldown_h` | number | `12` | Hours a repeat heal of the same job is suppressed. |
| `doctor.stale_slack` | object of number | `{}` | Interval multiplier before a row is stale, by cadence kind (weekly, monthly, quarterly, daily, default); absent kinds use 1.5. |
| `doctor.session_stamps` | array of object | `[]` | Scheduled tasks whose newest session time is written to a stamp file each run. |
| `doctor.backlog_append` | boolean | `false` | True appends each finding's proposed backlog line once, and fails the run if one cannot be written. |
| `doctor.checks.custom` | array of object | `[]` | Custom checks judged by exit code. |
| `doctor.checks.disk_free` | object or null | `null` | Disk free check; null skips it. |
| `doctor.notify_command` | string | `""` | Command run with the report path when a page is due. |
| `doctor.cause_policy` | string | `"off"` | Failure-cause policy: off, shadow or on. |
| `doctor.cause_probe_command` | string | `""` | Command whose exit 0 releases one held kick. |
| `doctor.budget.always_on_tokens` | integer | `6000` | Ceiling for the always-loaded instruction tokens. |
| `doctor.levers.rules` | object of any value | `{}` | Lever rules keyed by ledger column. |
| `doctor.levers.defaults` | boolean | `true` | False drops the built-in lever rules. |
| `doctor.levers.max_age_days` | integer | `10` | Days before the newest ledger row is stale. |
| `doctor.memory.sources` | array of string | `["~/.claude/projects/*/memory/*.md"]` | Globs of memory notes to check. |
| `doctor.memory.index_max_lines` | integer | `150` | Line cap for a memory index. |
| `doctor.memory.index_line_max_chars` | integer | `0` | Character cap per memory index line; 0 turns the check off. |
| `doctor.memory.index_max_bytes` | integer | `20000` | Byte cap for a memory index. |
| `doctor.mcp.stdio_allow` | array of string | `[]` | stdio MCP server names the mcp check accepts. |
| `doctor.pointers.sources` | array of string | none | Files the pointer check scans; unset uses a built-in list. |
| `doctor.pointers.exclude_sources` | array of string | `[]` | Globs of scanned files to skip, such as a clone of someone else's project. |
| `doctor.pointers.skill_roots` | array of string | none | Roots skills resolve against; unset uses a built-in list. |
| `doctor.pointers.agent_roots` | array of string | none | Roots agents resolve against; unset uses a built-in list. |
| `doctor.pointers.memory_roots` | array of string | none | Roots a memory note's paths must resolve under; unset uses a built-in list. |
| `doctor.pointers.ignore_prefixes` | array of string | none | Path prefixes the pointer check skips; unset uses a built-in list. |
| `doctor.pointers.ignore_segments` | array of string | none | Placeholder path segments to skip; unset uses a built-in list. |
| `doctor.pointers.known_mcp` | array of string | none | Extra MCP server names the pointer check accepts. |
| `doctor.pointers.known_agents` | array of string | none | Extra agent names the pointer check accepts. |
| `doctor.pointers.known_skills` | array of string | none | Extra skill names the pointer check accepts. |
| `doctor.pointers.known_models` | array of string | none | Model ids the pointer check accepts; unset uses a built-in list. |
| `reaper.roots` | array of string | `[]` | Trees scanned for repositories. |
| `reaper.sessions_dir` | string | `"~/.claude/sessions"` | Directory of live-session JSON files. |
| `reaper.grace_days` | integer | `14` | Age of an unmerged branch tip before it is reapable; with reaper.archive, days idle before a tree is archived. |
| `reaper.archive` | boolean | `false` | Keep the work of a tree idle past grace_days as a ref, then remove it. |
| `reaper.max_kills_per_tree` | integer | `20` | Over this many matches in the orphan sweep or one dev-server tree, no signal is sent. |
| `reaper.orphan_min_age_s` | integer | `172800` | Minimum runtime before a build daemon counts as orphaned. |
| `reaper.orphan_sweep` | boolean | `false` | Run the orphan-daemon sweep. |
| `reaper.dev_server_sweep` | boolean | `false` | Kill stale dev servers under reaper.roots on reap --procs-only, unless held by a terminal or an active session. |
| `reaper.dev_server_min_age_s` | integer | `10800` | Runtime before a dev server counts as stale. |
| `reaper.dev_server_patterns` | array of string | none | Regexes a dev-server command line matches; unset uses the built-in dev and watch list, set replaces it. |
| `reaper.kill_grace_s` | number | `5` | Seconds between SIGTERM and SIGKILL in the opt-in process sweeps. |
| `reaper.max_worktrees` | integer | `5` | Linked worktrees per repo before it is flagged; 0 disables. |
| `reaper.ignored_untracked_dirs` | array of string | `["node_modules","dist",".turbo"]` | Directory names treated as regenerated output. |
| `reaper.ignored_untracked_prefixes` | array of string | `[]` | Name prefixes: an untracked path with a segment starting with one is regenerated output. |
| `reaper.precious` | array of string | `[".env*","*.pem","*.key","*.p12","*.pfx","id_rsa","id_dsa","id_ecdsa","id_ed25519"]` | File-name globs; a tree holding an ignored match is kept, not removed. |
| `janitor.rules` | array of janitor rule | `[]` | Cleanup rules applied in order. |
| `janitor.watermarks` | array of object | `[]` | Size watermarks that append to the backlog. |
| `janitor.max_delete` | integer | `200` | Delete budget for one run. |
| `backlog.path` | string | `"~/.config/rigops/backlog.md"` | The backlog markdown file. |
| `backlog.areas` | array of string | see section | Allowed area tags in backlog lines. |
| `sources.ccusage.argv` | array of string | `["ccusage","daily","--json"]` | Command line of the ccusage source. |
| `sources.ccusage.timeout_s` | number | `60` | Timeout of the ccusage source. |
| `sources.custom` | array of object | `[]` | Custom JSON-emitting sources run on every ledger write. |
| `authprobe.enabled` | boolean | `false` | Run the credential probe without --force. |
| `authprobe.command` | array of string | `["claude","-p","reply with exactly: ok","--max-turns","1"]` | Argv the probe runs. |
| `authprobe.expect` | string | `"ok"` | Exact stdout expected on success. |
| `authprobe.timeout_s` | number | `60` | Probe timeout. |
| `authprobe.path` | string | `"/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"` | PATH of the scrubbed probe environment. |
| `authprobe.keychain_service` | string | `""` | Keychain service holding the long-lived token. |
| `eval.cases_dir` | string | `""` | Directory of eval case files. |
| `eval.system_file` | string | `""` | System prompt file sent before every case. |
| `eval.endpoint` | string | `""` | Base URL of the OpenAI-compatible API. |
| `eval.model` | string | `""` | Model id sent with every request. |
| `eval.api_key_env` | string | `""` | Name of the env var holding the bearer token. |
| `redaction.owners` | array of string | none | Remote owners the git-hook redaction guard scans; read by the hooks, not rigops. |
| `redaction.hosts` | array of string | none | Remote hosts those owners are matched on; read by the hooks, not rigops. |
| `redaction.private_owners` | array of string | none | Owners on those hosts known private, kept out of scope; read by the hooks, not rigops. |

## See also

- [INSTALL.md](INSTALL.md) - install, upgrade and uninstall. Nothing creates the config file for you; write it by hand.
- [LEDGER.md](LEDGER.md), [EVAL.md](EVAL.md), [REGISTRY.md](REGISTRY.md), [SAFETY.md](SAFETY.md) - the commands these keys drive.
