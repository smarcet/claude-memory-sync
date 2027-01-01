"""Exercise the learning CLI with two isolated Claude homes and a real Git remote."""
from datetime import datetime, timezone
import io
import json
import sys
import unittest
from unittest.mock import patch

import test_sync as fixtures


m = fixtures.m
PROJECT = "Decision [project:pagination]: Use cursors | Why: Stable ordering | Ref: PR #42"
GLOBAL = "Decisión [global:reviews]: Escribir los comentarios en inglés | Motivo: Consistencia | Ref: PR #42"
SESSION = "12345678-1234-1234-1234-123456789abc"
RULE = "fn-learned-reviews.md"


class LearningIntegration(unittest.TestCase):
    def setUp(self):
        self.fx = fixtures.GitIntegration()
        self.addCleanup(self.fx.doCleanups)
        self.fx.setUp()
        self.root, self.claude, self.mem, self.data = self.fx.clients[0]
        self.path = self.mem.parent / (SESSION + ".jsonl")
        self.note = self.mem / "review-pagination.md"
        self.index = self.mem / "MEMORY.md"
        self.rule = self.claude / "rules" / RULE
        self.initial = self.fx.git_head(self.fx.remote)

    def cli(self, *args, client=0):
        data, env = self.fx.session_env(client)
        argv = ["memory-sync", *args]
        if args[0] == "learning":
            argv.extend(["--cwd", str(self.fx.clients[client][0])])
        # Only the destination identity is mocked. Fetch, commit and push use Git.
        with data, env, patch.object(m, "verify_destination"), patch.object(sys, "argv", argv), \
                patch.object(sys, "stdout", new=io.StringIO()) as out:
            m.main()
            return json.loads(out.getvalue())

    def turn(self, text, *, timestamp=None, role="user"):
        row = {"type": role, "sessionId": SESSION, "cwd": str(self.root),
               "message": {"role": role, "content": text},
               "timestamp": timestamp or datetime.now(timezone.utc).isoformat()}
        with self.path.open("a") as stream:
            stream.write(json.dumps(row) + "\n")

    def test_opt_in_cutoff_and_disable(self):
        self.assertFalse(self.cli("learning", "status")["enabled"])
        self.turn(PROJECT, timestamp="2000-01-01T00:00:00Z")
        with self.assertRaises(m.SyncError):
            self.cli("learning", "sync")
        self.cli("learning", "enable")
        self.cli("learning", "sync")
        self.assertEqual(self.cli("learning", "history"), [])
        self.cli("learning", "disable")
        self.turn(PROJECT)
        with self.assertRaises(m.SyncError):
            self.cli("learning", "sync")
        self.assertEqual(self.fx.git_head(self.fx.remote), self.initial)
        self.assertFalse(self.note.exists())

    def test_new_decisions_reach_second_client_and_leave_quality_layer_intact(self):
        protected = {}
        for k, (_, cfg, _, _) in enumerate(self.fx.clients):
            (cfg / "rules").mkdir()
            for name in ("AGENTS.md", "CLAUDE.md", "settings.json", "rules/standards-python.md"):
                path = cfg / name
                protected[path] = b"{}" if name == "settings.json" else f"Existing {name} on {k}".encode()
                path.write_bytes(protected[path])
            self.cli("rules", "allow-pattern", "fn-*.md", "--include-remote", client=k)
        self.index.write_text("Existing index entry")
        self.cli("learning", "enable", "--auto-global")
        self.turn(PROJECT)
        self.turn(GLOBAL)
        self.turn("Decision [global:other]: Private example", role="assistant")
        original = self.path.read_bytes()
        self.cli("learning", "sync")
        self.assertEqual(self.cli("learning", "status")["accepted"], 2)
        self.assertEqual(self.cli("learning", "list"), [])
        for value in ("Use cursors", "Stable ordering", "PR #42", SESSION):
            self.assertIn(value, self.note.read_text())
        self.assertTrue(self.index.read_text().startswith("Existing index entry\n"))
        self.assertEqual(self.index.read_text().count("(review-pagination.md)"), 1)
        self.assertIn("Escribir los comentarios en inglés", self.rule.read_text())
        self.assertEqual(self.path.read_bytes(), original)
        head = self.fx.git_head(self.fx.remote)
        self.assertNotEqual(head, self.initial)
        self.turn(PROJECT)
        self.cli("learning", "sync")
        self.assertEqual(self.fx.git_head(self.fx.remote), head)
        self.assertEqual(len(self.cli("learning", "history")), 2)
        # No need to opt in to transcript processing on the receiving client.
        self.fx.sync(1)
        self.fx.sync_rules(1)
        _, cfg, mem, _ = self.fx.clients[1]
        self.assertEqual((mem / self.note.name).read_bytes(), self.note.read_bytes())
        self.assertEqual((cfg / "rules" / RULE).read_bytes(), self.rule.read_bytes())
        for path, content in protected.items():
            self.assertEqual(path.read_bytes(), content)
        files = m.git(self.fx.remote, "ls-tree", "-r", "--name-only", "main").stdout.splitlines()
        self.assertEqual(set(files), {"README.md", "global/rules/" + RULE,
                         "projects/github.com/org/api/memory/MEMORY.md",
                         "projects/github.com/org/api/memory/review-pagination.md"})
        self.assertEqual(m.git(self.root, "status", "--porcelain").stdout, "")

    def test_auto_global_cannot_bypass_rule_exclusion_or_missing_consent(self):
        self.cli("learning", "enable", "--auto-global")
        self.turn(GLOBAL)
        self.cli("learning", "sync")
        pending, = self.cli("learning", "list")
        with self.assertRaises(m.SyncError):
            self.cli("learning", "approve", pending["id"])
        self.cli("rules", "allow-pattern", "fn-*.md", "--include-remote")
        self.cli("rules", "exclude", RULE)
        with self.assertRaises(m.SyncError):
            self.cli("learning", "approve", pending["id"])
        self.assertFalse(self.rule.exists())
        self.assertEqual(self.fx.git_head(self.fx.remote), self.initial)
        self.cli("rules", "allow", RULE)
        self.cli("learning", "approve", pending["id"])
        self.assertIn("Consistencia", self.rule.read_text())
        self.assertNotEqual(self.fx.git_head(self.fx.remote), self.initial)

    def test_global_manual_by_default_and_review_only_for_project(self):
        self.cli("rules", "allow", RULE)
        self.cli("learning", "enable")
        self.turn(GLOBAL)
        self.cli("learning", "sync")
        self.assertFalse(self.rule.exists())
        self.assertEqual(self.cli("learning", "status")["pending"], 1)
        self.cli("learning", "enable", "--review-only")
        self.turn(PROJECT)
        self.cli("learning", "sync")
        self.assertEqual(self.cli("learning", "status")["pending"], 2)
        self.assertFalse(self.note.exists())
        self.assertEqual(self.fx.git_head(self.fx.remote), self.initial)

    def test_backfill_preview_no_writes_and_manual_decisions_are_durable(self):
        self.turn(PROJECT, timestamp="2000-01-01T00:00:00Z")
        self.turn(GLOBAL, timestamp="2000-01-01T00:00:00Z")
        self.cli("rules", "allow", RULE)
        self.cli("learning", "enable", "--auto-global")
        with patch.object(m, "atomic", side_effect=AssertionError("Preview wrote a file")), \
                patch.object(m, "prepare", side_effect=AssertionError("Preview contacted Git")):
            preview = self.cli("learning", "backfill", "--session", SESSION, "--dry-run")
        self.assertEqual(preview["added"], 2)
        self.assertEqual(self.cli("learning", "history"), [])
        self.assertEqual(self.cli("learning", "backfill")["added"], 2)
        self.assertEqual(self.fx.git_head(self.fx.remote), self.initial)
        by_scope = {r["scope"]: r["id"] for r in self.cli("learning", "list")}
        self.cli("learning", "reject", by_scope["global"])
        self.cli("learning", "approve", by_scope["project"])
        self.assertEqual(self.cli("learning", "backfill")["added"], 0)
        status = self.cli("learning", "status")
        self.assertEqual((status["pending"], status["accepted"], status["rejected"]), (0, 1, 1))
        self.assertFalse(self.rule.exists())
        self.fx.sync(1)
        self.assertIn("Use cursors", (self.fx.clients[1][2] / self.note.name).read_text())

    def test_replacement_requires_exact_prior_and_keeps_history(self):
        self.cli("learning", "enable")
        self.turn(PROJECT)
        self.cli("learning", "sync")
        previous, = self.cli("learning", "history")
        self.turn("Decision [project:pagination]: Use offsets")
        self.cli("learning", "sync")
        proposed, = self.cli("learning", "list")
        self.assertEqual(proposed["replaces"], previous["id"])
        for flags in ([], ["--replace", proposed["id"]]):
            with self.assertRaises(m.SyncError):
                self.cli("learning", "approve", proposed["id"], *flags)
            self.assertIn("Use cursors", self.note.read_text())
        self.cli("learning", "approve", proposed["id"], "--replace", previous["id"])
        self.assertIn("Use offsets", self.note.read_text())
        self.assertEqual(self.index.read_text().count("(review-pagination.md)"), 1)
        self.assertEqual({row["id"]: row["status"] for row in self.cli("learning", "history")},
                         {previous["id"]: "superseded", proposed["id"]: "accepted"})
        self.fx.sync(1)
        self.assertIn("Use offsets", (self.fx.clients[1][2] / self.note.name).read_text())

    def test_generated_filename_collision_never_overwrites_manual_rule(self):
        self.rule.parent.mkdir()
        self.rule.write_text("Existing manually managed rule")
        self.cli("rules", "allow", RULE)
        self.cli("learning", "enable", "--auto-global")
        self.turn(GLOBAL)
        self.cli("learning", "sync")
        proposed, = self.cli("learning", "list")
        with self.assertRaises(m.SyncError):
            self.cli("learning", "approve", proposed["id"])
        self.assertEqual(self.rule.read_text(), "Existing manually managed rule")

    def test_failing_learning_start_preserves_existing_stop_hook_and_log_privacy(self):
        self.cli("learning", "enable")
        self.index.write_text("Ordinary memory")
        self.turn(PROJECT)
        with patch.object(m.learning, "start", side_effect=ValueError("private transcript marker")):
            self.fx.session_hook(0, self.path, SESSION, event="Stop")
        self.fx.sync(1)
        self.assertEqual((self.fx.clients[1][2] / "MEMORY.md").read_text(), "Ordinary memory")
        self.assertNotIn("private transcript marker", (self.data / "sync.log").read_text())

    def test_authorize_all_and_backfill_stay_scoped_and_honor_project_exclusions(self):
        self.turn(PROJECT)
        for name in ("web", "excluded"):
            root = self.root.parent / name
            root.mkdir()
            self.fx.run_git(root, "init")
            self.fx.run_git(root, "remote", "add", "origin", f"git@github.com:org/{name}.git")
            mem = self.claude / "projects" / m.slug(root) / "memory"
            mem.mkdir(parents=True)
            row = json.loads(self.path.read_text())
            row["cwd"] = str(root)
            row["message"]["content"] = PROJECT.replace("Use cursors", "Use offsets")
            (mem.parent / self.path.name).write_text(json.dumps(row) + "\n")
            self.fx.clients.append((root, self.claude, mem, self.data))
        cfg = m.read_json(self.data / "config.json")
        cfg["excluded"] = ["github.com/org/excluded"]
        m.save_json(self.data / "config.json", cfg)
        self.cli("learning", "enable", "--authorize-all")
        report = self.cli("learning", "backfill", "--all")
        self.assertEqual({p["project"] for p in report["projects"]}, {"github.com/org/api", "github.com/org/web"})
        self.assertEqual(report["added"], 2)
        self.assertEqual([r["text"] for r in self.cli("learning", "list")], ["Use cursors"])
        self.assertEqual([r["text"] for r in self.cli("learning", "list", client=2)], ["Use offsets"])
        self.assertEqual(self.fx.git_head(self.fx.remote), self.initial)

    def test_worker_keeps_ready_item_across_network_failure(self):
        self.cli("learning", "enable")
        self.turn(PROJECT)
        event = dict(cwd=str(self.root), session_id=SESSION, transcript_path=str(self.path))
        data, env = self.fx.session_env(0)
        with data, env, patch.object(m, "prepare", side_effect=m.SyncError("private network details")):
            m.learning.worker(m, event)
        self.assertFalse(self.note.exists())
        self.assertEqual(self.cli("learning", "status")["ready"], 1)
        self.assertNotIn("private network details", (self.data / "sync.log").read_text())
        state, = (self.data / "learning").rglob("decisions.json")
        self.assertEqual(state.stat().st_mode & 0o777, 0o600)
        retry = self.cli("learning", "sync")
        self.assertEqual(retry["bytes_read"], 0)
        self.assertEqual(retry["accepted"], 1)
        self.assertNotEqual(self.fx.git_head(self.fx.remote), self.initial)

    def test_reset_all_does_not_retroactively_auto_publish_review_only_turns(self):
        self.cli("learning", "enable", "--authorize-all")
        self.cli("learning", "enable", "--review-only")
        self.turn(PROJECT)
        self.cli("learning", "enable", "--authorize-all")
        self.cli("learning", "sync")
        self.assertEqual(self.fx.git_head(self.fx.remote), self.initial)
        self.assertEqual(self.cli("learning", "backfill")["added"], 1)
        self.assertEqual(self.cli("learning", "status")["pending"], 1)

    def test_unpublished_project_commit_cannot_escape_after_exclusion(self):
        self.cli("learning", "enable")
        self.turn(PROJECT)
        original = m.push
        def offline(repo, cfg):
            if self.fx.git_head(repo) != self.initial:
                raise m.SyncError("Offline")
            return original(repo, cfg)
        with patch.object(m, "push", side_effect=offline), self.assertRaises(m.SyncError):
            self.cli("learning", "sync")
        self.assertTrue(self.note.exists())
        self.assertNotEqual(self.fx.git_head(self.data / "repo"), self.initial)
        cfg = m.read_json(self.data / "config.json")
        cfg["excluded"] = ["github.com/org/api"]
        m.save_json(self.data / "config.json", cfg)
        self.cli("rules", "allow", RULE)
        with self.assertRaisesRegex(m.SyncError, "project memory no longer authorized"):
            self.cli("rules", "sync")
        self.assertEqual(self.fx.git_head(self.fx.remote), self.initial)

    def test_check_working_directory_even_when_session_id_matches(self):
        self.cli("learning", "enable")
        self.turn(PROJECT)
        row = json.loads(self.path.read_text())
        row["cwd"] = str(self.root.parent / "foreign")
        self.path.write_text(json.dumps(row) + "\n")
        self.assertEqual(self.cli("learning", "sync")["added"], 0)
        nested = self.root / "nested"
        nested.mkdir()
        self.fx.run_git(nested, "init")
        row["cwd"] = str(nested)
        self.path.write_text(json.dumps(row) + "\n")
        self.assertEqual(self.cli("learning", "backfill")["added"], 0)
        del row["cwd"]
        self.path.write_text(json.dumps(row) + "\n")
        self.assertEqual(self.cli("learning", "sync")["pending"], 1)
        self.assertFalse(self.note.exists())

    def test_edited_note_and_full_index_are_preserved(self):
        self.cli("learning", "enable")
        self.turn(PROJECT)
        self.index.write_text("previous line\n" * 200)
        self.cli("learning", "sync")
        self.assertFalse(self.note.exists())
        item, = self.cli("learning", "list")
        self.index.write_text("previous entry\n")
        self.cli("learning", "approve", item["id"])
        edited = "Edited by user\n" + self.note.read_text()
        self.note.write_text(edited)
        self.turn("Decision [project:pagination]: Use offsets")
        self.cli("learning", "sync")
        proposed, = self.cli("learning", "list")
        with self.assertRaises(m.SyncError):
            self.cli("learning", "approve", proposed["id"], "--replace", item["id"])
        self.assertEqual(self.note.read_text(), edited)
