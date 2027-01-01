# Claude Memory Sync · Operations runbook

[Español](RUNBOOK.es.md) · [README](README.md) · [Documented release](https://github.com/smarcet/claude-memory-sync/releases/tag/v1.3.2)

**Ubuntu and macOS · 1.3.2** · [Command reference](#command-reference)

[Bulk approval](#approve-decisions-across-projects) · [Sync everything](#sync-everything) · [Global rules](#global-rules) · [Review decisions](#review-decisions) · [Switch computers](#switch-computers) · [Upgrade](#upgrade) · [Install](#install) · [Enable sessions](#enable-sessions) · [Verify](#verify) · [Troubleshoot](#troubleshoot)

## Daily use

With 1.3.2 installed, run one command from any directory on Ubuntu or macOS.

```bash
memory-sync sync-all
```

**When switching computers**, run it first on the source and then on the destination. To continue the conversation, enter the work project on the destination and run `memory-sync sessions resume --latest`.

**Before the first transfer**, preview with `memory-sync sync-all --dry-run`. If you enabled sessions, the command can upload older encrypted conversations too. Use `memory-sync sync-all --memory-only` to sync just project notes.

**Check the result.** Look for `"ok": true` and `"dry_run": false`. In `summary`, check that `sessions_pending`, `sessions_unchecked` and `queued` are zero. A positive `learning_pending` means [decisions await review](#approve-decisions-across-projects). [Read the details](#check-the-result).

## Upgrade

Once per computer, finish pending transfers, close Claude and run this block in a terminal if you cloned the plugin to `~/git/claude-memory-sync`. Review any conflicting local Git changes before proceeding.

```bash
cd "$HOME/git/claude-memory-sync" &&
git switch main &&
git pull --ff-only origin main &&
bash install.sh --upgrade &&
memory-sync version &&
claude plugin list
```

Check the version and restart Claude. The upgrade keeps permissions, keys and settings. You can skip initial setup and project authorization.

To install 1.3.2 specifically, extract the [release ZIP](https://github.com/smarcet/claude-memory-sync/releases/download/v1.3.2/claude-memory-sync-1.3.2.zip) into a fresh directory and run the commands starting with `bash install.sh --upgrade` from the extracted plugin directory.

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

1. [Upgrade](#upgrade) both computers. Let Claude finish active turns. Use the usual Claude profile on each computer, including `CLAUDE_CONFIG_DIR` if set.
2. Check permissions and preview the inventory from any directory on the sending computer.

```bash
memory-sync version
memory-sync status
memory-sync rules status
memory-sync sync-all --dry-run
```

The preview reports local counts and compares authorized sessions with the remote. Comparison can fetch Git objects and update caches. The preview skips uploads, queue changes, Markdown merge simulation and new decision scans. To check individual UUIDs, run `memory-sync sessions sync-all --dry-run` inside the work project.

If the scope is correct, run this command on the source. When it finishes, preview the scope on the receiving computer and repeat the command there. **Both computers can upload changes.**

```bash
memory-sync sync-all
```

- Exchanges notes in discovered, eligible projects under the configured roots. Skips the private destination and excluded projects.
- Syncs existing authorized rules in one shared pass, even with no eligible checkout. There is no need to add `rules sync`. Restart Claude to load newly received rules.
- Where learning is enabled, catches up on missed turns since activation. Accepted decisions travel with notes and rules. Pending decisions stay local. Use [backfill](#recover-earlier-decisions) to recover earlier decisions.
- Encrypts and uploads new or extended local sessions up to 512 MiB in authorized projects. Retries the queue for this device and profile, clearing only confirmed jobs. To resume a conversation, follow [Switch computers](#switch-computers).

### Check the result

The command returns one JSON object. If a script used to read one line per project, iterate over the `projects` array. Check `ok`, `dry_run`, `memory_only` and the `summary` object.

| Fields in `summary` | What to check |
| --- | --- |
| `projects`, `skipped` | Compare the included projects with your roots, remotes and exclusions. |
| `memory_changes`, `rule_changes` | Counts include both directions. Zero may mean both copies already match. |
| `sessions_uploaded`, `sessions_pending`, `queued` | For a complete transfer, look for zero pending and zero queued. A session may count toward both. |
| `sessions_unchecked` | Session-authorized checkouts whose comparison was incomplete. Inspect `errors` before relying on the pending count. |
| `learning_pending` | Review pending items with `memory-sync learning list --all`. Rerunning sync does not approve them. |
| `conflicts`, `errors` | Look for details in `global`, `projects` and `errors`. |

In the preview, inspect `global.local` and each project’s `memory.local` and `sessions.local` where available. If a step fails, zero counts may be incomplete.

Exit code `0` means the requested operation succeeded. A successful preview does not confirm an upload. Code `3` indicates errors, conflicts or incomplete work. Some changes may already have reached GitHub. Code `1` can indicate a setup issue. [Fix the cause](#troubleshoot) and rerun the command.

## Global rules

To exchange only authorized rules, run these commands from any directory. If your status already shows `"fn-*.md": "both"`, this includes new matching rules unless explicitly excluded.

```bash
memory-sync rules sync
memory-sync rules status
```

Look for `conflicts: []` in the first result. The `changes` count includes both directions. Zero can mean the copies already match. The second command reports local permissions without contacting GitHub.

### Configure once per computer

1. Check `memory-sync rules status` and review the files in `~/.claude/rules/`. If you use `CLAUDE_CONFIG_DIR`, check the `directory` field. Reserve the `fn-` prefix for files you own. The plugin cannot tell who created a rule.
2. Before enabling the pattern, exclude private files with `memory-sync rules exclude fn-private.md`, substituting the actual filename. Reapply exclusions from earlier releases.
3. Choose **one** option below. Keep the single quotes so the shell passes the literal pattern.

| Scope | Command |
| --- | --- |
| Discover new filenames on this computer | `memory-sync rules allow-pattern 'fn-*.md'` |
| Discover new local and remote filenames | `memory-sync rules allow-pattern 'fn-*.md' --include-remote` |

For automatic discovery in both directions, choose the second option on **both computers** only if you trust everyone with write access to the private repository. Imported rules can change Claude's instructions across all your projects. The first option also syncs files that already exist locally in both directions.

For your own rules with a different prefix, authorize each filename on both computers, even if the file has yet to arrive. For example, run `memory-sync rules allow review-checklist.md issue-links.md`. Avoid `rules allow *.md`, which can include Quality Layer files.

Run `memory-sync rules sync` on the source first, then on the receiving computer. Restart Claude to load newly received rules. The next successful sync hook (`SessionStart`, `Stop` or `SessionEnd`) or manual sync discovers new files. Creating a file while Claude is closed does not trigger an upload.

### Read the status

| Field | Meaning |
| --- | --- |
| `allowed` | Exact filename grants. This list can be empty with an active pattern. |
| `patterns` | `local` discovers local names. `both` also accepts new remote names. |
| `matched_local` | Local files matching the active pattern. They may also appear in `allowed`. |
| `excluded` | Explicit exclusions on this computer. These take precedence over the pattern. |

If eight exact grants include all five local matches, you have **eight distinct files**. A new rule such as `fn-new.md` can appear in `matched_local` without an entry in `allowed`.

The only supported pattern is `fn-*.md`. Use 1 to 117 lowercase ASCII letters, digits, hyphens or underscores between the prefix and extension. Only regular files directly inside the rules directory qualify. The plugin checks file size, encoding and some common credential formats. Review the contents before sharing. Absolute paths are copied verbatim and may differ between Ubuntu and macOS.

To stop discovery, run `memory-sync rules exclude-pattern 'fn-*.md'`. Individual grants remain active. Revoke one with `memory-sync rules exclude fn-example.md` or restore it with `memory-sync rules allow fn-example.md`, replacing the placeholder with the actual lowercase filename. Excluding a file preserves its contents and Git history.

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
git remote get-url origin
memory-sync learning status
memory-sync rules status
```

Using `--authorize-all` replaces project-specific learning choices and covers future eligible projects. Apply any project exceptions afterward. Keep pending items and history private on this computer.

For a global file, check the exact grant or [FN pattern](#global-rules) on both computers. With `"fn-*.md": "both"`, new `fn-learned-<topic>.md` files are already covered unless excluded. Review any older custom rule that also asks Claude to record decisions to avoid duplicate notes.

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

**Source computer.** [Enable sessions on both computers](#enable-sessions) before transferring a conversation. Wait for Claude to finish responding. In the work project, check the remote and process any queued uploads.

```bash
git remote get-url origin
memory-sync sync
memory-sync sessions flush
memory-sync sessions status
```

Confirm the project, `authorized: true`, `failed: 0` in the queue result and no errors. For a fully synced project, look for `pending: 0`, `unknown: 0` and `queued: 0`. If you intentionally keep older conversations local, check that the UUID you need is absent from `pending_sessions`, `unknown_sessions` and `queue`. A `null` count means the plugin could not verify it.

**Receiving computer.** Open the same work repository. The remote URL may use SSH or HTTPS. Check that the owner and project match.

```bash
git remote get-url origin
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

For transcripts up to 16 MiB, the plugin attempts an upload at the end of the turn. For larger transcripts up to 512 MiB, it schedules the upload two minutes after the last turn or when the session closes. Keep the source awake until the transfer finishes. Retry delays for temporary failures start at 15 seconds and grow to 15 minutes. The next hook can restart the queue after a reboot. For files over 512 MiB, keep the original and start a new conversation.

## Install

Follow these steps on each new computer.

1. Create one **private** GitHub repository initialized with a README. Verify its visibility and your write access. Use the same private destination on both computers.
2. Install Git, Bash, Python 3.9 or later and Claude Code with plugin support. Clone the work project under the authorized root on each machine. Before installation, record your current plugins and hooks with `claude plugin list` and `/hooks`. Check SSH access with `ssh -T git@github.com`. A greeting with your username confirms authentication even when GitHub returns exit code 1.
3. Replace the two sample paths. The first is your private data remote and the second is an existing work project directory. This block checks for an initialized private repository and authorizes one project.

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

If you already have the plugin source at that path, omit the `git clone` line. To include all current and future repositories under this root, replace `--allow "$PROJECT"` with `--authorize-all`. This grant covers project notes only. If you see `gh unavailable`, the installer relies on your confirmation that the destination is private.

```bash
export PATH="$HOME/.local/bin:$PATH"
memory-sync version
memory-sync status
claude plugin list
```

Review the destination, branch and roots. Restart Claude. Installation alone uploads no files. For the first sync, run `memory-sync sync` inside the work project. To add a project, run `memory-sync allow "$(git remote get-url origin)"` inside its checkout under a configured root. To exclude it, run `memory-sync exclude "$(git remote get-url origin)"` there on each computer.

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

For initial enrollment only, run these commands inside the work repository on each computer.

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
| Automatic rules | With `both` on A and B, create `fn-test.md` with a harmless comment on A. Finish a turn and open a new session on B after the upload. | The rule arrives on B. Restart Claude to load it. Compare its contents with GitHub. |
| Notes | In a test project, ask Claude to save a unique marker in native memory. Check its location with `/memory`. | The file reaches the same project on B. Other projects remain unchanged. |
| Conversation | Give Claude a second marker on A without saving it to memory. Wait for automatic upload. On B run `memory-sync sessions resume --latest` and ask for the marker without reading files. | Claude recalls the marker in a new session. Send another turn back to A. |
| Bulk approval | In an isolated test profile, queue an explicit decision and a preference. Run the [preview and approval](#approve-decisions-across-projects). | The preview writes no files. Only the explicit authorized decision is published. The preference remains pending. |
| Review decisions | In a test project on A, enable review-only mode. Send the pagination example and check the pending list. Approve it and open the same project on B. | The shared note appears only after approval. A second backfill does not duplicate it. |
| Combined sync | In a test environment with limited grants, prepare a note and an authorized rule. Run `memory-sync sync-all --dry-run` and then `memory-sync sync-all` outside a Git directory on A, then on B. | Preview leaves the remote intact. The note and rule arrive on B. Excluded files stay out. |
| Quality Layer | Compare `claude plugin list`, `/hooks` and the contents of a Quality Layer rule before and after syncing. Run your usual review in both a new and a resumed session. | Existing checks remain active. Unrelated rules stay out of the private repository. |

To test hooks, avoid `sync`, `sync-all` and `flush` during the test. To verify automatic downloads, inspect B's local clone before running any command that contacts GitHub. The plugin leaves Quality Layer's internal settings local. The `resume` command starts the `claude` executable on your shell's path. Verify any checks that depend on your usual launcher.

## Troubleshoot

| Symptom | Action |
| --- | --- |
| `sync-all` exits with code `3` | Check the errors and [conflicts](#diagnostics-and-conflicts). If a queued source is missing, verify the project, Claude profile and original file location with `memory-sync sessions status` in the source checkout. Preserve both copies and retry after fixing the cause. |
| `--memory-only` cannot push earlier commits | Review unpublished commits in the private clone. This mode blocks a push containing earlier changes outside its scope. Check their contents and permissions before deciding what to publish. |
| Decisions remain in `held` | Code `0` allows items to remain for review. Check rule grants, manual changes and competing decisions on a topic. Global topics can conflict across projects. Keep Quality Layer files out of the grants. |
| `learning approve-all` exits with code `3` | Some changes may have succeeded. Inspect the errors and `memory-sync learning list --all` before retrying. Code `1` can indicate a setup issue. |
| No captured decision | Confirm the project and activation with `memory-sync learning status`. Check the pending list and global permissions. English and Spanish patterns can miss implied decisions. Restate the outcome in the [explicit format](#capture-a-decision). Assistant text, tool results and a bare yes are insufficient. |
| `Ambiguous Claude project folder` | Two discovered paths can share a Claude directory, for example `a.b` and `a-b`. The batch skips them to prevent mixing data. Review the paths and notes before separating the checkouts. |
| `Another memory sync is running` | Let the transfer finish. Manual rule updates wait up to 120 seconds. Check `memory-sync rules status` and retry the failed command. Leave `sync.lock` in place. |
| `command not found: memory-sync` | Add `export PATH="$HOME/.local/bin:$PATH"` to `~/.bashrc` or `~/.zshrc`. Open a new terminal. Check the wrapper with the diagnostic block below. |
| Python looks for `memory_sync.py` in `~/.local/bin` | Check `type -a memory-sync` and `ls -l "$HOME/.local/bin/memory-sync"`. Back up the broken link or wrapper and move it aside before repeating the upgrade. The installer preserves custom wrappers. |
| `Permission denied (publickey)` or empty destination | Check your GitHub SSH key, private repository permissions and initial commit. Upload only your **public** SSH key to GitHub. |
| Homebrew rejects the Command Line Tools | Update Apple's tools through Software Update, open a new terminal and retry `brew install age`. |
| The old version remains after upgrading | Compare `type -a memory-sync`, `memory-sync version` and `claude plugin list`. Restart Claude and follow the [upgrade recovery steps](README.md#upgrade-an-existing-installation). |
| `sync` reports zero changes but data is missing | Check `project`, `local` and the path in `/memory`. For rules use `rules sync`. For conversations check `sessions status`. See [custom directories](README.md#custom-memory-directories). |
| `scp` returns `Connection refused` | Check the host, network and SSH server on the source computer. A Tailscale address alone does not guarantee a listening SSH service. |
| `Age identity must be a regular private file` | Check ownership, path, mode `600` and that the file is not a symlink. Compare recipients. A new key cannot recover earlier history. |
| Project not authorized or `rev-parse` fails | Run `git rev-parse --show-toplevel` and `git remote get-url origin` inside the work project. Check roots, exclusions and session grants separately. |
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
| Preview the scope | Any directory | `memory-sync sync-all --dry-run` |
| Sync all authorized data | Any directory | `memory-sync sync-all` |
| Sync only notes across discovered projects | Any directory | `memory-sync sync-all --memory-only` |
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
| Process the queue now | Source project | `memory-sync sessions flush` |
| Resume the last uploaded conversation | Same project on the receiving computer | `memory-sync sessions resume --latest` |

**Know which repository to use.** The public repository contains the plugin source. Each work project has its own Git `origin`, which identifies it across computers. The plugin stores data in a separate **private** repository with a dedicated clone. Run project commands from the work project's directory. Use the plugin checkout for installation and upgrades.

The private repository stores rules (`global/rules/`) and notes (`projects/`) as plaintext Markdown. Only conversations (`sessions/`) are encrypted. Anyone with repository access can see project names, identifiers and Git history. Keep the repository private and the private key outside it.
