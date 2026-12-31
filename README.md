# Claude Memory Sync 1.2.2

Keep Claude Code's native project memory, selected global rules, and optional encrypted session transcripts in sync between Ubuntu and macOS. The plugin uses a private GitHub repository and Claude Code hooks. It runs locally without an MCP server, embeddings, or a separate AI model.

[Install](#install-on-each-machine) · [Upgrade](#upgrade-an-existing-installation) · [Share global rules](#share-global-rules) · [Set up encrypted sessions](#set-up-encrypted-sessions) · [Upload existing conversations](#5-upload-existing-conversations) · [Resolve conflicts](#resolve-memory-conflicts) · [Check Quality Layer](#check-compatibility-with-quality-layer)

## Quick start on two computers

**New in 1.2.2** — Add one project to your session permissions, check how many conversations are missing, and upload them without copying UUIDs. If you use 1.2.0 or 1.2.1, [upgrade in place](#upgrade-an-existing-installation) on both computers. Existing keys and snapshots still work.

Start with the same Git project checked out on both computers. Each checkout must be eligible for memory sync. If you have never enabled session sync, [set up encrypted sessions](#set-up-encrypted-sessions) first. Transcripts can contain secrets, source code, and customer data. Only authorize projects you are permitted to share.

**On the computer with your conversations**, finish active turns, wait for background sync, and run these commands in the project directory.

```bash
memory-sync sessions allow
memory-sync sessions status
memory-sync sessions sync-all --dry-run
```

Check the project and pending count. If a transcript exceeds 16 MiB, make sure both computers have 1.2.2 or later. To encrypt and upload the missing conversations from this computer, run the following commands.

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

For future handoffs, wait for the last turn to sync and run just `memory-sync sessions resume --latest`. See [Choose a conversation](#4-choose-a-conversation) to select a device or resume a specific UUID.

## What gets synced

| Data | What you authorize | Storage in the private repository |
| --- | --- | --- |
| Project memory | Git projects under the roots you choose | Plaintext Markdown under `projects/<host>/<owner>/<repo>/memory/` |
| Global rules | Individual filenames on each machine | Plaintext Markdown under `global/rules/` |
| Sessions | A separate opt-in for eligible projects | Transcripts encrypted with [age](https://github.com/FiloSottile/age) under `sessions/<host>/<owner>/<repo>/` |

**The plugin encrypts session snapshots only.** Review what you are allowed to store in the destination. Even a file with no credentials can contain customer data or proprietary information. Get authorization before syncing work data to a personal repository.

The plugin does not sync project source files, uncommitted changes, Claude settings, hooks, root-level `CLAUDE.md`, `AGENTS.md`, `RTK.md`, or Quality Layer's internal state. A transcript can still contain code, command output, and other sensitive material.

## Requirements

- Ubuntu or macOS with Git, Bash, Python 3.9 or later, and a version of Claude Code that supports plugins and hooks.
- A **private GitHub repository with an initial commit**. When creating it, select **Private** and **Add a README**. Keep it separate from the public plugin repository and your development projects.
- Non-interactive read and write access to that private repository from each machine. For SSH, check `ssh -T git@github.com` on each machine. HTTPS with a credential helper also works. Keep tokens out of remote URLs.
- A local clone of each project you want to use, with a Git remote named `origin`.
- For session sync, install `age` and `age-keygen` on each machine.

## Install on each machine

Download the [1.2.2 plugin ZIP](https://github.com/smarcet/claude-memory-sync/releases/download/v1.2.2/claude-memory-sync-1.2.2.zip), extract it, and open the `claude-memory-sync` directory that contains `install.sh`. You can also use a checkout of the plugin's source repository.

In the commands below, replace `YOUR_USER/claude-memory` with your **private storage repository** and `ORG/PROJECT` with a **work project**. Set `--root` to the directory that contains your local Git projects. Repeat `--root` if you keep projects in multiple directories.

### Start with one project

```bash
bash install.sh \
  --remote git@github.com:YOUR_USER/claude-memory.git \
  --root "$HOME/git" \
  --allow git@github.com:ORG/PROJECT.git \
  --confirm-private
```

Repeat `--allow` for each additional project. To authorize native memory for **all current and future repositories** under the selected roots, replace the `--allow` lines with `--authorize-all`. This setting does not enable session sync or add global rules.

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

On each machine, wait for the latest sync to finish and close Claude Code. Extract the [1.2.2 plugin ZIP](https://github.com/smarcet/claude-memory-sync/releases/download/v1.2.2/claude-memory-sync-1.2.2.zip) into a fresh directory. Run these commands from the directory containing `install.sh`.

```bash
bash install.sh --upgrade
memory-sync version
claude plugin list
```

Confirm that the CLI and installed plugin both report **1.2.2**, then restart Claude Code. Upgrade **both computers** before sending transcripts larger than 16 MiB. Older versions cannot restore those large snapshots.

The upgrade reuses the marketplace, private clone, project roots, rule list, session permissions, and device identity. It preserves the hooks from 1.2.0 and 1.2.1. If sessions already work, keep your existing key and skip `init` and `sessions enable`. To add a new project, run `memory-sync sessions allow` inside its checkout on each computer.

If the marketplace update fails after the installer copies the files, inspect the error and `claude plugin list`. Once the marketplace contains the updated code, you can reinstall just this plugin.

```bash
claude plugin uninstall memory-sync@local-memory-sync --scope user
claude plugin install memory-sync@local-memory-sync --scope user
```

## How automatic sync works

| Claude Code event | What the plugin does |
| --- | --- |
| `SessionStart` | Updates the private clone, syncs eligible memory and rules, and downloads encrypted snapshots. If the memory index changed, it supplies the updated index as historical context. |
| `Stop` | Syncs in the background after a response. For an authorized transcript up to 16 MiB, it publishes a new encrypted snapshot when the transcript or recorded revision changes. |
| `SessionEnd` | Attempts one final sync within Claude Code's short shutdown window. |

Wait for `Stop` to finish before closing Claude or switching machines. A system lock prevents overlapping sync operations on the same machine. Git operations have timeouts and never force-push. If a push fails, the dedicated clone keeps pending commits for a later sync. Hooks log failures without blocking Claude's decisions.

The plugin syncs project memory only for eligible Git repositories. Global rules can sync even outside a Git project. Downloading a session does not open it or write a transcript into `~/.claude/projects/`. You choose when to resume.

## Manage project memory

Claude Code normally stores project memory in `~/.claude/projects/<project>/memory/`. The plugin uses the Git root, Claude settings, and the transcript path supplied by the hook to locate it. It syncs UTF-8 `.md` files, including files in non-hidden subdirectories. Hidden files and directories are skipped.

The plugin identifies projects by their normalized `origin` remote. SSH and HTTPS URLs for the same repository resolve to the same project. Branches and clones of that repository share memory, even if their local paths differ. Repositories with different owners stay separate.

For example, the following files belong to two different projects in the private repository.

```text
projects/github.com/acme/api/memory/MEMORY.md
projects/github.com/acme/api/memory/architecture.md
projects/github.com/acme/web/memory/MEMORY.md
```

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

To inspect the configuration and sync memory across the configured roots, run the following commands. Sync works in both directions and can publish local files.

```bash
memory-sync status
memory-sync sync-all
```

`memory-sync sync-all` syncs Markdown memory across eligible projects. For one project's memory, use `memory-sync sync`. To upload historical conversations for just the current project, use [`memory-sync sessions sync-all`](#5-upload-existing-conversations).

### Change project access

To exclude a project, even under a root authorized with `--authorize-all`, run this command on each machine where you want sync to stop.

```bash
memory-sync exclude git@github.com:ORG/PROJECT.git
```

To authorize it again, use `memory-sync allow git@github.com:ORG/PROJECT.git`. The project must still be within a configured root. Excluding a project leaves previously published files and their Git history in place.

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

Each machine starts with an empty list of authorized rules. Choose only files you own and are allowed to share. Leave rules managed by Quality Layer or other tools out of this list.

Rules live in `~/.claude/rules/` or `$CLAUDE_CONFIG_DIR/rules/`. Use exact lowercase Markdown filenames. Paths, subdirectories, wildcards, and symlinks are rejected. Files in the remote repository cannot grant themselves permission to sync.

Replace the example filenames with your own. Authorize the same names on both machines, even if the receiving machine does not have the files yet.

```bash
memory-sync rules allow \
  dependency-versions.md \
  pr-scope-infra-separation.md \
  pr-description-ticket-ref.md \
  always-link-references.md \
  ask-before-touching-code.md
memory-sync rules status
memory-sync rules sync
```

The plugin stores each authorized file under `global/rules/<filename>` in the private repository. Claude loads rules from its native rules directory. You do not need to edit `CLAUDE.md` or `AGENTS.md`. If a rule arrived during `SessionStart`, restart Claude so it loads the updated content.

**Portable paths.** The plugin copies rules verbatim. Review machine-specific paths before sharing a rule. If both machines use the same directory layout, write paths such as `$HOME/git` or `~/git`. Clone your projects separately on each machine.

### Resolve rule conflicts

The first sync preserves both copies if their contents differ. Once there is a shared baseline, a one-sided edit syncs automatically with a local backup. Different edits on both machines cause a conflict.

**Global rules have an extra deletion safeguard.** If a previously synced rule disappears on one side, the plugin reports a conflict. To restore the rule, explicitly select the copy that still exists.

| Keep | Command |
| --- | --- |
| Local rule | `memory-sync rules sync --file dependency-versions.md --prefer local` |
| Rule from the private clone | `memory-sync rules sync --file dependency-versions.md --prefer remote` |

To stop syncing a rule on this machine, run `memory-sync rules exclude dependency-versions.md`. The local file and remote history remain intact. Reauthorizing the filename starts a fresh comparison. Backups and conflict records stay under `~/.local/share/claude-memory-sync/conflicts/`.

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

If sessions are already enabled, skip to [Add another project](#add-another-project). For a new setup, choose one of the following scopes. To start with a single project, use the same project remote you authorized during installation. Run these commands inside its checkout.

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

`memory-sync sessions status` retains the existing configuration fields and adds `project`, `authorized`, three counts, and a `pending_sessions` list. It checks the remote only for an authorized project and never pushes. Unavailable counts are `null`. A zero means the count was available and empty.

| Field | Meaning for the selected project |
| --- | --- |
| `local` | Unique local session IDs found in top-level `UUID.jsonl` files. |
| `remote` | Unique synced session IDs across all devices. Multiple device copies count once. |
| `pending` | Local IDs with no snapshot from this device. A copy from a different device still leaves this device's copy pending. |

For example, if a laptop has four local conversations and only another computer has uploaded those same four IDs, the laptop can report `local = 4`, `remote = 4`, and `pending = 4`. A second computer with no local transcripts can report `local = 0`, `remote = 4`, and `pending = 0`. It can still resume a remote conversation.

Use `--cwd` with `sessions allow`, `sessions status`, or `sessions sync-all` to select a checkout from another directory.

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

**How the plugin chooses the latest session.** It follows the first-parent Git history of the updated private clone to find the most recently changed snapshot that still exists for the current project remote. It considers all project branches and devices, including the current device. An update to an older conversation can make it the latest. Bulk uploads use file modification times to order the commits. Once the snapshots are in Git, `--latest` follows commit order.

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

For Markdown memory such as `MEMORY.md`, use [`memory-sync sync`](#sync-existing-memory-for-one-project) for the current project or [`memory-sync sync-all`](#sync-memory-across-multiple-projects) for eligible projects across your configured roots.

The automatic hooks sync authorized conversations as you use them. To include older conversations, run the following commands on the computer that has the transcripts. Finish active turns and let the last background sync complete first.

```bash
memory-sync sessions status
memory-sync sessions sync-all --dry-run
```

Review the project and pending count. If you reused a checkout directory for a different repository, verify the listed UUIDs belong to this project before uploading. Both status and the preview report each missing transcript's UUID (`session`) and original size (`bytes`) in `pending_sessions`. The preview sends no transcripts. It can contact the private repository to check which snapshots exist. A pending file still has to pass validation before upload.

If you are authorized to share the pending transcripts, upload them and check the result.

```bash
memory-sync sessions sync-all
memory-sync sessions status
memory-sync sessions list
```

`memory-sync sessions sync-all` handles **one authorized project**. It looks for top-level `UUID.jsonl` transcripts, skips symbolic links and nested files such as subagent logs, and ignores filenames that are not session UUIDs. It encrypts missing snapshots for this device, starting with the oldest file modification time. Each upload records the project's current commit. A new upload can change which conversation [`--latest` selects](#4-choose-a-conversation).

The summary reports `uploaded`, `skipped`, and `failed`. After a successful push, `pending` counts the remaining local IDs without a snapshot from this device. A preview reports the current inventory without uploading anything. A partial failure returns a nonzero exit code. Inspect the reported errors. If a transcript was still being written, wait for the turn to complete and rerun the command. Successful uploads are skipped on the next run. Check the log at `~/.local/share/claude-memory-sync/sync.log` if needed.

**Existing snapshots stay untouched.** A pending count of zero means every detected local UUID has a snapshot from this device. These counts check for the snapshot path in Git. Use `memory-sync sessions restore UUID` to check that the snapshot decrypts and all parts are intact. To update one existing snapshot after more turns or retry one failed upload, replace `UUID` with the session ID and run the following command.

```bash
memory-sync sessions sync UUID
```

#### Large conversations

Automatic uploads stop when a transcript exceeds **16 MiB**. In 1.2.2, manual uploads support transcripts up to **512 MiB** before compression. Upgrade both computers first so the receiving plugin can restore the larger snapshot.

- If the conversation has never synced from this computer, use `memory-sync sessions sync-all` to include it with other missing conversations.
- If an earlier snapshot already exists, find the conversation ID with `memory-sync sessions list` and run `memory-sync sessions sync UUID` after the latest turn finishes. Repeat this manual step after further changes while the transcript is over the automatic limit.
- If the file exceeds the manual limit, keep the original transcript intact and start a new conversation for future work.

The plugin compresses large transcripts with gzip, divides the compressed stream into blocks of up to 16 MiB, and encrypts each block with age. The encrypted manifest records the order and checksums of any additional blocks. Use the usual `resume` or `restore` command on the other computer. The plugin handles reassembly and decompression.

### 6. Verify a round trip

1. On the first machine, start a conversation in an authorized test project. Give Claude a unique code and ask it to keep it in the conversation only. Wait for the background upload.
2. On the second machine, open the same project in a terminal and run `memory-sync sessions resume --latest`. Ask Claude for the code without repeating it or letting Claude read files.
3. Add a second code to the resumed conversation. After it syncs, run the same command on the first machine and ask for both codes in order.
4. If the project commits differ, check that the plugin warns and continues. Compare `git status --short` and `git rev-parse HEAD` before and after resuming. You can separately test `--strict-revision` to confirm it blocks the mismatch.

To check automatic download specifically, inspect the private clone before and after starting Claude, **before** running any session command that contacts the private repository.

### Snapshot format and retention

- Each device stores its snapshot at `sessions/<host>/<owner>/<repo>/<session-uuid>/<device-id>.jsonl.age`. Snapshots include the project, session UUID, device ID, and Git revision.
- Transcripts up to 16 MiB retain the previous format. For multipart snapshots, the same path holds an encrypted manifest and a sibling `<device-id>.parts/` directory holds the encrypted parts. Keep these files together. The plugin commits them as one snapshot.
- Repository names, IDs, sizes, and Git history remain visible. The private clone never receives plaintext JSONL from the plugin. A file starting with `age-encryption.org/v1` has an age header. Verify recovery by actually resuming it.
- The plugin checks the native transcript path and rejects incomplete JSONL, symlinks, unexpected locations, and files over the applicable [size limit](#large-conversations). Separate subagent files, checkpoints, and other plugins' state are excluded.
- Each device writes its own copy. The plugin refuses to overwrite divergent history. Resume a fork to continue a conversation on another machine.
- Every changed snapshot adds one or more Git blobs. Repeated snapshots of long conversations can grow the repository considerably. There is no automatic history pruning.

To stop future session uploads on the current device, run the following command.

```bash
memory-sync sessions disable
```

Memory and rule sync continue. Disabling sessions or deleting a local conversation does not remove previous snapshots from Git. If the private key leaks, treat the encrypted history as potentially exposed.

## Check compatibility with Quality Layer

1. Before upgrading, record `claude plugin list` and inspect `/hooks` in Claude Code. Note any hooks your Quality Layer installation provides.
2. Create a disposable rule of your own, such as `memory-sync-smoke.md`, with neutral text. Authorize only that test filename for this check using `memory-sync rules allow memory-sync-smoke.md`.
3. Run `memory-sync rules sync`. Check the file under `global/rules/` in the private clone and confirm the working tree is clean.
4. On the second machine, authorize the same filename and run the same sync command. Verify the contents, edit the test rule, sync again, and confirm the change on the first machine.
5. If you use session sync, choose a test project with harmless transcripts that you intend to authorize on this machine. Record `git status --short`, then run `memory-sync sessions allow`, `memory-sync sessions status`, and `memory-sync sessions sync-all --dry-run`. Verify the project and pending count before trying a real upload.
6. Compare the hooks with your earlier list. Run your usual Quality Layer review in a new session and a resumed one. Confirm that it still works and check the project for unexpected changes.
7. Run `memory-sync rules exclude memory-sync-smoke.md` on both machines. Excluding the filename preserves the local files and Git history.

The `sessions allow`, `sessions status`, and `sessions sync-all` commands run only when you invoke them. They leave Quality Layer settings, hooks, and rules untouched. Claude Memory Sync uses independent hooks and does not manage Quality Layer's planning or review workflow. Compatibility depends on your launcher, plugin policies, and rules. The plugin cannot detect who owns a rule or whether two instructions conflict.

## Security and troubleshooting

- Review imported memory and rules as carefully as local instructions. The plugin labels an imported memory index as historical context. Its contents can still influence Claude.
- Memory and rule checks reject symlinks, non-regular files, invalid UTF-8, files over 256 KiB, and some common credential patterns. Each project memory tree is limited to 1,000 files and 20 MiB. These checks cannot detect every secret or identify all customer data.
- If sync stops, inspect `memory-sync status` and the local `sync.log`. Hooks log failures without interrupting Claude. Manual commands report errors directly.
- If Git reports a dirty or diverged memory clone, review its status, changes, and history before retrying. Avoid force-pushing or rewriting shared history to resolve a sync problem.
- Store local backups, logs, conflict copies, and decrypted session files securely. The plugin publishes only through its dedicated Git clone.

## Tests

Run the test suite from the plugin source directory.

```bash
python3 -m unittest discover -s tests -v
```

Tests use temporary Git repositories and two clones to cover memory sync, conflicts, rules, project permissions, session counts, bulk uploads, and session selection even when machine clocks disagree. Most session tests simulate age and the Claude launcher. An additional integration test runs with real encryption when `age` and `age-keygen` are installed. For an end-to-end check, [verify a round trip](#6-verify-a-round-trip) and run your normal Quality Layer workflow on both machines.

## Uninstall

From the plugin source directory, run the uninstaller.

```bash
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
