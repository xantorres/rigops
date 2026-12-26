# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [1.0.0rc12] - 2026-12-26

1.0.0 is the first stable release. From it on, `docs/CONTRACT.md` holds until 2.0: the commands, flags, exit codes, `--json` keys, state files and config keys it lists as stable change only the way its compatibility section allows.

### Changed

- Relicensed from MIT to Apache 2.0. Versions already released stay under MIT.
- `reap` no longer signals a process in order to remove a worktree. A tree with a live process is kept and `reap --apply` prints the pids. It used to stop one that had no terminal and whose parent had exited. Only the opt-in orphan and dev-server sweeps signal, a process in a worktree under `reaper.roots` included, and `reaper.max_kills_per_tree` and `reaper.kill_grace_s` apply to those alone.
- `reaper.ignored_untracked_prefixes` defaults to `[]`; it was `["coverage"]`. The old default also matched an untracked source file such as `coverage_report.py`, so a merged tree holding one counted as clean and could be removed.
- `ledger diff` lists the notes dated on or after the baseline row and before the latest row. It used to list the ones after the baseline date up to and including the latest date, so a note written the day a row was taken showed against the week before it.
- The ledger no longer counts a reply the harness writes in place of the model (`model` `<synthetic>`) as a turn, and neither does `rigops eit`. Each row records what it counted as `"counting": 2` in `metric_defs`, and `ledger diff` prints `not comparable` for every transcript column between a row with that definition and one without. This also covers the resumed-session fix of 1.0.0rc11, which changed the counts without marking the rows.
- The plugin hook forwards `session-start` to `rigops hook`, so a plugin install prints the stale-gates line and the version line at session start. It printed nothing there since 1.0.0rc4.
- The `pointers` doctor check knows the `claude-opus-5-6` and `claude-sonnet-5-6` model names.
- Now experimental, so they can change or go in a minor release: the `text_per_prompt` ledger column, the per-surface session-start columns (`turn1_p50_desktop`, `turn1_p50_cli`, `turn1_p50_headless`, `turn1_sessions_by_surface`), `ledger.list_prices`, `reaper.archive` with its refs and backups, and `doctor.cause_policy` with `doctor.cause_probe_command` and `holds.json`. `docs/CONTRACT.md` and `docs/LEDGER.md` mark them.
- `docs/CONTRACT.md` gains the rules it was missing. A metric's definition can change within 1.x, recorded in `metric_defs`. A default or threshold can change in a minor release. Data from an experimental part stays experimental inside a stable command. The transcript, `launchctl`, `ps` and `lsof` formats rigops reads are not its own to keep stable.
- `docs/CONTRACT.md`, `docs/SAFETY.md`, `docs/LEDGER.md`, `docs/REGISTRY.md` and the README no longer say what the code does not do. `doctor --exit-zero` exits `0` on a config that cannot be loaded. A registry file with no `items:` line is an empty fleet. A custom check that times out is `fail` when `fail_exit` is set. Corrections are read from the first three non-blank lines of a prompt. `RIGOPS_PROBES` is internal. EIT is a fixed index, not a bill, and the diff does not prove which change moved a number. `docs/SAFETY.md` lists what `reap` cannot see: unpushed commits in a submodule that shows clean, an edit under `skip-worktree`, a worktree created a moment ago, and untracked files under `dist/`.

### Fixed

- A `janitor` rule with a field its action does not have, or with a number that is negative or not finite, is a config error: `config check` names it and the commands that read the config exit `2`. A mistyped `older_than_days` used to be ignored, which left the rule matching files of any age.
- `doctor` judges a lever band only against earlier rows counted the same way as the newest one, and the `ledger write` summary prints `not comparable` in place of a percentage across the change. The first weeks after an upgrade used to warn about a rise that `ledger diff` calls `not comparable`.
- `reap --apply` counts only the trees it removed as `reclaimed`, and lists ignored files as removed only for those. With `--dry-run` it leaves a tree that a live process blocks out of `reclaimable`. It counted every tree it had judged removable, the ones it kept included.
- A negative `reaper.max_kills_per_tree` works like `0`: no sweep signals anything. It used to keep every worktree as well.
- `ledger write`, `eit`, `tax --dead` and `tax --groups` skip an assistant line with a wrongly typed field, a tool call's `id`, `name` or `input` included, and count a user row or compaction boundary whose id is not text like one with no id. A line like that could stop the command with a traceback.

### Upgrading from 0.13.x

- Run `rigops config check` first. A `janitor` rule with an unknown field, or with a number that is negative or not finite, now stops `doctor`, `janitor`, `reap`, `tax` and `ledger write` with exit `2`. The scheduled `doctor` passes `--exit-zero`, so it prints the error and exits `0`.
- One default changed: `reaper.ignored_untracked_prefixes` is `[]`. Set it to `["coverage"]` to get the old behaviour back.
- The notes under "Upgrading from 1.0.0rc1" and "Upgrading from 0.13.x" further down still apply, apart from the line saying no default changed. Treat any non-zero exit code as not passed.
- The first `ledger diff` across the upgrade prints `not comparable` for the transcript columns. While its transcripts exist, an older row can be rewritten with `ledger write --at <date> --force`. The rewrite measures `fixed_tax_b` from the files as they are today.
- If a hook of your own prints the stale-gates line at session start, remove it or the plugin's: both print now.
- Coming from 0.10, 0.11 or 0.12: `docs/UPGRADING.md` has the whole path.

## [1.0.0rc11] - 2026-12-25

### Added

- Experimental: `ledger write` records how concentrated spend is (`tree_top10_eit_pct`, `tree_launches_p90`), compactions per 1,000 main-thread tool calls (`compactions_per_1k_calls`), the share of subagent launches whose files the parent session read again (`subagent_reread_pct`) and, with `ledger.list_prices` set, the window at list price (`list_usd`). `docs/LEDGER.md` defines each column.
- `ledger write` records a typical session start per surface (`turn1_p50_desktop`, `turn1_p50_cli`, `turn1_p50_headless`), leaving out sessions whose first turn carried no context, with the session count behind each median in `turn1_sessions_by_surface`. `ledger --show` gains one column per surface.
- Experimental: `rigops hooks` counts what each hook guard did in a window (fires, denials, blocks, rewrites and its share of all denials), read from the hook decision log `hooks.jsonl` and its dated rotations. It writes nothing and prints counts, guard names and dates only. `--retries` joins each denial to the refused call in its session transcript and counts, per guard, how many were followed within 3 turns by a call of the same tool (for a shell command, the same program) that went through, and how many of those repeated the identical call. `--usage` counts, per skill, invocations and `SKILL.md` reads and, per agent type, dispatches, launches, model and median EIT per launch.

### Fixed

- A resumed or forked session's copied calls, user rows and tool calls are counted once in the ledger and in `rigops tax`. Rows written by earlier versions counted them twice; while its transcripts exist, a row can be rewritten with `ledger write --at <date> --force`.
- `config check` rejects an incomplete price rate, the same way `ledger write` does.
- A call, user row, compaction boundary or tool call whose id is empty is counted like one with no id, instead of collapsing into the first.
- `rigops hooks` exits 2 for a missing `--transcripts-dir` only when `--retries` or `--usage` reads it.
- The `rigops hooks` tables show a name holding a lone surrogate escaped, instead of failing to print.
- `hooks --usage` skips an assistant line with a wrongly typed field and keeps the rest of the launch, instead of dropping the whole launch.
- `lines_parsed` in a ledger row no longer counts an assistant line with a wrongly typed field, so the parse warning now covers those lines too.

## [1.0.0rc10] - 2026-12-22

### Fixed

- The README said `jobs uninstall --apply` removes the scheduled jobs on Linux, where it only tells you to edit your crontab. The quickstart now covers adding and removing the crontab lines, and how to install `pipx`.

## [1.0.0rc9] - 2026-12-22

### Changed

- `eval` is experimental: its flags, `--json` output and case format can change in any minor release, and `rigops --help` lists it with the other experimental commands. It works as before.

### Fixed

- `doctor` no longer counts the hours the Mac spent asleep towards `max_runtime_h`. A job paused overnight by sleep was judged `hung`, and `--heal` killed it. If macOS does not report the awake time, the wall-clock age is used as before.
- `doctor --heal` stops a hung job's whole process tree, including a child in its own process group (as `timeout` creates), which used to survive while the log said `terminated`. The log now says `terminated` only when the tree is gone, and otherwise names the pids still running or says the job could not be signalled.
- The `reap` report names the precious file of a tree archived because of it (`holds .env: ...`), and `--json` carries it as `precious_file`, instead of calling a just-merged tree idle past `grace_days`.

## [1.0.0rc8] - 2026-12-15

### Added

- `reaper.archive` (default `false`) lets `reap` remove a worktree whose uncommitted edits, unpushed commits, detached commits or `.env` would otherwise keep it forever, once it has seen no commit, checkout or edit for `grace_days`. Its work is kept first: edits and untracked files as a snapshot commit, everything under `refs/rigops/reaped/<date>/<name>`, and a precious file the primary checkout lacks or holds differently copied to the state directory. The report prints the ref and a restore command. With it on, an unmerged clean tree also waits for `grace_days` of inactivity rather than its tip commit's age.

### Fixed

- `reap` counts a squash- or rebase-merged branch as merged when `git cherry` matches its commits to the merge target, instead of reporting it `needs-push` once its remote branch is deleted. Its branch is still kept, because `git branch -d` accepts ancestry only.
- `reap` removes a clean detached worktree whose HEAD is reachable from the merge target or a remote-tracking ref, and deletes no branch for it. A detached HEAD on a local-only commit is still `skip: detached`.

## [1.0.0rc7] - 2026-12-08

### Added

- `redaction.owners`, `redaction.hosts` and `redaction.private_owners` are known config keys, so `rigops config check` and `doctor` stop reporting `redaction` as unknown. The git hooks read them; rigops does not.

## [1.0.0rc6] - 2026-12-08

### Added

- `doctor.pointers.exclude_sources` takes globs of scanned files the pointer check skips, so a clone of someone else's project no longer reports their model ids and paths as yours.

### Fixed

- The pointer check's built-in model list knows `claude-opus-5-5`, `claude-sonnet-5-5`, `claude-haiku-5-5` and `claude-fable-5-2`.
- The cause classifier stops blaming a failure on an earlier run where it can tell the two apart. A job killed by SIGTERM or SIGKILL is `unknown`, and a log that marks its runs (`=====`, `[time] start:` or `[time] waiting:` headers, `[time] exit N` footers) is read from the current run only. An unmarked log is still read as its last 40 lines.

## [1.0.0rc5] - 2026-12-02

### Added

- `doctor.checks.custom` entries take optional `tags` that classify known findings as `decision`, `history` or `external`, each with an owner, a reason and an expiry at most 30 days out. A check whose every output line is covered reports `warn` with its class, shown in the report and the card; expired or malformed tags cover nothing, and `rigops config check` rejects malformed ones.

### Changed

- A custom check that times out reports `fail` when it sets `fail_exit`, instead of always `warn`.

## [1.0.0rc4] - 2026-12-01

### Added

- Registry rows take an optional `max_age_h`: a row with no interval (on-demand, manual, deadline) is `stale` once its evidence is older.
- `doctor.stale_slack` sets the interval multiplier per cadence kind (default `1.5` for all).
- `doctor.session_stamps` writes a stamp file's mtime from the newest session of a desktop-scheduled task.
- `doctor` warns on a `deadline YYYY-MM-DD` cadence that has passed, and `doctor.backlog_append` appends each finding's proposed backlog line once.
- `doctor.memory.index_line_max_chars` caps the length of a memory index line (`0` is off).
- The `agents` check flags a read-only agent that grants Bash with no `bash_reason:` line.
- Registry rows take an optional `evidence_file`, used as `health` when `health` is `-` or blank.
- `include` in the config file merges other config files: lists concatenate, nested objects merge, a differing scalar or a missing file is an error. Install this build before a live config uses it: an older loader ignores the key.
- `eit --by agent` and `eit --subagents` split EIT per agent type; `tax --groups` lists every loaded or called tool group.
- Ledger rows carry `tool_chars_p50` (built-in doctor floor `1000`, ceiling `80000`) and `metric_defs`, so `ledger diff` does not compare a metric across a changed definition.
- `python -m rigops.probes` runs the retrieval probes from a spec file (`RIGOPS_PROBES`), for use as a doctor custom check.

### Changed

- The "not judged" line of `doctor --report` skips rows with `trigger: manual`.
- The plugin `session-start` hook prints nothing.
- `doctor` records a failing `config` gate when the config will not load, and `--exit-zero` then exits 0.
- `doctor --report` no longer writes session stamps; an include listed twice is an error.
- The correction counter reads the first three non-blank lines of a user message.

## [1.0.0rc3] - 2026-11-28

No code change since 1.0.0rc2.

### Fixed

- The README and the install guide say what to do when the shell cannot find `rigops` right after the install, and how to install a release candidate, which the plain install commands skip.
- The README and the install guide say that `jobs status` exits `2` on Linux.
- The config guide says that a config file created under a `0002` umask is group-writable, which makes `doctor` exit `2` while `config check` passes.

## [1.0.0rc2] - 2026-11-28

### Added

- Experimental: the `pointers` doctor check resolves relative markdown links in the files it scans (key `link:<target>`) and checks agent names listed as bullets under a heading that names agents (key `agent:<name>`). Both are failing findings.
- Experimental: a `plugin_cache_clean` doctor check fails (key `stale:<directory>`) when a `temp_git_*` directory left in the plugin cache by a failed plugin clone is over eight days old.
- Experimental: `reap --procs-only` kills stale dev servers (`vite dev`, `turbo run dev`, `pnpm dev`, `nodemon` and other dev and watch commands, not `start` or `preview`) running longer than `reaper.dev_server_min_age_s` under `reaper.roots`, plus the orphan-daemon sweep, with no git work. A server is kept when it, an ancestor or a descendant has a controlling terminal, or when any agent session above it is active (not known to be idle longer than the threshold); any other parent does not protect it. Default patterns match only when the tool is the program being run, not when a command merely mentions it. Protected trees and live session processes are also exempt from the orphan sweep. `--min-age-s` overrides the age for one run. `--json` adds `dev_servers`, `skipped_owned`, `kills` and `deadline_hit`; text output prints `SKIP-DEADLINE` when the run deadline stops the sweep.
- Experimental: the opt-in `reap-procs` job runs `reap --procs-only --apply` every 15 minutes, under the same lock as `reap`. It is not in the default job set and signals nothing unless `reaper.dev_server_sweep` or `reaper.orphan_sweep` is `true`.

### Fixed

- `ledger write` counts a session whose project path contains `-cache-rig-drill-` as interactive even when a `friction.headless_projects` entry matches it; its corrections and denials used to be dropped with the headless ones.

### Upgrading from 1.0.0rc1

- `doctor` can exit `1` where 1.0.0rc1 exited `0`: on a relative markdown link that does not resolve, on an unknown agent name in a bullet under an agents heading, or on a stale `temp_git_*` directory in the plugin cache.
- New keys: `reaper.dev_server_sweep` (default `false`), `reaper.dev_server_min_age_s` (default `10800`) and `reaper.dev_server_patterns` (unset uses a built-in list of dev and watch commands; setting it replaces that list). With the defaults `reap --procs-only` signals no dev server.
- New keys, all inert by default: `doctor.stale_slack` (`{}`), `doctor.session_stamps` (`[]`), `doctor.backlog_append` (`false`) and `doctor.memory.index_line_max_chars` (`0`).
- `doctor` exits `1` for a read-only agent that grants Bash with no `bash_reason:` line.
- New key, inert by default: `doctor.pointers.exclude_sources` (`[]`).
- New key, inert by default: `reaper.archive` (`false`). With it off, `reaper.grace_days` means what it did.
- New key, unset by default: `ledger.list_prices`. Without it, the `list_usd` ledger column stays empty.
- `reaper.ignored_untracked_prefixes` defaults to `[]`; it was `["coverage"]`.

## [1.0.0rc1] - 2026-11-27

### Added

- `docs/CONTRACT.md` writes down what every 1.x release keeps stable: the command tiers, commands and flags, exit codes, `--json` output, state files, config, environment variables, hooks, extension points and eval cases, with the compatibility and deprecation policy and a CI recipe for gating on `eval diff`.
- `docs/UPGRADING.md` covers the move from 0.10 to 1.0: the steps, every changed exit code, and what changed in commands, config, state, `--json` and scheduled jobs.
- `SECURITY.md` has the threat model and how to report a vulnerability in private.
- The README opens with what rigops is and a five-minute quickstart; CI runs those commands on macOS and Ubuntu.
- Issue templates for a bug and for an install report.

### Changed

- `doctor` reports a scheduled job's plist that it cannot read as an `error` finding (key `unreadable:<plist>`) and exits `2`, as `jobs status` does; it used to be a failing finding with exit `1`. A plist that does not parse is the same `error`, and `jobs status` now exits `2` on it instead of showing a program problem with exit `1`. A directory or other non-file at a plist path is the same `error`; `doctor` used to skip it and exit `0`.
- `jobs install` without `--apply` ends with `nothing to change` when every job is already installed, current and loaded, instead of asking for a re-run with `--apply`.
- The release check fails a final tag that has no release candidate for its version; it used to pass with a note.
- The release workflow publishes the sdist and wheel that its test stage built and installed, instead of building them a second time.

### Fixed

- `jobs install` and `jobs status` exit `2` on a FIFO or other non-file at a plist path; they used to block reading a FIFO.
- `backlog lint` exits `2` with one `error:` line on a backlog file it cannot read, such as a directory or bytes that are not UTF-8; it used to print a traceback and exit `1`. A file in a directory it cannot search is the same error; it used to count as no backlog file, exit `0`. `backlog add` does the same when it cannot read or write the file.
- `doctor` no longer prints a `<lever>:value` warning for a built-in lever rule whose column is `null` on the newest ledger row. A row over a window with no turns set off up to eight of them on top of `no-turns`. A rule you configure still warns on `null`.

### Upgrading from 0.13.x

- A script that treats only exit `1` from `doctor` or `jobs status` as a failure misses the plist cases above, which now exit `2`. Treat any non-zero code as not passed.
- No config default changed since 0.13.0.
- Coming from 0.10, 0.11 or 0.12: `docs/UPGRADING.md` has the whole path.

## [0.13.0] - 2026-11-25

### Added

- RigOps is a Python package with a `rigops` console script and no runtime dependencies; `python -m rigops` runs the same entry point.
- `rigops help` gives a one-line description per command and marks the experimental ones: `authprobe`, `backlog`, `eit`, `mine`.
- Every command takes `-h` and prints its usage as `usage: rigops <command>`; the config and eval parsers no longer print `rigops-config` and `rigops-eval`.
- `rigops jobs install|uninstall|status` schedules the launchd jobs (dry run by default, `--apply`, `--heal`, `--jobs`; janitor and reap only when named) and replaces the installer's job wiring, with the same `com.rigops.*` labels so installing replaces an existing job set.
- Scheduled jobs run the `rigops` found on `PATH` by absolute path; `jobs install` refuses (exit 2) when there is none, when it is not the running one, or when it lives in an ephemeral runner's cache.
- `jobs status` and `doctor` fail when a scheduled job's program is missing or `<path> version` fails.
- `jobs status` exits 1 when an installed job is not loaded or its program fails that check, and 2 when it cannot ask launchd or read a plist.
- On Linux `jobs install` prints crontab lines.
- The plugin hook passes its version to the CLI, and the session line says when plugin and CLI major.minor differ.
- Releases are published to PyPI from a pushed tag, with attestations, after the test matrix, a tag and version check, and a wheel check; a final tag may differ from its last release candidate only in the version strings and the changelog heading. `docs/RELEASING.md` has the procedure.

### Changed

- A job already scheduled by a hand-written LaunchAgent under another label is no longer skipped when installing; remove that agent or the duplicate.
- Python 3.11 or newer is required.
- The plugin and the package share one version string, checked by tests.
- CI covers macOS and Linux on Python 3.11 and the latest release, runs the built wheel under `uvx`, `pipx run` and a venv, and checks on macOS that an upgrade leaves the scheduled jobs installed and loaded.

### Removed

- `install.sh` and its launchd smoke test, with its flags (`--prefix`, `--home`, `--statusline`, `--purge`, `--no-jobs`), `RIGOPS_INSTALL_LABEL_PREFIX` and the `bin/rigops` shell dispatcher. The `rigops` console script replaces the dispatcher, and the command scripts now live in the `rigops.cli` package. See Upgrading from 0.12.x.

### Fixed

- `reap --apply` now exits 2 when a removal fails, as the 0.12 exit-code contract says; it exited 0.
- `doctor.notify_command` and `cause_probe_command` now run in their own process group and are killed whole on timeout, like custom checks and janitor commands.

### Upgrading from 0.12.x

- `install.sh` is gone. Move off it in four steps: run `install.sh --uninstall --apply` from tag `v0.12.0` (it removes the prefix and its jobs and restores the `statusLine` a 0.10 `--statusline` replaced), install the package (`pipx install rigops`), run `rigops jobs install --apply`, then check with `rigops jobs status`. `docs/INSTALL.md` has the commands.
- Python 3.11 or newer is required.
- No config default changed since 0.12.0.

## [0.12.0] - 2026-11-21

### Changed

- Exit codes follow one model: `0` ok, `1` a negative verdict (failing check, failing or hung job, key not found), `2` an error or a run that cannot judge (usage, config, runtime, malformed state, a refused guard). When both apply, `2` wins.
- A library error that used to end the process with a message now raises one typed error, and every command maps it to exit `2` in one place, printing a single `error:` line. `rigops hook` still always exits 0.
- Plain `rigops doctor` exits `1` when a job is `failing` or `hung`, or a check or finding fails. `stale` and `unknown` jobs do not. `--heal` still heals and no longer forces exit 0.
- `rigops doctor --exit-zero` turns exit `1` into `0` and leaves `2` alone.
- `rigops eval diff` exits `2` whenever a case is unverified or dropped, even when another case regressed. The report still lists the regression.
- A `--since` or `--until` value that `tax` or `eit` cannot read exits `2` with one `error:` line. It used to print a traceback and exit `1`.
- A state row that is not a JSON object is malformed: `ledger write` and the other strict readers exit `2`. `ledger write` used to print a traceback.
- The doctor never judges, kills or kickstarts its own registry row: an item whose `entry_point` runs `rigops-doctor` or `rigops doctor` is reported `ok` with no action, under both supervisors.

- Config is validated on load from one key table. A known key with the wrong type, such as `"14"` for `reaper.grace_days` or `true` for an integer, exits `2` for every command and names the full key path.
- `rigops config get` always prints JSON, so a string value now prints quoted. A missing key still exits `1`.
- `rigops config check` reports unknown keys at every depth, not only the top level, and reports the keys 0.11 dropped as `removed in 0.11` with a note. The exit code does not change.
- `rigops doctor` prints one `info:` line naming unknown config keys, and `--json` carries them in `unknown_config_keys`. It is not a finding.
- The config defaults now cover keys the code already read with an inline fallback; each default equals that fallback.
- State files are locked, versioned and written atomically. Doctor runs that write state and `reap --apply` take a lock and a second run waits; JSON state goes through a temp-file rename; a JSONL row is one append and a row over 1 MiB is refused with exit `2`. The state directory is created `0700` and a wider one is tightened.
- Every JSONL row and JSON state file carries an integer `version`. A row without one reads as 0.
- Reports skip rows they cannot read, say `skipped N` on stderr and exit `0`; gates and writers stay strict. `ledger diff` marks the comparison `incomplete` and the doctor lever check warns with the count. An unreadable file exits `2` everywhere.
- Guard state fails closed: a stamp file written by a newer rigops, like a corrupt one, stops `doctor --heal` from acting and exits `2`. `reap --apply` refuses when a session file is unreadable.
- Every `--json` payload is one object with `"version": 1`, and a list is wrapped under a name. Existing keys are kept. `rigops config get` still prints a bare JSON value.
- Each ledger row records `lines_seen`, `lines_parsed` and `window_empty`. The row `version` stays 1: the fields are additive and an older row without them reads as unknown.
- `ledger write` reads each transcript once, not once per measure.
- `ledger write` warns on stderr when more than 1% of transcript lines did not parse and when the week has no turns, and still writes the row and exits `0`. The doctor lever check warns about the newest row for the same two reasons (`parse`, `no-turns`) and stays silent for a row without the fields.
- `ledger diff` prints `insufficient data` instead of percentage changes when either row has fewer than 20 turns or is marked empty; `--json` gains `insufficient_data`. The exit code stays `0`.

- `rigops reap` lists the gitignored files that go with a tree it will remove (top-level entries, ten shown, then `and N more`) in the report and the `--apply --dry-run` output, writes the full list to the reap log before a real removal, and adds `ignored_files` to the worktree entry in `--json`. A merged tree holding only `.DS_Store` and `node_modules` is removed.
- A tree kept as `skip: precious` names the file and the `reaper.precious` key in the report, the log and `--json` (`precious_file`).

- `rigops reap` never signals a terminal-less process it cannot attribute: one whose top-most matched ancestor still has a live parent outside the tree is listed as `owned` (`--json` `kills[].owned`), logged as `SKIP-OWNED`, and keeps the tree.

- Config is code. `doctor` (a fleet run or `--heal`), `janitor --apply`, `reap --apply`, `authprobe` and `ledger write` with `sources.custom` or a changed `sources.ccusage.argv` exit `2` when the config file is writable by group or others, and `doctor` checks the registry the same way. `chmod go-w` the file.
- Custom checks and janitor `command` rules run in their own process group, and a timeout kills the whole group. `reap` runs git through the same helper.
- `janitor` does not truncate a file modified in the last 60 seconds and reports it as skipped.
- `eval run` exits `2` before sending anything when the API key would go over plain http to a host that is not loopback.
- `rigops hook` output is capped at 1000 bytes, trailing newline included, cut on a character boundary. A closed or broken stdout no longer changes the exit status, which is always 0, and a very long session id no longer disables the context nudge.

- `rigops doctor` has a third finding severity, `error`, for a check that cannot measure: a check module that fails to import, a check that crashes, and an always-on file the `budget` check cannot read (key `unreadable`, which names the files). An `error` finding prints under `errors`, makes a full run and `--config-only` exit `2` with or without `--exit-zero`, and wins over a failing finding. `doctor/gates.json` keeps its shape: a group holding an `error` finding is recorded as `fail`.
- A check module that fails to import no longer stops the run. The other checks run and the broken one is reported as an `import` finding.
- The lever check warns (`<lever>:value`) when the newest ledger row holds a value that is not a number for a column a rule covers. It used to skip the rule without saying so.
- The findings and statuses that decide the doctor's exit code are listed in `lib/rigops/doctor/ids.py`, and a test pins the exact set that can exit `1`.
- `rigops doctor --supervisor` defaults to `launchd` on macOS and `none` elsewhere.
- While `doctor.registry` is left at its default and no `--registry` is given, the registry path follows `$XDG_CONFIG_HOME` (`$XDG_CONFIG_HOME/rigops/registry.md`), the same rule the config file uses.

- Eval flake count: not measured. The measurement needs five runs against a live endpoint and none was configured, so `eval run --repeat` is not in this release.

### Fixed

- Day windows are built from local calendar days. The ledger window and every date-only or `today` bound use the UTC offset that holds on the day itself, not today's, and a seven-day window is seven local days, not 168 hours. A window that spans a clock change is now 167 or 169 hours long and both edges are local midnights. The stored `window.since` and `window.until` strings are still UTC.
- `rigops reap` measures its run deadline and the kill grace period on the monotonic clock. A machine that slept during a run used to wake with the deadline spent and skip a healthy repository, or with the grace period already over.

### Upgrading from 0.11.x

- New key `reaper.precious`: the file-name globs that keep a tree from being removed. Its default is the list reap already used (`.env*`, `*.pem`, `*.key`, `*.p12`, `*.pfx`, `id_rsa`, `id_dsa`, `id_ecdsa`, `id_ed25519`), so nothing changes until you set it. `[]` makes no file name precious.
- A process that a live parent outside the tree still owns (an editor's language server, say) is no longer killed by `reap`, and its tree is kept with the reason printed. On Linux with a per-user service manager, orphans are reparented to the manager instead of pid 1, so those are left alone too.
- A config file that group or others can write (mode `664`, `666` and the like) now stops `doctor`, `janitor --apply`, `reap --apply`, `authprobe` and `ledger write` with `sources.custom` or a changed `sources.ccusage.argv` with exit `2`; so does a registry file like that under `doctor`. Check with `ls -l` and run `chmod go-w` on the file before upgrading a scheduled job. `doctor --list`, `doctor --config-only` and read-only previews are not checked.
- `eval diff` with a regression and an unverified or dropped case in the same comparison exits `2`, where it exited `1`. A gate that fails only on exit `1` must fail on any non-zero code.
- `eval run` with an API key and a plain http endpoint on another host used to send the key and now exits `2`. Use https, or a loopback address.
- A doctor check that crashed was a failing finding: exit `1`, or `0` under `--exit-zero`. It is now an `error` finding and the run exits `2` either way, as it does when a check fails to import or an always-on rule file cannot be read. A scheduled doctor that passes `--exit-zero` fails in those cases until the check or the file is fixed. `--json` findings can carry `"severity": "error"`.
- With `XDG_CONFIG_HOME` set and `doctor.registry` unset, the doctor reads `$XDG_CONFIG_HOME/rigops/registry.md` and no longer `~/.config/rigops/registry.md`. Move the file, pass `--registry`, or set `doctor.registry` to the full path of the old file.
- Off macOS, `rigops doctor` without `--supervisor` now judges from evidence-file age and no longer calls `launchctl`. On macOS nothing changes.
- `--json` shape changes (existing keys unchanged): `ledger write --show --json` was a list of rows, now `{"version", "rows", "skipped"}`; `ledger write --json` was the row, now `{"version", "row"}`; `ledger diff --json` gains `version`, `skipped`, `incomplete`; `tax --history --json` was a list of `{date, fixed_tax_b}`, now `{"version", "skipped", "rows"}`; `tax --starts --session --json` was a list, now `{"version", "rows"}`; `eval list --json` was a list, now `{"version", "rows"}`; `doctor --list --json` was a list, now `{"version", "items"}`; `doctor --config-only --json` was a list, now `{"version", "findings"}`. `doctor`, `reap`, `eit`, `eit --rebuilds`, `tax`, `tax --dead`, `eval run`, `eval diff`, `janitor`, `authprobe` and `backlog lint` gain `version`.
- State file shapes: `interventions.jsonl`, `eval.jsonl` and `doctor/events.jsonl` rows gain `version`. `heal-stamps.json`, `holds.json`, `kicked.json` and `notified.json` change from a flat object (`kicked.json` possibly a list) to `{"version": 1, "entries": {...}}`; the old shape still reads. 0.11 reads neither new shape, so do not run an older rigops against a state directory a newer one has written. `doctor/gates.json` and the context nudge file are unchanged. `ledger.jsonl` rows keep every existing field and gain `lines_seen`, `lines_parsed` and `window_empty`.
- `rigops doctor` exits `2` whenever guard state is unreadable, malformed or newer, and `--exit-zero` no longer turns that into `0`.
- A ledger or eval row over 1 MiB, or a state directory on a filesystem without `flock`, now fails; keep state on a local disk.
- A wider state directory is tightened to `0700` on first use.
- `rigops ledger write` exits `2` with one `error:` line, and writes no row and no `ledger.md`, when `transcripts_dir` does not exist; it used to write an empty row. `--dry-run` fails the same way and `--show` does not need the directory. A directory that exists but holds no turns still writes a row, now marked `window_empty` with a stderr warning. A scheduled `ledger write` pointed at a wrong path now fails instead of recording zeros.
- New row fields `lines_seen`, `lines_parsed` and `window_empty`; `ledger diff --json` gains `insufficient_data` (also present when fewer than two rows exist). Parsers must tolerate the new keys.
- Ledger weeks on either side of a clock change differ by an hour from what 0.11 computed: a row's window edges moved to the true local midnight, so turns in the hour around midnight can fall in the neighbouring week and a `ledger diff` across the change reads slightly differently. Rows already written are not rewritten. A date-only `--since`/`--until` with no offset is also read with the offset of that date. `ccusage` receives the local date of each edge.

- `rigops config get` on a missing key exited 3 and now exits 1. Treat 1 as "not found".
- A config that cannot be read, is not valid JSON or is not an object exited 1 and now exits 2, for every command including `rigops config check`. Treat 2 as "cannot run".
- A malformed or unreadable state file exited 1 in `rigops ledger` and `rigops tax --history` and now exits 2.
- `rigops janitor` exited 1 when a rule or watermark errored and now exits 2.
- `rigops doctor` with a missing registry file (an explicit `--registry`, or a configured `doctor.registry`) or a malformed registry exited 1 and now exits 2.
- Plain `rigops doctor` ignored failing and hung jobs and exited 0 with `--heal`. It now exits 1 on a failing or hung job, a failing check or a failing finding, with or without `--heal`. Pass `--exit-zero` to keep exit 0.
- Scheduled doctor jobs must pass `--exit-zero`, or a failing job makes the scheduled run itself fail. The launchd template already carries it: reinstall the job (`install.sh --apply`) or edit the plist's `ProgramArguments`. For cron, add `--exit-zero` to the `rigops doctor` line (`templates/cron/crontab.example`).
- A doctor registry row whose `entry_point` runs the doctor is no longer judged. Delete the row if you only kept it to watch the doctor.
- A config key of the wrong type used to fail late or be ignored; it now stops every command with exit `2`. Run `rigops config check` once and fix what it names. Integer keys no longer accept `true`/`false`, and a float is accepted only where the key is a number.
- `rigops config get <key>` printed a bare string; it now prints JSON, so strings are quoted. Scripts that read a string value must strip the quotes or parse the JSON.
- Keys 0.10 read and 0.11 dropped (`context.preload`, `context.card` except `context.card.doctor_max_age_h`, `context.nudges_path`, `context.prompt_nudge`, `doctor.imports`, `doctor.plans`, `doctor.rtk`, `render`, `retrieval`, `sources.rtk`, `sources.caveman`) are still ignored silently everywhere except `rigops config check`, which now says `removed in 0.11`.
- These keys gained a built-in default equal to the value the code already assumed, so nothing behaves differently until you set them: `context.card.doctor_max_age_h`, `doctor.budget.always_on_tokens`, `doctor.levers.defaults`, `doctor.levers.max_age_days`, `doctor.levers.rules`, `doctor.mcp.stdio_allow`, `doctor.memory.index_max_bytes`, `doctor.memory.index_max_lines`, `doctor.memory.sources`.

## [0.11.0] - 2026-11-20

### Upgrading from 0.10.x

- `reaper.roots` now defaults to `[]`; it was the home projects directory. Set `reaper.roots` to the directories to scan to keep the old behaviour. Until then `rigops reap` prints one line to stderr and exits 0, so a scheduled run no longer scans anything; `--root` and `--repo` still do.
- `rigops doctor` with no job registry at the default `doctor.registry` path no longer exits 1. It prints one `note:` line to stderr, skips the job checks, runs the config checks and writes the gates record. An explicit `--registry`, or a `doctor.registry` set to another path, that is missing still exits 1.
- The environment variables `RIGOPS_ROOTS`, `RIGOPS_RETRIEVAL_LOG` and `RIGOPS_PROBES` are no longer read; they belonged to the removed retrieval code.
- `reaper.ignored_untracked_dirs` lost one author-specific build directory from its default. Add it back to the list if your repos need it.
- `sources.rtk.argv` and `sources.rtk.timeout_s` are gone: the `rtk` source is no longer built in, and a config that still holds `sources.rtk` is silently ignored. Move it to a `sources.custom` entry (the example is in `docs/CONFIG.md`) to keep recording it. The `caveman` source is gone the same way. Rows written by 0.10 keep their columns.
- The corrections, denials and denials_headless metrics are redefined: Spanish handling is no longer built in, and two author-specific denial patterns are dropped. `ledger diff` marks all three `not comparable` across the 0.10 to 0.11 row change. To keep the old counting, put the old rules in `ledger.extra_correction_patterns`, `ledger.correction_exclude_patterns` and `ledger.extra_denial_patterns` (all three default to `[]`; see `docs/CONFIG.md`).
- `pointers.memory_roots` no longer lists the author's personal rig path by default. Add it under `doctor.pointers.memory_roots` if your memory notes point there.
- `install.sh --statusline` is removed and exits 2. Wire the statusline by hand from `patterns/statusline.md`. Re-running `install.sh --apply` over a 0.10 statusline install unwires it and prints a note.
- The plugin `card.sh` and `ctx-nudge.sh` hook scripts are replaced by `plugin/hooks/rigops-hook.sh`, which calls the hidden `rigops hook <event>`. Update the plugin; a hand-wired copy of either script must point at the new one. The prompt-scoped nudge is gone, so `context.prompt_nudge` has no effect. `ctx-probe.sh` moved to `patterns/statusline/`.
- The `imports` and `rtk` doctor checks and `doctor.imports.max_lines` are removed, and `doctor --config-only` no longer runs them. `doctor.rtk.version` and `doctor.rtk.path` are ignored. To keep an rtk check, copy the `checks.custom` example from `docs/CONFIG.md`.
- `ledger diff` output changed. Text output gains `always-loaded files:` and `measurement config:` lines, and a redefined metric's delta cell reads `not comparable`. `--json` gains a top-level `fingerprints` object (also present, as `unknown`, when fewer than two rows exist) and a boolean `comparable` on each delta. Parsers of either form must tolerate the new lines and keys, and treat a delta with `comparable` false as no trend.
- The doctor `budget` check no longer counts a registered repo's instruction file, so `budget.always_on_tokens` measures the global file, unscoped rules and the largest memory index only; re-tune the ceiling if you set it. The `agents` check reads the installed agents dir and looks for read-only claims in each file's `description` and body, not `purpose`, so a claim kept only in `purpose` is no longer checked; move it to `description`.
- `rigops mine` lists every group over the session threshold: no `realm:` or `nearest memory:` line and no "Dropped as already in memory" section, and the author slang is gone from the stopwords. Anything that parsed those lines or relied on dedupe against memory must filter the report itself.
- `rigops mine --registry` is removed and fails as an unknown argument. Registry client tokens are no longer masked; list them in your private redaction pattern files.
- `rigops janitor` no longer routes watermarks to realm backlogs and has no `unrouted` status, so it no longer exits non-zero for one. Every tripped watermark goes to `backlog.path`.
- Gate records and custom doctor check results no longer carry `realm`; a `realm` on `checks.custom[]` is accepted and ignored.
- The public redaction pattern file moved from `tools/` to `lib/rigops/redaction-patterns.public.txt`. Point any script that read the old path at the new one.
- `rigops card` is removed. Nothing in rigops replaces it; the session-start hook prints the stale-gates line. The 0.10.1 sources stay in git history at tag `v0.10.1`.
- `rigops nudge` is removed, with its prompt-time retrieval prefetch. Nothing in rigops replaces it; the context-size nudge stays in `rigops hook user-prompt-submit`. The 0.10.1 sources stay in git history at tag `v0.10.1`.
- `rigops render` is removed. Nothing in rigops replaces it, and its `--check` drift findings are gone with the `render` doctor check. The 0.10.1 sources stay in git history at tag `v0.10.1`.
- `rigops retrieval` is removed, with the roots registry, the realm model and the FTS5 index. Nothing in rigops replaces it. The 0.10.1 sources stay in git history at tag `v0.10.1`.
- The `plans`, `realms` and `render` doctor checks are removed, and `doctor --config-only` no longer runs them. Nothing in rigops replaces them. The 0.10.1 sources stay in git history at tag `v0.10.1`.
- These config keys are ignored: `render.source`, `doctor.plans.dir`, `context.prompt_nudge`, `context.nudges_path`, `context.card.max_tokens` and the `context.preload` keys. Of the `context.card` keys only `context.card.doctor_max_age_h` is still read, by the hook; `context.nudge_tiers` and `context.rearm_tokens` are read too. The `needs` and `prefetch` keys of a roots registry are unread with the registry.

### Added

- `rigops hook <event>` (`session-start`, `user-prompt-submit`) replaces the plugin's card and nudge scripts. It always exits 0, prints at most 1000 bytes and is held to a one-second budget in CI. It is hidden from `rigops help`.
- The session-start hook prints one line of stale gates, or one line saying the doctor gate record is missing or unreadable.
- `ledger.extra_correction_patterns`, `ledger.correction_exclude_patterns` and `ledger.extra_denial_patterns` extend the correction and denial detector shared by the ledger and `rigops mine`. The Spanish rules are no longer built in; `tests/fixtures/corrections/es.json` holds them as a config overlay.
- Ledger rows carry `version`, `fixed_tax_sha` and `config_sha`. `ledger diff` marks a delta `not comparable` when the metric was redefined between the two rows' versions, and reports whether the always-loaded files and the measurement config changed.

### Changed

- The statusline moved from `plugin/statusline/` to `patterns/statusline/`, with `ctx-probe.sh` beside it, and is an example to copy rather than an installed component. `install.sh --statusline` is removed and exits 2; re-running `install.sh --apply` over such an install restores the `statusLine` it replaced and removes the copied script, and `install.sh --uninstall` still does the same for an install not yet upgraded.
- The built-in `rtk` and `caveman` ledger sources are removed, and `sources.rtk` is no longer a default. Rows carry only `sources.ccusage` plus custom entries, and the summary line no longer prints `rtk saved` or `caveman proxy`. A `sources.custom` entry named `rtk` or `caveman` now works and stores the command's whole JSON output; `docs/CONFIG.md` shows both. Rows written by 0.10 keep their `rtk_*` columns without showing as deltas.
- `reaper.roots` defaults to `[]` (was `["~/projects"]`). `rigops reap` with no roots and no `--root` or `--repo` prints one line to stderr naming the config path and exits 0; with `--json` stdout still carries the empty report.
- `reaper.ignored_untracked_dirs` defaults to `["node_modules", "dist", ".turbo"]` (was with `"@mf-types"`), and `pointers.memory_roots` drops `~/rig` from its default.
- The `imports` and `rtk` doctor checks are removed. The module rules now run as `tests/test_module_rules.py`; `doctor.imports.max_lines` is gone, and a config that still sets `doctor.rtk` is ignored. `docs/CONFIG.md` shows the rtk pin as a `checks.custom` example.
- The prompt-scoped nudge left the plugin hook and `context.prompt_nudge` is ignored; only the context-size nudge remains.
- The plugin hooks no longer need `jq`.
- The plugin `week` command no longer names an exit code for an unset `ledger.week_reports`, and the `doctor` command says the skills work without the CLI while the hooks print nothing.
- The always-on budget no longer counts a registered repo's instruction file.
- `check_agents` reads the installed agents dir and the `description` field, not the render source and `purpose`.
- The built-in correction rule no longer has Spanish handling, and the denial set drops `checkout behind origin` and `stale backend checkout`. Add them back with `ledger.extra_correction_patterns`, `ledger.correction_exclude_patterns` and `ledger.extra_denial_patterns`.
- `rigops mine` reports "extra correction patterns" and "correction exclude patterns" counts instead of the Spanish ones.
- Watermarks no longer route to realm backlogs: every tripped watermark appends to `backlog.path`, and the `unrouted` status is gone.
- `checks.custom[].realm` is accepted and ignored.
- Gate records in `gates.json` no longer carry `realm`; `version` stays 1.
- `rigops mine` needs no registry or index. `--registry` is removed and now fails as an unknown argument.
- The `rigops mine` report drops memory dedupe and realm labels: every group over the session threshold is listed, with no `realm:` or `nearest memory:` line and no "Dropped as already in memory" section.
- Registry `client_tokens` are no longer masked in the report; list client names in the private pattern files instead.
- The public redaction pattern file moved from `tools/` to `lib/rigops/redaction-patterns.public.txt` and installs with the package.

### Removed

- `rigops card`, `rigops nudge`, `rigops render` and `rigops retrieval`, with their libexec scripts, the `retrieval`, `render` and `context` packages and `docs/RENDER.md`.
- The `plans`, `realms` and `render` doctor checks.
- `rigops mine`'s memory dedupe and Spanish modules (`mine_dedupe`, `mine_es`).
- The matching config keys and example entries (`render`, `context.prompt_nudge`, `context.nudges_path`, `context.card.max_tokens`, `context.preload`, `doctor.plans.dir`).

### Fixed

- `install.sh --apply` over an earlier prefix install now also removes the byte-code cache of the modules it retires and the directories they leave empty, so a later `install.sh --uninstall` can remove the prefix.

## [0.10.1] - 2026-11-20

### Upgrading from 0.10.0

- The scheduled doctor job only reports once the installer runs again. To
  keep self-heal, pass `--heal` on that run and on every later `--apply`.
- reap no longer signals orphan daemons. Set `reaper.orphan_sweep` to `true`
  to turn the sweep back on.
- An install that already holds the example config and the sample registry
  keeps them, because the installer never overwrites either. Replace them by
  hand with your own, or with `config/config.scaffold.json` and
  `config/registry.scaffold.md`.
- `render` leaves every file without its marker in place, including files
  rendered before the marker existed and copied skill scripts. Remove the
  ones you no longer want by hand.
- reap exits 2 on a config it used to accept: a `reaper.roots`,
  `reaper.ignored_untracked_dirs` or `reaper.ignored_untracked_prefixes` that
  is not a list of non-empty strings.

### Added

- doctor: `--exit-zero` makes a run that would exit 1 on a failing finding
  exit 0. Output, findings and heal behaviour do not change.
- install: `--heal` schedules the doctor job with `--heal`. It applies to
  that run only, and is a usage error with `--no-jobs`, `--plugin-only`,
  `--uninstall`, or a `--jobs` list without `doctor`.
- reap: `reaper.orphan_sweep` (default `false`). Anything but a JSON boolean
  exits 2.

### Changed

- install: the scheduled doctor job is report-only unless `--heal` is passed,
  and the installer prints which of the two it installs. The job always
  passes `--exit-zero`, so a failing finding does not make the job itself
  exit 1.
- install: a first install scaffolds an empty config and an empty registry.
  The example config and the sample registry stay under `config/` as
  examples.
- reap: the orphan-daemon sweep runs only when `reaper.orphan_sweep` is
  `true`. With the default config reap signals no orphan.
- reap: a merged worktree that holds a gitignored secret or key file
  (`.env*`, `*.pem`, `*.key`, `*.p12`, `*.pfx`, `id_rsa`, `id_dsa`,
  `id_ecdsa`, `id_ed25519`) or an ignored nested git repository is kept with
  the verdict `skip: precious`, and the log names the file. Paths under
  `node_modules`, `site-packages` and `reaper.ignored_untracked_dirs` are not
  checked.
- ci: the step that requires the private redaction secret is skipped on a
  fork, where the gate runs the public patterns only.

### Fixed

- render: only files that carry the render marker are deleted, and a missing
  source directory exits 2 before anything is written. A hand-made skill or
  agent in a rendered directory used to be pruned as stale.
- install: `--uninstall` removes the paths its manifest lists, their compiled
  files and the directories that leaves empty. It used to sweep `__pycache__`
  and empty directories under the whole prefix, which with `--prefix "$HOME"`
  meant the home directory.
- reap: `reaper.roots`, `reaper.ignored_untracked_dirs` and
  `reaper.ignored_untracked_prefixes` must be lists of non-empty strings, or
  reap exits 2 before any scan. A string was read character by character, and
  an empty prefix marked every untracked file as noise, so a tree holding
  real work could be removed.
- reap: the tree is judged again after the kill and grace wait, right before
  removal. A file written during the wait keeps the tree.
- doctor: `--heal` fails closed on its own state. When `heal-stamps.json` or
  `holds.json` does not parse, is not an object or holds a non-numeric stamp,
  the run kickstarts nothing and releases no hold, moves the file aside as
  `<name>.corrupt-<timestamp>` and raises a failing `heal-state` finding. It
  used to load as empty, which re-armed every cooldown.
- tests: the suite sets its own `HOME`, state and config directories, so a
  run never reads or writes the real ones.

## [0.10.0] - 2026-11-19

### Added

- plugin: `/rigops:week` ends by listing proposed changes: repeated
  corrections from `rigops mine`, backlog lines added since the baseline row,
  and the newest report matching the new `ledger.week_reports` key. Nothing
  is applied without a yes, and each applied change gets a ledger note.
- reap: a repository left with more linked worktrees than the new
  `reaper.max_worktrees` (default 5, `0` for off) is flagged in the report,
  the JSON and the log line. It is a report only; nothing extra is removed.
- install: `--jobs` also ships a janitor job (weekly, Sunday 10:00) and a
  reap job (daily, 08:30), both running `--apply`. They delete on a schedule,
  so a bare first install does not place them, and a bare re-run keeps the ones
  the manifest recorded.
- install: a job that another enabled LaunchAgent already runs is skipped and
  the plist that runs it is named. A copy this install placed earlier is booted
  out and dropped from the manifest, like a job `--jobs` leaves out.

### Changed

- registry: an item missing a required field exits naming the item and every
  missing or blank field, where only `id` was checked before. Presence only;
  `last_verified` is not parsed.
- gate: with no `RIGOPS_REDACTION_PATTERNS_B64`, both default private pattern
  files load, as in CI, and `RIGOPS_REDACTION_PATTERNS` takes a
  colon-separated list. A listed file that is missing exits 2; the two
  defaults stay optional and warn.
- gate: a hit prints where it is (file and line, or commit, part and layer
  rule) and never the matched text. A tag hit prints the tag object sha, and a
  tracked path that matches prints its `git ls-files` entry number.
- gate: `--history` also scans committer name and email and every tag, name,
  tagger and message, and the tree scan covers tracked file paths.
- mine: redaction layers load as the gate loads them, so a colon list, the
  base64 layer and the default files behave the same in both.

### Removed

- config: `config/config.schema.json` is gone. Nothing read it, it required
  nothing, and it lagged the code by about twenty keys. `docs/CONFIG.md` is
  the reference.

### Fixed

- reap: `--help` and usage errors no longer need a valid config, and the
  `--grace-days` help names the config key instead of a resolved number.
- tax, ledger diff, backlog lint, janitor: `--json` prints valid JSON on empty
  state, with the keys the populated payload has. Prose stays without `--json`.
- render: `--json` without `--check` is a usage error, exit 2.
- tax: a `--dir` that does not exist exits 2 with `error: --dir not found`, as
  eit does.
- reap: worktree status is read NUL-delimited, so a path with a space or a
  non-ASCII character stays dirty instead of reading clean and letting a merged
  branch go with uncommitted edits. A rename's source path is compared too, and
  a name that is not UTF-8 no longer aborts the run.
- reap: each worktree is judged again from its current record and session
  files before anything in it is signalled or removed. One that gained work or
  a session since the scan is kept with `verdict changed`.
- reap: when the process snapshot fails (`ps` or `lsof` times out, is missing,
  or lists nothing), the run is report-only: nothing is removed and no signal
  is sent. The failure goes to stderr, the log and a `process_observation_ok`
  JSON key. A liveness check that cannot be read counts as alive.
- reap: a stale-directory sweep only takes real directories that sit directly
  in the repository's own worktrees dir. A symlink there, or a worktrees dir
  that is itself a link, no longer makes the target's processes kill targets,
  and the sweep reads the current worktree list and sessions first.
- janitor: a directory ages by its newest content, not its own mtime, and
  `only_empty` removes it with `rmdir`, so a directory that gained a file is
  left in place and reported.
- janitor: a dry run charges the `max_delete` cap as `--apply` would, and a
  home base reached through a symlinked ancestor is refused.
- launchd: a hung job's process group keeps getting SIGKILL after its leader
  exits, so a worker that ignores SIGTERM no longer outlives the doctor's
  kill.
- launchd: the doctor plist is well-formed XML, so `cause.log_paths` finds
  the installed job's logs, and both job plists put the Homebrew prefixes first
  on `PATH`, so a scheduled run finds `rtk` and `jq`.
- doctor: a `heal-stamps` or `notified` state file holding a number, list or
  string no longer crashes the run.
- fixed tax: one test decides whether a rule loads in every session, so the
  ledger, the context card and the doctor budget count the same rules, and a
  rule file that is not UTF-8 counts toward the tax.
- gate: a missing public layer, or a layer with no rules, exits 2 instead of
  passing everything. So do an unreadable or undecodable layer (it exited 1,
  the "hits found" code), a match file that cannot be written, and a failing
  `git log` in `--history`, where grep's status had hidden it.
- gate: a message holding a NUL byte is scanned, a rule file with CRLF
  endings matches, a failed hit mapping in `--history` exits 2, an author hit
  prints once, a hit in a renamed file names the new path, and same-named
  layers get a position suffix such as `p.txt#2`.
- install: the manifest is written around each launchd job, so a failed
  bootstrap no longer leaves earlier jobs and the failing job's plist out of it.
  Removal boots a job out of both the `gui` and `user` domains.
- install: a `--jobs` run that leaves out an installed job unloads it and
  removes its plist, and `--no-jobs` or `--plugin-only` keeps the job records.
- install: `--uninstall` restores the `statusLine` the user had, or drops the
  key if there was none, after a backup. It keeps a symlinked `settings.json` a
  symlink, deletes a `settings.json` install created once it is empty, and
  finishes when the file cannot be read. A second prefix records the user's
  value, not the first prefix's script, and a settings backup is never
  overwritten.
- install: the manifest goes last in an uninstall, so a declined `--purge`
  keeps it, and the records the uninstall removed are dropped so the next bare
  install does not reschedule them. A plan says `would remove`, not `removed`.
- install: a re-install removes files the previous install recorded that
  this version no longer ships. An edited one is kept with a warning, and a
  file neither manifest lists is never touched.
- reap: a `reaper.max_worktrees` that is not a non-negative integer exits 2
  with an error naming the key, instead of a traceback.
- reap: `--dry-run` without `--apply` exits 2, the usage-error code every
  other command uses, instead of 64.
- doctor: a job with an `always-on` or `keepalive` cadence is no longer
  judged hung and killed once it outlives `max_runtime_h`.
- doctor, ledger: two runs writing the same state file at once both finish.
  Each write uses a temp file of its own instead of one fixed `.tmp` name.
- ledger: friction counts no longer stop at a transcript row holding bytes
  that are not UTF-8.
- tax, eit, rebuilds: a transcript row holding bytes that are not UTF-8 no
  longer stops the run.
- doctor, context card: a path beside the home directory that only shares its
  name prefix, like `/Users/alice2` for home `/Users/alice`, is no longer
  shown as `~2`.
- tools: `memory-path-sweep` exempts a macOS temp path under
  `/private/var/folders` as well as `/var/folders`.

## [0.9.0] - 2026-11-17

### Added

- doctor: built-in lever rules watch turn-1 context (overall and per
  `ledger.watch_projects` group), EIT per turn, cache hit rate, fixed tax,
  corrections and tool errors against the trailing weekly baseline, with no
  config. A configured rule replaces a built-in, `null` turns one off,
  `doctor.levers.defaults: false` drops them all, and `{group}` in a rule key
  expands over the watch groups. Each warning names the command that shows the
  cause. `tools/replay-levers.py` replays a ledger through the rules.
- tax: `rigops tax --starts` attributes session-start context to surface,
  system prompt and tool group, from the request shapes transcripts record;
  `--session ID` shows one start's largest tools. Ledger rows record
  `start_tools` and `start_tool_chars`, and a built-in lever rule watches the
  latter.
- tax: `rigops tax --dead` joins start-time tool schemas with tool-call counts
  over 30 days and ranks the tools and server groups that load but go unused
  by characters carried.
- eit: `rigops eit --rebuilds` finds main-thread turns that re-created a
  cached prefix and classes them as compaction, quick restart, idle resume or
  other, with the model, version and request-shape changes and entry types
  around each. Ledger rows record the EIT share per class, and a built-in lever
  rule watches the total.
- ledger: `rigops ledger diff` lists commits that touched always-loaded config
  in the repos under `ledger.derive_interventions`, tagged as derived, beside
  the manual notes.
- ledger: rows record `main_default_model_pct`, the main thread's EIT share on
  the model settings name as default, and a built-in lever floor of 50% warns
  when sessions run on something else.
- eit: `rigops eit --by group` splits EIT over the `ledger.watch_projects`
  groups, with unmatched turns under `other`.

- eit: `rigops eit --by surface` splits usage over desktop, cli and headless
  sessions, `--by day` lists the last N local days in order, and every group
  reports an input-equivalent cost split into cache reads, cache writes,
  output and input, with output at 5x and 1-hour cache writes at 2x. Ledger
  rows record `cost_by_surface` and the summary line prints each surface at
  1% or more.
- ledger: a built-in `caveman` source records proxy requests and caveman's own
  saved-token estimate, shown on the summary line when `caveman` is on PATH.
- mine: `rigops mine --dry-run` reports the corrections that repeat across
  sessions over a window (`--since`, default 90d). Corrections group as
  complete-linkage cliques, so A~B and B~C never unite A with C, and
  `--min-sessions 1` lists the single ones instead of dropping them. Dry-run
  is the only mode. Paths, amounts, domains, ids and addresses in the report
  are masked, and broken redaction rules are counted and reported.
- doctor: `cause_policy` (`off`, `shadow` or `on`, default `off`) classifies
  each failing job from the tail of its plist log as auth, quota, network,
  deterministic or unknown. `shadow` changes nothing and writes what `on`
  would do to `events.jsonl`; `on` holds auth, quota and network failures
  instead of kicking them and never kicks a deterministic one.
  Exit 0 from `cause_probe_command` releases one kick, and a network hold asks
  it on every run.
- doctor: registry health evidence takes glob patterns. A glob picks the
  newest match; one with no match is no evidence, so the row reads unknown
  instead of healthy.
- doctor: a memory store lint warns on index pointers with no note, unindexed
  notes and an index past its line or byte cap. Wikilinks without a note stay
  allowed and are not counted.
- doctor: flags agents whose prose claims read-only while their tool grants
  allow edits.
- render: rig workflows are copied into the workflows dir. The directory
  stays unmanaged, so a reapply never prunes workflows the harness saves
  there itself.
- render: an agent's `effort` passes through to the rendered frontmatter, so
  an agent can pin its own reasoning effort. Tools and effort are validated
  at render time and the roster gains an Effort column.
- realm: trusted realms resolve for watermarks and probes. A realm is the dir
  behind a realm link that sits at a non-personal registry root. Memory
  watermarks for a realm's projects go to that realm's backlog, or stay
  unrouted when it has none, and never fall back to the personal backlog.
- janitor: a truncate rule archives the head it drops to a dated sibling, so a
  log can be bounded without losing history on the first cut; a delete rule
  ages the siblings out.
- redaction: the gate adds shape rules for tax ids, IBANs, phone numbers and
  street addresses, word-bounded so hashes, uuids and versions stay clear.
- tools: `tools/memory-path-sweep.py` counts dead absolute paths across memory
  notes, archives included. The default mode classes other-host, ephemeral,
  cut-name and template paths separately and never touches token or env
  paths; `--no-exempt` and `--plain` give comparable baselines.

### Changed

- doctor: `notify_command` runs for a finding not yet sent, or one last sent
  24 hours ago or more. A failure that flaps inside 6 hours is the same
  finding. A job the doctor kicked in that run does not page, once per key per
  7 days; kills always page, and at most 2 other pages go out per local day.
  Sent keys live in `doctor/notified.json`, and `tools/replay-notify.py`
  replays an events log through the rules.
- doctor: jobs sharing a launchd label get one kick per run, and a custom
  check that times out is a warning.

### Fixed

- ledger: `corrections` counted Spanish questions and statements that open
  with "no" as corrections and missed Spanish rebukes; it now applies the
  Spanish rule `rigops mine` already keeps.
- eit: `--dir` naming one project directory read only its subagent files and
  labelled them by session; it now reads every session file under the
  project's own label.
- doctor: the summary line printed `OK` while custom checks or config checks
  failed; it now counts failing checks and failing config findings beside
  failing jobs, and a `red for:` line shows how long each has been failing,
  from a `since` the gates record carries between runs.
- retrieval: an explicit search from inside a repo also runs the loose query
  restricted to that repo and ranks the merged pool by score, so a repo
  document that holds only some of the question's words reaches the ranking.
  Prefetch is unchanged.
- realm: trusted mounts match by canonical path, so a symlinked start dir or
  mount resolves and a relative registry path never trusts a dir by cwd. A
  missing realm registry fails closed.
- janitor: watermarks stay unrouted when the registry is unreadable, and the
  janitor reports that as an error; routing them to the personal backlog
  would file client findings there.
- install: a bare re-install keeps the previous manifest's job set, so a job
  dropped on purpose no longer comes back with the next `--apply`. First
  installs and manifests without jobs still install every job.
- doctor: a corrupt stamp in a state file (NaN, infinite, in the future or a
  huge integer) counts as no stamp.

## [0.8.0] - 2026-10-04

### Added

- doctor: `check_mcp` flags every stdio MCP server reachable from the main
  CLI's config -- `~/.claude.json` (user and project scope), `settings.json`,
  `.mcp.json` and every enabled plugin's `.mcp.json` or inline manifest. A
  stdio server spawns one process per live session and the desktop app never
  reaps an idle one; `doctor.mcp.stdio_allow` names servers that stay stdio on
  purpose.
- card: `rigops card` prints a short session-start card for the working
  directory: the realm and prefetch scopes in force, one line per scope from the
  registry's `scope_notes`, a stale line only when a gate the doctor recorded has
  tripped and is visible to that realm, and a budget line only when the estimated
  preload exceeds `context.preload.budget_tokens`. `--hook` reads the
  SessionStart payload and never fails the session. The plugin's `card.sh`
  runs it at session start. The registry's optional `needs` map adds up to 15
  `- need <need>: <route>` lines, the cwd realm's entries then `mixed`'s.
- nudge: `rigops nudge` injects prompt-time context under one token budget:
  the `say` line of every pattern in a `nudges.json` beside the registry that
  matches the prompt (at most once per `repeat_after` prompts in a session),
  then the realm-scoped prefetch with whatever budget remains. Silent when
  nothing matches. The plugin's `ctx-nudge.sh` calls it on every prompt.
- doctor: a fleet run records the gates it found tripped (jobs, custom checks,
  config findings) in `doctor/gates.json` under the local state directory,
  custom checks may carry a `realm`, and a failing check's first stdout line
  becomes its detail.

### Changed

- retrieval: prefetch returns a row only when it clears `min_score` (default now
  -14), matches at least `min_terms` distinct prompt words (2), and matches at
  least `min_head_terms` of them in its title, section, answers or path (1).
  Rows under `memory/archive/` are left to explicit search. Replaying real
  coding prompts, the prefetch had fired on nine turns in ten with fewer than
  half its rows relevant.
- doctor: the pointer check reads the vault's `AGENTS.md` and `playbooks/*.md`
  by default, and ignores `YYYY` date templates as placeholders. It also builds
  its launchd label pattern from `doctor.label_prefix`: `com.` and `local.`
  always count, and so does each configured prefix that ends in a dot when a
  hyphenated name follows (`user.sync-job`, not `user.email` in a code sample).

### Fixed

- ledger: `rigops ledger write` re-checks the date under an exclusive lock
  after its transcript scan, so two overlapping writers can no longer both
  append a row for the same week; the later one refuses, or replaces the row
  with `--force`. It had only checked before a scan that can run for minutes.
- doctor: the rtk check runs the binary named by `doctor.rtk.path` when set.
  The scheduled doctor runs under launchd's minimal `PATH`, which misses a
  Homebrew rtk, so every scheduled run reported rtk missing while an
  interactive `rigops doctor` passed.
- render: `rigops render` leaves a regular file that already holds the
  rendered bytes untouched, still applies its mode, and prints `wrote` only
  for real writes. Rewriting every target bumped each mtime, so a no-op
  render tripped any check comparing a run time against config mtimes.
- render: `rigops render` keeps a target it just wrote over a symlink in a
  managed directory. The stale pass matched files against the symlink's
  destination instead of the target path, so it deleted the fresh file and
  `rigops render all --check` reported it missing until the next render.
- doctor: a notify command that exits non-zero is recorded in `events.jsonl`
  as `notify command exited N`. Only a timeout or a failure to start was
  recorded, so a notifier that ran and failed (command not found, a missing
  dependency) left no trace and alerts stopped without any signal.
- render: `rigops render` and `--check` leave alone the type files the
  function-hook engine writes into a plugin directory each time it loads the
  plugin: everything under `types/` in the plugin manifest directory (the one
  holding `plugin.json`), and a `tsconfig.json` beside that directory when the
  source tree has none. Both were reported as stale and deleted, so a
  doctor-gated commit blocked until the next render removed them, and the next
  plugin load wrote them again.

## [0.7.0] - 2026-09-16

### Added

- doctor: a `levers` config check that reads `ledger.jsonl` and warns when a
  lever configured under `doctor.levers.rules` breaks its limit (`max`) or moves
  past a band around the median of earlier weekly rows (`rise_pct`, `drop_pct`).
  Findings carry a new `warn` severity: printed under `warnings`, never a
  nonzero exit, so a regression in last week's sessions cannot block a commit.
  A missing, stale or malformed ledger is a warning, never a crash.
- ledger: `rigops ledger note --accept LEVER` records a deliberate change, so
  doctor stops warning about that lever's current level.

- ledger: a `text/prompt` column, visible main-thread text characters per human
  prompt, as the prose-verbosity lever. `out/turn` counts thinking and tool-call
  arguments as well as text, so it moves with effort level and batching and no
  longer says anything about verbosity on its own; its description now says so.

- retrieval: a document may declare what it answers, as `answers: ...` in
  frontmatter, in an HTML comment or in a leading line comment. The value is
  indexed into its own column and ranks above a passing mention of the same
  words, so a question phrased in a reader's vocabulary reaches the document
  written in the author's. A document that declares nothing is unchanged.

- retrieval: a `rigops.retrieval` package and `rigops retrieval` command. One
  section-granular FTS5 index over every tree a roots registry claims, each row
  tagged at index time with the realm that owns it, its store, its repository,
  its heading, its start line and its `verified` date. `search` ranks sections
  under a token budget and a scope filter; `prefetch` derives realm and scopes
  from the working directory, never widens, and stays silent below a score
  threshold; `roots` explains what a directory may read; `probe` scores a
  labelled question suite as precision at 3 per realm, with negative probes
  asserting that no row crosses a realm; `stats` reports query latency, returned
  tokens, prefetch silence and how often a query is followed by a raw scan of an
  already indexed tree. Every query appends a row to `retrieval.jsonl` under the
  state directory. `build` and `update` walk only the subtrees an include
  pattern can match, so a large repository contributing two files costs two
  files' worth of work.
- doctor: `check_realms` reports a registry that defines a root with no realm, a
  working directory granted a scope its realm cannot produce, or a root that
  matches nothing on disk, and an index that is missing, stale or holds a realm
  or scope the registry does not define.

### Changed

- doctor: memory notes are a pointer source. `~/.claude/projects/*/memory/*.md`
  joins the default sources, held to the path rule alone and only for paths
  under the new `doctor.pointers.memory_roots` (the rig's own trees by default).
  A note is recalled and acted on, so a dead script or plan path in one misleads
  like a dead rule; it is also a dated record, so another host's filesystem and a
  label, model id, plugin, agent, skill or server it names are left alone.

## [0.6.0] - 2026-09-16

### Added

- doctor: `--staged` (with `--config-only`) judges the commit instead of the
  tree. The checks read the staged content of every staged file through a
  content overlay in `rigops.core`, and only findings about the files the
  commit touches are reported. As a pre-commit hook the unscoped run failed
  every commit while any unrelated edit sat in the working tree, and judged a
  staged fix on the unstaged copy of the same file; the unscoped run still
  answers the other question, whether the live configuration is sound.
- eval: a `rigops.eval` package and `rigops eval` command that gates prompt
  and model changes on a versioned case suite, run against any
  OpenAI-compatible endpoint. A case is one JSON file: a prompt plus
  `contains`, `not_contains`, `regex`, `not_regex`, `json` and `json_keys`
  assertions. `run` scores pass rate and p50/p95 latency per group and appends
  one row per run to `eval.jsonl`; `diff` compares two runs on the cases they
  share unchanged and exits 1 when any case that passed in the base run stops
  passing, or, with `--latency-tolerance`, when a group's p95 grows past the
  tolerance. It exits 2 rather than 0 when the comparison cannot be trusted: a
  baseline case that errored, or a passing case edited or deleted since. `list`
  prints the run history. A seeded demo suite ships under `examples/eval/`.

### Changed

- doctor: `check_budget` measures the instruction file of the largest
  repository in `<render.source>/registry/roots.json` too. A session pays for
  one project file on top of everything the instruction tree authors, so the
  ceiling used to guard a fraction of the surface and call it the whole.
- doctor: the module line cap is a repository rule, judging every module under
  the package root rather than only those inside a subpackage. The
  sibling-import rule stays a package rule: the flat modules are the layer
  `core` wraps. `check_imports.LINE_ALLOWANCES` records the two flat modules
  that predate the cap at the size they were on the day it became a repository
  rule -- they may shrink, never grow -- instead of leaving them advertising a
  limit they are twice over.
- doctor: a plugin id that is neither enabled nor installed is a finding
  rather than a silent skip, so a retired plugin cannot keep being
  recommended. The id pattern now requires a marketplace that starts with a
  letter and rejects dist tags, scoped packages, email addresses and ssh
  remotes, none of which are plugin ids and all of which share their shape.
- doctor: a configured root that does not exist is reported rather than
  disabling its check silently -- `doctor.plans.dir` and the pointer check's
  `skill_roots`/`agent_roots`, matching what the source list already did. A
  default root that is absent stays quiet: not every rig has the layout.
- doctor: the pointer check no longer ignores the transcripts directory
  wholesale. Only session transcripts are skipped, matched by shape (a
  uuid-named `.jsonl` file or its sidecar directory), so a pointer into the
  memory store beside them is verified like any other.

### Fixed

- doctor: `check_rtk` runs only when `doctor.rtk.version` pins a version. It
  used to demand one specific rtk release on every host, so the install smoke
  test, and CI with it, failed wherever rtk was not installed.
- render: an agent source with no tool class list renders no `tools:` line at
  all. It used to render an empty one, which reads as "no tools" rather than
  the "every tool" the omission means.

### Removed

- plugin: the skill-forcing gate hook (`skill-gate.sh`, its example config and
  its table tests) no longer ships with the plugin, and neither does the
  `RIGOPS_SKILL_GATES` variable. Which workflow a prompt must be routed
  through is rig policy, so the engine belongs in the operator's own
  `UserPromptSubmit` dispatcher, where the `rg -r`/`-rn`/`-rl` guard went in
  0.5.0. `patterns/scope-gated-hooks.md` keeps the pattern itself.

## [0.5.0] - 2026-09-09

### Added

- render: a `rigops.render` package and `rigops render` command that renders a
  single source tree onto every surface that consumes it: `claude` (CLAUDE.md,
  rules, agents, skills into `~/.claude`), `codex` (a trimmed AGENTS.md digest
  and per-agent TOML into `~/.codex`), `local` (the law and voice sections into
  `~/.config/ai-agent/system-prompt.md`), `agents` (a generated agent roster at
  `~/.claude/references/agents.md`), and `repos` (a fixed AGENTS.md pointer
  into every registered repo). `--check` reports drift without writing; `all`
  renders every target in one pass.
- doctor: `check_render` runs `rigops render all --check` and turns every
  drifted or stale path into a finding; `check_rtk` pins the token-reduction
  proxy to a configured version and flags a missing install or a mismatch.

### Removed

- plugin: the `rg -r`/`-rn`/`-rl` guard hook is no longer shipped with the
  plugin. It now lives in the user's own `PreToolUse` dispatcher.

## [0.4.0] - 2026-09-08

### Added

- doctor: a `rigops/doctor/` package of config checks, one module per check,
  discovered by naming convention (`check_*.py`). Each module imports
  `rigops.core` and nothing else from the package, and `check_imports` fails the
  run when a module reaches for a sibling or grows past its line cap.
- doctor: `check_pointers` extracts every path, agent, skill, plugin id, MCP
  server, launchd label and model id from the instruction surface (CLAUDE.md,
  rules, references, skills, agents, settings.json, the vault entry points and
  personal-repo CLAUDE.md files) and asserts each one resolves against the
  filesystem, `enabledPlugins`, `installed_plugins.json` and `launchctl list`.
  Prose cannot be type-checked, so a pointer to something deleted is the one
  defect class that rots silently; this makes it a build failure.
- doctor: `check_budget` caps the always-on instruction surface, meaning
  CLAUDE.md plus the rules that carry no `paths:` frontmatter plus the memory
  index, measured as bytes over four. Ceiling is `doctor.budget.always_on_tokens`.
- doctor: `check_plans` lints plan filenames, frontmatter and archive placement
  against the grammar the plans directory documents.
- doctor: `--config-only`, `--no-config` and `--check NAME` flags. Findings print
  in the backlog line grammar with a stable id derived from the defect, so a run
  can be deduplicated against an existing backlog. A finding exits nonzero
  everywhere except under `--heal`, the unattended supervisor path whose own
  registry row is judged by that exit code.
- core: a `rigops/core/` package holding the shared config, state and `Finding`
  primitives, the single import hop the modular packages are allowed.

## [0.3.2] - 2026-09-07

### Fixed

- reap: `discover_repos` no longer aborts a whole `--root` scan when one
  directory under it cannot be read. The `.git` probe raises EACCES on
  Linux where macOS answers False, so a single unreadable directory ended
  a nightly sweep of the tree.

## [0.3.1] - 2026-09-07

### Added

- CLI: `rigops version` (and `rigops --version`) prints the installed
  version, so a report can name the copy it came from.
- reap: the run summary carries `listing_skipped`, the repositories whose
  worktree listing the deadline cut short. `deadline_skipped` counts
  worktrees, so it read 0 when none were ever enumerated.

### Changed

- The install smoke test runs as part of `make check`. It is hermetic --
  a throwaway `HOME`, `--no-jobs`, no network -- and adds about 14 s.
  `make smoke-launchd` stays manual: it loads real launchd jobs.

### Fixed

- reap: the worktree size probe is capped at what is left of the run
  deadline instead of a fixed 120 s, the last call in a repository scan
  that could carry a run past its deadline. A budget too thin to spend
  leaves the size at 0 and marks the repository timed out.
- janitor: the `max_files ignored` warning is printed once per watermark
  instead of once per matched file.
- ledger: `diff` no longer lets the per-model share lifted out of
  `eit_pct_by_model` overwrite a top-level `<model>_pct`, matching the
  precedence the cave score lift already had.
- tests: `tests/__init__.py` makes `python3 -m unittest tests.<module>`
  work alongside `unittest discover`.

## [0.3.0] - 2026-09-06

### Added

- reap: `--repo` is repeatable and resolved paths are deduped, so one run
  can scan several checkouts and a checkout named twice is scanned once.
  Discovery now accepts a `.git` directory one or two levels below the
  root, not only `root/<group>/<repo>`.
- reap: the run summary carries `deadline_skipped`, the worktrees a spent
  budget left unjudged.
- ledger: `diff` lifts the per-model shares and the cave score out of the
  nested source payloads, so the Opus share is visible again. rtk counters
  are all-time snapshots and stay out of the diff.
- janitor: a watermark whose glob matches a single file is judged by
  `max_kb` instead of being skipped. `max_files` against a file is a
  configuration error and says so on stderr.
- doctor: the events log and `--json` carry `stale_count` beside
  `fail_count`, so report-only stale rows stay countable without
  opening the report. Staleness still never triggers the notify
  command.

### Changed

- doctor: a completed run exits 0. Fleet health flows through the report,
  the notify command, the events log and `--json`; nonzero is left to an
  unreadable registry or a bad argument. A red job elsewhere in the fleet
  no longer made the doctor kickstart itself.
- doctor: an item with no launchd label and no evidence collapses into one
  footer line under the table. The JSON payload still lists every job.

### Fixed

- reap: the run deadline is enforced inside each repository scan. The
  worktree listing, every per-worktree git call, and merge-target and
  default-branch resolution take what is left of the budget; worktrees
  with nothing left are reported as deadline skips rather than judged.
  Nightly runs no longer finish hours past a 3600 s deadline.
- doctor: an item whose launchd label does not resolve is judged by
  evidence age. Unknown is reserved for an item with neither a label nor
  evidence.
- doctor: interval cadences are tested before the on-demand pattern, and
  monthly and quarterly are understood, so "manual, expected at least
  monthly" is staleness-checked.
- doctor: a stale item with no label reports no action, since the heal
  loop skips those and nothing would act on a kickstart.
- janitor: a tripped single-file watermark reports one file, not zero.
- reap tests: every case redirects the state directory and the config path
  into a temporary directory, so a run can no longer append fake kill and
  overflow lines to the operator's reaper log.

## [0.2.0] - 2026-08-27

### Added

- Ledger friction columns: `denials`, `denials_headless`, `corrections`,
  `tier3_breaches`, `tool_err_per_100`, computed from user-role transcript
  rows each `ledger write`. Historical rows render `-`. New config key
  `friction.headless_projects` scopes the headless split.
- skill-gate: each gate now fires at most once per session (marker files
  under the state dir, 7-day GC). `RIGOPS_SKILL_GATE_NO_DEDUPE=1` restores
  the old every-prompt behavior.

### Fixed

- reap: git subprocesses run in their own process group and are SIGKILLed
  group-wide on timeout, so a hung remote can no longer stall a run for
  hours past the deadline. The fetch and worktree-list timeouts are also
  clamped to the remaining run budget. Deeper local git calls are not yet
  deadline-clamped; worst-case overrun is one repo scan.

## [0.1.0] - 2026-08-24

Initial release.

### Added

- Measure, intervene, diff loop: `rigops eit` and `rigops ledger` weekly
  rollups, with `ledger note` to record an intervention and `ledger diff` to
  compare the weeks around it.
- Context tax loop: `rigops tax` tracks the config-regrowth series so
  always-loaded context earns its keep.
- Fleet doctor loop: `rigops doctor` reports on registered automation jobs,
  report-only by default with `--heal` as an explicit opt-in.
- Hygiene loop: `rigops reap` for stale worktrees and processes, a
  rules-driven janitor for state directories, and a linted backlog for
  deferred findings.
- Ledger source adapters for `rtk`, `ccusage`, and custom commands or JSON
  files, annotating ledger rows without ever breaking a write.
- Headless auth probe for unattended rigs; ships disabled and off the
  default schedules.
- Claude Code plugin: five commands (doctor, ledger, tax, backlog, week),
  two skills (ops-loop, fleet-triage), three hooks (skill gate, context
  nudge, rg flag guard), and an EIT statusline.
- `install.sh` installer that prints its plan by default and only writes
  with `--apply`, plus launchd job templates for macOS and a cron example
  for Linux.
- Redaction gate over the working tree and full history, shellcheck, ruff,
  unit tests, hook table tests, plugin manifest validation, and fresh-HOME
  smoke tests wired into `make check` and CI.
