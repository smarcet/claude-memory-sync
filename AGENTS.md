# claude-memory-sync repository instructions

## Project

Claude Code plugin `memory-sync` (local marketplace `local-memory-sync`). Its hooks sync three things through one private GitHub repository: native project memory (plaintext Markdown), opt-in global rules from `~/.claude/rules/`, and opt-in session transcripts encrypted with `age`. Python 3.9+, standard library only: no third-party packages, no build step, no MCP server.

| Path | Owns |
|---|---|
| `plugins/memory-sync/scripts/memory_sync.py` | CLI and hook entry point, Git wrapper, three-way reconcile, project memory, global rules |
| `plugins/memory-sync/scripts/session_sync.py` | Encrypted transcript snapshots, inventory, `restore` and `resume` |
| `plugins/memory-sync/scripts/session_queue.py` | Durable per-session job queue and the detached worker |
| `plugins/memory-sync/hooks/hooks.json` | `SessionStart`, `Stop` and `SessionEnd`, all running `memory_sync.py hook` |
| `install.sh`, `uninstall.sh` | Copy the plugin to `~/.local/share/claude-memory-sync/marketplace` and register it with `claude plugin` |
| `tests/` | `unittest` suites; `test_sync.py` also holds the shared `GitIntegration` fixture |
| `README.md` | The user documentation |

## Commands

```bash
python3 -B -m unittest discover -s tests                      # full suite, about 20 s
python3 -B -m unittest discover -s tests -p 'test_queue.py'   # one module
node scripts/sync-agent-assets.mjs --check                    # agent guidance drift check (the release workflow runs it too)
```

`-B` keeps `__pycache__` out of the tree; the repository has no `.gitignore`. One integration test uses real encryption and is skipped unless `age` and `age-keygen` are installed.

## Repository rules

- **Source is not the installed plugin.** Claude Code runs the copy under `~/.local/share/claude-memory-sync/marketplace/`; a source edit takes effect only after `bash install.sh --upgrade`. That data directory also holds the user's real config, queue and private clone, so never use it for experiments: tests build temporary repositories, and manual runs should point `CLAUDE_MEMORY_SYNC_HOME` at a scratch directory.
- **Standard library only, Python 3.9 syntax.** The plugin must run on a stock interpreter with nothing to install.
- **Hooks never block Claude.** `hook()` catches every exception and writes one line to `sync.log`. Only `SessionStart` may print, and only `additionalContext`.
- **Logs stay free of secrets.** No remote URLs, credentials, subprocess output, key paths or transcript text in `sync.log` or in queue job files.
- **Run Git through `memory_sync.git()`.** It strips inherited `GIT_*` variables, disables repository hooks and terminal prompts, bounds every call with a timeout, and stops a timed-out command together with everything it started. The plugin never force-pushes and never runs a Git write in a source repository.
- **Create and replay commits with `OWN_COMMITS`.** A commit in the private clone, or a pull that rebases local commits, must not depend on the user's Git identity or signing setup.
- **Touch the filesystem through `safe_path()` and `atomic()`.** Symlinks are refused and writes are atomic.
- **Never resolve a conflict by guessing.** `reconcile()` keeps both copies under `conflicts/` and backs up anything it replaces or deletes. Deletions of global rules never propagate.
- **Consent gates stay on every publishing path.** Projects must sit under a configured root and be authorized, sessions need their own opt-in, and `push()` refuses unpublished session commits that are no longer authorized.
- **Transcripts are only ever published encrypted.** `seal()` verifies the encrypt/decrypt round trip, snapshots are append-only per device, divergent history is refused, and files under `~/.claude/projects/` are never modified.
- **`session_sync` and `session_queue` take the `memory_sync` module as their `m` argument** instead of importing it. Tests rely on that to patch `m.DATA` and `m.CONFIG`.
- **Tests** build on `GitIntegration` from `tests/test_sync.py`: a temporary bare remote and two client clones. `fake_age` is a test double, not encryption.
- **Version bumps** change these files together: `plugins/memory-sync/.claude-plugin/plugin.json`, the `version` command in `memory_sync.py`, the final message in `install.sh`, `README.md` (title, "New in" note, download links), and `RUNBOOK.md` and `RUNBOOK.es.md` (documented release, version checks, download links).
- **Releases:** push the tag `vX.Y.Z` on the `main` commit that carries that version. `.github/workflows/release-draft.yml` checks that the tag matches the plugin version, runs the tests, stops if the tag no longer points to the commit it tested, builds `claude-memory-sync-X.Y.Z.zip` from the tagged commit and drafts the release with the patch record of `.github/RELEASE_NOTES_TEMPLATE.md` followed by notes generated from what was merged since the previous one, grouped by `.github/release.yml`. Fill in the patch record, then publish the draft. A repository rule keeps `v*` tags from being moved or deleted: a tag pushed on the wrong commit is replaced by a new version, never moved.
- **Docs:** update `README.md` in the same change whenever CLI flags, limits, timeouts or documented behaviour change.
- **Branches:** branch off `main` as `feature/<name-of-the-task>`, `fix/<name-of-the-task>` or `chore/<name-of-the-task>`, in lower case with `-` between words.
- **Commits:** Conventional Commits, for example `feat: reuse unchanged encrypted parts when a large session grows`. Older history written without a type prefix is not the convention.
