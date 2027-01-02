"""Source identity, consent and isolation with two homes and one local Git destination."""
import io
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import test_sync as fixtures

m = fixtures.m
API = "github.com/org/api"
LOCAL = "local/api"
ALT = "git@github.com:org/alternate.git"


class ProjectIdentityTests(unittest.TestCase):
    def setUp(self):
        self.fx = fixtures.GitIntegration()
        self.addCleanup(self.fx.doCleanups)
        self.fx.setUp()
        self.root, self.profile, self.mem, self.data = self.fx.clients[0]
        self.private = self.data / "repo"
        self.config = self.data / "config.json"
        self.initial = self.fx.git_head(self.fx.remote)
        self.quality = self.fx.p / "quality"
        for context in (patch.object(m, "HOME", self.fx.p),
                        patch.dict(os.environ, {"QUALITYLAYER_HOME": str(self.quality),
                                                "GIT_ALLOW_PROTOCOL": "file"})):
            context.start()
            self.addCleanup(context.stop)

    def invoke(self, *args, client=0, code=0):
        data, env = self.fx.session_env(client)
        # Only the fixture's private destination uses a local path and a fake age CLI.
        with data, env, patch.object(m, "verify_destination"), \
                patch.object(m.session_sync, "age_run", self.fx.fake_age), \
                patch.object(sys, "argv", ["memory-sync", *map(str, args)]), \
                patch.object(sys, "stdout", new=io.StringIO()) as out:
            status = m.main()
        self.assertEqual(status or 0, code, out.getvalue())
        return out.getvalue()

    def cli(self, *args, **kwargs):
        return json.loads(self.invoke(*args, **kwargs))

    def local(self):
        self.fx.run_git(self.root, "remote", "remove", "origin")
        return self.root

    def new(self, path):
        path.mkdir(parents=True)
        self.fx.run_git(path, "init")
        return path

    def settings(self, **changes):
        cfg = m.read_json(self.config)
        cfg.update(changes)
        m.save_json(self.config, cfg)

    def test_unregistered_repository_stays_private_and_explains_next_step(self):
        self.local()
        self.fx.setup_sessions(0)
        (self.mem / "MEMORY.md").write_text("local notes")
        path, sid = self.fx.transcript(0, "local transcript")
        self.fx.session_hook(0, path, sid)
        self.assertIsNone(self.cli("projects", "status", self.root, code=3)["project"])
        report = self.cli("sync-all")
        self.assertEqual(report["projects"], [])
        self.assertIn("projects add", report["skipped_details"][0]["reason"])
        with patch.object(m.session_sync.shutil, "which", return_value="/fake/age"):
            self.assertIn("projects add", self.cli("doctor", "--json")["skipped"][0]["reason"])
        self.assertEqual(self.fx.git_head(self.fx.remote), self.initial)

    def test_bulk_registration_nested_paths_and_removal_keep_history(self):
        self.local()
        child = self.new(self.root / "nested folder" / "tools")
        self.settings(all_under_roots=False, allowed=[])
        m.atomic(self.profile / "projects" / m.slug(child) / "memory/MEMORY.md", b"child")
        (self.mem / "MEMORY.md").write_text("parent")
        old = [(p / ".git/config").read_bytes() for p in (self.root, child)]
        result = self.cli("projects", "add", self.root, child)
        self.assertEqual({r["project"] for r in result["added"]}, {LOCAL, "local/tools"})
        self.assertEqual(len(self.cli("projects", "list")), 2)
        status = self.cli("projects", "status", child)
        self.assertTrue(status["registered"] and status["authorized"])
        self.assertIsNone(status["remote"])
        self.assertEqual(self.fx.git_head(self.fx.remote), self.initial)
        report = self.cli("sync-all")
        self.assertEqual(report["summary"]["memory_changes"], 2)
        for row in report["projects"]:
            self.assertFalse(row["sessions"]["enabled"] or row["learning"]["enabled"])
        self.assertEqual((self.private / "projects/local/tools/memory/MEMORY.md").read_text(), "child")
        self.assertEqual((self.private / "projects/local/api/memory/MEMORY.md").read_text(), "parent")
        head = self.fx.git_head(self.fx.remote)
        self.assertEqual(len(self.cli("projects", "remove", self.root, child)["removed"]), 2)
        self.assertEqual(self.cli("projects", "list"), [])
        self.assertEqual(self.cli("sync-all")["summary"]["projects"], 0)
        self.assertEqual(self.fx.git_head(self.fx.remote), head)
        self.assertEqual(old, [(p / ".git/config").read_bytes() for p in (self.root, child)])

    def test_local_identity_crosses_paths_via_hook_and_restores_latest(self):
        self.local()
        other = self.new(self.fx.clients[1][0].parent / "mac copy")
        cfg = self.fx.setup_sessions(0)
        self.fx.setup_sessions(1)
        self.cli("projects", "add", self.root)
        self.cli("projects", "add", other, "--local", "api", client=1)
        protected = {
            self.profile / "settings.json": b'{"hooks":{"Stop":[]}}',
            self.profile / "rules/verification.md": b"Tool owned",
            self.profile / "rules/managed.md": b"Managed file",
            self.quality / "manifest.json": json.dumps({"schema": 1, "entries": [
                {"kind": "file", "path": str(self.profile / "rules/managed.md")}]}).encode(),
            self.root / ".git/config": (self.root / ".git/config").read_bytes(),
            other / ".git/config": (other / ".git/config").read_bytes(),
        }
        for path, content in protected.items():
            if not path.exists():
                m.atomic(path, content)
        self.settings(global_rule_profiles=[str(self.profile)])
        (self.profile / "rules/mine.md").write_text("Personal")
        (self.mem / "MEMORY.md").write_text("Shared project note")
        path, sid = self.fx.transcript(0, "private test content")
        self.fx.session_hook(0, path, sid)
        cipher = self.private / "sessions/local/api" / sid / (cfg["sessions"]["device"] + ".jsonl.age")
        self.assertTrue(cipher.read_bytes().startswith(m.session_sync.HEADER))
        self.assertNotIn(b"private test content", cipher.read_bytes())
        self.assertEqual(list((self.private / "global/rules").iterdir()), [self.private / "global/rules/mine.md"])
        self.cli("sync-all", client=1)
        folder = self.fx.clients[1][1] / "projects" / m.slug(other)
        target = folder / "memory/MEMORY.md"
        self.assertEqual(target.read_text(), "Shared project note")
        with patch.object(sys, "stderr", new=io.StringIO()):
            restored = self.invoke("sessions", "restore", "--latest", "--cwd", other, client=1)
        self.assertEqual(Path(restored.strip()).read_bytes(), path.read_bytes())
        self.assertFalse((folder / path.name).exists())
        target.write_text("Reply from second client")
        self.cli("sync", "--cwd", other, client=1)
        self.assertTrue(self.fx.sync(0)["imported"])
        self.assertEqual((self.mem / "MEMORY.md").read_text(), "Reply from second client")
        self.assertEqual({f: f.read_bytes() for f in protected}, protected)

    def test_worktree_uses_main_registration_and_preserves_queue_identity(self):
        self.local()
        self.fx.run_git(self.root, "-c", "user.name=Test", "-c", "user.email=test@example.org",
                        "commit", "--allow-empty", "-m", "initial")
        linked = self.root.parent / "other-checkout"
        self.fx.run_git(self.root, "worktree", "add", "--detach", str(linked), "HEAD")
        self.fx.setup_sessions(0)
        self.cli("projects", "add", self.root)
        status = self.cli("projects", "status", linked)
        self.assertEqual((status["main"], status["project"]), (str(self.root), LOCAL))
        path, sid = self.fx.transcript(0, "queued")
        data, env = self.fx.session_env(0)
        with data, env:
            job = m.session_queue.enqueue(m, dict(hook_event_name="Stop", cwd=str(linked),
                                                  transcript_path=str(path), session_id=sid))
        self.assertEqual(job["project"], LOCAL)
        preview = self.cli("sync-all", "--dry-run")["summary"]
        self.assertEqual((preview["unique_projects"], preview["sessions_pending"], preview["sessions_shared"]),
                         (1, 1, 1))
        sent = self.cli("sync-all")["summary"]
        self.assertEqual((sent["sessions_uploaded"], sent["queued"]), (1, 0))
        self.assertEqual(self.cli("sync-all")["summary"]["sessions_uploaded"], 0)

    def test_session_and_learning_consent_remain_independent(self):
        self.local()
        self.cli("projects", "add", self.root)
        self.fx.transcript(0, "sensitive")
        self.assertFalse(self.cli("sessions", "status", "--cwd", self.root)["authorized"])
        self.assertFalse(self.cli("learning", "status", "--cwd", self.root)["enabled"])
        self.assertEqual(self.cli("sync-all")["summary"]["sessions_uploaded"], 0)
        key = self.data / "identity"
        m.atomic(key, b"fixture")
        with patch.object(m.session_sync.shutil, "which", return_value="/fake/age"):
            result = self.cli("sessions", "enable", "--identity", key, "--allow", LOCAL, "--confirm-sensitive")
        self.assertEqual(result["allowed"], [LOCAL])
        self.assertEqual(self.cli("sync-all")["summary"]["sessions_uploaded"], 1)
        self.assertEqual(self.cli("learning", "enable", "--review-only", "--cwd", self.root)["project"], LOCAL)
        self.assertTrue(self.cli("learning", "status", "--cwd", self.root)["review_only"])

    def test_exclusion_blocks_prior_unpublished_memory_on_unrelated_sync(self):
        self.local()
        self.cli("projects", "add", self.root)
        (self.mem / "MEMORY.md").write_text("unsent")
        with patch.object(m, "push", side_effect=m.SyncError("offline")), self.assertRaises(m.SyncError):
            self.fx.sync(0)
        self.assertNotEqual(self.fx.git_head(self.private), self.initial)
        self.invoke("exclude", LOCAL)
        with self.assertRaises(m.SyncError):
            m.project(self.root, m.read_json(self.config))
        unrelated = self.new(self.root.parent / "unrelated")
        self.fx.run_git(unrelated, "remote", "add", "upstream", ALT)
        with self.assertRaises(m.SyncError):
            self.cli("sync", "--cwd", unrelated)
        self.assertEqual(self.fx.git_head(self.fx.remote), self.initial)
        self.invoke("allow", LOCAL)
        self.assertEqual(m.project(self.root, m.read_json(self.config))[1], LOCAL)

    def test_duplicate_labels_and_invalid_paths_do_not_partially_register(self):
        self.local()
        other = self.new(self.root.parent / "group/api")
        outside = self.new(self.fx.p / "outside")
        self.settings(roots=[str(self.root.parent), str(self.data)])
        private_child = self.new(self.private / "internal")
        original = self.config.read_bytes()
        for second in (other, outside, self.private, private_child):
            with self.subTest(path=second), self.assertRaises(m.SyncError):
                self.invoke("projects", "add", self.root, second)
            self.assertEqual(self.config.read_bytes(), original)
        self.cli("projects", "add", self.root)
        with self.assertRaises(m.SyncError):
            self.invoke("projects", "add", other)
        self.cli("projects", "add", other, "--local", "other_api")
        self.assertEqual(self.cli("projects", "status", other)["project"], "local/other_api")

    def test_initial_local_grant_needs_a_binding_and_destination_still_needs_origin(self):
        self.local()
        self.config.unlink()
        destination = "https://github.com/me/private.git"
        self.fx.run_git(self.private, "remote", "set-url", "origin", destination)
        # Pre-seeded clone, no GitHub access or gh subprocess.
        with patch.object(m.shutil, "which", return_value=None), patch.object(sys, "stderr", new=io.StringIO()):
            self.invoke("init", "--root", self.root.parent, "--remote", destination,
                        "--allow", LOCAL, "--confirm-private")
        cfg = m.read_json(self.config)
        self.assertFalse(cfg["all_under_roots"])
        self.assertEqual(cfg["allowed"], [LOCAL])
        with self.assertRaises(m.SyncError):
            m.project(self.root, cfg)
        self.cli("projects", "add", self.root)
        self.assertTrue(self.cli("projects", "status", self.root)["authorized"])
        self.fx.run_git(self.private, "remote", "rename", "origin", "backup")
        with self.assertRaises(m.SyncError):
            m.verify_destination(self.private, cfg)

    def test_single_invalid_alternate_does_not_create_a_local_identity(self):
        self.fx.run_git(self.root, "remote", "rename", "origin", "upstream")
        original = self.config.read_bytes()
        for url in ("https://user:topsecret@github.com/org/api", "/tmp/fixture",
                    "https://local/api/memory", "git@github.com:me/private.git"):
            self.fx.run_git(self.root, "remote", "set-url", "upstream", url)
            with self.subTest(url=url):
                report = self.cli("projects", "status", self.root, code=3)
                self.assertFalse(report["authorized"])
                self.assertNotIn("topsecret", json.dumps(report))
                with self.assertRaises(m.SyncError):
                    self.invoke("projects", "add", self.root, "--local", "api")
                self.assertEqual(self.config.read_bytes(), original)

    def test_invalid_local_labels_never_enter_config(self):
        self.local()
        previous = self.config.read_bytes()
        for invalid in ("../private", "api/tools", ".", "api.git", "API", "a" * 65, "_api"):
            with self.subTest(label=invalid), self.assertRaises(m.SyncError):
                self.invoke("projects", "add", self.root, "--local", invalid)
            self.assertEqual(previous, self.config.read_bytes())

    def test_new_remote_after_enrollment_requires_review(self):
        self.local()
        self.cli("projects", "add", self.root)
        self.fx.run_git(self.root, "remote", "add", "origin", ALT)
        with self.assertRaises(m.SyncError):
            m.project(self.root, m.read_json(self.config))
        self.cli("projects", "remove", self.root)
        self.assertEqual(self.cli("projects", "status", self.root)["project"], "github.com/org/alternate")

    def test_different_labels_cannot_share_a_colliding_claude_directory(self):
        first = self.new(self.root.parent / "service_demo")
        second = self.new(self.root.parent / "service-demo")
        self.assertEqual(m.slug(first), m.slug(second))
        with self.assertRaisesRegex(m.SyncError, "Ambiguous Claude"):
            self.invoke("projects", "add", first, "--local", "first")
        self.assertEqual(self.cli("projects", "list"), [])

    def test_replaced_checkout_cannot_inherit_local_binding(self):
        self.local()
        self.cli("projects", "add", self.root)
        self.root.rename(self.root.parent / "previous")
        self.new(self.root)
        (self.mem / "MEMORY.md").write_text("Notes for old checkout")
        with self.assertRaises(m.SyncError):
            m.project(self.root, m.read_json(self.config))
        self.assertFalse(self.cli("projects", "status", self.root, code=3)["authorized"])
        self.root.rename(self.root.parent / "replacement")
        # An obsolete path can be forgotten without recreating the directory.
        self.cli("projects", "remove", self.root)
        self.assertEqual(self.cli("projects", "list"), [])
        self.assertEqual(self.fx.git_head(self.fx.remote), self.initial)

    def test_removing_local_binding_blocks_retry_of_unpublished_session(self):
        self.local()
        self.fx.setup_sessions(0)
        self.cli("projects", "add", self.root)
        path, sid = self.fx.transcript(0, "unpublished")
        data, env = self.fx.session_env(0)
        with data, env:
            m.session_queue.enqueue(m, dict(hook_event_name="Stop", cwd=str(self.root),
                                            transcript_path=str(path), session_id=sid))
        with patch.object(m, "push", side_effect=m.SyncError("offline")), self.assertRaises(m.SyncError):
            self.cli("sessions", "sync", sid, "--cwd", self.root)
        self.assertNotEqual(self.fx.git_head(self.private), self.initial)
        self.cli("projects", "remove", self.root)
        self.assertFalse(list((self.data / "queue").glob("*.json")))
        unrelated = self.new(self.root.parent / "different-project")
        self.fx.run_git(unrelated, "remote", "add", "origin", ALT)
        with self.assertRaises(m.SyncError):
            self.cli("sync", "--cwd", unrelated)
        self.assertEqual(self.fx.git_head(self.fx.remote), self.initial)

    def test_single_alternate_uses_same_origin_identity_with_existing_grants(self):
        self.fx.run_git(self.root, "remote", "rename", "origin", "company")
        self.settings(all_under_roots=False, allowed=[API])
        status = self.cli("projects", "status", self.root)
        self.assertEqual((status["project"], status["remote"]), (API, "company"))
        self.assertFalse(status["registered"])
        (self.mem / "MEMORY.md").write_text("same network identity")
        self.assertEqual(self.cli("sync-all")["summary"]["memory_changes"], 1)
        self.fx.sync(1)
        self.assertEqual((self.fx.clients[1][2] / "MEMORY.md").read_text(), "same network identity")
        self.assertEqual(m.git(self.root, "remote").stdout.strip(), "company")
        self.invoke("exclude", "https://" + API)
        self.assertFalse(self.cli("projects", "status", self.root, code=3)["authorized"])

    def test_origin_wins_and_invalid_origin_never_falls_back(self):
        self.fx.run_git(self.root, "remote", "add", "another", ALT)
        self.assertEqual(self.cli("projects", "status", self.root)["remote"], "origin")
        with self.assertRaises(m.SyncError):
            self.invoke("projects", "add", self.root, "--remote", "another")
        for url in ("https://user:topsecret@github.com/org/api.git", "/tmp/example", "git@github.com:me/private.git"):
            self.fx.run_git(self.root, "remote", "set-url", "origin", url)
            with self.subTest(url=url), self.assertRaises(m.SyncError):
                m.project(self.root, m.read_json(self.config))
            raw = self.invoke("sync-all", "--dry-run")
            self.assertNotIn("topsecret", raw)
            self.assertEqual(json.loads(raw)["projects"], [])

    def test_ambiguous_remotes_require_a_pin_and_drift_blocks_publication(self):
        self.fx.run_git(self.root, "remote", "rename", "origin", "company")
        self.fx.run_git(self.root, "remote", "add", "upstream", ALT)
        before = (self.root / ".git/config").read_bytes()
        status = self.cli("projects", "status", self.root, code=3)
        self.assertFalse(status["authorized"])
        self.assertIn("--remote", status["reason"])
        with self.assertRaises(m.SyncError):
            self.invoke("projects", "add", self.root, "--remote", "absent")
        self.cli("projects", "add", self.root, "--remote", "company")
        self.assertEqual((self.root / ".git/config").read_bytes(), before)
        self.assertEqual(self.cli("projects", "status", self.root)["project"], API)
        self.fx.run_git(self.root, "remote", "set-url", "company", "https://github.com/org/different.git")
        with self.assertRaises(m.SyncError):
            m.project(self.root, m.read_json(self.config))
        self.fx.run_git(self.root, "remote", "set-url", "company", "https://github.com/org/api.git")
        self.fx.run_git(self.root, "remote", "add", "origin", ALT)
        with self.assertRaises(m.SyncError):
            m.project(self.root, m.read_json(self.config))
        self.assertEqual(self.fx.git_head(self.fx.remote), self.initial)
