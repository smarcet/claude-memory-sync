"""Rule discovery through the CLI and SessionStart with two isolated clones."""
import io
import sys
import unittest
from unittest.mock import patch

import test_sync as fixtures

m = fixtures.m
PATTERN = "fn-*.md"


class RulePatternTests(unittest.TestCase):
    def setUp(self):
        self.fx = fixtures.GitIntegration()
        self.addCleanup(self.fx.doCleanups)
        self.fx.setUp()
        self.a, self.b = [client[1] / "rules" for client in self.fx.clients]
        for folder in (self.a, self.b):
            folder.mkdir()
        self.shared = self.fx.clients[0][3] / "repo/global/rules"

    def cli(self, client, *args):
        data, env = self.fx.session_env(client)
        with data, env, patch.object(m, "verify_destination"), \
                patch.object(sys, "argv", ["memory-sync", "rules", *args]), \
                patch("sys.stdout", io.StringIO()), patch("sys.stderr", io.StringIO()):
            return m.main()

    def test_start_discovers_future_local_files_without_importing_unseen_names(self):
        for client in (0, 1):
            self.cli(client, "allow-pattern", PATTERN)
        (self.a / "standards-python.md").write_text("Quality Layer")
        for name in ("fn-first.md", "fn-next.md"):
            (self.a / name).write_text(name)
            self.fx.sync_rules(0, hook=True)
            self.assertEqual((self.shared / name).read_text(), name)
            self.fx.sync_rules(1, hook=True)
            self.assertFalse((self.b / name).exists())
        self.assertFalse((self.shared / "standards-python.md").exists())
        self.assertEqual((self.a / "standards-python.md").read_text(), "Quality Layer")

    def test_remote_opt_in_is_bidirectional_and_limited_to_the_prefix(self):
        for client in (0, 1):
            self.cli(client, "allow-pattern", PATTERN, "--include-remote")
        self.cli(0, "allow", "unrelated.md")
        (self.a / "unrelated.md").write_text("other instructions")
        (self.a / "fn-first.md").write_text("first")
        self.fx.sync_rules(0, hook=True)
        self.assertTrue((self.shared / "unrelated.md").exists())
        self.fx.sync_rules(1, hook=True)
        self.assertEqual((self.b / "fn-first.md").read_text(), "first")
        self.assertFalse((self.b / "unrelated.md").exists())
        (self.b / "fn-first.md").write_text("updated")
        (self.b / "fn-second.md").write_text("second")
        self.fx.sync_rules(1, hook=True)
        self.fx.sync_rules(0, hook=True)
        self.assertEqual((self.a / "fn-first.md").read_text(), "updated")
        self.assertEqual((self.a / "fn-second.md").read_text(), "second")

    def test_exclusions_override_both_directions_until_explicitly_allowed(self):
        self.cli(0, "allow-pattern", PATTERN)
        self.cli(1, "allow-pattern", PATTERN, "--include-remote")
        self.cli(1, "exclude", "fn-local.md", "fn-remote.md")
        (self.a / "fn-remote.md").write_text("remote")
        (self.b / "fn-local.md").write_text("local")
        self.fx.sync_rules(0)
        for _ in range(2):
            self.fx.sync_rules(1, hook=True)
        self.assertFalse((self.b / "fn-remote.md").exists())
        shared = self.fx.clients[1][3] / "repo/global/rules"
        self.assertFalse((shared / "fn-local.md").exists())
        self.cli(1, "allow", "fn-local.md", "fn-remote.md")
        self.fx.sync_rules(1)
        self.assertEqual((self.b / "fn-remote.md").read_text(), "remote")
        self.assertEqual((shared / "fn-local.md").read_text(), "local")

    def test_deleted_local_match_reports_conflict_and_preserves_remote_copy(self):
        self.cli(0, "allow-pattern", PATTERN)
        path = self.a / "fn-delete.md"
        path.write_text("keep")
        self.fx.sync_rules(0)
        self.cli(0, "allow", "other.md")
        path.unlink()
        self.assertEqual(self.fx.sync_rules(0)["conflicts"], [path.name])
        self.assertFalse(path.exists())
        self.assertEqual((self.shared / path.name).read_text(), "keep")

    def test_disabling_pattern_keeps_exact_grants_and_stops_automatic_matches(self):
        self.cli(0, "allow", "fn-explicit.md")
        self.cli(0, "allow-pattern", PATTERN)
        (self.a / "fn-auto.md").write_text("first")
        self.fx.sync_rules(0)
        self.cli(0, "exclude-pattern", PATTERN)
        for name in ("fn-explicit.md", "fn-auto.md", "fn-new.md"):
            (self.a / name).write_text("second")
        self.fx.sync_rules(0, hook=True)
        self.assertEqual((self.shared / "fn-explicit.md").read_text(), "second")
        self.assertEqual((self.shared / "fn-auto.md").read_text(), "first")
        self.assertFalse((self.shared / "fn-new.md").exists())

    def test_broad_patterns_and_paths_are_rejected(self):
        for value in ("*.md", "*", "../fn-*.md", "fn-*"):
            with self.subTest(value=value):
                with self.assertRaises((m.SyncError, SystemExit)) as error:
                    self.cli(0, "allow-pattern", value)
                if isinstance(error.exception, SystemExit):
                    self.assertNotEqual(error.exception.code, 0)

    def test_symlinks_and_subdirectories_do_not_expand_scope(self):
        self.cli(0, "allow-pattern", PATTERN)
        real = self.a / "unrelated.md"
        real.write_text("sensitive")
        (self.a / "fn-link.md").symlink_to(real)
        (self.a / "fn-folder.md").mkdir()
        (self.a / "fn-folder.md" / "fn-nested.md").write_text("skip")
        (self.a / "fn-real.md").write_text("match")
        self.fx.sync_rules(0)
        self.assertEqual([p.name for p in self.shared.iterdir()], ["fn-real.md"])

    def test_failed_rule_push_is_not_retried_after_exclusion(self):
        self.cli(0, "allow-pattern", PATTERN)
        (self.a / "fn-staged.md").write_text("local")
        before = self.fx.git_head(self.fx.remote)
        with patch.object(m, "push", side_effect=m.SyncError("offline")):
            with self.assertRaises(m.SyncError):
                self.fx.sync_rules(0)
        self.cli(0, "exclude", "fn-staged.md")
        with self.assertRaisesRegex(m.SyncError, "no longer authorized"):
            self.fx.sync(0)
        self.assertEqual(self.fx.git_head(self.fx.remote), before)
