"""Exercise central review from outside the checkouts with a real local Git remote."""
from datetime import datetime, timezone
import io
import json
import sys
import unittest
from unittest.mock import patch

import test_sync as fixtures

m = fixtures.m
API = "github.com/org/api"
WEB = "github.com/org/web"
SESSION = "12345678-1234-1234-1234-123456789abc"
PROJECT = "Decision [project:pagination]: Use cursors | Why: Stable ordering | Ref: PR #42"
GLOBAL = "Decisión [global:reviews]: Escribir los comentarios en inglés"
RULE = "fn-learned-reviews.md"


class LearningBatchTests(unittest.TestCase):
    def setUp(self):
        self.fx = fixtures.GitIntegration()
        self.addCleanup(self.fx.doCleanups)
        self.fx.setUp()
        self.root, self.claude, self.mem, self.data = self.fx.clients[0]
        self.web = self.checkout("app with spaces", "web")
        self.rule = self.claude / "rules" / RULE
        self.note = self.mem / "review-pagination.md"
        self.initial = self.fx.git_head(self.fx.remote)

    def checkout(self, name, origin):
        path = self.root.parent / "team" / name
        path.mkdir(parents=True)
        self.fx.run_git(path, "init")
        self.fx.run_git(path, "remote", "add", "origin", f"git@github.com:org/{origin}.git")
        self.memory(path).mkdir(parents=True)
        return path

    def memory(self, root):
        return self.claude / "projects" / m.slug(root) / "memory"

    def cli(self, *args, root=None, code=0):
        data, env = self.fx.session_env(0)
        argv = ["memory-sync", "learning", *args]
        if root is not None:
            argv.extend(["--cwd", str(root)])
        # The test remote has no GitHub identity. All Git transfers use the local bare repo.
        with data, env, patch.object(m, "verify_destination"), patch.object(sys, "argv", argv), \
                patch.object(sys, "stdout", new=io.StringIO()) as out:
            result = m.main()
        self.assertEqual(result or 0, code, out.getvalue())
        return json.loads(out.getvalue())

    def approve(self, *flags, code=0):
        report = self.cli("approve-all", "--all", *flags, code=code)
        self.assertEqual(report["ok"], code == 0)
        self.assertEqual(report["dry_run"], "--dry-run" in flags)
        self.assertIsInstance(report["errors"], list)
        counts = report["summary"]
        for key in ("projects", "candidates", "eligible", "approved", "held", "errors"):
            self.assertIsInstance(counts[key], int)
        if not code:
            self.assertEqual(len(report["items"]), counts["candidates"])
            for entry in report["items"]:
                self.assertTrue({"id", "project", "scope", "topic", "status"} <= set(entry))
        return counts

    def turn(self, root, *lines):
        path = self.memory(root).parent / (SESSION + ".jsonl")
        with path.open("a") as stream:
            for text in lines:
                row = dict(type="user", sessionId=SESSION, cwd=str(root),
                           timestamp=datetime.now(timezone.utc).isoformat(),
                           message=dict(role="user", content=text))
                stream.write(json.dumps(row) + "\n")
        return path

    def backfill(self):
        self.cli("enable", "--authorize-all", "--review-only", root=self.root)
        return self.cli("backfill", "--all", root=self.root)["added"]

    def test_all_lists_pending_and_ready_without_changing_local_list_shape(self):
        self.cli("enable", "--authorize-all", root=self.root)
        path = self.turn(self.root, PROJECT)
        self.turn(self.web, "Prefiero usar PostgreSQL")
        data, env = self.fx.session_env(0)
        with data, env, patch.object(m, "prepare", side_effect=m.SyncError("offline")):
            m.learning.worker(m, dict(cwd=str(self.root), session_id=SESSION, transcript_path=str(path)))
        self.cli("backfill", root=self.web)
        single, = self.cli("list", root=self.root)
        self.assertNotIn("project", single)
        self.assertNotIn("checkout", single)
        rows = self.cli("list", "--all")
        self.assertEqual({(r["project"], r["checkout"], r["status"]) for r in rows},
                         {(API, str(self.root), "ready"), (WEB, str(self.web), "pending")})
        self.assertEqual(len(rows), 2)
        self.assertEqual(self.fx.git_head(self.fx.remote), self.initial)

    def test_preview_reads_only_existing_data_and_changes_neither_client_nor_remote(self):
        self.turn(self.root, PROJECT)
        self.turn(self.web, GLOBAL, "Prefiero usar PostgreSQL")
        self.fx.rules(0, RULE)
        self.assertEqual(self.backfill(), 3)
        before = self.cli("list", "--all")
        git = m.git

        def offline(where, operation, *args, **kwargs):
            self.assertNotIn(operation, ("fetch", "pull", "push", "commit", "add"))
            return git(where, operation, *args, **kwargs)

        with patch.object(m, "git", offline), patch.object(m, "atomic", side_effect=AssertionError("write")), \
                patch.object(m, "prepare", side_effect=AssertionError("contacted remote")):
            self.assertEqual(self.cli("list", "--all"), before)
            counts = self.approve("--dry-run")
        self.assertEqual((counts["projects"], counts["candidates"], counts["eligible"],
                          counts["approved"], counts["held"]), (2, 3, 2, 0, 1))
        self.assertEqual(self.cli("list", "--all"), before)
        self.assertFalse(self.note.exists() or self.rule.exists())
        self.assertEqual(self.fx.git_head(self.fx.remote), self.initial)

    def test_backfill_publishes_both_projects_and_global_rule_without_touching_quality_layer(self):
        self.turn(self.root, PROJECT, GLOBAL)
        self.turn(self.web, PROJECT, "Prefiero usar PostgreSQL")
        self.assertEqual(self.backfill(), 4)
        self.fx.rules(0, RULE)
        # Identical IDs in separate repositories must still produce two independent notes.
        self.assertEqual(len([r for r in self.cli("list", "--all") if r["topic"] == "pagination"]), 2)
        self.rule.parent.mkdir(exist_ok=True)
        protected = [self.claude / n for n in ("AGENTS.md", "CLAUDE.md", "settings.json",
                                              "rules/standards-python.md", "RTK.md")]
        for path in protected:
            path.write_text('{"hooks":{"Stop":[]}}' if path.name == "settings.json" else "Quality Layer")
        protected.append(self.data / "config.json")
        expected = {p: p.read_bytes() for p in protected}
        result = self.approve()
        self.assertEqual((result["approved"], result["held"]), (3, 1))
        pending, = self.cli("list", "--all")
        self.assertEqual((pending["project"], pending["explicit"]), (WEB, False))
        paths = m.git(self.fx.remote, "ls-tree", "-r", "--name-only", "main").stdout.splitlines()
        self.assertEqual(set(paths), {"README.md", "global/rules/" + RULE} |
                         {f"projects/{ident}/memory/{name}" for ident in (API, WEB)
                          for name in ("MEMORY.md", self.note.name)})
        self.fx.sync(1)
        self.fx.rules(1, RULE)
        self.fx.sync_rules(1)
        _, config, memory, _ = self.fx.clients[1]
        self.assertIn("comentarios en inglés", (config / "rules" / RULE).read_text())
        self.assertIn("Use cursors", (memory / self.note.name).read_text())
        head = self.fx.git_head(self.fx.remote)
        self.assertEqual(self.approve()["approved"], 0)
        self.assertEqual(self.fx.git_head(self.fx.remote), head)
        for path, original in expected.items():
            self.assertEqual(path.read_bytes(), original)
        for root in (self.root, self.web):
            self.assertEqual(m.git(root, "status", "--porcelain").stdout, "")
            self.assertEqual((self.memory(root) / "MEMORY.md").read_text().count(self.note.name), 1)

    def test_single_checkout_scope_and_individual_rejection(self):
        self.turn(self.root, PROJECT)
        self.turn(self.web, PROJECT, GLOBAL)
        self.backfill()
        target = next(r for r in self.cli("list", "--all") if r["scope"] == "global")
        self.cli("reject", target["id"], root=self.web)
        report = self.cli("approve-all", root=self.web)
        self.assertEqual(report["summary"]["approved"], 1)
        self.assertFalse(self.note.exists() or self.rule.exists())
        self.assertTrue((self.memory(self.web) / self.note.name).is_file())
        item, = self.cli("list", "--all")
        self.assertEqual(item["project"], API)
        self.assertEqual({r["status"] for r in self.cli("history", root=self.web)}, {"accepted", "rejected"})

    def test_duplicate_checkout_and_excluded_project_do_not_expand_review_scope(self):
        self.turn(self.root, PROJECT)
        self.turn(self.web, GLOBAL)
        self.backfill()
        self.checkout("other-api", "API")
        path = self.data / "config.json"
        cfg = m.read_json(path)
        cfg.update(excluded=[WEB], global_rules=[RULE], roots=cfg["roots"] + [str(self.root)])
        m.save_json(path, cfg)
        candidate, = self.cli("list", "--all")
        self.assertEqual(candidate["project"], API)
        counts = self.approve()
        self.assertEqual((counts["projects"], counts["candidates"], counts["approved"]), (1, 1, 1))
        self.assertFalse(self.rule.exists())
        self.assertEqual(len(self.cli("list", "--all")), 0)

    def test_only_learning_enabled_projects_are_eligible(self):
        self.turn(self.root, PROJECT)
        self.turn(self.web, GLOBAL)
        self.backfill()
        self.cli("disable")
        self.cli("enable", root=self.root)
        item, = self.cli("list", "--all")
        self.assertEqual(item["project"], API)
        self.assertEqual(self.approve("--dry-run")["projects"], 1)

    def test_global_grant_and_explicit_exclusion_are_enforced(self):
        self.turn(self.root, GLOBAL)
        self.backfill()
        self.assertEqual(self.approve()["held"], 1)
        config = self.data / "config.json"
        cfg = m.read_json(config)
        cfg.update(global_rule_patterns={"fn-*.md": "both"}, global_rule_excluded=[RULE])
        m.save_json(config, cfg)
        self.assertEqual(self.approve()["held"], 1)
        self.assertFalse(self.rule.exists())
        self.assertEqual(self.fx.git_head(self.fx.remote), self.initial)
        self.fx.rules(0, RULE)
        self.assertEqual(self.approve()["approved"], 1)
        self.assertTrue(self.rule.exists())

    def test_no_arbitrary_winner_for_shared_global_or_project_topics(self):
        self.turn(self.root, PROJECT, PROJECT.replace("cursors", "offsets"), GLOBAL)
        self.turn(self.web, GLOBAL.replace("inglés", "español"), PROJECT)
        self.fx.rules(0, RULE)
        self.backfill()
        self.assertEqual(self.approve("--dry-run")["held"], 4)
        result = self.approve()
        self.assertEqual((result["held"], result["approved"]), (4, 1))
        self.assertFalse(self.rule.exists() or self.note.exists())
        self.assertTrue((self.memory(self.web) / self.note.name).exists())
        self.assertEqual(len(self.cli("list", "--all")), 4)

    def test_replacements_and_manually_managed_files_remain_pending(self):
        self.turn(self.root, PROJECT)
        self.backfill()
        self.approve()
        previous = self.note.read_bytes()
        self.rule.parent.mkdir(exist_ok=True)
        self.rule.write_text("A manually managed rule")
        self.fx.rules(0, RULE)
        self.turn(self.root, PROJECT.replace("cursors", "offsets"), GLOBAL)
        self.cli("backfill", root=self.root)
        for flags in (("--dry-run",), ()):
            report = self.approve(*flags)
            self.assertEqual((report["approved"], report["held"]), (0, 2))
        self.assertEqual(self.note.read_bytes(), previous)
        self.assertEqual(self.rule.read_text(), "A manually managed rule")
        self.assertEqual(len(self.cli("list", "--all")), 2)

    def test_preview_accounts_for_index_capacity_across_multiple_notes(self):
        self.turn(self.root, PROJECT, "Decision [project:sorting]: Sort by creation date")
        self.backfill()
        index = self.mem / "MEMORY.md"
        index.write_text("Existing line\n" * 199)
        self.assertEqual(self.approve("--dry-run")["eligible"], 1)
        self.assertEqual(self.approve()["approved"], 1)
        self.assertEqual(len(index.read_text().splitlines()), 200)
        self.assertEqual(len(self.cli("list", "--all")), 1)

    def test_failure_to_refresh_remote_cannot_approve_stale_candidates(self):
        self.turn(self.root, PROJECT)
        self.backfill()
        before = self.cli("list", "--all")
        with patch.object(m, "prepare", side_effect=m.SyncError("offline")):
            counts = self.approve(code=3)
        self.assertGreater(counts["errors"], 0)
        self.assertEqual(self.cli("list", "--all"), before)
        self.assertFalse(self.note.exists())
        self.assertEqual(self.fx.git_head(self.fx.remote), self.initial)

    def test_unrelated_authorized_rule_edits_remain_local_until_rules_sync(self):
        self.rule.parent.mkdir(exist_ok=True)
        other = self.rule.parent / "fn-editing.md"
        other.write_text("Already shared")
        self.fx.rules(0, RULE, other.name)
        self.fx.sync_rules(0)
        other.write_text("Unrelated work in progress")
        self.turn(self.web, GLOBAL)
        self.backfill()
        self.assertEqual(self.approve()["approved"], 1)
        self.assertEqual(other.read_text(), "Unrelated work in progress")
        shared = f"main:global/rules/{other.name}"
        self.assertEqual(m.git(self.fx.remote, "show", shared).stdout, "Already shared")
        self.assertIn("comentarios en inglés", m.git(self.fx.remote, "show", f"main:global/rules/{RULE}").stdout)
        self.assertEqual(self.fx.sync_rules(0)["conflicts"], [])
        self.assertEqual(m.git(self.fx.remote, "show", shared).stdout, "Unrelated work in progress")

    def test_remote_edit_after_preview_is_never_overwritten(self):
        self.turn(self.root, GLOBAL)
        self.fx.rules(0, RULE)
        self.backfill()
        self.assertEqual(self.approve("--dry-run")["eligible"], 1)
        remote_rule = self.fx.clients[1][1] / "rules" / RULE
        remote_rule.parent.mkdir()
        remote_rule.write_text("Edited on the second machine")
        self.fx.rules(1, RULE)
        self.fx.sync_rules(1)
        head = self.fx.git_head(self.fx.remote)
        counts = self.approve()
        self.assertEqual((counts["approved"], counts["held"]), (0, 1))
        self.assertEqual(self.fx.git_head(self.fx.remote), head)
        self.assertEqual(m.git(self.fx.remote, "show", f"main:global/rules/{RULE}").stdout,
                         "Edited on the second machine")
        self.assertEqual(len(self.cli("list", "--all")), 1)

    def test_failed_push_with_existing_index_can_retry_without_duplicate_links(self):
        index = self.mem / "MEMORY.md"
        index.write_text("Existing entry\n")
        self.fx.sync(0)
        head = self.fx.git_head(self.fx.remote)
        self.turn(self.root, PROJECT)
        self.backfill()
        with patch.object(m, "push", side_effect=m.SyncError("offline")):
            self.assertEqual(self.approve(code=3)["approved"], 0)
        self.assertEqual(self.fx.git_head(self.fx.remote), head)
        self.assertFalse(self.note.exists())
        self.assertEqual(index.read_text(), "Existing entry\n")
        self.assertEqual(len(self.cli("list", "--all")), 1)
        self.assertEqual(self.approve()["approved"], 1)
        self.assertEqual(index.read_text().count("review-pagination.md"), 1)
        self.assertEqual(self.fx.git_head(self.fx.remote), self.fx.git_head(self.data / "repo"))

    def test_symlink_is_held_and_cannot_change_a_quality_layer_rule(self):
        self.turn(self.root, PROJECT, GLOBAL)
        self.backfill()
        self.fx.rules(0, RULE)
        self.rule.parent.mkdir(exist_ok=True)
        original = self.rule.parent / "standards-python.md"
        original.write_text("Quality Layer")
        self.rule.symlink_to(original)
        counts = self.approve()
        self.assertEqual((counts["approved"], counts["held"]), (1, 1))
        self.assertEqual(original.read_text(), "Quality Layer")
        self.assertTrue(self.rule.is_symlink())
        self.assertTrue(self.note.exists())
        self.assertFalse((self.data / "repo/global/rules" / RULE).exists())
