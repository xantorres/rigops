# Ledger

Tracks whether a change to a Claude Code rig actually moved the numbers, one append-only row at a time.

## Concepts

- One row per `rigops ledger` run, one per calendar date; by convention run weekly.
- **Window** = the 7 full days before the row's date (local midnight to local midnight, each edge with the UTC offset of its own day, stored as UTC). A week that spans a clock change is 167 or 169 hours long.
- `ledger.jsonl` (in the [state directory](CONFIG.md#resolution)) is the source of truth. `ledger.md` is fully regenerated from `ledger.jsonl` on every write - never hand-edit it, column additions would desync a hand-edited table from the jsonl anyway.
- `interventions.jsonl` is a side file: free-text notes, each with a date and a UTC timestamp, written by `rigops ledger note`.
- Every row in both files carries an integer `version`; a row without one reads as 0, and a row newer than this rigops is skipped by reports and refused by writers. A row over 1 MiB is refused. Writes take a lock, so concurrent `ledger write` and `ledger note` runs never interleave. See [SAFETY.md](SAFETY.md#state-files).
- Every `--json` payload is one object with `"version": 1`. Lists sit under `rows`, `items` or `findings`, and report payloads carry `"skipped"`, the count of unreadable rows left out. `ledger write --show --json` is `{"version", "rows", "skipped"}`, `ledger write --json` is `{"version", "row"}`, and `ledger diff --json` gains `version`, `skipped`, `incomplete` and `insufficient_data`.

## EIT

EIT ("effective input tokens") is the cost-weighted token count everything else in the ledger is built from:

```
EIT = input + 1.25 * cache_creation + 0.1 * cache_read
```

(`lib/rigops/transcripts.py`, `eit()`). A cache-creation token costs more than a plain input token (writing the cache), a cache-read token costs much less (reading it back) - EIT weights each turn by fixed ratios rather than by raw token count. The ratios are the same for every model and do not follow prices, so EIT is an index for comparing weeks, not a bill. The `list USD` column is the one in money.

## Columns

A resumed or forked session copies earlier calls into its own transcript. The ledger counts each once: a call by `message.id` plus `requestId`, a compaction boundary or user row by `uuid`. Tool columns are read from those turns; only `rigops tax` counts a tool call by its block id. Known limit: if a fork rewrites the session id, the copied early turns belong to the file that sorts first, so the other file's session starts at its first own call.

A reply the harness writes in place of the model, one whose `model` is `<synthetic>`, is not a turn and counts in no column.

Each row's `metric_defs` records the definitions it was counted under: `corrections` for that column, and `counting` for what counts as a turn. `ledger diff` marks a column `not comparable` across two rows whose definitions differ. A change of `counting` does that for every column read from transcripts, so only a column that does not come from transcripts, such as `fixed tax`, keeps a delta.

A column marked experimental can change or go in any minor release, as [CONTRACT.md](CONTRACT.md) says.

| Column | Meaning |
|---|---|
| `date` | Row's date (`YYYY-MM-DD`). |
| `label` | Optional free-text tag (`--label`). |
| `version` | Row shape version (currently `1`). A row without it reads as `0`, the 0.10 shape. A metric's definition is tracked apart, in `metric_defs`. |
| `fixed_tax_sha` | First 16 hex characters of a sha256 over the always-loaded files (home-relative path plus content hash, sorted). Hash only; no path or content is stored. `null` when no file is counted. |
| `config_sha` | Same form over the config sections the ledger reads: `ledger`, `fixed_tax`, `sources`, `transcripts_dir`. |
| `turns` | Assistant turns in the 7-day window. |
| `sessions` | Sessions whose *first* turn fell in the window. |
| `EIT/turn 7d` | Total window EIT divided by window turns. |
| `EIT/turn 30d` | Same ratio over a trailing 30-day window - a smoother trend line than the noisier 7-day figure. |
| `out/turn` | Output tokens divided by turns. Counts thinking and tool-call arguments as well as text, so it moves with effort level and batching. |
| `text/prompt` | Experimental. Visible main-thread text characters divided by human prompts. The prose-verbosity lever. |
| `ctx p50` | Median context size (`input + cache_creation + cache_read`) across window turns. |
| `>300k EIT %` | Share of window EIT that came from turns whose context exceeded 300k tokens. |
| `cache %` | `cache_read` divided by total context, window-wide - prompt-cache reuse rate. |
| `turn-1 p10` | 10th-percentile context size of each session's *first* turn, this window. The floor a bare harness plus a small first prompt costs. |
| `turn-1 p50` | Median of the same - a typical session start. |
| `desktop turn-1 p50`, `cli turn-1 p50`, `headless turn-1 p50` | Experimental. The same median for the sessions started on one surface, read from the entrypoint tag the harness writes in the transcript. A session whose first turn carried no context is left out, since it would pull the median toward zero. `turn1_sessions_by_surface` in `ledger.jsonl` is how many sessions each median covers. |
| `Agent/100` | `Agent` tool calls per 100 main-thread turns (subagent transcripts excluded from both sides of the ratio). Delegation rate. |
| `cheap-model EIT %` | Share of window EIT attributed to `sonnet`/`haiku`-family models, over all window turns - moves with the main session's model choice. |
| `subagent cheap %` | Same share, restricted to turns whose transcript path contains `/subagents/` - the routing lever, isolated from the main session's model. |
| `fixed tax` | `fixed_tax.paths`/`fixed_tax.globs` byte total at write time - see [CONFIG.md](CONFIG.md#fixed_tax). |
| `main_default_model_pct` (`ledger.jsonl` only) | Share of main-thread EIT on the model family that `settings.json` beside `transcripts_dir` names as `model` at write time, recorded in `default_model`. Empty when settings name no single model (unset, `default`, or a `*plan` alias). |
| `denials` | Permission-denial tool-result rows across the window's user turns: the built-in denial set plus `ledger.extra_denial_patterns` ([CONFIG.md](CONFIG.md#ledger-correction-and-denial-patterns)). |
| `denials hl` | Same, restricted to transcript paths matching a `friction.headless_projects` substring - see [CONFIG.md](CONFIG.md#friction). |
| `corrections` | User text turns where one of the first three non-blank lines reads as a correction (at most one counted per turn), by the same detector `rigops mine` uses; rows record `"corrections": 2` in `metric_defs` and `ledger diff` marks the metric not comparable against rows without it (built-in English set, `ledger.extra_correction_patterns`, minus `ledger.correction_exclude_patterns`). |
| `tier3 sess` | Main-thread sessions with at least one turn at or above the third `context.nudge_tiers` threshold. |
| `tool err/100` | `is_error` tool-result rows per 100 main-thread turns (subagent transcripts excluded from the denominator). |
| `top-10 tree EIT %` | Experimental. Share of window EIT in the ten largest trees. A tree is one session plus the subagents it launched, so a high share means a few long sessions carry the spend. |
| `launches p90` | Experimental. 90th percentile of subagent launches per tree, over trees that launched at least one. |
| `compact/1k calls` | Experimental. Compactions per 1,000 main-thread tool calls, counted from the compaction boundary records of main-session transcripts. |
| `reread %` | Experimental. Share of subagent launches that read files whose parent session read one of the same files again after the launch ended. `subagent_reread_pct_by_agent` in `ledger.jsonl` splits it by subagent type. File paths are compared in memory and never written to a row. |
| `list USD` | Experimental. The window's tokens priced at `ledger.list_prices` ([CONFIG.md](CONFIG.md#ledgerlist_prices)); `-` while the key is unset. `list_usd_unpriced_eit_pct` in `ledger.jsonl` is the EIT share of models with no rate. |
| `<name> turn-1 p10` | One column per `ledger.watch_projects` entry: turn-1 p10 restricted to sessions whose transcript path (relative to `transcripts_dir`) contains that entry's configured substring. |

Any column can be `-` (no data yet - e.g. `sessions` and everything downstream of `watch_projects` on early rows, before per-session/per-project tracking had data to compute from).

## Commands

### `rigops ledger` (same as `rigops ledger write`)

Appends today's row (or `--at`'s date). Flags:

- `--at YYYY-MM-DD` - row date, default today.
- `--label TEXT` - free-text tag stored on the row.
- `--dry-run` - compute and print, write nothing. Needs the transcripts dir like a real write. `sources.custom` commands still run to compute the row (see [CONFIG.md](CONFIG.md)).
- `--force` - replace an existing row for that date.
- `--show` - print the current ledger and exit; no write, no computation.
- `--json` - machine-readable row instead of the summary line.

A write reads each transcript once. It exits `2` with one `error:` line, and writes no row and no `ledger.md`, when `transcripts_dir` does not exist. Two things are written but flagged on stderr: more than 1% of transcript lines that did not parse (`warning: N of M transcript lines (P%) did not parse; this row may undercount`), and a week with no turns (`warning: no transcript turns in the 7 days before DATE; row written, marked empty`). Both exit `0`.

Each row records `lines_seen` and `lines_parsed` (non-blank transcript lines in the whole corpus, and how many were JSON objects; an assistant line with a wrongly typed field is not counted among the latter) and `window_empty` (`true` when the window holds no turns). Rows written before these fields have none of them, and a missing count means unknown, not zero. The row `version` is unchanged. `rigops doctor` warns (`parse`, `no-turns`) about the newest row when it crossed either line; it stays silent for a row without the fields.

A row already existing for that date is a no-op ("row exists, nothing appended") unless `--force`.

### `rigops ledger note "<text>"`

- `--at YYYY-MM-DD` - note date, default today.
- `--accept LEVER` - repeatable. Records that the lever's current level is deliberate, so `rigops doctor` stops warning about it: rows on or before the note's date are not judged for that lever. The name must be a lever the doctor judges: a built-in rule or a `doctor.levers.rules` entry, with `{group}` expanded (see [CONFIG.md](CONFIG.md#doctor)); anything else is refused, since a misspelt acceptance would silence nothing.

Appends `{ts, date, text}` to `interventions.jsonl` (`ts` is a UTC, second-precision timestamp independent of `--at`'s date), plus `accept` when given. `rigops ledger diff` lists accepted levers beside the note.

### `rigops ledger diff`

- `--since YYYY-MM-DD` - pick an explicit baseline.
- `--json`.

Needs at least 2 ledger rows total; with fewer it prints "not enough ledger rows to diff yet (need at least 2)" and exits `0`. Baseline selection: without `--since`, the baseline is the second-to-last row (the previous run). With `--since`, the baseline is the latest row on or before that date - an error if no row qualifies, and an error if the selected baseline turns out to be the same row as the latest one (a baseline can't be its own comparison point). When a metric's definition changed between the two rows' versions (`corrections`, `denials` and `denials_headless` from version 1), or between their `metric_defs`, its delta prints `not comparable` and `--json` sets `comparable` to `false` with `delta` and `pct` null. When either row holds fewer than 20 turns, or is marked `window_empty`, the diff prints `insufficient data` in place of every percentage change and `--json` sets `insufficient_data` to `true` and every delta's `pct` to null; the exit code stays `0`. After the table it prints `always-loaded files:` and `measurement config:`, each `changed`, `unchanged` or `unknown` (a row lacks the hash); `--json` returns them under `fingerprints`. The diff prints every numeric column's old/new/delta/percent, plus every intervention noted on or after the baseline date and before the latest date. A note dated the same day as the latest row shows in the next diff, since that row measured the days before it. Commits in the repos listed under `ledger.derive_interventions` ([CONFIG.md](CONFIG.md)) that touch always-loaded config in the same window print in date order among the notes, tagged `[derived <repo>@<sha>]`; `--json` returns them under `derived`, with the files each commit touched.

### `rigops eit`

Ad hoc usage report, independent of the ledger (no row is written).

- `--since` - ISO date/time, `today`, or `-Nd` (default `-7d`).
- `--until` - ISO date/time.
- `--json`.
- `--by {project,model,session,group,surface,day}` - grouping for the top-N breakdown (default `project`). `group` maps each transcript path onto the `ledger.watch_projects` substrings, first match wins, and puts the rest under `other`. `surface` is where the session ran (`desktop`, `cli`, `headless`), from the entrypoint tag its transcript records, the same mapping `rigops tax --starts` uses. `day` lists the last N local days in order.
- `--top N` - how many groups to show (default `10`).
- `--dir PATH` - override `transcripts_dir` for this run, either a transcripts root or one project directory.
- `--by agent` splits turns by subagent type (main sessions as `main`), reading each subagent transcript's `.meta.json`, and adds per-group `eit_by_model`; `--subagents` keeps subagent turns only, and the report's `cheap_eit_pct` then equals the ledger's `subagent_cheap_eit_pct`.
- `--rebuilds` - cache rebuilds instead of the usage report: main-thread turns where at least 10k tokens of the previous turn's context (input, cache creation and cache read) came back uncached and under half of it was read. Each is classed `compaction` (a compact boundary sat between the turns), `quick` (within 5 minutes of the previous turn, so the short cache lifetime should still hold: a prefix change such as a model, tool-list or system-prompt switch), `idle` (more than an hour later, past the long lifetime) or `other`. Per class: turns, share of main-thread EIT, median gap, how many changed model, harness version or request shape, and the entry types most often found between the two turns. `--top N` lists the costliest rebuilds.

Every group, and the window as a whole, also reports `cost`: input-equivalent tokens at list-price ratios, with cache reads at 0.1x, cache writes at 1.25x (5-minute lifetime) or 2x (1-hour lifetime) and output at 5x, split by usage class (`read`, `write`, `out`, `in`). It is still tokens, not money. EIT itself is unchanged.

Each ledger row records `rebuild_eit_pct` (all rebuild turns' share of main-thread EIT) and `rebuild_<class>_eit_pct` per class, and a built-in doctor lever watches the total.

### `rigops hooks`

What each hook guard did in a window, read from the hook decision log. It writes nothing and prints counts, guard names and dates, never a row's other fields.

- `--since` - ISO date/time, `today`, or `-Nd` (default `-30d`).
- `--until` - ISO date/time (default: now).
- `--json`.
- `--log-dir PATH` - directory holding `hooks.jsonl` and its dated rotations `hooks.jsonl.YYYY-MM-DD` (default `${XDG_STATE_HOME:-~/.local/state}/rigops`, also when `RIGOPS_STATE_DIR` points elsewhere).
- `--retries` - also read session transcripts and count the denials followed by a call that went through (below).
- `--usage` - also count what the window used per skill and per subagent type (below).
- `--transcripts-dir PATH` - the transcripts `--retries` and `--usage` read (default: `transcripts_dir` from config). A path that is not a directory exits 2.

rigops does not write this log. Your hook dispatcher appends one JSON object per hook run: `ts` (ISO, with a time zone), `event`, `branch` (the guard that answered) and, when the guard decided something, `decision`. Per guard the report counts `fires` (rows naming it), `denials` (`deny` or `block` on `PreToolUse`, a refused tool call), `blocks` (the same decisions on any other event, such as `Stop`), `rewrites` (`rewrite`) and its share of all denials. A line that is not a JSON object, or has no readable `ts`, or falls in the window without a guard name, is counted as skipped.

`--retries` is a rough sign of a guard refusing work that then went ahead anyway. Each denial is matched to a call in its session's transcripts (the row's `session_id` and `tool`; subagent transcripts included): the nearest call of that tool that came back as an error and was logged no more than 120 seconds before the decision or 2 seconds after it, each call answering one denial. Per guard it counts `denials`, `matched`, `retried` (in the next 3 assistant turns of the same transcript, a call of the same kind returned without error) and `repeated` (one of those was the identical call). Two calls are of the same kind when they use the same tool and, for a shell command, run the same program: the first word after one leading `cd DIR &&` and any leading `VAR=value` words, without its directory. Identical means the same tool input, for a shell command the same text once runs of spaces are collapsed. The program is read from the command's first words, not parsed as shell: a quoted assignment, a command substitution or a leading comment line gives a wrong program and adds noise to `retried`. `share` is `retried` over `matched`.

Read the two counts as bounds, not as a false-positive rate. `retried` overstates: another command of the same program passing says little about the one refused, and a guard that asks for a step first is meant to be followed by a success. `repeated` understates: a refused call is rarely sent again unchanged. A denial whose session transcript is gone stays unmatched and is left out of both.

`--usage` adds two tables and needs no hook log. Per skill: `invocations` (calls of the `Skill` tool naming it, a plugin prefix dropped) and `reads` (`Read` calls on `skills/<name>/SKILL.md`; a `SKILL.md` anywhere else is not counted, so no other directory name is printed), main and subagent transcripts alike, a call that a resumed session's transcript repeats counted once. The two answer different questions, which is why counts of skill use disagree between tools: a skill can be invoked without its file being read, and read without being invoked. Per subagent type: `launches` (subagent transcripts with a turn in the window, typed by their sidecar, `unknown` without one; a transcript the reader cannot parse is left out), `model` (the model family that carried most of the type's EIT) and `eit/launch p50` (the median EIT of one launch, turns inside the window only), then from `dispatch.jsonl` in the log directory `dispatches` (its rows naming the type) and `tier` (the tier most asked for). rigops does not write that log either; a dispatcher appends `ts`, `agent` and `tier` per subagent it routes. Dispatches and launches come from different sources and need not agree. It prints skill names, subagent types and counts, never a call's arguments or a prompt.

### `rigops tax` / `rigops tax --history` / `rigops tax --starts` / `rigops tax --dead` / `rigops tax --groups`

- `rigops tax` - current `fixed_tax` file-by-file breakdown and total (or a "not configured" / "no matching files" message if empty).
- `--history` - sparkline plus first/last/delta across every ledger row's `fixed_tax_b`, the regrowth gauge for always-loaded config.
- `--starts` - what session starts send before the first prompt, read from the request-shape entries transcripts record: per surface (desktop, cli, headless) the start count and median tool count, tool-schema characters and system-prompt characters, then tool groups (`builtin`, or `mcp__<server>` for every server tool) ranked by median characters times starts. A tool's size is `len(json.dumps(tool))`. Window `--since` (default `-7d`) and `--until`; `--subagents` counts subagent transcripts too; `--top N` caps the ranked tables.
- `--starts --session ID` - one session's start: its surface, totals, every group and the largest tools. The window is unbounded unless `--since` is given.
- `--dead` - dead weight: tools and tool groups loaded at session start but called at most `--max-per-100` times (default 1) per 100 starts that loaded them, ranked by characters carried (schema size summed over every loading start). Calls are counted across main and subagent transcripts; loads across main starts (`--subagents` adds subagent starts). Window `--since` (default `-30d`) and `--until`. A group row lists a server whose tools all go unused: the candidate to disable or defer.
- `--groups` - every tool group loaded at a session start or called in a transcript: tools, starts that loaded it, median schema characters, lifetime calls and calls since `--since` (default `-30d`). The lifetime figures read every transcript. A group called but never loaded shows 0 starts.
- `--json` on any of them.

Each ledger row also records `start_tools`, `start_tool_chars` and `tool_chars_p50` (the same median under the lever name a `min`/`max` doctor rule watches): medians over the window's main-session starts that sent at least one tool (a headless run with no tools would otherwise drag the median to zero whenever the surface mix shifts). Older rows lack them; transcripts carry request shapes only from the harness version that began writing them.

## `sources` annotations

A row's `sources` object (`ccusage` and any `sources.custom` entries) is written to `ledger.jsonl` only - it never becomes a column in `ledger.md`. See [CONFIG.md](CONFIG.md#sources) for how `ccusage` is gated and how to add a custom source. `ccusage`'s contribution is a context annotation; spend accounting stays `ccusage`'s own job.

A row's `cost_by_surface` object holds each surface's share of the window's input-equivalent cost and its split by usage class; the summary line prints every surface at 1% or more.

## Examples

`rigops ledger --show` (`ledger.md`, middle rows elided):

```text
# Token ledger

One row per ledger run (`rigops ledger`). Window = the 7 full days before the row date.
Columns map to levers: turn-1 and ctx p50 track context diet and discipline (p10 is the
floor a bare harness plus a small first prompt costs, p50 is a typical session start);
Agent/100 tracks delegation rate; cheap-model EIT % is the overall cheap-model share
(moves with the main session's model), while subagent cheap % is the same share over
subagent turns only, the routing lever; out/turn counts every output token (thinking,
tool-call arguments, text) per API response, so it moves with effort level and batching;
text/prompt tracks prose verbosity as main-thread
text characters per human prompt; cache % tracks prompt-cache reuse; fixed tax tracks the
always-loaded config bytes named in `fixed_tax.paths`/`fixed_tax.globs`, the regrowth
gauge for the per-session fixed context cost.
Machine form of the same rows: `ledger.jsonl`. Re-run with `--show` to print this table.

| date | label | turns | sessions | EIT/turn 7d | EIT/turn 30d | out/turn | ctx p50 | >300k EIT % | cache % | turn-1 p10 | turn-1 p50 | Agent/100 | cheap-model EIT % | fixed tax |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2026-06-29 |  | 384 | - | 36.4k | - | - | - | - | - | - | - | - | - | 97.0 KB |
...
| 2026-08-10 |  | 412 | 38 | 41.0k | 38.2k | 1450 | 212.0k | 34.2 | 71.4 | 78.0k | 92.0k | 6.3 | 11.2 | 136.0 KB |
| 2026-08-17 |  | 397 | 41 | 29.2k | 35.6k | 1290 | 168.0k | 18.7 | 76.9 | 41.0k | 44.5k | 11.8 | 23.6 | 87.0 KB |
```

`rigops ledger diff`:

```text
ledger diff: 2026-08-10 -> 2026-08-17
column               old       new       delta     pct
-------------------  --------  --------  --------  -------
agent_per_100        6.3       11.8      5.5       +87.6%
cache_hit_pct        71.4      76.9      5.5       +7.7%
cheap_model_eit_pct  11.2      23.6      12.4      +110.7%
ctx_mean             189000    151000    -38000    -20.1%
ctx_p50              212.0k    168.0k    -44.0k    -20.8%
eit_per_turn         41.0k     29.2k     -11.8k    -28.8%
eit_per_turn_30d     38.2k     35.6k     -2.6k     -6.8%
eit_total            16892000  11592400  -5299600  -31.4%
fixed_tax_b          136.0 KB  87.0 KB   -49.0 KB  -36.0%
out_per_turn         1450      1290      -160      -11.0%
over300k_pct         34.2      18.7      -15.5     -45.3%
sessions             38        41        3         +7.9%
turn1_p10            78.0k     41.0k     -37.0k    -47.4%
turn1_p50            92.0k     44.5k     -47.5k    -51.6%
turns                412       397       -15       -3.6%

Interventions in this window:
2026-08-12  pruned always-loaded rules: moved the code-search runbook to an on-demand reference
2026-08-13  turned on ctx-nudge tiers; long sessions now get restarted at the 350k nudge
2026-08-13  drop the docs server from the default settings  [derived dotfiles@3f9c2a1]
2026-08-14  mechanical multi-file edits now go to a cheap-model subagent by default
```

`rigops tax --history`:

```text
▂▃▄▅▆▇█▁
first 2026-06-29: 97.0 KB
last  2026-08-17: 87.0 KB
delta: -10215 B (-10.3%)
```

`rigops ledger note "..."`:

```text
noted 2026-08-14: mechanical multi-file edits now go to a cheap-model subagent by default
```

`rigops eit` - run against this repo's own tiny test fixtures (`tests/fixtures/transcripts`), not a real rig:

```text
Window: 2016-08-25T10:53:13.488827+00:00 -> now
Turns: 6
EIT total: 314,625
EIT/turn: 52,438
Output tokens total: 426
Cache hit %: 0.2
Context mean/p50/p90/max: 52,500 / 1,150 / 156,000 / 310,000
EIT share from turns >300k ctx: 98.5%
Cost (input-equivalent, output x5): 316,755  read 0% write 0% out 1% in 99%

Top tool calls:
  Read: 1
  Write: 1
  Agent: 1
  Bash: 1

Top 2 by project (EIT):
  proj-alpha: EIT=314,000 turns=5 cost=315,880 (99.7%)  read 0% write 0% out 1% in 99%
  proj-beta: EIT=625 turns=1 cost=875 (0.3%)  read 0% write 14% out 29% in 57%
```

## The ops loop

Reading a diff every week, one deliberate change at a time, is the point - a single row or a single diff proves nothing on its own. The plugin's `ops-loop` skill and the `/rigops:week` command (`plugin/commands/week.md`) walk the full measure → intervene → note → diff cycle; see [INSTALL.md](INSTALL.md) for what the plugin installs.

## See also

- [CONFIG.md](CONFIG.md) - `ledger.watch_projects`, `fixed_tax`, `friction`, `sources`.
- [SUPPORT-MATRIX.md](SUPPORT-MATRIX.md) - the Python floor these scripts run under.
- [../patterns/drift-ledger.md](../patterns/drift-ledger.md)
- [../patterns/context-tax.md](../patterns/context-tax.md)
