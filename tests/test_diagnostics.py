"""Offline diagnostics, redacted receipts and profile isolation."""
import argparse
import io
import json
import os
import stat
import sys
import time
import unittest
from unittest.mock import patch

import test_sync as fixtures
import diagnostics

m = fixtures.m


class DiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.fx = fixtures.GitIntegration()
        self.addCleanup(self.fx.doCleanups)
        self.fx.setUp()
        self.source, self.profile, self.memory, self.data = self.fx.clients[0]
        self.cfg = self.fx.setup_sessions(0)
        self.fx.run_git(self.data / "repo", "remote", "set-url", "origin", "git@github.com:me/private.git")
        for setup in (*self.fx.session_env(0), patch.object(m, "HOME", self.data.parent),
                      patch.dict(os.environ, {"QUALITYLAYER_HOME": str(self.data / "quality")}),
                      patch.object(diagnostics.shutil, "which", return_value="/fake/age"),
                      patch.object(m.session_sync, "age_run", self.fx.fake_age)):
            setup.start()
            self.addCleanup(setup.stop)

    def doctor(self, *flags, status=0):
        parser = argparse.ArgumentParser()
        diagnostics.register(parser.add_subparsers())
        args = parser.parse_args(["doctor", *flags])
        with patch("sys.stdout", new=io.StringIO()) as out:
            result = diagnostics.command(m, args)
        self.assertEqual(result, status, out.getvalue())
        return json.loads(out.getvalue()) if args.json else out.getvalue()

    def test_offline_read_only_and_ownership(self):
        file, sid = self.fx.transcript(0, "secret transcript")
        self.cfg["global_rule_profiles"] = [str(self.profile)]
        m.save_json(m.CONFIG, self.cfg)
        rules = self.profile / "rules"
        rules.mkdir()
        (rules / "testing.md").write_text("Owned by Quality Layer")
        (rules / "guidance.md").write_text("Private project guidance")

        def snapshot():
            return {p: (p.stat().st_mtime_ns, p.stat().st_size) for p in self.fx.p.rglob("*")}

        def local_only(where, *args, **kwargs):
            self.assertFalse({"fetch", "pull", "push", "ls-remote", "commit", "add"}.intersection(args))
            return git(where, *args, **kwargs)

        before = snapshot()
        git = m.git
        with patch.object(m, "git", local_only):
            report = self.doctor("--json")
            self.assertIn("offline", self.doctor())
        self.assertEqual(snapshot(), before)
        self.assertTrue(report["clone"]["clean"])
        self.assertTrue(report["offline"])
        self.assertEqual(report["summary"]["sessions_local"], 1)
        self.assertEqual(report["rules"]["protected"], 1)
        self.assertEqual(report["rules"]["local"], 1)
        self.assertEqual(report["history"], [])
        self.assertIsNone(report["last_sync"])
        for private in (sid, "secret transcript", self.cfg["sessions"]["recipient"], str(file),
                        self.cfg["sessions"]["identity"], "Owned by Quality Layer"):
            self.assertNotIn(private, json.dumps(report))

    def test_unpublished_commits_are_visible_offline(self):
        self.fx.run_git(self.data / "repo", "-c", "user.name=Fixture", "-c", "user.email=test@example.com",
                        "commit", "--allow-empty", "-m", "local only")
        report = self.doctor("--json")
        self.assertEqual((report["clone"]["ahead"], report["clone"]["behind"]), (1, 0))
        self.assertIn("1 ahead", self.doctor())

    def test_bad_quality_layer_manifest_is_reported_without_touching_it(self):
        directory = self.data / "quality"
        directory.mkdir()
        manifest = directory / "manifest.json"
        manifest.write_text("invalid")
        self.assertIn("Quality Layer", self.doctor(status=3))
        self.assertEqual(manifest.read_text(), "invalid")

    def test_grants_and_current_errors(self):
        self.cfg["sessions"]["all_authorized_projects"] = False
        self.cfg["roots"].append(str(self.data / "absent"))
        m.save_json(m.CONFIG, self.cfg)
        (self.data / "repo" / "dirty").write_text("private")
        with patch.object(m.session_sync, "age_run", return_value=b"wrong"):
            report = self.doctor("--json", status=3)
        self.assertFalse(report["projects"][0]["sessions"]["enabled"])
        self.assertEqual(report["missing_roots"], self.cfg["roots"][-1:])
        self.assertEqual({c["check"] for c in report["checks"] if c["level"] == "error"},
                         {"clone", "discovery", "sessions"})
        self.fx.run_git(self.data / "repo", "remote", "set-url", "origin", "git@github.com:me/wrong.git")
        with patch.object(diagnostics.shutil, "which", return_value=None):
            output = self.doctor(status=3)
        self.assertIn("age-keygen", output)
        self.assertIn("origin", output)
        m.CONFIG.unlink()
        report = self.doctor("--json", status=3)
        self.assertFalse(report["ok"])
        self.assertFalse(m.CONFIG.exists())

    def test_queue_only_inspected(self):
        file, sid = self.fx.transcript(0, "test")
        self.fx.session_hook(0, file, sid)
        report = self.doctor("--json")
        self.assertEqual(report["summary"]["queued"], 1)
        self.assertNotIn(sid, json.dumps(report))
        self.cfg["sessions"]["enabled"] = False
        m.save_json(m.CONFIG, self.cfg)
        report = self.doctor("--json")
        self.assertEqual(report["summary"]["queued"], 0)
        self.assertEqual(report["summary"]["ineligible"], 1)

    def test_history_sanitized_correlated_and_profile_scoped(self):
        now = time.time()
        secret = "https://user:credential@example.com/private"
        result = {"ok": False, "projects": [{"checkout": str(self.source), "project": "github.com/org/api",
                  "sessions": {"local": 3, "error": secret, "pending": secret, "uploaded": 2},
                  "memory": {"conflicts": [secret]}}],
                  "summary": {"sessions_uploaded": 2, "session": 123, "errors": 1},
                  "errors": [{"scope": "sessions", "error": "Git failed: push " + secret, "project": secret}]}
        run = diagnostics.record(m, result, now)
        diagnostics.record(m, {"ok": True, "memory_only": True, "dry_run": True}, now)
        report = self.doctor("--json")
        self.assertEqual(len(report["history"]), 1)
        self.assertTrue(report["history"][0]["dry_run"])
        last = report["last_sync"]
        self.assertEqual(last["run"], run)
        self.assertEqual(last["projects"][0]["ref"], report["projects"][0]["ref"])
        self.assertEqual(last["projects"][0]["sessions"], {"local": 3, "uploaded": 2})
        self.assertIn("write access", last["errors"][0]["action"])
        self.assertTrue(last["started"].endswith("+00:00"))
        records = self.doctor("--json", "--history", "10")["history"]
        self.assertEqual(len(records), 2)
        for path in (self.data / "history").rglob("*.json"):
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            for private in (secret, str(self.source), "github.com", "12345678-1234", '"session":'):
                self.assertNotIn(private, path.read_text())
        with patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.fx.clients[1][1])}):
            self.assertEqual(self.doctor("--json")["history"], [])

    def test_linked_checkout_shares_local_transcript(self):
        self.fx.transcript(0, "only one physical transcript")
        self.fx.run_git(self.source, "-c", "user.name=Test", "-c", "user.email=test@example.com",
                        "commit", "--allow-empty", "-m", "initial")
        linked = self.source.parent / "a-linked"
        self.fx.run_git(self.source, "worktree", "add", "--detach", str(linked), "HEAD")
        summary = self.doctor("--json")["summary"]
        self.assertEqual(summary["worktrees"], 1)
        self.assertEqual(summary["projects"], 2)
        self.assertEqual(summary["unique_projects"], 1)
        self.assertEqual(summary["sessions_local"], 1)
        self.assertEqual(summary["sessions_shared"], 1)

    def test_cli_integrates_history_for_preview_and_failed_run(self):
        def invoke(*args):
            with patch.object(sys, "argv", ["memory-sync", *args]), patch("sys.stdout", new=io.StringIO()) as out:
                status = m.main()
            return status, json.loads(out.getvalue())

        status, preview = invoke("sync-all", "--dry-run", "--memory-only")
        self.assertEqual(status, 0, preview)
        (self.data / "repo" / "dirty").write_text("uncommitted")
        status, failed = invoke("sync-all", "--memory-only")
        self.assertEqual(status, 3, failed)
        status, report = invoke("doctor", "--json", "--history", "2")
        self.assertEqual(status, 3)
        self.assertEqual(len(report["history"]), 2)
        self.assertTrue(report["history"][1]["dry_run"])
        self.assertFalse(report["last_sync"]["ok"])
        self.assertTrue(report["last_sync"]["memory_only"])

    def test_history_resolves_paths_on_screen_only(self):
        diagnostics.record(m, {"ok": False, "errors": [
            {"checkout": str(self.source), "scope": "sessions", "error": "Transcript changed during snapshot"}]},
            time.time())
        receipt, = (self.data / "history").rglob("*.json")
        before = receipt.read_bytes()
        self.assertNotIn(str(self.source).encode(), before)
        # The same ref format has been used since v1.3.5.
        ref = json.loads(before)["errors"][0]["ref"]
        output = self.doctor("--history", "5")
        self.assertIn(str(self.source), output)
        self.assertIn("active turn", output)
        self.source.rename(self.source.parent / "renamed")
        self.assertIn(ref, self.doctor())
        self.assertEqual(before, receipt.read_bytes())

    def test_history_retention_and_links(self):
        for _ in range(51):
            diagnostics.record(m, {"ok": True}, time.time())
        directory = diagnostics._directory(m)
        self.assertEqual(len(list(directory.glob("*.json"))), 50)
        (directory / "unrelated.json").write_text("{}")
        link = directory / ("9" * 19 + "-abcdefabcdef.json")
        link.symlink_to(m.CONFIG)
        diagnostics.record(m, {"ok": True}, time.time())
        self.assertTrue(link.is_symlink())
        self.assertTrue((directory / "unrelated.json").is_file())
        report = self.doctor("--json", "--history", "50")
        self.assertEqual(len(report["history"]), 50)
        self.assertNotIn(self.cfg["sessions"]["recipient"], json.dumps(report))
