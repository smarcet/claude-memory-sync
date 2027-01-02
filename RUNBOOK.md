# Claude Memory Sync · Operations runbook

[Español](RUNBOOK.es.md) · [README](README.md) · [Documented release](https://github.com/smarcet/claude-memory-sync/releases/tag/v1.3.7)

**Ubuntu and macOS · 1.3.7** · [Command reference](#command-reference)

[Upgrade](#upgrade) · [Active sessions](#sync-active-sessions) · [Projects without `origin`](#projects-without-origin) · [Diagnose a sync](#diagnose-sync-issues) · [Enable all rules](#upgrade-and-enable-all-rules) · [Bulk approval](#approve-decisions-across-projects) · [Sync everything](#sync-everything) · [Global rules](#global-rules) · [Review decisions](#review-decisions) · [Switch computers](#switch-computers) · [Install](#install) · [Enable sessions](#enable-sessions) · [Verify](#verify) · [Troubleshoot](#troubleshoot)

## Upgrade

Once per computer, finish pending transfers, close Claude and run this block in a terminal if you cloned the plugin to `~/git/claude-memory-sync`. Review any conflicting local Git changes before proceeding.

```bash
cd "$HOME/git/claude-memory-sync" &&
git switch main &&
git pull --ff-only origin main &&
bash install.sh --upgrade &&
memory-sync version &&
claude plugin list &&
memory-sync doctor
```

Look for `1.3.7` in both version checks. [Review the offline diagnostic](#diagnose-sync-issues) before restarting Claude. The upgrade keeps permissions, keys and settings. You can skip initial setup and project authorization.

To install 1.3.7 specifically, extract the [release ZIP](https://github.com/smarcet/claude-memory-sync/releases/download/v1.3.7/claude-memory-sync-1.3.7.zip) into a fresh directory and run the commands starting with `bash install.sh --upgrade` from the extracted plugin directory.

**Before restarting Claude**, preview the scope on **each** computer. Existing `--authorize-all` permissions can cover nested repositories and projects whose only remote has a different name from `origin`. Existing all-project session and learning permissions can cover them too.

```bash
memory-sync sync-all --dry-run
```

Check `projects[].checkout`, `skipped_details` and `errors`. To keep a project out, run `memory-sync exclude "$(git remote get-url origin)"` inside the checkout on each computer. Substitute the active remote name or use `memory-sync exclude local/tools` for a local ID. This [cancels its queued uploads](README.md#change-project-access).

Restart Claude once to load the new plugin. [Active session sync](#sync-active-sessions) then works with the existing hooks and grants. Leave Quality Layer and the age key as they are.

## Projects without origin

**Once per computer.** Start with an existing Git checkout under a configured root. If this is your first install, follow [Install](#install) first. The private memory clone still needs `origin`. No changes to the work project's Git remotes, Quality Layer or hooks are required.

Inside the work project, check the remote names and the ID the plugin will use. If `projects status` returns code `3`, check `reason` before continuing.

```bash
git remote
memory-sync projects status
```

| Remote names | Action |
| --- | --- |
| `origin`, alone or with others | Keep the current setup. The plugin uses `origin` by default. |
| One name other than `origin` | Check `project` and `authorized`. A valid network URL works automatically with existing grants. If needed, use `memory-sync allow "$(git remote get-url upstream)"`, substituting your remote name. |
| Several names without `origin` | Choose one explicitly. For example, run `memory-sync projects add "$HOME/git/app" --remote upstream`. |
| None | Register the checkout below. Without a registration, even `--authorize-all` skips it. |

**Two local projects.** Replace these paths with the Git root directories of the projects you want to share. This command authorizes project memory in both checkouts together. If either path fails, neither registration is saved. Existing exclusions apply. Registration uploads nothing and leaves session and learning settings unchanged. If either feature already covers all authorized projects, the next hook or sync can process the new project.

```bash
memory-sync projects add "$HOME/git/tools" "$HOME/git/personal/scanner" &&
memory-sync projects list &&
memory-sync sync-all --dry-run
```

Look for `local/tools` and `local/scanner` under `projects[].project`. For local IDs, `projects[].remote` is `null`. Check `skipped_details` and `errors`. Run `memory-sync sync-all` if the preview covers the expected projects. The usual [Quality Layer checks](#verify) still apply.

**Another computer, different folder.** Have the same work project available there. For a local checkout named `work-scanner` on the Mac, reuse the scanner's label as follows.

```bash
memory-sync projects add "$HOME/git/work-scanner" --local scanner &&
memory-sync projects status "$HOME/git/work-scanner"
```

Expect `project` to be `local/scanner` on both computers, with `remote` set to `null` and `authorized` set to `true`. Sync on the sender, then on the receiver. The plugin shares notes under `projects/local/scanner/memory/` and authorized encrypted sessions under `sessions/local/scanner/`. It leaves source code in each checkout.

Use different labels for unrelated projects. A label defaults to the directory name. Pick a label with `--local` for one checkout if needed. Use 1–64 lowercase ASCII letters, digits, underscores or hyphens, starting with a letter or digit. One main checkout per label is allowed on each computer. Its linked worktrees share the registration.

**Pause or change a registration.** Use `memory-sync exclude local/tools` on each computer to stop syncing that ID and `memory-sync allow local/tools` to restore permission.

**If a registered project stops syncing**, compare `memory-sync projects list` with `memory-sync projects status PATH`. Check whether someone replaced `.git`, added a remote to a local project, added `origin` alongside a pinned remote or changed the remote's identity.

Before using `memory-sync projects remove PATH` to forget the mapping, finish pending work. Removing a local ID cancels its queued jobs and can block a push with its [unpublished commits](README.md#security-and-troubleshooting). Automatic discovery can resume. Published data stays under its old ID. There is no automatic migration.

## Daily use

With 1.3.7 installed, keep Claude open and run this command in another terminal from any directory on Ubuntu or macOS.

```bash
memory-sync sync-all
```

**When switching computers**, [confirm the last response](#switch-computers) on the sender before running the command on the receiver. To continue, open the destination project and run `memory-sync sessions resume --latest`.

If you enabled sessions, `sync-all` can upload older encrypted conversations too. Use `memory-sync sync-all --memory-only` to sync just project notes.

**Check the result.** Look for `"ok": true` and `"dry_run": false`. A successful run can leave [active sessions](#sync-active-sessions) in the queue. For a complete transfer, check that `sessions_pending`, `sessions_deferred`, `sessions_unchecked` and `queued` in `summary` are zero. A positive `learning_pending` means [decisions await review](#approve-decisions-across-projects). [Read the details](#check-the-result).

## Sync active sessions

Keep working in Claude. To sync **one project**, open another terminal in that checkout with the same Claude profile. If [session sync](#enable-sessions) is already enabled and all its pending conversations are safe to share, run the following commands.

```bash
memory-sync sessions sync-all
memory-sync sessions status
```

For just one conversation, use `memory-sync sessions sync UUID` with its session ID. If you see both `changed: true` and `deferred: true`, the remote snapshot was updated and more data is queued. For every authorized project, use [the daily command](#daily-use).

- The plugin tries a local read up to three times if the file changes during the check. It encrypts complete, validated JSONL records through the last newline. If even the first record is unfinished, it cannot publish a snapshot yet.
- If the last line is unfinished or Claude adds more data during the transfer, the worker queues another pass. For example, `deferred: 1` with `failed: 0` means one session has a verified snapshot with more data to send. Look for the UUID in `deferred_sessions`. The project can still show `pending: 1` and `queued: 1` for that same conversation.
- Let the worker catch up. Run `memory-sync sessions status` after the response finishes. For a fully synced project, check `authorized: true`, no error and zero `pending`, `unknown` and `queued`. If a transfer holds the lock, check again once it completes. [Investigate errors](#troubleshoot) without deleting files or clearing the queue.

### When uploads run

| Transcript size | Automatic upload schedule |
| --- | --- |
| Up to 16 MiB | At the end of each response. |
| Over 16 MiB through 512 MiB | Two minutes after the latest response or four minutes after the first pending response, whichever comes first. Closing the session requests immediate processing. |
| Over 512 MiB | Exceeds the limit. Keep the original and start a new conversation for future work. |

Keep the source awake. The queue retries temporary failures after 15 seconds, doubling the delay up to 15 minutes. The next hook can restart the queue after a reboot. Hooks and the queue drive updates without a continuous file watcher.

## Approve decisions across projects

Use the computer and Claude profile where you captured the decisions. If you already have pending items, start at step 2 from any directory. The batch covers authorized projects with learning enabled. Multiple clones of the same remote share one review history.

**1. Optionally recover earlier decisions.** Inside an authorized checkout, run `memory-sync learning backfill --all --dry-run`. Check `added` and `failed`. To queue the results for review, run `memory-sync learning backfill --all`. This step reads local conversations and keeps candidates on your computer.

**2. Review without publishing.** Keep the list private. It includes decision text and checkout paths. The preview uses the existing local copy of the private repository and works offline.

```bash
memory-sync learning list --all
memory-sync learning approve-all --all --dry-run
```

Check `eligible` and `held` in `summary`. Preferences, competing decisions on one topic and manually edited files require individual review. A global rule needs permission for its filename and can affect every project. Manual approval also covers explicit global decisions when automatic global capture is off.

**3. Approve and publish.** If you agree with all eligible decisions, run the following block. The command evaluates the batch again. New candidates and remote changes can affect the result. The plugin publishes accepted decisions as **plaintext Markdown** even if you use encrypted sessions.

```bash
memory-sync learning approve-all --all
```

Check `approved`, `held` and `errors` in `summary`. Run `memory-sync learning list --all` again to see what remains. You can [handle an individual decision](#recover-earlier-decisions) without changing directories using `memory-sync learning approve ID --cwd "/path/to/project"`. Substitute the ID and checkout path from the list.

## If learning list returns an empty array

With `memory-sync learning list --all`, `[]` means the included projects on this computer have no decisions awaiting review or processing. Without `--all`, the list covers just the current project. The plugin checkout shows the plugin's own decisions. To investigate a specific project, enter its work directory.

```bash
memory-sync learning status
memory-sync learning history
```

- Verify that `project` matches your intended repository. `all_authorized_projects` describes the grant. The counters cover the current project.
- If `enabled` is `false`, choose a [capture mode](#enable-capture). If it is `true`, learning processes new turns from activation onward.
- To find earlier decisions across projects, follow [step 1 of bulk approval](#approve-decisions-across-projects).

## Sync everything

**If you upgraded from 1.3.0 or earlier, review grants before the first run.** With session sharing enabled, `sync-all` can upload older conversations you never reopened. To keep the previous scope, use `memory-sync sync-all --memory-only` in the terminal and in scripts.

1. [Upgrade](#upgrade) both computers. Use the usual Claude profile on each computer, including `CLAUDE_CONFIG_DIR` if set.
2. Check permissions and preview the inventory from any directory on the sending computer.

```bash
memory-sync version
memory-sync status
memory-sync rules status
memory-sync sync-all --dry-run
```

The preview records a local run summary, reports local counts and compares authorized sessions with the remote. Comparison can fetch Git objects and update caches. The preview skips uploads, queue changes, Markdown merge simulation and new decision scans. To check individual UUIDs, run `memory-sync sessions sync-all --dry-run` inside the work project.

If the scope is correct, run this command on the source. When it finishes, preview the scope on the receiving computer and repeat the command there. **Both computers can upload changes.**

```bash
memory-sync sync-all
```

- Exchanges notes in discovered, eligible projects under the configured roots. Skips the private destination and excluded projects.
- Syncs existing authorized rules in one shared pass, even with no eligible checkout. There is no need to add `rules sync`. Restart Claude to load newly received rules.
- Where learning is enabled, catches up on missed turns since activation. Accepted decisions travel with notes and rules. Pending decisions stay local. Use [backfill](#recover-earlier-decisions) to recover earlier decisions.
- Encrypts and uploads new or extended local sessions up to 512 MiB in authorized projects. Retries the queue for this device and profile, clearing only confirmed jobs. To resume a conversation, follow [Switch computers](#switch-computers).

### Check the result

The command returns one JSON object. Keep it private because it includes local paths. Check `ok`, `dry_run`, `memory_only` and the `summary` object.

| Fields in `summary` | What to check |
| --- | --- |
| `projects`, `unique_projects`, `skipped` | Included checkouts, distinct projects and skipped candidates. Look up the path and reason under `skipped_details`. |
| `sessions_local`, `sessions_shared` | Local sessions and extra references in other worktrees. Only the first number counts toward the total. |
| `sessions_ambiguous` | Session IDs backed by different files in the same project. These sessions stay local. |
| `memory_changes`, `rule_changes` | Counts include both directions. Zero may mean both copies already match. |
| `sessions_uploaded`, `sessions_pending`, `queued` | For a complete transfer, look for zero pending and zero queued. A session may count toward both. |
| `sessions_deferred` | Sessions with a verified snapshot and newer bytes queued for another pass. One session may count as both deferred and pending. |
| `sessions_unchecked` | Session-authorized checkouts whose comparison was incomplete. Inspect `errors` before relying on the pending count. |
| `learning_pending` | Review pending items with `memory-sync learning list --all`. Rerunning sync does not approve them. |
| `conflicts`, `errors` | Look for details in `global`, `projects` and `errors`. |

In the preview, inspect `global.local` and each project’s `memory.local` and `sessions.local` where available. If a step fails, zero counts may be incomplete.

Exit code `0` means the requested operation succeeded. A successful preview does not confirm an upload. Code `3` indicates errors, conflicts or incomplete work. Some changes may already have reached GitHub. Code `1` can indicate a setup issue. [Fix the cause](#troubleshoot) and rerun the command.

## Diagnose sync issues

**Did the last run upload anything?** On the sender, use the same Claude profile. Run these commands from any directory.

```bash
memory-sync doctor
memory-sync doctor --json --history 5
```

1. `doctor` checks this computer offline. Review configuration, the private clone, session key and tools, queue and rule protections. It leaves your data and hooks untouched. Exit code `3` means a current check failed. Warnings alone return `0`. [Verify Quality Layer](#verify) separately with a live review.
2. In the JSON, `last_sync` is the latest recorded `sync-all` run without `--dry-run`. A `null` value means there is no such run in the retained history. Check `ok`, `memory_only`, `summary.sessions_uploaded` and `errors`. Previews always show zero uploads. A real run can also show zero if the files already match.
3. To check one folder, find its `checkout` and `ref` under `projects`. Match that `ref` in `last_sync.projects` and read `sessions.uploaded` and `sessions.deferred`. The history reflects the end of that run. To compare authorized sessions with the remote now, use `memory-sync sync-all --dry-run`.

`--history N` accepts 1 to 50 and defaults to one. The local `history/` directory keeps the last 50 top-level `sync-all` runs per Claude profile, including previews. Records include UTC timestamps, counts, flags, hashed checkout references and error categories. Keep the JSON private because the current inventory includes project names and paths.

For failed operations, `memory-sync doctor --history 5` shows the checkout path when a current checkout matches the stored reference. This also works with 1.3.5 records. If the checkout moved or disappeared, the report keeps the reference. Local receipts still store only the reference. Keep the printed paths private. Run `memory-sync sessions status` in each affected checkout to check its current state.

When a tracking branch exists, `clone.ahead` and `clone.behind` in the JSON compare the private clone to its last fetched reference. GitHub may have changed since then.

**A repository is missing.** Look at `memory-sync status` for the configured roots and permissions. Discovery continues inside Git checkouts, so `~/git/team/api` can appear even if `~/git/team` has its own `.git`. It skips symlinks, hidden directories, `vendor`, `node_modules` and the private clone. Check `missing_roots` and `skipped` in `doctor --json`, or `skipped_details` and `errors` in the preview. In the project directory, verify its Git identity and the current checkout.

```bash
git remote
memory-sync projects status
git worktree list
memory-sync sessions status
```

**The same project appears twice.** Check `checkout` in both rows. If `app` and `app-fix` share three transcript files, the batch reports two checkouts, one project, `sessions_local: 3` and `sessions_shared: 3`. Those are three conversations. The batch counts each file under `sessions.local` in one checkout and the additional reference under `sessions.shared` in the other. A fourth file visible only in `app-fix` still counts. Avoid adding the two individual `sessions status` totals. Projects with similar names but different project IDs stay separate.

## Upgrade and enable all rules

**Once on Ubuntu, then on the Mac.** If you already installed the plugin and cloned it to `~/git/claude-memory-sync`, finish pending transfers and close Claude on both computers. The last command syncs rules immediately in both directions. Use it only if you can share the rules in plaintext and trust everyone with write access to the private repository.

To preview first or keep files private, [upgrade without enabling](#upgrade) and follow the [global rules steps](#global-rules).

```bash
cd "$HOME/git/claude-memory-sync" &&
git switch main &&
git pull --ff-only origin main &&
bash install.sh --upgrade &&
memory-sync version &&
memory-sync rules allow-all
```

Look for `1.3.7`, `"allow_all": true` and `"conflicts": []`. Check `protected` for Quality Layer rules left alone and `skipped` for other omissions. [Verify what reached GitHub](#check-what-reached-github). If the Mac had rules of its own, run `memory-sync rules sync` on Ubuntu to receive them immediately. Restart Claude.

**Already on 1.3.3 or later?** Just run `memory-sync rules allow-all` once per computer and Claude profile. New rules are picked up on the next sync without individual approvals.

## Global rules

**To enable all eligible rules once per computer and Claude profile**, use `memory-sync rules allow-all`. It saves permission and immediately syncs in both directions. Once enabled, `memory-sync rules sync` exchanges only rules and `memory-sync sync-all` includes them automatically.

### Preview before enabling

Run the preview on both computers. It works offline and leaves files and permissions unchanged.

```bash
memory-sync rules allow-all --dry-run
```

Review `~/.claude/rules/` or `$CLAUDE_CONFIG_DIR/rules/` and `global/rules/` in the private repository. Rules are shared in plaintext. Anyone with write access to that repository can change how Claude behaves across your projects.

| Field | Meaning |
| --- | --- |
| `allow_all` | With `"dry_run": true` this shows the proposed permission. Use `memory-sync rules status` for the saved setting. |
| `matched_local` | Local files that meet the criteria. |
| `matched_remote` | The preview uses the cached clone. GitHub may have newer changes. |
| `protected` | Quality Layer or Pilot rules left untouched. |
| `skipped` | Paths skipped in both directions and the reasons. Check both computers if a rule is missing. |
| `excluded` | Manual exclusions. They apply in both directions. |
| `allowed` and `patterns` | Existing individual and pattern grants. `allowed` need not list every synced file. |

**Quality Layer.** The plugin protects [18 reserved names and rule paths recorded in manifests](README.md#what-gets-protected) even when earlier grants exist. If a managed file is missing from `protected`, exclude it on both computers before enabling sync. For example, run `memory-sync rules exclude private.md "team/Local notes.md"`. Supply actual paths relative to the rules folder. Exclusions persist when switching profiles within the same plugin configuration.

**Coverage.** Discovery covers current and future `.md` files, including subfolders and names with spaces or accents. Hidden paths and symlinks are skipped. The limits are 256 KiB per file, 1,000 rules and 20 MiB per side. Credential checks cannot detect every secret. Absolute paths in a rule are copied verbatim.

### Enable or change access

After upgrading, run this from any directory on the source first and then on the destination.

```bash
memory-sync rules allow-all
```

Check for `"conflicts": []`. `changes` counts changes in both directions and may be zero when the copies already match. If the network fails, the permission stays enabled. Retry with `memory-sync rules sync` once connected. Restart Claude to load imported rules.

The next successful sync hook (`SessionStart`, `Stop` or `SessionEnd`) or manual sync picks up new files. Creating a file while Claude is closed does not trigger an upload.

| Task | Command |
| --- | --- |
| Check permissions offline | `memory-sync rules status` |
| Restore access to a personal rule with `allow-all` enabled | `memory-sync rules allow "team/Local notes.md"` |
| Stop broad discovery and retain individual grants, patterns and exclusions | `memory-sync rules disable-all` |
| Authorize one name | `memory-sync rules allow review-checklist.md` |
| Discover new local `fn-` names | `memory-sync rules allow-pattern 'fn-*.md'` |
| Discover new local and remote `fn-` names | `memory-sync rules allow-pattern 'fn-*.md' --include-remote` |
| Remove the FN pattern | `memory-sync rules exclude-pattern 'fn-*.md'` |

To narrow the scope, disable `allow-all` first and check the remaining grants in `rules status`. If you previously ran `rules allow *.md`, that command's individual grants remain on file. Exclude each file you want to leave out. Nested paths depend on `allow-all` even if you used `rules allow` to lift an exclusion. Exclusion preserves files and Git history. The FN pattern only discovers files at the root of the rules directory. For automatic exchange in both directions, use `--include-remote` on both computers.

### Check what reached GitHub

On either computer, the following commands update the remote-tracking reference for the private repository's default branch, `main`, without changing the working tree or the plugin's `FETCH_HEAD`. If you use a different branch, replace `main` in both blocks.

```bash
R="${CLAUDE_MEMORY_SYNC_HOME:-$HOME/.local/share/claude-memory-sync}/repo"
git -C "$R" fetch --no-write-fetch-head origin refs/heads/main:refs/remotes/origin/main &&
git -C "$R" ls-tree -r --name-only origin/main -- global/rules/
```

To compare a rule's **contents** with the remote copy you just fetched, substitute its filename below. The two Git object IDs should match.

```bash
R="${CLAUDE_MEMORY_SYNC_HOME:-$HOME/.local/share/claude-memory-sync}/repo"
name=fn-example.md
git -C "$R" hash-object --no-filters "${CLAUDE_CONFIG_DIR:-$HOME/.claude}/rules/$name" &&
git -C "$R" rev-parse --verify "origin/main:global/rules/$name"
```

## Review decisions

**Choose what can leave your computer.** Learning reads your local Claude Code messages. Accepted decisions become **plaintext** Markdown in the private repository. This works even when encrypted session sharing is off. Global rules can affect all projects. Allow only your own files and check the content before sharing sensitive work.

### Enable capture

[Upgrade](#upgrade) on each computer first. In the work project where you use Claude, choose **one** command. Repeat on the other computer if you want to capture decisions there too.

| Mode | Command |
| --- | --- |
| Review everything first in this project | `memory-sync learning enable --review-only` |
| Automatically save clear project decisions and review global ones | `memory-sync learning enable` |
| Automatically save clear project and global decisions across authorized projects | `memory-sync learning enable --authorize-all --auto-global` |

```bash
memory-sync projects status
memory-sync learning status
memory-sync rules status
```

Using `--authorize-all` replaces project-specific learning choices and covers future eligible projects. Apply any project exceptions afterward. Keep pending items and history private on this computer.

For a global file, check [rule access](#global-rules) on both computers. With `"allow_all": true` or `"fn-*.md": "both"`, new `fn-learned-<topic>.md` files are covered unless excluded or protected. Review any older custom rule that also asks Claude to record decisions to avoid duplicate notes.

### Capture a decision

Send one of these examples as **your own message in Claude Code**, on a single line. Keep the same topic when the decision changes.

```text
Decision [project:pagination]: Use cursors | Why: Stable ordering | Ref: PR #42
Decisión [global:reviews]: Escribir los comentarios en inglés | Motivo: Consistencia | Ref: PR #42
```

The first goes to `review-pagination.md` in project memory with a link from `MEMORY.md`. The second goes to `~/.claude/rules/fn-learned-reviews.md` after approval or authorized automatic capture. For a narrow grant, use `memory-sync rules allow fn-learned-reviews.md` on both computers. Restart Claude to reload rules.

Wait for the turn to finish. Existing `Stop` and `SessionEnd` hooks start background processing. Check `memory-sync learning list` and `memory-sync learning history` on the source. Check the receiving project with `memory-sync sync` and the [global files on GitHub](#check-what-reached-github). For manual recovery, run `memory-sync learning sync` in the source project. This also exchanges other authorized notes and rules. An `accepted` item in local history alone does not confirm a Git push.

### Recover earlier decisions

Run the preview on the computer with local transcripts after enabling capture. It reads the current project's history, including older turns. Encrypted archives on GitHub alone are insufficient.

```bash
memory-sync learning backfill --dry-run
```

For one conversation, add `--session UUID` with its actual ID. For multiple projects, follow the [bulk approval guide](#approve-decisions-across-projects). To review just the current project after checking the preview, run the following commands.

```bash
memory-sync learning backfill
memory-sync learning list
```

**Backfill requires approval even in automatic mode.** Check the text, scope and current policy. To approve eligible decisions for one project, run `memory-sync learning approve-all --dry-run` and, after reviewing the result, `memory-sync learning approve-all`. For individual items, check `hold` and `replaces`. Choose one action and substitute the actual IDs.

| Action | Command |
| --- | --- |
| Save and share | `memory-sync learning approve ID` |
| Supersede a different decision on the same topic | `memory-sync learning approve ID --replace OLD_ID` |
| Dismiss | `memory-sync learning reject ID` |

To stop future capture, run `memory-sync learning disable` on each computer. Normal memory and rule sync continues. Existing files and Git history remain. Correct a wrong decision by stating the replacement with the same topic and reviewing both versions.

## Switch computers

To update all projects, use [Sync everything](#sync-everything). The steps below hand off a single project without processing all your history.

**Source computer.** [Enable sessions on both computers](#enable-sessions) before transferring a conversation. To include the entire last response, let it finish with Claude still open. In the work project, check the project ID and process any queued uploads.

```bash
memory-sync projects status
memory-sync sync
memory-sync sessions flush
memory-sync sessions status
```

Confirm the project, `authorized: true`, `failed: 0` in the queue result and no errors. For a fully synced project, look for `pending: 0`, `unknown: 0` and `queued: 0`. If you intentionally keep older conversations local, check that the UUID you need is absent from `pending_sessions`, `unknown_sessions` and `queue`. A `null` count means the plugin could not verify it.

**Receiving computer.** Open the same work project. Verify the same `project` ID on both computers. Remote names and SSH or HTTPS URLs may differ. Local projects need [matching labels](#projects-without-origin).

```bash
memory-sync projects status
memory-sync sessions status
memory-sync sessions resume --latest
```

You can have zero local sessions and several remote ones. For this project, `--latest` follows Git publication order across devices and branches. It starts a continuation with a new UUID and preserves the original conversation. If commits differ, the plugin warns you and continues without changing the checkout. Add `--strict-revision` to require a match. Use `memory-sync sessions list` and `memory-sync sessions resume UUID --device DEVICE_ID` to choose a specific copy.

### Upload older conversations

In the source project, run `memory-sync sessions sync-all --dry-run`. Review the project, UUIDs and sizes before publishing. To upload all pending conversations for **that project**, run the following commands.

```bash
memory-sync sessions sync-all
memory-sync sessions status
```

For a single conversation, use `memory-sync sessions sync UUID`. On this device, `pending` is the sum of `new` and `updated`. The `synced` count reflects content matches. The `remote` count covers unique UUIDs across devices. Equal local and remote counts do not guarantee that the latest turn arrived. The `flush` command processes existing jobs for this checkout and Claude configuration. Older conversations may never have entered the queue.

## Install

Follow these steps on each new computer.

1. Create one **private** GitHub repository initialized with a README. Verify its visibility and your write access. Use the same private destination on both computers.
2. Install Git, Bash, Python 3.9 or later and Claude Code with plugin support. Place the work repository under the authorized root on each machine. Before installation, record your current plugins and hooks with `claude plugin list` and `/hooks`. Check SSH access with `ssh -T git@github.com`. A greeting with your username confirms authentication even when GitHub returns exit code 1.
3. Replace the two sample paths. The first is your private data remote and the second is an existing work project directory. This block checks for an initialized private repository and authorizes one project.

This example assumes the work project has `origin`. For a different remote, use its name in the `PROJECT=` line. With no remotes, replace that whole line with `PROJECT=local/tools &&`, choosing the label for your project. After installation, [register the path](#projects-without-origin).

```bash
STORE=git@github.com:YOUR_USER/private-memory.git
WORK="$HOME/git/team/api"
mkdir -p "$HOME/git" &&
git ls-remote --exit-code "$STORE" HEAD &&
PROJECT="$(git -C "$WORK" remote get-url origin)" &&
git clone https://github.com/smarcet/claude-memory-sync.git "$HOME/git/claude-memory-sync" &&
cd "$HOME/git/claude-memory-sync" &&
bash install.sh --remote "$STORE" --root "$HOME/git" --allow "$PROJECT" --confirm-private
```

If you already have the plugin source at that path, omit the `git clone` line. To include all eligible current and future repositories under this root, replace `--allow "$PROJECT"` with `--authorize-all`. This grant covers project notes only. If you see `gh unavailable`, the installer relies on your confirmation that the destination is private.

```bash
export PATH="$HOME/.local/bin:$PATH"
memory-sync version
memory-sync status
claude plugin list
```

Check the destination, branch and roots. Installation alone uploads no files. [Resolve the work project's identity](#projects-without-origin) before restarting Claude. Check `memory-sync projects status` inside its checkout and run `memory-sync sync` for the first exchange. To add another project with `origin`, run `memory-sync allow "$(git remote get-url origin)"` inside that checkout.

**To authorize all project notes after installation**, check `memory-sync status` and confirm the private remote before running `memory-sync init --remote "$STORE" --root "$HOME/git" --authorize-all --confirm-private` with the `STORE` value from the setup block. This covers other configured roots too. Running `init` with a narrower scope later does not revoke this grant. Use project exclusions.

## Enable sessions

Session sync is optional. If `memory-sync sessions status` already shows `enabled: true`, keep your existing identity. To add an eligible work project, run `memory-sync sessions allow` inside that repository on each computer. Conversations may contain code, credentials and third-party data. Authorize only projects you can share.

**First-time setup.** Install `age` on both computers with `sudo apt update && sudo apt install age` on Ubuntu or `brew install age` on macOS. Check `age --version` and `command -v age-keygen`. Only if you have no identity yet, generate one **once on the source computer**.

```bash
(
  set -e
  umask 077
  D="$HOME/.config/claude-memory-sync"
  mkdir -p "$D"
  chmod 700 "$D"
  if [ ! -e "$D/session.agekey" ] && [ ! -L "$D/session.agekey" ]; then
    age-keygen -o "$D/session.agekey"
  fi
)
```

Keep a secure backup. Transfer the same private key through a trusted channel, outside Git and chat. If using SSH, verify the source host's identity first. On the **receiving computer**, substitute the username and host. If the file already exists, check the public key before proceeding.

```bash
(
  set -e
  umask 077
  D="$HOME/.config/claude-memory-sync"
  mkdir -p "$D"
  chmod 700 "$D"
  if [ ! -e "$D/session.agekey" ] && [ ! -L "$D/session.agekey" ]; then
    scp USER@SOURCE_HOST:.config/claude-memory-sync/session.agekey "$D/session.agekey"
  fi
)
```

On both computers, confirm the key is a regular file you own outside all repositories. The public recipient must match. Each device generates a unique identifier, so keep each computer's `config.json` separate.

```bash
KEY="$HOME/.config/claude-memory-sync/session.agekey"
test -f "$KEY" && test ! -L "$KEY" && chmod 600 "$KEY" && age-keygen -y "$KEY"
```

For initial enrollment only, run these commands inside the work repository on each computer. For another remote, replace `origin` with the selected name. For a registered local ID, replace the entire first line with `PROJECT=local/tools &&` using the ID from `memory-sync projects status`.

```bash
PROJECT="$(git remote get-url origin)" &&
memory-sync sessions enable --identity "$HOME/.config/claude-memory-sync/session.agekey" \
  --allow "$PROJECT" --confirm-sensitive &&
memory-sync sessions status
```

Each `sessions enable` call **replaces** that computer's session grants. To enable every project already authorized for notes, replace `--allow "$PROJECT"` with `--authorize-all` in that command. Check `enabled` and `authorized`. Verify that `recipient` matches across computers and `device` differs.

## Verify

Use disposable test data. Start with A as the sender and B as the receiver. Then reverse the direction.

| Test | Action | Expected result |
| --- | --- | --- |
| Automatic rules | With `allow-all` active on A and B, create `team/test-rule.md` with a harmless comment in A’s rules folder. Finish a turn and open a new session on B after the upload. | The rule arrives on B. Restart Claude to load it. Compare its contents with GitHub. |
| Local repository | Register two differently named folders for the same test project on A and B with `--local demo`. Check `memory-sync projects status` on each. | Both report `local/demo`. A linked worktree uses the same ID. `git remote` stays empty. |
| Alternative remote | Use a test project with only `upstream` on A and `origin` on B pointing to the same project. | The project IDs match. Multiple remotes without `origin` require explicit selection. |
| Notes | In a test project, ask Claude to save a unique marker in native memory. Check its location with `/memory`. | The file reaches the same project on B. Other projects remain unchanged. |
| Conversation | Give Claude a second marker on A without saving it to memory. Wait for automatic upload. On B run `memory-sync sessions resume --latest` and ask for the marker without reading files. | Claude recalls the marker in a new session. Send another turn back to A. |
| Active session | On A, use an authorized test project. Send a marker and [sync the project](#sync-active-sessions) in another terminal during the response. Leave Claude open. | A fast run may show zero deferred. Once the response and retries finish, the queue clears, `synced` matches `local` and B can recover the marker. |
| Bulk approval | In an isolated test profile, queue an explicit decision and a preference. Run the [preview and approval](#approve-decisions-across-projects). | The preview writes no files. Only the explicit authorized decision is published. The preference remains pending. |
| Review decisions | In a test project on A, enable review-only mode. Send the pagination example and check the pending list. Approve it and open the same project on B. | The shared note appears only after approval. A second backfill does not duplicate it. |
| Combined sync | In a test environment with limited grants, prepare a note and an authorized rule. Run `memory-sync sync-all --dry-run` and then `memory-sync sync-all` outside a Git directory on A, then on B. | Preview leaves the remote intact. The note and rule arrive on B. Excluded files stay out. |
| Quality Layer | Compare `claude plugin list`, `/hooks` and the contents of a Quality Layer rule before and after syncing. Run your usual review in both a new and a resumed session. | Existing checks remain active. Protected rules retain their original content on each computer. |

To test hooks, avoid `sync`, `sync-all` and `flush` during the test. To verify automatic downloads, inspect B's local clone before running any command that contacts GitHub. The plugin leaves Quality Layer's internal settings local. The `resume` command starts the `claude` executable on your shell's path. Verify any checks that depend on your usual launcher.

## Troubleshoot

| Symptom | Action |
| --- | --- |
| `doctor` is unknown or the version is old | Run `type -a memory-sync` to check the wrapper on your path. [Upgrade the installed copy](#upgrade) on this computer. Pulling the public source alone leaves the installed plugin unchanged. |
| A session UUID belongs to two distinct local files for one project | The batch skips that session. Keep both files. Check the paths with `memory-sync doctor --json` and review `memory-sync sessions sync-all --dry-run` from each checkout before choosing a source. |
| `sync-all` exits with code `3` | Check the errors and [conflicts](#diagnostics-and-conflicts). If a queued source is missing, verify the project, Claude profile and original file location with `memory-sync sessions status` in the source checkout. Preserve both copies and retry after fixing the cause. |
| `--memory-only` cannot push earlier commits | Review unpublished commits in the private clone. This mode blocks a push containing earlier changes outside its scope. Check their contents and permissions before deciding what to publish. |
| Decisions remain in `held` | Code `0` allows items to remain for review. Check rule grants, manual changes and competing decisions on a topic. Global topics can conflict across projects. Keep Quality Layer files out of the grants. |
| `learning approve-all` exits with code `3` | Some changes may have succeeded. Inspect the errors and `memory-sync learning list --all` before retrying. Code `1` can indicate a setup issue. |
| No captured decision | Confirm the project and activation with `memory-sync learning status`. Check the pending list and global permissions. English and Spanish patterns can miss implied decisions. Restate the outcome in the [explicit format](#capture-a-decision). Assistant text, tool results and a bare yes are insufficient. |
| `Ambiguous Claude project folder` | Two discovered paths can share a Claude directory, for example `a.b` and `a-b`. The batch skips them to prevent mixing data. Review the paths and notes before separating the checkouts. |
| A rule is missing | Run `memory-sync rules status` on both computers. Check `directory`, `allow_all`, `protected`, `excluded` and `skipped`. [Compare with GitHub](#check-what-reached-github). If a manifest is invalid, check the Quality Layer or Pilot installation before retrying. |
| `Another memory sync is running` | Let the transfer finish. Manual rule updates wait up to 120 seconds. Check `memory-sync rules status` and retry the failed command. Leave `sync.lock` in place. |
| `command not found: memory-sync` | Add `export PATH="$HOME/.local/bin:$PATH"` to `~/.bashrc` or `~/.zshrc`. Open a new terminal. Check the wrapper with the diagnostic block below. |
| Python looks for `memory_sync.py` in `~/.local/bin` | Check `type -a memory-sync` and `ls -l "$HOME/.local/bin/memory-sync"`. Back up the broken link or wrapper and move it aside before repeating the upgrade. The installer preserves custom wrappers. |
| `Permission denied (publickey)` or empty destination | Check your GitHub SSH key, private repository permissions and initial commit. Upload only your **public** SSH key to GitHub. |
| Homebrew rejects the Command Line Tools | Update Apple's tools through Software Update, open a new terminal and retry `brew install age`. |
| The old version remains after upgrading | Compare `type -a memory-sync`, `memory-sync version` and `claude plugin list`. Restart Claude and follow the [upgrade recovery steps](README.md#upgrade-an-existing-installation). |
| `sync` reports zero changes but data is missing | Check `project`, `local` and the path in `/memory`. For rules use `rules sync`. For conversations check `sessions status`. See [custom directories](README.md#custom-memory-directories). |
| `scp` returns `Connection refused` | Check the host, network and SSH server on the source computer. A Tailscale address alone does not guarantee a listening SSH service. |
| `Age identity must be a regular private file` | Check ownership, path, mode `600` and that the file is not a symlink. Compare recipients. A new key cannot recover earlier history. |
| Missing `origin` or a skipped project | Run `git remote` and `memory-sync projects status`. Check `reason`. [Register a local path or select one remote](#projects-without-origin) as needed. |
| Project not authorized or `rev-parse` fails | Run `git rev-parse --show-toplevel` and `memory-sync projects status` inside the work project. Check roots, exclusions and session grants separately. |
| `Transcript changed during comparison` | Check `memory-sync version`. [Upgrade](#upgrade) older copies, then [sync with Claude open](#sync-active-sessions). If the error persists, inspect `unknown_sessions` and check whether another process rewrites or replaces the file. Keep the original and queue intact. |
| A session stays deferred | Check `memory-sync sessions status` on the source. A partial last line must finish before it can be sent. Once it does, let the worker retry or run `memory-sync sessions flush`. A malformed complete record, truncated file or conflicting history requires investigation. Never edit the transcript to force an upload. |
| `blocked: true` or `unknown` above zero | Inspect `queue`, `unknown_sessions` and the log. Fix the cause and run `memory-sync sessions flush` at the source. If histories diverge, keep both copies and resume a fork. |
| Different project commit | Check `git status --short` and `git rev-parse HEAD`. The default warning allows you to continue. The plugin leaves your branch unchanged. |
| Hook failure | Identify the plugin and script in `/hooks`. For Node errors, check `node -v` and `type -a node` in the terminal that starts Claude. Keep other plugins' controls enabled. |

### Diagnostics and conflicts

```bash
D="${CLAUDE_MEMORY_SYNC_HOME:-$HOME/.local/share/claude-memory-sync}"
bash "$D/marketplace/plugins/memory-sync/scripts/cli.sh" version
git -C "$D/repo" status -sb
tail -n 40 "$D/sync.log"
find "$D/conflicts" -name conflict.json
```

The conflict directory and log may not exist yet. To review unpublished commits, run `git -C "$D/repo" log --oneline --name-only '@{upstream}..HEAD'`. A revoked project, rule or session grant can block a push. Make a backup before resolving the issue. Avoid force-pushing, deleting the clone or sharing private diagnostics.

Compare both copies first. Choose **one** command per conflict and replace the sample filename. Check other pending changes because the same command also syncs the remaining authorized files.

| File | Keep local | Keep remote |
| --- | --- | --- |
| Rule | `memory-sync rules sync --file fn-example.md --prefer local` | `memory-sync rules sync --file fn-example.md --prefer remote` |
| Project note | `memory-sync sync --file MEMORY.md --prefer local` | `memory-sync sync --file MEMORY.md --prefer remote` |

If a previously synced rule disappears on one side, the plugin reports a conflict. Restore it by choosing the side where it still exists. Deleting a project note can propagate when the other copy remains unchanged.

### Stop syncing

On each computer, finish any queued uploads you want to keep. If learning is enabled, run `memory-sync learning disable`. Run `memory-sync sessions disable` to cancel remaining session jobs. To uninstall the plugin, run `bash uninstall.sh` from its source directory. The clone, configuration, local copies and history remain. Keep the key if you need to recover conversations.

[Command reference](README.md) · [Claude Code plugins](https://code.claude.com/docs/en/plugins/install) · [Hooks](https://code.claude.com/docs/en/hooks) · [GitHub SSH](https://docs.github.com/en/authentication/connecting-to-github-with-ssh/testing-your-ssh-connection) · [age](https://github.com/FiloSottile/age)

## Command reference

| Task | Where to run it | Command |
| --- | --- | --- |
| Check project ID and permission | Work checkout | `memory-sync projects status` |
| List saved registrations | Any directory | `memory-sync projects list` |
| Register a repository with no remotes | Any directory | `memory-sync projects add PATH --local LABEL` |
| Select a remote when `origin` is absent | Any directory | `memory-sync projects add PATH --remote NAME` |
| Forget a registration | Any directory | `memory-sync projects remove PATH` |
| Check local setup offline | Any directory | `memory-sync doctor` |
| Inspect recent batch runs | Any directory | `memory-sync doctor --json --history 5` |
| Preview the scope | Any directory | `memory-sync sync-all --dry-run` |
| Sync all authorized data | Any directory | `memory-sync sync-all` |
| Sync only notes across discovered projects | Any directory | `memory-sync sync-all --memory-only` |
| Preview all rules without enabling sync | Any directory | `memory-sync rules allow-all --dry-run` |
| Enable and sync current and future rules | Any directory | `memory-sync rules allow-all` |
| Return to the existing grants | Any directory | `memory-sync rules disable-all` |
| Send and receive authorized rules | Any directory | `memory-sync rules sync` |
| Check permissions and local matches | Any directory | `memory-sync rules status` |
| Sync `MEMORY.md` and other notes | Inside the project | `memory-sync sync` |
| List pending decisions across projects | Any directory | `memory-sync learning list --all` |
| Preview bulk approval | Any directory | `memory-sync learning approve-all --all --dry-run` |
| Approve and publish eligible decisions | Any directory | `memory-sync learning approve-all --all` |
| Review pending decisions for one project | Source project | `memory-sync learning list` |
| Catch up on new decisions and retry sync | Source project | `memory-sync learning sync` |
| Preview historical decisions | Source project | `memory-sync learning backfill --dry-run` |
| Check pending conversations | Inside the project | `memory-sync sessions status` |
| Preview older conversations before uploading | Source project | `memory-sync sessions sync-all --dry-run` |
| Sync all pending conversations in one project with Claude open | Source project | `memory-sync sessions sync-all` |
| Process the queue now | Source project | `memory-sync sessions flush` |
| Resume the last uploaded conversation | Same project on the receiving computer | `memory-sync sessions resume --latest` |

**Know which repository to use.** The public repository contains the plugin source. The plugin identifies a work project by its Git remote or registered local ID. The plugin stores data in a separate **private** repository with a dedicated clone. Run project commands from the work project's directory. Use the plugin checkout for installation and upgrades.

The private repository stores rules (`global/rules/`) and notes (`projects/`) as plaintext Markdown. Only conversations (`sessions/`) are encrypted. Anyone with repository access can see project names, identifiers and Git history. Keep the repository private and the private key outside it.
