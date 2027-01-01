"""Persistent global rule discovery using two profiles and one real Git remote."""
import io
import json
import os
import sys
import unittest
from unittest.mock import patch

import test_sync as fixtures

m = fixtures.m


class AllRulesTests(unittest.TestCase):
    def setUp(self):
        self.fx = fixtures.GitIntegration()
        self.addCleanup(self.fx.doCleanups)
        self.fx.setUp()
        self.root, self.claude, self.mem, self.data = self.fx.clients[0]
        self.a, self.b = [c[1] / "rules" for c in self.fx.clients]
        self.a.mkdir()
        self.b.mkdir()
        self.config = self.data / "config.json"
        self.repo = self.data / "repo"
        home = patch.object(m, "HOME", self.fx.p)
        home.start()
        self.addCleanup(home.stop)
        self.quality = self.fx.p / "quality-layer"
        env = patch.dict(os.environ, {"QUALITYLAYER_HOME": str(self.quality)})
        env.start()
        self.addCleanup(env.stop)

    def cli(self, *args, client=0, code=0):
        data, env = self.fx.session_env(client)
        cmd = ["memory-sync"] + ([] if args[0] == "sync-all" else ["rules"])
        with data, env, patch.object(m, "verify_destination"), \
                patch.object(sys, "argv", cmd + list(args)), patch("sys.stdout", io.StringIO()) as out:
            try:
                result = m.main()
            except SystemExit as exit_status:
                result = exit_status.code
        self.assertEqual(result or 0, code, out.getvalue())
        return json.loads(out.getvalue())

    def published(self):
        return set(m.git(self.fx.remote, "ls-tree", "-r", "--name-only", "main").stdout.splitlines())

    def test_preview_is_offline_and_does_not_enable_or_write(self):
        (self.a / "mine.md").write_text("Keep instruction text private")
        (self.a / "verification.md").write_text("Local tool")
        (self.a / "private.md").write_text("Excluded")
        self.cli("exclude", "private.md")

        def snapshot():
            return {p: p.read_bytes() for p in self.fx.p.rglob("*") if p.is_file()}

        before = snapshot()
        with patch.object(m, "prepare", side_effect=AssertionError("Fetched")), \
                patch.object(m, "push", side_effect=AssertionError("Pushed")):
            plan = self.cli("allow-all", "--dry-run")
        self.assertEqual(snapshot(), before)
        self.assertEqual(plan["matched_local"], ["mine.md"])
        self.assertIn("verification.md", plan["protected"])
        self.assertNotIn("Keep instruction text private", json.dumps(plan))
        self.assertFalse(self.cli("status")["allow_all"])
        self.fx.sync_rules(0, hook=True)
        self.assertEqual(self.published(), {"README.md"})

    def test_enable_syncs_only_rules_immediately_and_is_idempotent(self):
        (self.mem / "MEMORY.md").write_text("Do not publish this project")
        (self.a / "custom.md").write_text("Share this")
        (self.a / "settings.json").write_text("{}")
        (self.claude / "CLAUDE.md").write_text("@AGENTS.md")
        (self.claude / "AGENTS.md").write_text("Local imports")
        result = self.cli("allow-all")
        self.assertTrue(result["allow_all"])
        self.assertEqual(result["changes"], 1)
        self.assertEqual(result["conflicts"], [])
        self.assertEqual(self.published(), {"README.md", "global/rules/custom.md"})
        head = self.fx.git_head(self.fx.remote)
        self.assertEqual(self.cli("allow-all")["changes"], 0)
        self.assertEqual(self.fx.git_head(self.fx.remote), head)
        self.assertEqual((self.claude / "CLAUDE.md").read_text(), "@AGENTS.md")
        self.assertEqual((self.claude / "AGENTS.md").read_text(), "Local imports")
        self.assertEqual(m.git(self.root, "status", "--porcelain").stdout, "")

    def test_future_rules_flow_in_both_directions_through_hooks_and_sync_all(self):
        (self.a / "one.md").write_text("First")
        self.cli("allow-all")
        self.fx.sync_rules(1, hook=True)
        self.assertFalse((self.b / "one.md").exists())
        self.assertTrue(self.cli("allow-all", client=1)["imported"])
        self.assertEqual((self.b / "one.md").read_text(), "First")
        nested = "Team rules/Guías de revisión.md"
        m.atomic(self.b / nested, b"Second")
        (self.b / "one.md").write_text("Edited")
        self.fx.sync_rules(1, hook=True)
        self.assertEqual(self.cli("sync-all")["summary"]["rule_changes"], 2)
        self.assertEqual((self.a / nested).read_text(), "Second")
        self.assertEqual((self.a / "one.md").read_text(), "Edited")
        (self.a / "another.md").write_text("Third")
        self.cli("sync-all", "--memory-only")
        self.assertNotIn("global/rules/another.md", self.published())
        self.cli("sync-all")
        self.fx.sync_rules(1, hook=True)
        self.assertEqual((self.b / "another.md").read_text(), "Third")

    def test_protected_rules_override_old_exact_grants_on_both_sides(self):
        protected = ["browser-automation.md", "standards-python.md", "task-and-workflow.md",
                     "testing.md", "verification.md"]
        cfg = m.read_json(self.config)
        cfg["global_rules"] = protected
        m.save_json(self.config, cfg)
        for name in protected:
            (self.a / name).write_text("Machine managed")
        self.fx.sync_rules(0, hook=True)
        self.assertEqual(self.published(), {"README.md"})
        # An older installation could have already published managed files.
        m.atomic(self.repo / "global/rules/testing.md", b"From older plugin")
        m.git(self.repo, "add", "global/rules/testing.md")
        m.git(self.repo, "-c", "user.name=Test", "-c", "user.email=test@example.com",
              "commit", "-m", "fixture")
        m.git(self.repo, "push", "origin", "main")
        (self.a / "testing.md").unlink()
        (self.b / "testing.md").write_text("Other machine")
        self.cli("allow-all")
        self.cli("allow-all", client=1)
        self.assertFalse((self.a / "testing.md").exists())
        self.assertEqual((self.b / "testing.md").read_text(), "Other machine")
        self.assertEqual((self.repo / "global/rules/testing.md").read_text(), "From older plugin")
        self.assertTrue(set(protected) - {"testing.md"} <= set(self.cli("status")["protected"]))
        with self.assertRaises(m.SyncError):
            self.cli("allow", "testing.md")
        with self.assertRaises(m.SyncError):
            self.cli("sync", "--file", "testing.md", "--prefer", "remote", client=1)
        self.assertEqual((self.b / "testing.md").read_text(), "Other machine")

    def test_new_manifest_entries_override_previous_grants(self):
        self.cli("allow", "first.md", "extra.md")
        self.cli("allow-all")
        m.save_json(self.claude / ".pilot-manifest.json", {"files": ["rules/first.md"]})
        m.save_json(self.quality / "manifest.json", {
            "schema": 1, "entries": [{"kind": "file", "path": str(self.a / "extra.md")}]})
        for name in ("first.md", "extra.md", "personal.md"):
            (self.a / name).write_text(name)
        self.fx.sync_rules(0, hook=True)
        self.assertEqual(self.published(), {"README.md", "global/rules/personal.md"})
        self.assertTrue({"first.md", "extra.md"} <= set(self.cli("status")["protected"]))

    def test_unreadable_ownership_never_authorizes_new_rules(self):
        self.cli("allow-all")
        (self.a / "unknown.md").write_text("Potentially managed")
        for manifest in (self.claude / ".pilot-manifest.json", self.quality / "manifest.json"):
            with self.subTest(manifest=manifest.name):
                m.atomic(manifest, b'{"files":')
                self.fx.sync_rules(0, hook=True)
                self.assertEqual(self.published(), {"README.md"})
                manifest.unlink()
        self.fx.sync_rules(0, hook=True)
        self.assertIn("global/rules/unknown.md", self.published())

    def test_similar_names_and_references_to_quality_layer_are_user_rules(self):
        names = ["my-testing.md", "review-checklist.md", "deployment-verification.md"]
        for name in names:
            (self.a / name).write_text("Remember to run Quality Layer after edits.")
        self.cli("allow-all")
        self.assertEqual(self.cli("status")["matched_local"], sorted(names))
        self.assertEqual(self.published(), {"README.md"} | {"global/rules/" + n for n in names})

    def test_exclusions_win_on_both_sides_including_subdirectories(self):
        self.cli("exclude", "private.md", "fn-local.md", "team/remote.md")
        self.cli("allow-pattern", "fn-*.md", "--include-remote")
        (self.a / "private.md").write_text("Only local")
        (self.a / "fn-local.md").write_text("Only local")
        m.atomic(self.b / "team/remote.md", b"Only remote")
        self.cli("allow-all", client=1)
        self.cli("allow-all")
        self.fx.sync_rules(0, hook=True)
        self.assertFalse((self.a / "team/remote.md").exists())
        self.assertEqual(self.published(), {"README.md", "global/rules/team/remote.md"})
        self.cli("allow", "team/remote.md")
        self.cli("sync")
        self.assertEqual((self.a / "team/remote.md").read_text(), "Only remote")

    def test_allow_all_does_not_carry_over_to_another_claude_profile(self):
        (self.a / "main.md").write_text("Only for this profile")
        self.cli("allow-all")
        alternate = self.claude.parent / "alternate"
        m.atomic(alternate / "rules/other.md", b"Other profile")
        self.fx.clients[0] = self.root, alternate, self.mem, self.data
        self.assertFalse(self.cli("status")["allow_all"])
        self.fx.sync_rules(0, hook=True)
        self.assertFalse((alternate / "rules/main.md").exists())
        self.assertNotIn("global/rules/other.md", self.published())

    def test_destination_parent_symlink_and_case_collision_cannot_redirect_imports(self):
        m.atomic(self.a / "docs/new.md", b"From remote")
        m.atomic(self.a / "notes/new.md", b"From remote")
        self.cli("allow-all")
        outside = self.b.parent / "outside"
        outside.mkdir()
        (self.b / "docs").symlink_to(outside, target_is_directory=True)
        (self.b / "Notes").mkdir()
        result = self.cli("allow-all", client=1)
        self.assertTrue({"docs/new.md", "notes/new.md"} <= set(result["skipped"]))
        self.assertFalse((outside / "new.md").exists())
        self.assertFalse((self.b / "Notes/new.md").exists())
        self.assertFalse((self.b / "notes/new.md").exists())

    def test_disabling_discovery_preserves_individual_and_pattern_grants(self):
        self.cli("allow", "exact.md")
        self.cli("allow-pattern", "fn-*.md", "--include-remote")
        (self.a / "temporary.md").write_text("Old")
        self.cli("allow-all")
        self.cli("disable-all")
        status = self.cli("status")
        self.assertFalse(status["allow_all"])
        self.assertEqual(status["patterns"], {"fn-*.md": "both"})
        self.assertEqual(status["allowed"], ["exact.md"])
        for name in ("fn-future.md", "exact.md", "temporary.md", "new.md"):
            (self.a / name).write_text("New")
        self.assertEqual(self.cli("sync")["changes"], 2)
        self.assertEqual((self.repo / "global/rules/temporary.md").read_text(), "Old")
        self.assertNotIn("global/rules/new.md", self.published())

    def unpublished(self):
        self.cli("allow-all")
        m.atomic(self.a / "team/new.md", b"Local")
        with patch.object(m, "push", side_effect=m.SyncError("offline")):
            with self.assertRaises(m.SyncError):
                self.cli("sync")
        self.assertNotEqual(self.fx.git_head(self.repo), self.fx.git_head(self.fx.remote))

    def test_failed_push_cannot_publish_after_disabling(self):
        self.unpublished()
        self.cli("disable-all")
        with self.assertRaises(m.SyncError):
            self.fx.sync(0)
        self.assertEqual(self.published(), {"README.md"})

    def test_failed_push_cannot_retry_if_ownership_changes(self):
        self.unpublished()
        m.save_json(self.claude / ".pilot-manifest.json", {"files": ["rules/team/new.md"]})
        with self.assertRaises(m.SyncError):
            self.fx.sync(0)
        self.assertEqual(self.published(), {"README.md"})

    def test_conflicts_preserve_local_edits_and_deletions(self):
        (self.a / "shared.md").write_text("A")
        (self.b / "shared.md").write_text("B")
        self.cli("allow-all")
        conflict = self.cli("allow-all", client=1, code=3)
        self.assertEqual(conflict["conflicts"], ["shared.md"])
        self.assertEqual((self.b / "shared.md").read_text(), "B")
        self.cli("sync", "--file", "shared.md", "--prefer", "remote", client=1)
        (self.b / "shared.md").unlink()
        self.assertEqual(self.cli("sync", client=1, code=3)["conflicts"], ["shared.md"])
        self.assertFalse((self.b / "shared.md").exists())
        self.assertEqual((self.repo / "global/rules/shared.md").read_text(), "A")

    def test_unsafe_files_and_directory_symlinks_stay_out(self):
        outside = self.claude / "outside"
        outside.mkdir()
        (outside / "other.md").write_text("Never follow")
        (self.a / "link").symlink_to(outside, target_is_directory=True)
        (self.a / "linked.md").symlink_to(outside / "other.md")
        (self.a / ".hidden.md").write_text("Hidden")
        (self.a / "token.md").write_text("ghp_" + "a" * 30)
        (self.a / "large.md").write_bytes(b"x" * (m.MAX_FILE + 1))
        (self.a / "binary.md").write_bytes(b"\xff")
        (self.a / "personal.md").write_text("OK")
        result = self.cli("allow-all")
        self.assertTrue({"token.md", "large.md", "binary.md"} <= set(result["skipped"]))
        self.assertNotIn("ghp_", json.dumps(result))
        self.assertEqual(self.published(), {"README.md", "global/rules/personal.md"})
        self.assertEqual((outside / "other.md").read_text(), "Never follow")

    def test_relative_pilot_paths_and_equivalent_profile_paths_are_protected(self):
        self.fx.clients[0] = self.root, self.claude / ".." / ".claude", self.mem, self.data
        m.save_json(self.claude / ".pilot-manifest.json", {"files": ["./rules/team/one.md"]})
        m.save_json(self.quality / "manifest.json", {
            "schema": 2, "entries": [{"kind": "file", "path": str(self.a / "two.md")}]})
        m.atomic(self.a / "team/one.md", b"Pilot")
        m.atomic(self.a / "two.md", b"Quality Layer")
        self.assertEqual(self.cli("allow-all")["protected"], ["team/one.md", "two.md"])
        self.assertEqual(self.published(), {"README.md"})

    def test_offline_opt_in_survives_and_only_rules_are_retried(self):
        (self.a / "shared.md").write_text("Local")
        with patch.object(m, "prepare", side_effect=m.SyncError("offline")):
            with self.assertRaises(m.SyncError):
                self.cli("allow-all")
        self.assertTrue(self.cli("status")["allow_all"])
        self.assertEqual(self.published(), {"README.md"})
        self.fx.sync_rules(0, hook=True)
        self.assertIn("global/rules/shared.md", self.published())

    def test_authorizing_rules_does_not_push_a_pending_project_commit(self):
        (self.mem / "MEMORY.md").write_text("Project only")
        with patch.object(m, "push", side_effect=m.SyncError("offline")):
            with self.assertRaises(m.SyncError):
                self.fx.sync(0)
        with self.assertRaisesRegex(m.SyncError, "outside global rules"):
            self.cli("allow-all")
        self.assertEqual(self.published(), {"README.md"})

    def test_global_learning_uses_the_same_profile_and_manifest_policy(self):
        self.cli("allow-all")
        data, env = self.fx.session_env(0)
        item = {"scope": "global", "topic": "reviews"}
        with data, env:
            cfg = m.read_json(self.config)
            self.assertTrue(m.learning.authorized(m, cfg, item))
            m.save_json(self.claude / ".pilot-manifest.json", {"files": ["rules/fn-learned-reviews.md"]})
            self.assertFalse(m.learning.authorized(m, cfg, item))

    def test_new_ownership_during_import_blocks_the_write(self):
        (self.a / "late.md").write_text("Remote")
        self.cli("allow-all")
        original = m.rules_tree

        def read_then_install(root, names):
            result = original(root, names)
            if root != self.b:
                m.save_json(self.b.parent / ".pilot-manifest.json", {"files": ["rules/late.md"]})
            return result

        with patch.object(m, "rules_tree", side_effect=read_then_install):
            self.assertEqual(self.cli("allow-all", client=1, code=3)["conflicts"], ["late.md"])
        self.assertFalse((self.b / "late.md").exists())
