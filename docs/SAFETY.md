# Safety

What each rigops command can destroy, what's opt-in, and the caps that bound it.

## Defaults and caps

| Command | Default | Destructive opt-in | Caps |
|---|---|---|---|
| `rigops doctor` | Report-only: judges and prints, never kills or kickstarts. Custom checks and the notify command still run their configured commands regardless. | `--heal` applies every judged `kill`/`kickstart` from that run. `--exit-zero` makes a failing finding exit 0; the scheduled job always passes it. | Kill only fires on a job judged `hung` (live past `max_runtime_h`, not counting time asleep) and never on the doctor's own process tree; `heal_cooldown_h` (default 12h) turns a repeat kickstart of the same job id into a notify, and never holds back the kill of a hung job. |
| `rigops reap` | Read-only report. | `--apply` performs removals. `--dry-run` (only meaningful together with `--apply`) prints the exact git commands instead of running them. The opt-in scheduled `reap` job (`rigops jobs install --jobs reap`, daily 08:30) runs with `--apply`, so it removes on schedule. | Removing a tree signals no process. Removal is fail-closed: any live process under a to-be-removed tree blocks that removal, and `--apply` prints its pid. Each tree is re-judged from its current git record and sessions before it is removed, so one that turned dirty, locked or in use since the scan, or was detached onto a commit that neither the target nor a remote-tracking ref holds, is kept, and so is one the run deadline leaves no time to re-judge. Unregistered dirs under `.claude/worktrees` are judged stale against the registry and sessions as they stand at the sweep, never the scan's. If the `ps` or `lsof` snapshot fails, the run signals and removes nothing and says so on stderr. `--selftest` exercises the kill module against disposable throwaway processes, never your rig. The experimental opt-in `reap-procs` job (`rigops jobs install --jobs reap-procs`, every 15 minutes) runs `reap --procs-only --apply`: it signals only stale dev servers (see the kill rules below) and, with the orphan sweep on, orphan daemons, and nothing unless `reaper.dev_server_sweep` or `reaper.orphan_sweep` is `true`. `max_kills_per_tree` (default 20) caps the orphan sweep and each dev-server tree: more matched processes than that and nothing there is signalled. |
| `rigops janitor` | Dry-run: reports every match, deletes/truncates nothing. | `--apply` performs the rules' actions. The opt-in scheduled `janitor` job (`rigops jobs install --jobs janitor`, Sunday 10:00) runs with `--apply`, so it deletes on schedule. | `janitor.max_delete` (default 200) - a rule whose match total would push the running delete count over the cap is skipped **whole**, never partially applied. `action: "command"` runs an arbitrary shell command under `--apply`, outside the path-safety gating and outside `max_delete` accounting - a janitor rule with `action: command` deserves the same scrutiny as code. |
| `rigops jobs` | Dry run: `install` and `uninstall` print a plan and touch nothing; `status` only reads. | `install --apply` writes the plists and loads them; `uninstall --apply` boots out and removes only the five `com.rigops.*` plists. `install --heal` lets the scheduled `doctor` heal. | `install` refuses when the `rigops` on `PATH` is not the running one or lives in an ephemeral runner's cache, so a plist never points at a program that disappears (see [INSTALL.md](INSTALL.md)). |
| `rigops authprobe` | Ships disabled (`authprobe.enabled: false`); running it reports "disabled" and does nothing else. | `authprobe.enabled: true` in config, or `--force` on the command line. | Runs under a scrubbed environment (`HOME`/`USER`/`PATH`/`SHELL`/`TERM` only, plus an optional injected token) - never inherits the calling shell's environment. |

`rigops reap` counts a branch as merged when it is an ancestor of the merge target, or when `git cherry` matches its commits, one by one or squashed into one, to target commits by patch-id, so a rebase or squash merge whose remote branch was deleted still counts. The check is offline and reads local refs only. Building the squash writes one unreferenced commit object per unmerged branch, which `git gc` collects; no ref, index or file changes. Patch-ids ignore whitespace, so a match is not byte-exact: removal takes the worktree, and the branch goes only through `git branch -d`, which accepts ancestry alone, so a squash- or rebase-merged branch and its commits outlive the worktree. A detached HEAD has no branch to keep, so its tree is removed only when the HEAD is reachable from the merge target or a remote-tracking ref, never on age or patch-id, and only under the same clean, unlocked and not-in-use guards.

`rigops reap` keeps a worktree that holds a gitignored file whose name matches `reaper.precious` (default `.env*`, `*.pem`, `*.key`, `*.p12`, `*.pfx`, `id_rsa`, `id_dsa`, `id_ecdsa`, `id_ed25519`) or an ignored nested git repository, because removing the tree would delete the only copy. The report, the dry run, the log and `--json` name the file, and the text names the `reaper.precious` key to change; an empty list makes no file name precious but keeps the nested-repository guard. Files under `node_modules` or `site-packages` are not checked; list a noisy directory in `reaper.ignored_untracked_dirs` to exclude it too.

`reaper.archive` (default `false`) is the one setting that lets reap remove a tree holding work found nowhere else, and only after that work has a copy: a snapshot commit of its uncommitted and untracked files on top of HEAD, a ref under `refs/rigops/reaped/` that keeps the snapshot and every local commit reachable, and a `0600` copy in the state directory of each precious file the primary checkout lacks or holds differently. It waits until the tree has gone `grace_days` without a commit, a checkout or an edit to a changed or untracked file; the index is not counted, because every `git status` rewrites it. Gitignored files other than precious ones, such as build output, go with the tree. A tree with an ignored nested repository is never archived, and any failure to snapshot, back up or write the ref keeps the tree. The refs stay until you delete them, and `git gc` keeps what they point at.

For a tree that will be removed, reap also lists the gitignored files that go with it, collapsed to top-level entries (`node_modules/` is one entry) with at most ten printed, and a real removal writes the same list to the reap log first. `--json` carries it as `ignored_files` on the worktree entry.

Known limits of that judgment. reap reads `git status`, the branch and the ignored files, and these cases fall outside what it sees:

- A submodule that `git status` shows as clean goes with the tree, and so does any commit in it that was never pushed.
- An edit that `git status` does not show, such as one to a file marked `skip-worktree`, goes with the tree.
- A worktree created a moment ago, with no commit of its own, counts as merged. If it is clean and no session or process is in it, it is removed.
- An untracked file under `dist/`, `node_modules/` or `.turbo/` counts as build output even when no `.gitignore` covers it. Change `reaper.ignored_untracked_dirs` to keep such a tree.

Config and registry are code. A custom check, notify command, probe, janitor `command` rule, `sources.custom` entry or `sources.ccusage.argv` runs with your rights, and the reaper kills and removes on the word of the config, so a config or registry file that group or others can write is refused with exit `2` before anything runs (`doctor` fleet runs and `--heal`, `janitor --apply`, `reap --apply`, `authprobe`, `ledger write` with `sources.custom` or a changed `sources.ccusage.argv`). Custom checks and janitor commands run in their own process group, killed whole on timeout. Janitor never truncates a file written in the last 60 seconds. An eval API key is only sent over https or to a loopback host. Janitor base containment is unchanged (it refuses `/`, `$HOME` and the parent of `$HOME`); the permission check is the guard against a config someone else can edit.

`doctor --heal` fails closed on its own state: if `heal-stamps.json` (or `holds.json`, when `cause_policy` reads it) is unreadable, not a JSON object, or holds a non-numeric stamp, the run kickstarts nothing and releases no hold, moves the file aside as `<name>.corrupt-<timestamp>`, and raises a failing finding. A run that cannot heal reports the finding and leaves the file where it is.

A doctor check that cannot measure fails closed too. A check module that fails to import, a check that crashes, an always-on file the `budget` check cannot read, or a scheduled job's plist the `jobs` check cannot read is an `error` finding: the run exits `2` and `--exit-zero` does not hide it. The other checks still run.

## State files

- The state directory is `0700`; a wider one is tightened on first use. So is `${XDG_STATE_HOME:-~/.local/state}/rigops`, which holds the doctor gate record and the hook's nudge state even when `RIGOPS_STATE_DIR` points elsewhere. Keep it on a local disk, because locking is `flock` and appends are `O_APPEND`.
- JSON state (`heal-stamps.json`, `holds.json`, `kicked.json`, `notified.json`, the nudge file, `report-latest.txt`) is written to a temp file and renamed, so a reader never sees half a file.
- A JSONL row is appended with one write, and a row over 1 MiB (`MAX_ROW_BYTES`, 1048576 bytes) is refused with exit `2` instead of being truncated or interleaved.
- Every JSONL row and every JSON state file carries an integer `version` (currently `1`). A row without one reads as version 0. The stamp files are `{"version": 1, "entries": {...}}`; the older flat object, and for `kicked.json` the older list, still read.
- Two writers never interleave: `rigops doctor` runs that write state (`--heal` or a fleet run) and `rigops reap --apply` (including `--procs-only`) each hold a lock, and a second run waits for the first. The full reap and `reap --procs-only --apply` share the `reap` lock, so two reaps never signal at the same time.
- Readers split by what they decide. Gates and writers are strict: a malformed or newer-version row, or an unreadable file, exits `2`. Reports (`ledger diff`, `ledger --show`, `tax --history`, `doctor` lever checks) skip rows they cannot read, print `skipped N ...` on stderr and exit `0`; `ledger diff` marks the comparison `incomplete`. An unreadable file is exit `2`, except in the `doctor` lever checks, which report it as a warning.
- Guard state fails closed: a newer-version stamp file, like a corrupt one, makes `doctor --heal` act on nothing and exit `2`, even with `--exit-zero`. `rigops reap --apply` refuses to remove anything when a live-session file is unreadable.

## Kill-path design

Two independent kill paths, same shape, different scope.

**`rigops doctor`** (`lib/rigops/launchd.py`, `terminate_process_group`) signals one job's processes: the pid launchd reports as running that job's label, everything started under it, and every member of a process group one of those leads:

- Signals nothing if `ps` cannot be read, if the pid's process-group id is `<= 1` or equals the doctor process's own group (self-protection, and a pgid of 0/1 can only be a lookup artifact here, never a real job's group), or if the job's processes include init, the doctor itself or one of its ancestors.
- Every signal goes to a single pid, never to a group. A child that moved to its own process group (as `timeout` does) is reached, and when the job's pid leads no group its unrelated siblings are left alone. A process that detached completely, reparented to init in a group of its own, is not found.
- SIGTERM, poll every 0.5s up to `kill_grace_s` (default 5s), then SIGKILL whatever is left. The process table is read again at each poll, so a child started meanwhile is included, and a process whose state cannot be read counts as alive.
- The heal log says `terminated` only when every process it found is gone; otherwise it names the pids still running.

**`rigops reap`** (`lib/rigops/reap_procs.py`, `kill_pids` / `_filter_killable` / `removal_blockers`) signals no process in order to remove a worktree. It signals only in the two opt-in sweeps below, a *set* of matched pids plus their full descendant closure:

- A process whose cwd or command line sits under a worktree is not signalled to clear the way. While one is alive the tree is kept: `reap --apply`, with or without `--dry-run`, prints `live process(es) block removal` with the pids. An own-uid process with no terminal is also listed in the kill preview as `SKIP-OWNED` and in `--json` (`owned` on the kill entry, reason `owned`), and a run with `--apply` writes a `SKIP-OWNED` line to the log. The same listing covers an unregistered directory under `.claude/worktrees`, where reap signals nothing either. The two sweeps are a separate path: they match processes under `reaper.roots`, and a worktree under a root is not exempt.
- That check has limits. `ps` and `lsof` are read once per run, so a process started in a tree after that is not seen. A command line is matched one word at a time, so under a path that holds a space a process is found by its cwd only. Where the locale is not UTF-8, as it often is under launchd or cron, `lsof` escapes non-ASCII bytes and a cwd under such a path is not matched.
- In a sweep, only own-uid, terminal-less (no controlling tty) pids are eligible - an interactive shell is never a target.
- A never-signal set (init, the reaper's own pid, and its full ancestor chain) is subtracted first.
- Every pid is re-verified against its original command-line snapshot immediately before a signal is sent, to dodge PID reuse between snapshot and signal.
- The orphan-daemon sweep (launchd-reparented `node_modules` daemons rooted under `reaper.roots`) is off unless `reaper.orphan_sweep` is `true`; with the default config reap signals no orphan.
- The dev-server sweep (`reap --procs-only`, experimental) is off unless `reaper.dev_server_sweep` is `true`. It takes the top-most process under `reaper.roots` (by cwd or a path in its command line), owned by the current user, whose command matches `reaper.dev_server_patterns` and that has run longer than `reaper.dev_server_min_age_s`, with its descendants. It keeps, as `SKIP-OWNED`, a server with a controlling terminal on itself, an ancestor or a descendant (`terminal`), and a server while any live agent session above it is active, that is not known to be idle longer than the same threshold (`session`); a session is idle only when its file says `"status": "idle"` and has not changed for longer than the threshold, and busy, waiting or an unreadable status counts as active. A live session process and its ancestors are never selected. Any other live parent does not protect a server. Protected trees and session processes are also exempt from the orphan sweep in `--procs-only`. Default patterns match only when the tool is the program being run, not when a command merely mentions it. A failed `ps` or `lsof` signals nothing and exits 0; `--apply` refuses a config writable by group or others, exits 2 on a session file it cannot read or interpret, exits 2 on a relative `reaper.roots` entry, and stops signalling at `RIGOPS_RUN_DEADLINE_S`. `max_kills_per_tree` and `kill_grace_s` apply per server tree.
- A matched-set size over `max_kills_per_tree` skips signalling entirely for that set, the whole orphan sweep or one dev-server tree - at that size the match itself isn't trusted, it isn't "be more careful."
- SIGTERM, wait `kill_grace_s`, SIGKILL survivors.
- `git worktree remove` fails closed: any pid under that tree still alive blocks the removal. The liveness check backing this gate treats "can't tell" as "alive."

## Example: janitor dry-run

```text
janitor dry-run
rule stale-session-spool [delete] matched=4 acted=0
  ~/.local/state/demo/spool/req-000.json
  ~/.local/state/demo/spool/req-001.json
  ~/.local/state/demo/spool/req-002.json
  ~/.local/state/demo/spool/req-003.json
rule cap-run-log [truncate] matched=1 acted=0
  ~/.local/state/demo/run.log
rule rolling-settings-backups [keep_newest_n] matched=2 acted=0
  ~/.claude/settings.json.backup.20260801
  ~/.claude/settings.json.backup.20260800
watermark memory-store ~/.claude/projects/demo-app/memory: files=70 kb=0 would-append
total deleted: 0 (files, directory contents included)
```

`matched` lists what the rule found; `acted=0` throughout because this is a dry-run. Re-run with `--apply` to actually delete, truncate, or prune.

## Redaction gate

`make check` runs `tools/redaction-gate.sh` over the working tree (file contents and paths), and - via `make gate-history` - the full git history: commit diffs, authors, committers, subjects, bodies, and tag names, taggers and messages, against public and private pattern layers. Every example output block in this repository's docs, README, or tests is generated on a throwaway sandbox `$HOME` from seeded demo data, or hand-authored from scratch - never captured from a real rig; see `CONTRIBUTING.md` for the process contributors follow.

## Scope of these guarantees

These are the guards the code actually enforces, described at the level the code enforces them - not a claim that any of this is foolproof against, say, a misconfigured registry pointing `health` at the wrong path, or a `janitor` rule whose `path` legitimately contains what you meant to keep. Read a plan, dry-run, or report before reaching for `--apply` or `--heal`.

## See also

- [REGISTRY.md](REGISTRY.md) - the judgment model that decides when `doctor` kills something.
- [INSTALL.md](INSTALL.md) - install, upgrade and uninstall in full.
- [CONFIG.md](CONFIG.md) - every cap's config key.
