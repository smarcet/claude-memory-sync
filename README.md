# Claude Memory Sync 1.3.7

Keep Claude Code's native project memory, selected global rules, and optional encrypted session transcripts in sync between Ubuntu and macOS. The plugin uses a private GitHub repository and Claude Code hooks. It runs locally without an MCP server, embeddings, or a separate AI model.

**Operations runbook** · [English](RUNBOOK.md) · [Español](RUNBOOK.es.md)

For daily commands, computer handoffs, and recovery steps, open the runbook. This README covers configuration and reference details.

[Upgrade](#upgrade-an-existing-installation) · [Projects without `origin`](#projects-without-origin) · [Diagnose a sync](#diagnose-a-sync) · [Enable all rules](RUNBOOK.md#upgrade-and-enable-all-rules) · [Install](#install-on-each-machine) · [Sync everything](#sync-everything-you-authorized) · [Review across projects](#review-decisions-across-projects) · [Active sessions](#sync-an-active-session) · [Automatic uploads](#how-automatic-sync-works) · [Share global rules](#share-global-rules) · [Capture review decisions](#capture-review-decisions) · [Set up encrypted sessions](#set-up-encrypted-sessions) · [Read session counts](#read-the-session-counts) · [Upload existing conversations](#5-upload-existing-conversations) · [Resolve conflicts](#resolve-memory-conflicts) · [Check Quality Layer](#check-compatibility-with-quality-layer)

**New in [1.3.7](https://github.com/smarcet/claude-memory-sync/releases/tag/v1.3.7)** — [Sync a conversation while Claude is writing](#sync-an-active-session). The plugin retries reads, encrypts complete records and queues the rest. It uses the same permissions, encryption key and hooks. Quality Layer keeps its own rules and review workflow.

**Already installed?** [Upgrade](RUNBOOK.md#upgrade) on both computers. Before restarting Claude, preview the scope below. With `--authorize-all`, a checkout whose only remote has a name other than `origin` can become eligible for hooks and batch sync, including any existing all-project session and learning grants. Review nested repositories too. [Exclude any project](#change-project-access) you want to keep local.

**Upgrading from 1.3.0 or earlier?** Check [what `sync-all` will cover](#sync-everything-you-authorized) before running it. If you enabled session sync, the command can upload older conversations you have never reopened. For the previous project Markdown scope, use `memory-sync sync-all --memory-only`.

## Sync everything you authorized

On Ubuntu or macOS, open a second terminal and check the current machine's configuration. Claude can keep running. If you use a custom Claude profile, select it with the same `CLAUDE_CONFIG_DIR` you use to launch Claude.

```bash
memory-sync doctor
memory-sync sync-all --dry-run
```

The preview records a local run summary, inventories eligible data and compares authorized sessions with the remote. When comparing sessions, it may fetch Git objects and update comparison caches. It leaves notes, rules, the learning history and queue untouched and uploads nothing. It does not simulate Markdown merges, extract decisions or guarantee that every pending conversation will pass validation. To inspect individual conversations, use `memory-sync sessions sync-all --dry-run` in the relevant checkout.

If the scope is correct, run the command below on the sending computer. Preview and repeat on the receiving computer. **Both computers can publish local changes.** Each uses its own grants.

```bash
memory-sync sync-all
```

| Scope | What runs |
| --- | --- |
| [Project memory](#manage-project-memory) | Exchanges native Markdown for eligible checkouts discovered under configured roots. The private destination and excluded projects are skipped. |
| [Global rules](#share-global-rules) | Processes existing authorized rules in one shared pass, even with no eligible checkout. Explicit exclusions still apply. Restart Claude to load newly received rules. |
| [Review decisions](#capture-review-decisions) | Accepted notes and rules travel with their Markdown. Where learning is enabled, the plugin catches up on eligible turns since activation under the existing review policy. Publishing a new decision can trigger another sync of its scope. Pending decisions stay local. [Historical backfill](#recover-older-decisions) remains a separate operation. |
| [Encrypted sessions](#5-upload-existing-conversations) | For projects with session permission, uploads new and extended local transcripts up to 512 MiB, including older ones. Retries queued work for this Claude profile and removes confirmed jobs only. It never resumes or restores a session automatically. |

The command does not grant access, enable features or install new hooks. Use the [runbook](RUNBOOK.md#sync-everything) to check the result on both machines.

### Read the combined result

The command prints one JSON object. Keep it private because the `projects` array includes absolute checkout paths. Check `ok`, `dry_run` and `memory_only`, then review `summary`. Use `global`, `projects` and `errors` to investigate individual results.

| Summary fields | How to read them |
| --- | --- |
| `projects`, `unique_projects`, `skipped` | Included checkouts, distinct project identities and skipped candidates. Inspect `skipped_details` for the path and reason. |
| `sessions_local`, `sessions_shared` | Local sessions assigned to a checkout and extra references to the same files. Count the first number only when checking totals. |
| `sessions_ambiguous` | Session IDs backed by different files in the same project. These sessions stay local. |
| `memory_changes`, `rule_changes` | Markdown changes can go in either direction. Zero can mean the files already match. |
| `sessions_uploaded`, `sessions_pending`, `queued` | Check the sending computer for unconfirmed work. A queued session can also be pending. |
| `sessions_deferred` | Sessions with a verified snapshot and newer bytes queued for another pass. They can also count toward `sessions_pending`. A run can succeed with work deferred. |
| `sessions_unchecked` | Number of authorized checkouts without a complete session comparison. Check `errors` before relying on a zero pending count. |
| `learning_pending` | Review these decisions with `memory-sync learning list --all`. Running sync again does not approve them. |
| `conflicts`, `errors` | Inspect the affected files and projects before retrying. |

During preview, check `global.local` and each project’s `memory.local` and `sessions.local` where available. These are local counts. After an error, incomplete counts can be zero even when work remains.

Exit code `0` means the requested operation succeeded. A successful preview has not uploaded anything. Code `3` means the operation was incomplete or encountered a conflict. Changes in other scopes may already have reached GitHub. Code `1` indicates an error such as invalid setup. Follow the [recovery steps](RUNBOOK.md#troubleshoot) and rerun the command after addressing the cause.

### Diagnose a sync

Run these commands from any directory on the sending computer. Select the same Claude profile you used for the transfer.

```bash
memory-sync doctor
memory-sync doctor --json --history 5
```

`doctor` checks local configuration, the private clone, rule protections, session prerequisites, the queue and checkout layout. It works offline and makes no changes. A failed check returns exit code `3`. Warnings alone return `0`. To compare authorized sessions with GitHub, run `memory-sync sync-all --dry-run`. The preview always shows zero uploads. Check `summary.sessions_pending`, `summary.sessions_unchecked` and `errors`.

**Missing checkout?** Discovery continues inside Git repositories under configured roots, skipping hidden directories, symlinks, `vendor`, `node_modules` and the private clone. Each nested repository needs its own [project identity](#projects-without-origin) and permission. Inspect `missing_roots` and `skipped` in `doctor --json`.

**Two checkouts, one project.** Suppose `app` and `app-fix` are worktrees of the same repository. If both see the same three transcripts, `summary` shows `projects: 2`, `unique_projects: 1`, `sessions_local: 3` and `sessions_shared: 3`. Each row includes its absolute `checkout` path. The batch assigns each file to one checkout and records extra references under `sessions.shared`. A fourth transcript visible only in `app-fix` also gets processed. If two different files use the same session UUID for one project, the batch leaves that session unsent. [Inspect both copies](RUNBOOK.md#diagnose-sync-issues) before retrying.

**Local history.** `--history N` shows 1 to 50 recent top-level `sync-all` runs, newest first, including previews. The default is one. The report also includes the last recorded non-preview run. In JSON, `last_sync` is `null` if none remains. To see what a particular checkout uploaded, match `projects[].ref` to the same `ref` in `last_sync.projects` and read `sessions.uploaded` and `sessions.deferred`. A historical count describes the end of that run. Use `memory-sync sessions status` for the current state.

The plugin keeps up to 50 records per profile under `history/` in its local data directory. Records contain UTC timestamps, flags, totals, hashed checkout references and error categories. Keep the JSON report private because the current inventory includes project names and local paths.

For failed operations, `memory-sync doctor --history 5` shows the checkout path when a current checkout matches the stored reference. This also works with 1.3.5 records. If the checkout moved or disappeared, the report keeps the reference. Local receipts still store only the reference. Keep the printed paths private. Run `memory-sync sessions status` in each affected checkout to check its current state.

When a tracking branch exists, `clone.ahead` and `clone.behind` in the JSON compare the private clone to its last fetched reference. GitHub may have changed since then.

## Quick start on two computers

To transfer sessions for one project, start with the same Git project checked out on both computers. Check that `memory-sync projects status` shows the same `project` and `authorized: true` in both checkouts. If you have never enabled session sync, [set up encrypted sessions](#set-up-encrypted-sessions) first. Transcripts can contain secrets, source code, and customer data. Only authorize projects you are permitted to share.

**On the computer with your conversations**, run these commands in the project directory. The first command authorizes the plugin to upload transcripts automatically as you use that project.

```bash
memory-sync sessions allow
memory-sync sessions status
memory-sync sessions sync-all --dry-run
```

Check the project and [session counts](#read-the-session-counts). Review the listed IDs before sharing any history. To encrypt and upload new and updated conversations from this computer, run the following commands.

```bash
memory-sync sessions sync-all
memory-sync sessions status
```

## Resume the latest session

**On the other computer**, open a terminal in its checkout of the same project. Authorize that project on this computer, check the remote count, and resume the latest synced conversation.

```bash
memory-sync sessions allow
memory-sync sessions status
memory-sync sessions resume --latest
```

The continuation opens in Claude as a new session. The original conversation stays intact. If the project commit changed, the plugin shows both revisions and continues. Check the current code before acting on earlier advice. Use `--strict-revision` to stop when the commits differ.

For future handoffs, wait for the last turn to sync, then run just `memory-sync sessions resume --latest` on the receiving computer. If you are switching immediately, [flush the queue](#switch-computers-without-waiting) on the sending computer first. See [Choose a conversation](#4-choose-a-conversation) to select a device or resume a specific UUID.

## What gets synced

| Data | What you authorize | Storage in the private repository |
| --- | --- | --- |
| Project memory | Git projects under the roots you choose | Plaintext Markdown under `projects/<project-id>/memory/` |
| Global rules | All eligible rules, the FN pattern or individual files on each machine | Plaintext Markdown under `global/rules/` |
| Review decisions | Separate permission to read local user messages and turn selected statements into notes or rules | Plaintext Markdown in the project or global locations above |
| Sessions | A separate opt-in for eligible projects | Transcripts encrypted with [age](https://github.com/FiloSottile/age) under `sessions/<project-id>/` |

**The plugin encrypts session snapshots only.** Review what you are allowed to store in the destination. Even a file with no credentials can contain customer data or proprietary information. Get authorization before syncing work data to a personal repository.

The plugin does not sync project source files, uncommitted changes, Claude settings, hooks, root-level `CLAUDE.md`, `AGENTS.md`, `RTK.md`, or Quality Layer's internal state. A transcript can still contain code, command output, and other sensitive material.

## Requirements

- Ubuntu or macOS with Git, Bash, Python 3.9 or later, and a version of Claude Code that supports plugins and hooks.
- A **private GitHub repository with an initial commit**. When creating it, select **Private** and **Add a README**. Keep it separate from the public plugin repository and your development projects.
- Non-interactive read and write access to that private repository from each machine. For SSH, check `ssh -T git@github.com` on each machine. HTTPS with a credential helper also works. Keep tokens out of remote URLs.
- A Git checkout for each work project on each machine. [Work projects can be local](#projects-without-origin). The private storage clone still needs its own `origin`.
- For session sync, install `age` and `age-keygen` on each machine.

## Install on each machine

Extract the [1.3.7 ZIP](https://github.com/smarcet/claude-memory-sync/releases/download/v1.3.7/claude-memory-sync-1.3.7.zip) and open the `claude-memory-sync-1.3.7` directory that contains `install.sh`.

In the commands below, replace `YOUR_USER/claude-memory` with your **private storage repository** and `ORG/PROJECT` with a **work project**. Set `--root` to the directory that contains your local Git projects. Repeat `--root` if you keep projects in multiple directories.

### Start with one project

```bash
bash install.sh \
  --remote git@github.com:YOUR_USER/claude-memory.git \
  --root "$HOME/git" \
  --allow git@github.com:ORG/PROJECT.git \
  --confirm-private
```

Repeat `--allow` for each additional project. For a first project without remotes, use `--allow local/tools` above, then [register its path](#projects-without-origin) after installation. For a remote named `upstream`, supply its repository URL. If several remotes exist without `origin`, also select one after installation.

To authorize native memory for **all eligible current and future repositories** under the selected roots, replace the `--allow` lines with `--authorize-all`. This setting does not register local paths or enable learning, session sync or global rules.

`--confirm-private` means you have verified the destination's visibility. If the GitHub CLI (`gh`) is available and authenticated, the installer also checks the repository and rejects a public destination. If that check is unavailable, the installer relies on your confirmation. Stop syncing before changing the repository's visibility.

The installer creates a dedicated clone at `~/.local/share/claude-memory-sync/repo`, copies the local marketplace, and registers the plugin for your user with Claude Code. Setup does not upload memory files. Claude Code manages its plugin registration. The installer leaves your project repositories, `CLAUDE.md`, and `autoMemoryDirectory` unchanged.

Restart Claude Code and verify the installation.

```bash
memory-sync version
memory-sync status
claude plugin list
```

Check `/hooks` in an actual Claude Code session, including one started through Quality Layer if you use it. If an administrator has disabled local marketplaces, respect that policy.

### If your shell cannot find the command

The installer creates an executable wrapper at `~/.local/bin/memory-sync`. It replaces a direct symlink to the old CLI and preserves other existing wrappers.

If the wrapper exists but the shell cannot find it, add the following line to `~/.bashrc` for Bash or `~/.zshrc` for zsh. Open a new terminal afterward.

```bash
export PATH="$HOME/.local/bin:$PATH"
```

You can also check the CLI directly, even when the wrapper is missing from `PATH`.

```bash
CLI="$HOME/.local/share/claude-memory-sync/marketplace/plugins/memory-sync/scripts/cli.sh"
bash "$CLI" version
```

## Upgrade an existing installation

On each machine, wait for the latest sync to finish and close Claude Code. Extract the [1.3.7 ZIP](https://github.com/smarcet/claude-memory-sync/releases/download/v1.3.7/claude-memory-sync-1.3.7.zip) into a fresh directory. Run these commands from the directory containing `install.sh`.

```bash
bash install.sh --upgrade
memory-sync version
claude plugin list
memory-sync doctor
```

Confirm that the CLI and installed plugin both report **1.3.7**. Check [project identities](#projects-without-origin) and run `memory-sync sync-all --dry-run` before restarting Claude Code. Restart once to load the new plugin code. After that, you can keep Claude open during session sync. If upgrading from 1.3.0 or earlier, update scheduled commands and aliases to `sync-all --memory-only` to keep the previous project Markdown scope. Versions before 1.2.2 cannot restore transcripts larger than 16 MiB.

If you want to start capturing review decisions, [enable learning](#capture-review-decisions) separately on each computer. Existing learning settings carry over. Upgrading alone leaves `rules allow-all` off if you have never enabled it. [Check the rules](#share-global-rules) before expanding access. The upgrade keeps the marketplace, private clone, project roots, rules, session permissions, device identity, and hook definitions. If sessions already work, keep your existing key and skip `init` and `sessions enable`. To add a new project, run `memory-sync sessions allow` inside its checkout on each computer.

**Upgrading from 1.2.2** enables automatic uploads of large transcripts in projects you already authorized. Review your session permissions before resuming work, especially if you authorized all projects. Older conversations that you have not reopened can be [synced in bulk](#5-upload-existing-conversations).

If the marketplace update fails after the installer copies the files, inspect the error and `claude plugin list`. Once the marketplace contains the updated code, you can reinstall just this plugin.

```bash
claude plugin uninstall memory-sync@local-memory-sync --scope user
claude plugin install memory-sync@local-memory-sync --scope user
```

## How automatic sync works

| Claude Code event | What the plugin does |
| --- | --- |
| `SessionStart` | Updates the private clone, syncs eligible memory and rules, and downloads encrypted snapshots. If the memory index changed, it supplies the updated index as historical context. |
| `Stop` | After a response, attempts an immediate background upload for an authorized transcript up to 16 MiB. For larger files, the next upload is due two minutes after the latest response or four minutes after the first pending response, whichever comes first. |
| `SessionEnd` | Attempts to sync a small transcript during shutdown, with the queue available if the attempt fails. For a transcript over 16 MiB, requests immediate background processing even if the two-minute timer is still running. The transfer can finish after Claude exits. |

With learning enabled, `Stop` and `SessionEnd` also start background processing of new user messages. The plugin uses the existing hooks and emits no stop decision.

For example, a 200 MiB conversation gets a response every minute from 10:00 to 10:03. The upload is due at 10:04 even if the conversation stays active. Closing the session earlier requests immediate processing. Transfer time depends on queue load, transcript size and connection speed. Keep the source computer awake until the transfer finishes.

The plugin syncs project memory only for eligible Git repositories. Global rules can sync even outside a Git project. Downloading a session does not open it or write a transcript into `~/.claude/projects/`. You choose when to resume.

### Sync an active session

Leave Claude running. In a second terminal, open the authorized project and run `memory-sync sessions sync-all` to include **all** its pending conversations. To send only the current conversation, run `memory-sync sessions sync UUID` with its session ID. Use `memory-sync sync-all` for [all authorized scopes](#sync-everything-you-authorized).

The plugin compares the published bytes with the beginning of the local file. A growing file can still match every byte already on GitHub. For transient changes, each local read operation gets up to three attempts with pauses of 0.1 and 0.3 seconds. It validates complete JSONL records through the last newline and encrypts that snapshot. If the first record is still incomplete, there is nothing to publish yet. A malformed complete line, a shorter or divergent history, or an ambiguous session ID needs investigation.

If Claude adds more bytes during the transfer or the final line is unfinished, the worker schedules another pass for the remaining data. For example, if 100 records are complete and Claude is writing record 101, the receiver can get the first 100 now and record 101 after it is complete. The original file stays intact. Hooks and queued retries drive updates. There is no continuous file watcher.

For a handoff that includes the last response, let that response finish and run `memory-sync sessions status`. Check that the project is authorized, the counts are available and `pending`, `unknown` and `queued` are all zero. [Check the individual session](#switch-computers-without-waiting) if other conversations are still in progress.

### Background queue and retries

On Ubuntu and macOS, a detached process runs under your user account while there is work to do. It needs no system service or login item. The queue persists locally under `~/.local/share/claude-memory-sync/queue/`. Jobs record the project path, session ID, source Git revision, and next attempt time. A branch change while the job waits does not replace the recorded revision. They contain no transcript text. Keep the native transcripts and their checkouts in place until the upload succeeds.

If the network is unavailable, the worker waits 15 seconds before its first retry. The delay doubles after each failure up to 15 minutes. If the computer restarts or the worker is interrupted, the next Claude Code hook can restart processing. To retry sooner, use `memory-sync sessions flush` in the source checkout.

Run `memory-sync sessions status` to inspect `queue`. Each job shows its `session`, `due` time in Unix seconds, and `attempts`. A job with `active: true` continues a snapshot that already reached GitHub. If `blocked` is true, the worker paused the job. Review `error`, address the issue, and run `memory-sync sessions flush` from the original checkout. A changed project remote, a missing key, or divergent history can require your attention.

During a transfer, `sessions status` can report the queue and an in-progress message with unavailable remote counts. Let the transfer finish and check again. A lock serializes operations on the private clone. Git operations have timeouts and never force-push. Hooks log failures without changing Claude's decisions.

### Switch computers without waiting

On the **sending computer**, wait for the last response you need and its `Stop` hook. Claude can stay open. In the project checkout, use the following commands to process queued uploads immediately and check the result.

```bash
memory-sync sessions flush
memory-sync sessions status
```

`flush` processes jobs for the current checkout and Claude configuration in the foreground. It reports `processed` and `failed`. To include local conversations that never entered the queue, use [`memory-sync sessions sync-all`](#5-upload-existing-conversations). Check that the session you need is absent from `queue`, `pending_sessions`, and `unknown_sessions`. The receiving computer can only see snapshots that have reached the private repository.

## Manage project memory

Claude Code normally stores project memory in `~/.claude/projects/<project>/memory/`. The plugin uses the Git root, Claude settings, and the transcript path supplied by the hook to locate it. It syncs UTF-8 `.md` files, including files in non-hidden subdirectories. Hidden files and directories are skipped.

The plugin uses the same project ID for memory, the local decision history and encrypted session snapshots. A normalized network URL gives an ID such as `github.com/acme/api`. The same repository over SSH or HTTPS has the same ID, even when the computers use different paths or remote names. Branches and worktrees share that ID. A registered local repository uses an ID such as `local/tools`.

For example, the following files belong to three different projects in the private repository.

```text
projects/github.com/acme/api/memory/MEMORY.md
projects/github.com/acme/api/memory/architecture.md
projects/github.com/acme/web/memory/MEMORY.md
projects/local/tools/memory/MEMORY.md
```

### Projects without origin

Use `memory-sync projects status` inside the work project, or pass a path from anywhere. Check `project`, `remote`, `registered` and `authorized`. When the ID cannot be resolved or permission is missing, the command returns code `3` and includes `reason`. In `doctor --json` and `sync-all --dry-run`, each included checkout shows the selected name in `remote` or `null` for a local project. The following choices apply to an **unregistered** checkout under a configured root.

| What `git remote` shows | How the plugin identifies the project |
| --- | --- |
| `origin`, possibly alongside others | Uses `origin`. The selected remote must have exactly one valid network fetch URL. |
| One other remote | Uses that remote's valid network URL automatically, subject to normal permissions. |
| Multiple remotes without `origin` | Skips the checkout until you select a remote, for example `memory-sync projects add "$HOME/git/app" --remote upstream`. |
| No remotes | Skips the checkout until you register it explicitly, even with `--authorize-all`. |

**Register local projects once per computer.** Pass the root directory of each Git checkout. This example assigns `local/tools` and `local/scanner` from the directory names. The batch saves all registrations together or none if a path fails.

```bash
memory-sync projects add "$HOME/git/tools" "$HOME/git/personal/scanner" &&
memory-sync projects list &&
memory-sync projects status "$HOME/git/personal/scanner"
```

**Match the same project on another computer.** If the second computer calls the scanner checkout `work-scanner`, run the following there. The plugin shares the project's data through the private repository. You provide the source checkout on each machine.

```bash
memory-sync projects add "$HOME/git/work-scanner" --local scanner &&
memory-sync projects status "$HOME/git/work-scanner"
```

Both sides should show `project` equal to `local/scanner` and `remote` equal to `null`. Choose distinct labels for unrelated repositories, including projects on different machines. A label is 1–64 lowercase ASCII letters, digits, underscores or hyphens, starting with a letter or digit. Use `--local LABEL` with one checkout if the directory name is unsuitable or already taken. Each label can identify one main checkout per machine. Registration rejects colliding Claude folder names, such as sibling checkouts named `api-demo` and `api_demo`. Linked worktrees share its registration. The private repository exposes the label in Git paths, so keep it free of sensitive details.

**Permissions.** `projects add` authorizes project memory without uploading anything. Exclusions still apply. Existing all-project grants can make sessions and learning active at the next hook or sync. Otherwise, authorize these features separately. Run `memory-sync sync-all --dry-run`, check the paths and IDs, then use `memory-sync sync-all`. The existing hooks, [global rule protections](#what-gets-protected) and private storage remote stay in place.

**Changes and removal.** `memory-sync projects list` shows saved registrations only. Sync stops for the registration if you replace its `.git` directory, add a remote to a local project, add `origin` to a pinned project or change the pinned remote to another repository. Compare the saved ID with `git remote` and `memory-sync projects status` before changing anything. The plugin does not migrate existing Git history to a new project ID.

Use `memory-sync projects remove "$HOME/git/tools"` to forget a mapping on this computer. You can pass multiple paths. Removing a local ID cancels its queued jobs and can block a push that includes its unpublished commits. [Review those commits](#security-and-troubleshooting) before removing the registration. Source files and published history stay intact. Automatic discovery may resume under a network ID. To block sync, [exclude the relevant identity](#change-project-access) on each computer.

### Sync existing memory for one project

On the machine that already has the memories, open a terminal in the project's Git directory and run this command.

```bash
memory-sync sync
```

This syncs `MEMORY.md` and the project's other eligible Markdown files, including files that predate installation. It commits and pushes new local files to the private memory repository. It also imports remote changes. If a previously synced file disappeared, the [deletion rules](#resolve-memory-conflicts) apply. There is no upload-only mode for Markdown memory.

Check the returned `project`, `local`, and `conflicts` fields. The `changes` count includes both directions. A value of zero can mean the files already match. If `project` is null, check the configured paths and whether the project has native auto memory. This command does not publish conversation transcripts or global rules.

### Sync memory across multiple projects

By default, the plugin syncs each project as you open it. Before syncing existing projects in bulk, review the files on the machine.

```bash
find "${CLAUDE_CONFIG_DIR:-$HOME/.claude}/projects" -type f -path '*/memory/*.md'
```

To exchange only project Markdown across configured roots, use `--memory-only`. It includes previously accepted project notes. It skips global rule discovery, learning scans and session processing. If the private clone has unpublished commits outside this scope, the command refuses to push. [Review those commits](#security-and-troubleshooting) before retrying.

```bash
memory-sync sync-all --memory-only --dry-run
```

After reviewing the scope, run `memory-sync sync-all --memory-only`. For all authorized data, see [the unified command](#sync-everything-you-authorized).

### Change project access

To exclude a project, even under a root authorized with `--authorize-all`, run this command on each machine where you want sync to stop.

```bash
memory-sync exclude git@github.com:ORG/PROJECT.git
```

For a local ID, use `memory-sync exclude local/tools`. To restore permission, use `memory-sync allow local/tools` or `memory-sync allow git@github.com:ORG/PROJECT.git`. Local IDs also require a saved registration. The project must still be within a configured root. Excluding a project cancels its queued session jobs on that machine and leaves previously published files and their Git history in place. [Review any unpublished commits](#security-and-troubleshooting) if a push was interrupted.

Running `init` again adds roots and permissions. Passing a narrower list does not revoke an earlier `--authorize-all`. Use explicit exclusions for projects you want to keep local.

### Custom memory directories

Claude's project directory naming convention can change. Worktrees, long paths, disabled auto memory, and custom directory settings can make discovery ambiguous. The plugin skips ambiguous cases. Check `/memory` in Claude Code, especially when managed settings apply.

To select a native memory directory for a single manual sync, use an absolute path ending in `/memory`. Verify that the directory belongs to the project you specify.

```bash
memory-sync sync --cwd "$HOME/git/PROJECT" \
  --memory-dir /absolute/path/to/project/memory
```

This override applies only to that command. It does not change Claude's configuration or override session path checks.

### Resolve memory conflicts

The plugin compares each file with its last shared state. A change on one side propagates to the other. Identical copies are accepted. If both sides changed differently, or if the first sync finds two different copies, the plugin preserves both versions for review.

A deletion propagates only when both sides share a known previous state and the remaining copy has not changed. The plugin backs up files locally before replacing or deleting them.

Inspect the log and conflict records.

```bash
tail -n 40 "$HOME/.local/share/claude-memory-sync/sync.log"
find "$HOME/.local/share/claude-memory-sync/conflicts" -name conflict.json
```

After reviewing both versions, choose **one** resolution from the project directory.

| Keep | Command |
| --- | --- |
| Local file | `memory-sync sync --file MEMORY.md --prefer local` |
| File from the private clone | `memory-sync sync --file MEMORY.md --prefer remote` |

You can also edit the copies to match and sync again. If concurrent pushes cause a Git conflict, inspect the dedicated memory clone before resolving the rebase or merge. Leave your development repositories untouched.

The default data directory is `~/.local/share/claude-memory-sync/`. If you set `CLAUDE_MEMORY_SYNC_HOME`, adjust the paths in this guide and make sure the variable is available to Claude Code.

## Share global rules

The plugin syncs Markdown between `~/.claude/rules/` (or `$CLAUDE_CONFIG_DIR/rules/`) and `global/rules/` in your **private** repository. Rules are plaintext. Someone who can write to this repository can change how Claude behaves in every project on a receiving computer. Enable broad access only if you trust all writers and can share the files.

### Enable all current and future rules

After upgrading, run this command once on each machine from any directory. Start on the computer with the rules you want to send.

```bash
memory-sync rules allow-all
```

This saves permission for the active Claude profile on that machine and immediately syncs eligible rules in **both directions**. If you use multiple `CLAUDE_CONFIG_DIR` paths, enable each separately. Files can arrive from either computer, including files created later without an `fn-` prefix. For example, `rules/team/Review notes.md` keeps its relative path under `global/rules/team/Review notes.md`. Restart Claude to load imported rules.

- **Preview first** with `memory-sync rules allow-all --dry-run`. It uses local files and the cached private clone. It does not change permissions, contact GitHub or write files. With `"dry_run": true`, `"allow_all": true` shows the proposed scope. Run `memory-sync rules status` to check the saved permission. The next real sync may find new remote changes.
- **Keep a file private** with `memory-sync rules exclude private.md "team/Local notes.md"` on each machine before enabling. Supply exact paths relative to the rules folder. Exclusions apply in both directions and across profiles sharing a plugin configuration. To restore access while this mode is active, use `memory-sync rules allow "team/Local notes.md"`. For a nested or mixed-case name, this clears the exclusion and leaves discovery dependent on `allow-all`.
- **Check coverage** with `memory-sync rules status`. Look at `allow_all`, `matched_local`, `protected`, `excluded` and the reasons in `skipped`. `matched_remote` reflects the cached clone. To confirm delivery, [check GitHub](RUNBOOK.md#check-what-reached-github).
- **Retry** with `memory-sync rules sync` if the network was unavailable. The setting survives a failed transfer. Review `conflicts` even if other files arrived. If a previous push left unpublished changes outside global rules, `allow-all` stops before sending them. [Inspect the private clone](#security-and-troubleshooting) before retrying.
- **Narrow access** with `memory-sync rules disable-all`. Exact grants, the FN pattern and exclusions remain in effect. Check `rules status` for earlier grants, especially if you previously ran `rules allow *.md`. Disabling or excluding leaves files and Git history in place.

Future discovery runs during the next successful sync hook (`SessionStart`, `Stop` or `SessionEnd`), `memory-sync rules sync` or `memory-sync sync-all`. The plugin does not watch the filesystem between sessions. It adds no new hooks and does not edit `CLAUDE.md`, `AGENTS.md` or Claude settings.

### What gets protected

Protection applies in both directions, even to previously authorized files. The plugin checks the Claude profile's `.pilot-manifest.json` and `~/.qualitylayer/manifest.json` for managed paths. If `QUALITYLAYER_HOME` is an absolute path, it also checks `$QUALITYLAYER_HOME/manifest.json`. A malformed manifest stops rule sync. Check the relevant installation before retrying.

To cover older installations without manifests, these top-level filenames from [Pilot 10](https://github.com/maxritter/qualitylayer/tree/v10.0.0/pilot/rules) and [Pilot 11](https://github.com/maxritter/qualitylayer/tree/v11.0.10/pilot/rules) are reserved even if the tools are no longer installed.

| Group | Reserved files at the root of the rules directory |
| --- | --- |
| Tools | `browser-automation.md`, `cli-tools.md`, `mcp-servers.md`, `mobile-development.md` |
| Development | `code-review-reception.md`, `development-practices.md`, `documentation-sync.md`, `response-shape.md`, `task-and-workflow.md`, `testing.md`, `verification.md` |
| Standards | `standards-backend.md`, `standards-blazor.md`, `standards-dotnet.md`, `standards-frontend.md`, `standards-golang.md`, `standards-python.md`, `standards-typescript.md` |

A tool may add a file outside these names and manifests. Check the preview on **both machines** and exclude any other managed files before enabling. Use a distinct name for personal rules that would otherwise be protected. Existing copies in Git and their history remain in place.

**File checks.** Automatic discovery includes regular, non-hidden `.md` files in the rules directory and its subdirectories. Spaces and accents are supported. Use printable names of at most 255 UTF-8 bytes per component. Avoid backslashes, colons, `*`, `?`, brackets, leading or trailing whitespace and trailing dots. Keep spelling and case consistent across machines to avoid filename collisions. Symlinks, invalid UTF-8, possible credentials and files over 256 KiB are skipped. The scope is limited to 1,000 rules and 20 MiB per side. A skipped path stays out of the exchange on both sides in that run. Keep paths portable between Ubuntu and macOS. Rule text is copied verbatim, including absolute paths.

### Automatically discover FN rules

For a narrower scope, leave `allow-all` off or run `memory-sync rules disable-all` first. Choose one option on each machine. Keep the single quotes to prevent shell expansion.

| Discovery | Command |
| --- | --- |
| New local names | `memory-sync rules allow-pattern 'fn-*.md'` |
| New local and remote names | `memory-sync rules allow-pattern 'fn-*.md' --include-remote` |

The first option also syncs names that already exist locally in both directions. Only the top-level `fn-*.md` pattern is supported. Between the prefix and extension use 1 to 117 lowercase ASCII letters, digits, hyphens or underscores. Run `memory-sync rules sync` to exchange the authorized files. Use `memory-sync rules exclude-pattern 'fn-*.md'` to remove the pattern. Individual grants remain in effect.

### Authorize individual filenames

To share just a few rules, keep broad discovery and the pattern off. Authorize the same lowercase top-level filenames on both machines, including the machine that has yet to receive them.

```bash
memory-sync rules allow review-checklist.md issue-links.md
memory-sync rules sync
```

For manual rule edits and sync commands the plugin waits up to 120 seconds for another transfer to finish. If the wait expires, let the active transfer finish and retry. Leave the lock file in place. The read-only `memory-sync rules status` command is available while the lock is held.

### Resolve rule conflicts

The first sync preserves both copies if their contents differ. Once there is a shared baseline, a one-sided edit syncs automatically with a local backup. Different edits on both machines cause a conflict.

**Global rules have an extra deletion safeguard.** If a previously synced rule disappears on one side, the plugin reports a conflict. To restore the rule, explicitly select the copy that still exists.

| Keep | Command |
| --- | --- |
| Local rule | `memory-sync rules sync --file dependency-versions.md --prefer local` |
| Rule from the private clone | `memory-sync rules sync --file dependency-versions.md --prefer remote` |

To stop syncing a rule in this plugin configuration, run `memory-sync rules exclude dependency-versions.md`. The local file and remote history remain intact. Reauthorizing the filename starts a fresh comparison. Backups and conflict records stay under `~/.local/share/claude-memory-sync/conflicts/`.

## Capture review decisions

Learning records decisions **you state in Claude Code**. It reads local transcripts even when encrypted session sharing is off. It uses English and Spanish text patterns, with no model or external analysis service. It cannot infer every outcome of a review, read a PR on GitHub or determine what a bare “yes” refers to. Assistant suggestions and tool output do not count as your decisions.

**Check privacy before enabling.** Accepted text, rationale, references, dates and session IDs can reach the private repository as **plaintext**. A global rule can influence unrelated projects. Filters cannot catch every secret, pasted instruction or customer detail. Use review-only mode when you need to check each item before publication. Protect pending items, local history and backups under `~/.local/share/claude-memory-sync/learning/` too. Disabling session uploads does not disable learning.

### Choose a capture mode

[Upgrade](#upgrade-an-existing-installation) first. On each computer where you want to capture decisions, enter an authorized work repository, check `memory-sync projects status` and choose **one** mode.

| Goal | Command |
| --- | --- |
| Review every candidate for this project | `memory-sync learning enable --review-only` |
| Save clear new project decisions automatically and review global ones | `memory-sync learning enable` |
| Save clear new project and global decisions across all authorized projects | `memory-sync learning enable --authorize-all --auto-global` |

Check `memory-sync learning status` and `memory-sync rules status`. Learning commands accept `--cwd PATH` to select the work project. The `--authorize-all` option sets the default for current and future eligible projects and replaces project-specific learning choices. Set any per-project overrides afterward. Run `memory-sync learning sync` before switching modes so you can catch up under the previous settings.

Project eligibility still follows the configured roots, grants and exclusions. Global files also need [rule access](#share-global-rules) through `allow-all`, the FN pattern or an individual grant. Reserve `fn-learned-*.md` for generated rules. Keep Quality Layer files out of the grants. If you have an older custom rule asking Claude to write review decisions, check whether it duplicates this workflow before running both.

### State the decision

In Claude Code, send one decision per message. These are two independent examples. Use a stable topic of up to 48 characters. Separate lowercase ASCII words or numbers with single hyphens. Supply a reason or reference when useful.

```text
Decision [project:pagination]: Use cursors | Why: Stable ordering | Ref: PR #42
Decisión [global:reviews]: Escribir los comentarios en inglés | Motivo: Consistencia | Ref: PR #42
```

Once accepted, the first creates a project note `review-pagination.md` with a link in the native `MEMORY.md`. The second targets `~/.claude/rules/fn-learned-reviews.md`. To share just that filename, authorize it with `memory-sync rules allow fn-learned-reviews.md` on both machines. If both computers use `allow-all` or the FN pattern with `--include-remote`, the file is already covered unless excluded or protected. Restart Claude to load new global rules.

A clear statement such as “Decidimos usar paginación por cursor porque evita duplicados” can also qualify. Use the explicit form when a decision changes. Reuse the same scope and topic so the plugin can flag a replacement. Different phrasing can produce a different inferred topic. Always verify a historical decision against the current code, documentation and project policies.

**Recognition limits.** Keep the message to 1,100 characters and the decision and reason to 480 characters each. Use plain text. References such as `PR #42`, `issue #42` and `ABC-123` work. URLs, multiline text, common credential patterns and temporary exceptions are skipped. Some preferences and uncertain statements go to review.

The scanner reads complete JSONL records in pages and saves a local checkpoint for live turns. It skips malformed records and lines larger than 1 MiB. An unfinished last line waits for a later scan. Live capture requires a matching session ID and a timestamp with a time zone from the current activation period. A missing working directory forces review. A directory outside the checkout or in another nested repository is skipped. If a conversation predates activation, use backfill.

### Review decisions across projects

On the computer holding the local decisions, use the same Claude profile you used to capture them. The three commands below work from any directory. If you need to scan older conversations first, follow [Recover older decisions](#recover-older-decisions). Listing and approving read the existing candidates without scanning transcripts.

**Review the proposed changes.** The list can display private text, references and local checkout paths. Keep its output private. The offline preview uses the local files and the existing private clone. It makes no changes and does not contact GitHub.

```bash
memory-sync learning list --all
memory-sync learning approve-all --all --dry-run
```

The list returns a JSON array of `pending` and `ready` items with their project and checkout. It covers authorized projects discovered under the configured roots with learning enabled. Checkouts with the same project ID share one decision history. Without `--all`, both commands use the current project or the one selected with `--cwd PATH`.

Read the preview before proceeding. Check the scope and topic of each decision against current policy. **Approval publishes eligible decisions as plaintext Markdown** in the private memory repository, even if you disabled encrypted session uploads. A global rule can affect all projects. Review each global grant and keep Quality Layer files outside the allowed names.

**Approve the eligible decisions** only when you agree with the batch.

```bash
memory-sync learning approve-all --all
```

The command checks current data again. New candidates and remote edits between preview and approval can change the result. It can publish a selected project note and its shared `MEMORY.md` index or an authorized global rule. The batch counts as manual approval, including for backfilled decisions and explicit global decisions when automatic global capture is off. It preserves permissions, capture settings and hooks. It does not upload unrelated rules or run session sync.

| Field in `summary` | Meaning |
| --- | --- |
| `projects`, `candidates` | Project and decision counts for the review |
| `eligible`, `approved` | Decisions eligible for approval and decisions accepted by this run. The preview approves zero. |
| `held` | Decisions left for individual review |
| `errors` | Problems that prevented completion |

Only explicit decisions are eligible. Preferences, ambiguous statements, competing decisions on one topic and replacements need individual review. A global topic can conflict across projects. A global decision also requires authorization for its generated rule. The batch does not overwrite a manually managed file or choose a winner in a conflict.

An exit code of `0` can still mean some decisions were held. Code `3` means the run encountered errors and may have made partial progress. Code `1` can indicate a setup problem. Recheck `memory-sync learning list --all` before retrying. For individual [approval or rejection](#review-pending-items), pass the listed checkout path with `--cwd`, for example `memory-sync learning approve ID --cwd "/path/to/project"`.

### Review pending items

After the turn finishes, allow the background worker to run. In the source project, inspect pending decisions and history.

```bash
memory-sync learning list
memory-sync learning history
```

The list includes `pending` items for your review and `ready` items awaiting automatic processing. History also includes `accepted`, `superseded` and `rejected` items. These are local records. An accepted decision can still be waiting for a successful Git push.

Review the text, scope and reason before approving. Substitute actual identifiers in these commands.

| Action | Command |
| --- | --- |
| Accept one decision | `memory-sync learning approve ID` |
| Replace a previous decision on the same topic after checking both | `memory-sync learning approve ID --replace OLD_ID` |
| Dismiss a candidate | `memory-sync learning reject ID` |
| Catch up on messages since activation and retry synchronization | `memory-sync learning sync` |

Approval and automatic publication first synchronize the affected scope. A manual `learning sync` exchanges both the project's memory and authorized rules, including any unrelated edits. Check a pending item's `hold` and `replaces` fields when present. An unmanaged or manually edited file blocks replacement. If appending a link would take the memory index over 200 lines or 25,000 bytes, shorten the index after reviewing it and retry approval.

A decision replacement and a [file sync conflict](#resolve-memory-conflicts) require separate checks. Review both copies of any conflicting Markdown file before resolving it. Verify delivery on the other computer with `memory-sync sync` in the same project and `memory-sync rules sync` for authorized global rules. The receiver can use published files with learning off. If a push failed and you later excluded that project, the plugin stops further pushes until you review the unpublished commit in the private clone. Do not force-push.

### Recover older decisions

Start on the computer with the original local transcripts. Enable learning for the project, using `--review-only` if you want to review future turns too. Preview the current project first. A backfill reads local history, including turns from before activation. It does not fetch and decrypt remote session archives.

```bash
memory-sync learning backfill --dry-run
```

The preview reports counts without saving decisions. Check `project`, `sessions`, `added`, `duplicates` and `failed`. Review any failures before relying on the result. If the project and scope are correct, queue the results for local review.

```bash
memory-sync learning backfill
memory-sync learning list
```

To narrow the scan, use `memory-sync learning backfill --session UUID --dry-run`. To cover discovered projects with learning enabled under the configured roots, use `memory-sync learning backfill --all --dry-run`. Run `memory-sync learning backfill --all` from an authorized checkout to queue results. [Review all projects together](#review-decisions-across-projects) from any directory. **Backfill always requires approval**, including in automatic mode. The local history identifies duplicates by scope, topic and normalized decision text. Changing only the reference or reason does not create a new decision. Rejected or superseded wording also stays deduplicated. Rephrase a correction under the same topic to propose it again. For full encrypted conversations, use [session uploads](#5-upload-existing-conversations).

To stop capture on a computer, run `memory-sync learning disable`. Already published files remain subject to normal project and global rule sync. Previously shared files and Git history persist. To reverse a decision, review the current note or rule and approve a corrected decision with the same topic.

## Set up encrypted sessions

Session sync is **off by default**, even if you enabled memory sync for every project. A full transcript may include messages, file paths, passwords, customer data, source code, and tool output. Confirm that you can store encrypted copies of this material in your chosen repository.

### 1. Install age on both machines

On Ubuntu, use APT.

```bash
sudo apt update
sudo apt install age
```

On macOS, use Homebrew.

```bash
brew install age
```

Run `age --version` and `command -v age-keygen` in the shell that launches Claude. Both tools must be on its `PATH`. The plugin supports native X25519 identities, including those created by older Ubuntu packages, and post-quantum identities. For post-quantum identities, use age 1.3 or later on both machines.

### 2. Generate one identity and share it securely

If you already have an identity, use it. Generating a new key will not give you access to earlier snapshots. For a new setup, run this block **only on the first machine**.

```bash
(
  set -e
  umask 077
  dir="$HOME/.config/claude-memory-sync"
  mkdir -p "$dir"
  chmod 700 "$dir"
  if [ ! -e "$dir/session.agekey" ] && [ ! -L "$dir/session.agekey" ]
  then
    age-keygen -o "$dir/session.agekey"
    chmod 600 "$dir/session.agekey"
  fi
)
```

**Keep the private key out of Git, including private repositories, and out of chat.** Make a secure backup. Transfer the same identity file to the second machine using a trusted channel, such as SCP over SSH after verifying the host. Keep it outside all project roots and the memory clone. On the receiving machine, use a private directory with mode `700` and a regular file owned by your user with mode `600`.

Verify that both machines print the same **public** recipient.

```bash
age-keygen -y "$HOME/.config/claude-memory-sync/session.agekey"
```

Keep each machine's `config.json` separate. Each device needs a unique ID, which the plugin generates when you first enable sessions.

### 3. Authorize sessions on each machine

If sessions are already enabled, skip to [Add another project](#add-another-project). For a new setup, choose one of the following scopes. To start with a single project, use the authorized project URL or substitute `--allow local/tools` for a [registered local project](#projects-without-origin). Run these commands inside its checkout.

```bash
memory-sync sessions enable \
  --identity "$HOME/.config/claude-memory-sync/session.agekey" \
  --allow git@github.com:ORG/PROJECT.git \
  --confirm-sensitive
memory-sync sessions status
```

To enable sessions for **every project already eligible for memory sync**, use this alternative. It also covers future projects if your memory settings allow them.

```bash
memory-sync sessions enable \
  --identity "$HOME/.config/claude-memory-sync/session.agekey" \
  --authorize-all \
  --confirm-sensitive
memory-sync sessions status
```

Each `sessions enable` call **replaces the session scope on that machine**. Repeat `--allow` in the same command for every project you want to keep. Memory permissions, configured roots, and exclusions still apply. Enabling sessions leaves global rules alone and will not silently switch to a different encryption key.

#### Add another project

In the project's Git directory on each machine, run the following commands.

```bash
memory-sync sessions allow
memory-sync sessions status
```

`sessions allow` adds the current project to this machine's existing session permissions. It preserves earlier approvals, the encryption identity, and the device ID. It requires session sync to be enabled and the project to be eligible for memory sync. Running it again is safe. The command itself uploads nothing. Future authorized turns can sync automatically.

If you see `Session synchronization not authorized for this project`, check which project you opened before using `sessions allow`. If the project is outside the configured roots or excluded from memory sync, [review project access](#change-project-access) first.

#### Read the session counts

Run `memory-sync sessions status` inside the checkout. Check `project` and `authorized` first. The command checks the remote only for an authorized project and never pushes. An unavailable count is `null`. A zero means the count was available and empty.

| Field | Meaning for the selected project |
| --- | --- |
| `local` | Unique local session IDs found in top-level `UUID.jsonl` files. |
| `remote` | Unique synced session IDs across all devices. Multiple device copies count once. |
| `new` | Local sessions without a snapshot from **this device**. A copy from another device still counts toward `remote`. |
| `updated` | Local transcripts that extend this device's published copy with more data. |
| `synced` | Local transcripts that match this device's published copy. |
| `unknown` | Local sessions that could not be safely compared or updated. Check `unknown_sessions` for the affected IDs and errors. |
| `pending` | The sum of `new` and `updated`. Review `pending_sessions` for IDs, sizes in bytes, and reasons. |
| `queued` | Jobs in this project's local upload queue. Inspect `queue` for details. A queued job may also be pending. |

For example, if you have four local sessions, three published copies, and no later edits, expect `new = 1`, `synced = 3`, and `pending = 1`. After all four sync, adding a turn to one of them can leave `local = 4` and `remote = 4` while `updated = 1`. A second computer with no local transcripts can report `local = 0`, `remote = 4`, and `pending = 0`. It can still resume a remote conversation.

The plugin compares transcript contents against the published snapshots for this device. A local metadata cache under `~/.local/share/claude-memory-sync/session-index/` avoids repeated decryption when the files and snapshots have not changed. The first check after an upgrade can take longer and may need the age identity to decrypt existing snapshots. A successful [restore](#4-choose-a-conversation) on the receiving machine verifies that it can read the data.

Use `--cwd` with `sessions allow`, `sessions status`, `sessions flush`, or `sessions sync-all` to select a checkout from another directory.

```bash
memory-sync sessions status --cwd "$HOME/git/PROJECT"
```

### 4. Choose a conversation

From the work project, run `memory-sync sessions resume --latest` to continue the last synced conversation. The command refreshes the private clone before choosing a snapshot.

| Goal | Command |
| --- | --- |
| Resume the latest session from a specific device | `memory-sync sessions resume --latest --device DEVICE_ID` |
| List available session and device IDs | `memory-sync sessions list` |
| Resume a specific conversation | `memory-sync sessions resume UUID` |
| Require the same project commit | `memory-sync sessions resume --latest --strict-revision` |
| Decrypt the latest snapshot and print its local path | `memory-sync sessions restore --latest` |

Use either a UUID or `--latest`. If the same UUID has copies on several devices, add `--device DEVICE_ID` to select the one you want.

**How the plugin chooses the latest session.** It follows the first-parent Git history of the updated private clone to find the most recently changed snapshot that still exists for the current project ID. It considers all project branches and devices, including the current device. An update to an older conversation can make it the latest. Bulk uploads use file modification times to order the commits. Once the snapshots are in Git, `--latest` follows commit order.

The plugin makes one commit per changed snapshot. If an external commit changes several snapshots together, the first valid path Git returns wins. The command fails if no snapshot matches the project and device filter. It also stops if the selected snapshot fails validation or decryption, so you cannot accidentally resume an older conversation.

**When the project commit has changed.** Both `resume` and `restore` compare the commit recorded in the snapshot with your current project commit. A mismatch triggers a warning by default. Use `--strict-revision` to stop or the legacy `--allow-revision-mismatch` to silence the warning. The flags are mutually exclusive. All modes still verify authorization, project, session, device, key, and snapshot integrity.

`resume` decrypts into a private temporary directory, starts `claude --resume /path/to/transcript.jsonl --fork-session` from the project root, and removes the temporary copy when Claude exits. The continuation receives a new UUID. Check local paths, previous command results, and Quality Layer task state before continuing. Only resume conversations from trusted sources. Encryption does not prove who created a snapshot.

`restore` leaves a decrypted file on disk with mode `600`. It writes the file path to standard output and messages to standard error. You can pass the path to a compatible launcher and remove the copy afterward.

```bash
if FILE="$(memory-sync sessions restore --latest)"
then
  claude --resume "$FILE" --fork-session
  rm -- "$FILE"
  rmdir -- "$(dirname "$FILE")"
fi
```

Keep temporary copies outside Git. An abrupt exit can leave files in `~/.local/share/claude-memory-sync/session-imports/`.

### 5. Upload existing conversations

For Markdown memory such as `MEMORY.md`, use [`memory-sync sync`](#sync-existing-memory-for-one-project) for the current project or [`memory-sync sync-all --memory-only`](#sync-memory-across-multiple-projects) for eligible projects across your configured roots.

The automatic hooks sync authorized conversations as you use them. To include older conversations and changes made before this upgrade, run the following commands on the computer that has the transcripts. Claude can stay open. If another transfer holds the sync lock, let it finish first.

```bash
memory-sync sessions status
memory-sync sessions sync-all --dry-run
```

Review the project and [session counts](#read-the-session-counts). If you reused a checkout directory for a different repository, verify the listed UUIDs belong to this project before uploading. Both status and the preview list each pending transcript's UUID (`session`), original size (`bytes`), and `reason` in `pending_sessions`. The preview can fetch and compare encrypted snapshots. It sends no transcripts. A pending file still has to pass validation before upload.

If you are authorized to share the pending transcripts, upload them and check the result.

```bash
memory-sync sessions sync-all
memory-sync sessions status
memory-sync sessions list
```

`memory-sync sessions sync-all` handles **one authorized project**. It looks for top-level `UUID.jsonl` transcripts, skips symbolic links and nested files such as subagent logs, and ignores filenames that are not session UUIDs. It publishes new transcripts and append-only updates from this device, starting with the oldest file modification time. It skips matching copies and preserves remote history if a transcript disappears, shrinks, or diverges. For queued uploads, the plugin keeps the project revision recorded by the hook. Otherwise, it records the current project commit. A new upload can change which conversation [`--latest` selects](#4-choose-a-conversation).

The summary reports `uploaded`, `skipped`, `deferred` and `failed`. Check `deferred_sessions` for the IDs. A [deferred session](#sync-an-active-session) has more data queued and may also appear as pending. Check `memory-sync sessions status` for the latest comparison. A partial failure returns a nonzero exit code. If a conversation diverged, keep both copies and resume the desired snapshot as a fork. Check `~/.local/share/claude-memory-sync/sync.log` for details.

To sync a single conversation immediately, replace `UUID` with its session ID and run the following command.

```bash
memory-sync sessions sync UUID
```

In a single-session result, `snapshot_bytes` gives the size of the complete records before compression. The command can return `changed: true` and `deferred: true` together. The push updated the snapshot while newer bytes were waiting for the next pass. A repeat with `changed: false` can mean that all complete records had already reached GitHub. Check `memory-sync sessions status` before switching machines.

#### Large conversations

Automatic and manual uploads support transcripts up to **512 MiB** before compression. For transcripts over **16 MiB**, the [background queue](#background-queue-and-retries) combines closely spaced updates to reduce CPU usage, network traffic, and Git history growth. If the file exceeds 512 MiB, keep it intact and start a new conversation for future work.

The plugin compresses large transcripts with gzip, divides the compressed stream into blocks of up to 16 MiB, and encrypts each block with age. The encrypted manifest records the order and checksums of any additional blocks. When a conversation only grows, the blocks before the new text usually stay identical and keep their existing encrypted files. Each update still publishes a new manifest, which carries the first block, and the blocks at the end that changed, so a long-running conversation can consume substantial disk space and bandwidth. Use the usual `resume` or `restore` command on the other computer. The plugin handles reassembly and decompression.

### 6. Verify a round trip

1. On the first machine, start a conversation in an authorized test project. Give Claude a unique code and ask it to keep it in the conversation only. Wait for the background upload. In a separate terminal in that checkout, run `memory-sync sessions status` and inspect the counts.
2. On the second machine, open the same project in a terminal and run `memory-sync sessions resume --latest`. Ask Claude for the code without repeating it or letting Claude read files.
3. Add a second code to the resumed conversation. After it syncs, run the same command on the first machine and ask for both codes in order.
4. If the project commits differ, check that the plugin warns and continues. Compare `git status --short` and `git rev-parse HEAD` before and after resuming. You can separately test `--strict-revision` to confirm it blocks the mismatch.

To check automatic download specifically, inspect the private clone before and after starting Claude, **before** running any session command that contacts the private repository.

To test [active sync](#sync-an-active-session), send a harmless marker on the first machine. During the response, run `memory-sync sessions sync-all` in a second terminal in the same test project. Keep Claude open. A fast response can finish before the check, so `deferred` may be zero. Give the worker time to finish, check `memory-sync sessions status` and verify the marker on the second machine.

To test the timer separately, use an authorized test conversation larger than 16 MiB. Send several messages without running any manual upload commands. Check `queue` with `memory-sync sessions status`. After the [scheduled upload](#how-automatic-sync-works) and any follow-up pass, verify that the job clears and the conversation is `synced`. To test shutdown, repeat the test and close Claude after a response.

### Snapshot format and retention

- Each device stores its snapshot at `sessions/<project-id>/<session-uuid>/<device-id>.jsonl.age`. Snapshots include the project, session UUID, device ID, and Git revision.
- Transcripts up to 16 MiB retain the previous format. For multipart snapshots, the same path holds an encrypted manifest and a sibling `<device-id>.parts/` directory holds the encrypted parts. Keep these files together. The plugin commits them as one snapshot.
- Repository names, IDs, sizes, and Git history remain visible. The private clone never receives plaintext JSONL from the plugin. A file starting with `age-encryption.org/v1` has an age header. Verify recovery by actually resuming it.
- The plugin checks the native transcript path and publishes only complete, validated JSONL records. It rejects symlinks, unexpected locations, and files over the applicable [size limit](#large-conversations). Separate subagent files, checkpoints, and other plugins' state are excluded.
- Each device writes its own copy. The plugin refuses to overwrite divergent history. Resume a fork to continue a conversation on another machine.
- Every changed snapshot adds one or more Git blobs. Repeated snapshots of long conversations can grow the repository considerably. There is no automatic history pruning.

To stop future session uploads on the current device, run the following command.

```bash
memory-sync sessions disable
```

Disabling sessions clears the local session queue and leaves memory and rule permissions intact. Existing Git commits remain in the private clone. If a push would include session history for a project or device that is no longer authorized, the plugin blocks the push until you [review the unpublished commits](#security-and-troubleshooting). Deleting a local conversation also leaves its published snapshots intact. If the private key leaks, treat the encrypted history as potentially exposed.

## Check compatibility with Quality Layer

1. Before upgrading, record `claude plugin list` and inspect `/hooks` in Claude Code. Note any hooks your Quality Layer installation provides. After upgrading, run `memory-sync doctor`, check the rule protections and compare the hook list. The diagnostic cannot test a live review.
2. Record the contents of a managed rule on each computer. Run `memory-sync rules allow-all --dry-run` and check that the rule appears in `protected`. Exclude any additional managed files on both computers. In an isolated test profile, enable `rules allow-all` on both computers and create a harmless rule such as `memory-sync-smoke.md` on the first.
3. Run `memory-sync rules sync`. Check the file under `global/rules/` in the private clone and confirm the working tree is clean.
4. On the second machine, run the same sync command. Verify the contents, edit the test rule, sync again and confirm the change on the first machine. Confirm that each managed rule still matches the local copy you recorded.
5. If you use session sync, choose a test project with harmless transcripts that you intend to authorize on this machine. Record `git status --short`, then run `memory-sync sessions allow`, `memory-sync sessions status`, and `memory-sync sessions sync-all --dry-run`. Verify the project and pending count before trying a real upload. [Test a round trip](#6-verify-a-round-trip) with a queued conversation if one is available.
6. In a disposable project, enable review-only mode and send a [sample decision](#state-the-decision). Check `memory-sync learning list --all` outside the checkout and preview with `memory-sync learning approve-all --all --dry-run`. Confirm that the shared Markdown is unchanged. In an isolated profile containing only test data, approve the batch. Verify the note on the second machine and compare the Quality Layer files with your baseline.
7. In a test setup where every grant is safe to exercise, run `memory-sync sync-all --dry-run` and then `memory-sync sync-all` outside any Git project. Check the summary and confirm the test rule and note reached the second machine. Compare the hooks with your earlier list. Run your usual Quality Layer review in a new session and a resumed one. Check that its review decisions still appear, its rules and settings are unchanged, and the plugin leaves no new files in your project.
8. Run `memory-sync rules exclude memory-sync-smoke.md` on both machines. Excluding the filename preserves the local files and Git history.

The queue runs through Claude Memory Sync's existing hooks. Its worker processes authorized session uploads. [Rule protections](#what-gets-protected) apply to global rule sync. The plugin does not manage Quality Layer's planning or review workflow. Compatibility depends on your launcher, plugin policies, and rules. The plugin cannot infer ownership for every filename or tell whether two instructions conflict.

## Security and troubleshooting

- If a checkout is missing or a batch failed, start with `memory-sync doctor --history 5`. [Review the runbook](RUNBOOK.md#diagnose-sync-issues) for nested repositories, worktrees and exit codes.
- Review imported memory and rules as carefully as local instructions. The plugin labels an imported memory index as historical context. Its contents can still influence Claude.
- Memory and rule checks reject symlinks, non-regular files, invalid UTF-8, files over 256 KiB, and some common credential patterns. Each project memory tree is limited to 1,000 files and 20 MiB. These checks cannot detect every secret or identify all customer data.
- If an upload is delayed, check `memory-sync sessions status` on the sending machine. Inspect `queue`, `unknown_sessions`, any `error` field, and the local `sync.log`. If Git or SSH access failed, restore connectivity and run `memory-sync sessions flush` in the project. Keep native transcripts in place during retries.
- If you revoked permission after an interrupted push, inspect `git status -sb` and `git log --oneline --name-only @{upstream}..HEAD` inside the **private memory clone**. The plugin blocks pushes containing unauthorized project memory, session or global rule history, even when a later sync concerns only memory or rules. Keep a secure backup and review those commits before deciding what to publish.
- If Git reports a dirty or diverged memory clone, review its status, changes, and history before retrying. Avoid force-pushing or rewriting shared history to resolve a sync problem.
- Store local backups, logs, queue metadata, comparison caches, conflict copies, and decrypted session files securely. The plugin publishes only through its dedicated Git clone.

## Tests

Run the test suite from the plugin source directory.

```bash
python3 -B -m unittest discover -s tests -v
```

Tests use temporary Git repositories and two clones to cover decision extraction, cross-project review, transcript scanning, memory sync, conflicts, rules, local registrations, named remotes, project permissions, session comparisons, background uploads, bulk uploads, and session selection even when machine clocks disagree. Most session tests simulate age and the Claude launcher. An additional integration test runs with real encryption when `age` and `age-keygen` are installed. For an end-to-end check, [verify a round trip](#6-verify-a-round-trip) and run your normal Quality Layer workflow on both machines.

## Uninstall

If you have queued work to keep, run `memory-sync sessions flush` in each affected checkout and check the results before uninstalling. Stop learning if enabled and disable sessions to cancel remaining session jobs. A detached worker can otherwise keep retrying after plugin removal. From the plugin source directory, run the following commands.

```bash
memory-sync learning disable
memory-sync sessions disable
bash uninstall.sh
```

This removes the user-scoped plugin and preserves native memory, the private clone, and backups. To remove the local marketplace as well, run `claude plugin marketplace remove local-memory-sync`. Neither step deletes the repository or its history on GitHub.

## Official references

- [Claude Code memory](https://code.claude.com/docs/en/memory)
- [Claude Code hooks](https://code.claude.com/docs/en/hooks)
- [Claude Code CLI reference](https://code.claude.com/docs/en/cli-reference)
- [Plugin manifests](https://code.claude.com/docs/en/plugins/manifest-reference)
- [Installing plugins](https://code.claude.com/docs/en/plugins/install)
- [Creating a plugin marketplace](https://code.claude.com/docs/en/plugins/create-marketplace)
- [age documentation](https://github.com/FiloSottile/age)
