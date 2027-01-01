"""Top-level sync-all uses two isolated clients and a real local bare remote."""
from datetime import datetime, timezone
import io
import json
import sys
import unittest
from unittest.mock import patch

import test_sync as fixtures

m = fixtures.m
PROJECT = "github.com/org/api"
SECOND = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"


class UnifiedSyncTests(unittest.TestCase):
    def setUp(self):
        self.fx = fixtures.GitIntegration()
        self.addCleanup(self.fx.doCleanups)
        self.fx.setUp()
        self.root, self.claude, self.mem, self.data = self.fx.clients[0]
        self.repo = self.data / "repo"
        self.rules = self.claude / "rules"
        self.rules.mkdir()
        self.initial = self.fx.git_head(self.fx.remote)

    def settings(self, **updates):
        path = self.data / "config.json"
        cfg = m.read_json(path)
        cfg.update(updates)
        m.save_json(path, cfg)

    def extra(self, name, origin=None):
        root = self.root.parent / "team" / name
        root.mkdir(parents=True)
        self.fx.run_git(root, "init")
        self.fx.run_git(root, "remote", "add", "origin", origin or f"git@github.com:org/{name}.git")
        mem = self.claude / "projects" / m.slug(root) / "memory"
        mem.mkdir(parents=True)
        return root, mem

    def remote_files(self):
        return set(m.git(self.fx.remote, "ls-tree", "-r", "--name-only", "main").stdout.splitlines())

    def cli(self, *args, client=0, code=0):
        data, env = self.fx.session_env(client)
        # Only the fixture destination bypasses GitHub identity checks.
        # fake_age is a framing double. The real encryption test lives in test_sync.
        with data, env, patch.object(m, "verify_destination"), \
                patch.object(m.session_sync, "age_run", self.fx.fake_age), \
                patch.object(sys, "argv", ["memory-sync", *args]), \
                patch.object(sys, "stdout", new=io.StringIO()) as out:
            result = m.main()
        self.assertEqual(result or 0, code, out.getvalue())
        return json.loads(out.getvalue())

    def sync(self, *flags, client=0, code=0):
        result = self.cli("sync-all", *flags, client=client, code=code)
        self.assertEqual(result["ok"], code == 0)
        self.assertEqual(result["memory_only"], "--memory-only" in flags)
        self.assertEqual(result["dry_run"], "--dry-run" in flags)
        self.assertIsInstance(result["errors"], list)
        self.assertEqual(result["summary"]["projects"], len(result["projects"]))
        for key in ("skipped", "memory_changes", "rule_changes", "sessions_uploaded",
                    "sessions_pending", "queued", "learning_pending", "conflicts", "errors"):
            self.assertIsInstance(result["summary"][key], int, key)
        return result["summary"]

    def enqueue(self, transcript):
        data, env = self.fx.session_env(0)
        event = dict(hook_event_name="Stop", cwd=str(self.root), session_id=transcript.stem,
                     transcript_path=str(transcript))
        with data, env:
            return m.session_queue.enqueue(m, event)

    def jobs(self):
        return sorted(json.loads(path.read_text())["session"]
                      for path in (self.data / "queue").glob("*.json"))

    def test_nested_projects_overlapping_roots_exclusions_and_quality_layer(self):
        nested, mem = self.extra("web")
        _, excluded = self.extra("excluded")
        _, private = self.extra("private", "git@github.com:me/private.git")
        self.settings(roots=[str(self.root.parent), str(nested.parent), str(nested)],
                      excluded=["github.com/org/excluded"], global_rule_patterns={"fn-*.md": "both"},
                      global_rule_excluded=["fn-private.md"])
        for folder in (self.mem, mem, excluded, private):
            (folder / "MEMORY.md").write_text("Notes for " + folder.parent.name)
        protected = {"settings.json": '{"hooks":{"Stop":[]}}', "CLAUDE.md": "@AGENTS.md",
                     "AGENTS.md": "@rules/standards-python.md", "rules/standards-python.md": "Quality Layer",
                     "rules/fn-private.md": "Excluded rule"}
        for name, content in protected.items():
            (self.claude / name).write_text(content)
        (self.rules / "fn-current.md").write_text("Current global rule")
        config = (self.data / "config.json").read_bytes()
        result = self.sync()
        self.assertEqual((result["projects"], result["memory_changes"], result["rule_changes"]), (2, 2, 1))
        self.assertEqual(self.remote_files(), {
            "README.md", "global/rules/fn-current.md",
            "projects/github.com/org/api/memory/MEMORY.md",
            "projects/github.com/org/web/memory/MEMORY.md"})
        self.assertEqual((self.data / "config.json").read_bytes(), config)
        for name, content in protected.items():
            self.assertEqual((self.claude / name).read_text(), content)
        for root in (self.root, nested):
            self.assertEqual(m.git(root, "status", "--porcelain").stdout, "")
        head = self.fx.git_head(self.fx.remote)
        again = self.sync()
        self.assertEqual((again["memory_changes"], again["rule_changes"]), (0, 0))
        self.assertEqual(self.fx.git_head(self.fx.remote), head)

    def test_rules_work_without_project_grants(self):
        self.settings(all_under_roots=False, allowed=[])
        (self.mem / "MEMORY.md").write_text("Private project")
        (self.rules / "custom.md").write_text("One global rule")
        self.fx.rules(0, "custom.md")
        result = self.sync()
        self.assertEqual((result["projects"], result["rule_changes"]), (0, 1))
        self.assertEqual(self.remote_files(), {"README.md", "global/rules/custom.md"})

    def test_receiver_imports_project_notes_and_only_authorized_rules(self):
        (self.mem / "MEMORY.md").write_text("Shared notes")
        for name in ("one.md", "two.md"):
            (self.rules / name).write_text(name)
        self.fx.rules(0, "one.md", "two.md")
        self.sync()
        _, cfg, mem, _ = self.fx.clients[1]
        self.fx.rules(1, "one.md")
        result = self.sync(client=1)
        self.assertEqual((result["memory_changes"], result["rule_changes"]), (1, 1))
        self.assertEqual((mem / "MEMORY.md").read_text(), "Shared notes")
        self.assertEqual((cfg / "rules" / "one.md").read_text(), "one.md")
        self.assertFalse((cfg / "rules" / "two.md").exists())

    def test_session_consent_is_independent_and_never_granted_by_sync(self):
        self.fx.transcript(0, "sensitive text")
        (self.rules / "fn-new.md").write_text("Unapproved")
        self.sync()
        self.assertEqual(self.fx.git_head(self.fx.remote), self.initial)
        cfg = self.fx.setup_sessions(0)
        cfg["sessions"].update(all_authorized_projects=False, allowed=["github.com/org/web"])
        self.settings(sessions=cfg["sessions"])
        _, web = self.extra("web")
        (web.parent / (SECOND + ".jsonl")).write_text('{"type":"user","message":"permitted"}\n')
        (self.mem / "MEMORY.md").write_text("Approved memory")
        result = self.sync()
        self.assertEqual(result["sessions_uploaded"], 1)
        self.assertEqual(self.remote_files(), {
            "README.md", "projects/github.com/org/api/memory/MEMORY.md",
            f"sessions/github.com/org/web/{SECOND}/{cfg['sessions']['device']}.jsonl.age"})

    def test_memory_only_preserves_other_scopes_and_queue(self):
        self.fx.setup_sessions(0)
        path, sid = self.fx.transcript(0, "Unpublished")
        self.enqueue(path)
        (self.rules / "custom.md").write_text("Global")
        self.fx.rules(0, "custom.md")
        (self.mem / "MEMORY.md").write_text("Native")
        self.cli("learning", "enable", "--cwd", str(self.root))
        with patch.object(m.learning, "collect", side_effect=AssertionError("Scanned learning")):
            self.assertEqual(self.sync("--memory-only")["memory_changes"], 1)
        self.assertEqual(self.jobs(), [sid])
        self.assertEqual(self.remote_files(), {"README.md", "projects/github.com/org/api/memory/MEMORY.md"})

    def test_preview_preserves_both_ends_and_does_not_run_learning(self):
        self.fx.setup_sessions(0)
        path, sid = self.fx.transcript(0, "Do not upload")
        self.enqueue(path)
        (self.mem / "MEMORY.md").write_text("Local")
        (self.rules / "custom.md").write_text("Unsent")
        self.fx.rules(0, "custom.md")
        self.cli("learning", "enable", "--cwd", str(self.root))
        before = {p: p.read_bytes() for p in self.claude.rglob("*") if p.is_file()}
        with patch.object(m, "push", side_effect=AssertionError("Pushed during preview")), \
                patch.object(m.learning, "collect", side_effect=AssertionError("Scanned learning")):
            result = self.sync("--dry-run")
        self.assertEqual((result["sessions_uploaded"], result["sessions_pending"], result["queued"]), (0, 1, 1))
        self.assertEqual(self.fx.git_head(self.fx.remote), self.initial)
        self.assertEqual(self.fx.git_head(self.repo), self.initial)
        self.assertEqual(self.jobs(), [sid])
        self.assertEqual({p: p.read_bytes() for p in self.claude.rglob("*") if p.is_file()}, before)

    def test_new_updated_and_queued_transcripts_are_confirmed_idempotently(self):
        cfg = self.fx.setup_sessions(0)
        path, sid = self.fx.transcript(0, "First")
        self.enqueue(path)
        first = self.sync()
        self.assertEqual((first["sessions_uploaded"], first["sessions_pending"], first["queued"]), (1, 0, 0))
        self.assertEqual(self.jobs(), [])
        with path.open("a") as stream:
            stream.write('{"type":"user","message":"Sensitive second line"}\n')
        self.fx.transcript(0, "Another conversation", SECOND)
        self.assertEqual(self.sync("--dry-run")["sessions_pending"], 2)
        self.assertEqual(self.sync()["sessions_uploaded"], 2)
        head = self.fx.git_head(self.fx.remote)
        self.assertEqual(self.sync()["sessions_uploaded"], 0)
        self.assertEqual(self.fx.git_head(self.fx.remote), head)
        blob = m.git(self.fx.remote, "show",
                     f"main:sessions/{PROJECT}/{sid}/{cfg['sessions']['device']}.jsonl.age", binary=True).stdout
        self.assertTrue(blob.startswith(m.session_sync.HEADER))
        self.assertNotIn(b"Sensitive second line", blob)

    def test_failed_transcript_keeps_its_job_while_other_work_succeeds(self):
        self.fx.setup_sessions(0)
        broken, sid = self.fx.transcript(0, "Incomplete")
        broken.write_bytes(b'{"type":"user"')
        good, _ = self.fx.transcript(0, "Complete", SECOND)
        self.enqueue(broken)
        self.enqueue(good)
        (self.mem / "MEMORY.md").write_text("Still sync this")
        result = self.sync(code=3)
        self.assertEqual(self.jobs(), [sid])
        self.assertEqual((result["queued"], result["sessions_uploaded"]), (1, 1))
        self.assertIn("projects/github.com/org/api/memory/MEMORY.md", self.remote_files())
        self.assertTrue(any(SECOND in p for p in self.remote_files()))
        self.assertFalse(any(sid in p for p in self.remote_files()))

    def test_failed_push_preserves_queue_for_retry(self):
        self.fx.setup_sessions(0)
        path, sid = self.fx.transcript(0, "Private message")
        self.enqueue(path)
        original = m.git

        def offline(where, operation, *args, **kwargs):
            if operation == "push":
                raise m.SyncError("offline")
            return original(where, operation, *args, **kwargs)

        with patch.object(m, "git", offline):
            self.sync(code=3)
        self.assertEqual(self.jobs(), [sid])
        self.assertEqual(self.fx.git_head(self.fx.remote), self.initial)
        self.sync()
        self.assertEqual(self.jobs(), [])
        self.assertTrue(any(sid in p for p in self.remote_files()))

    def test_conflicts_do_not_overwrite_or_cancel_other_checkouts(self):
        (self.mem / "MEMORY.md").write_text("Local preference")
        other = self.fx.clients[1]
        (other[2] / "MEMORY.md").write_text("Remote preference")
        self.fx.sync(1)
        _, web = self.extra("web")
        (web / "MEMORY.md").write_text("Unrelated")
        result = self.sync(code=3)
        self.assertEqual(result["conflicts"], 1)
        self.assertEqual((self.mem / "MEMORY.md").read_text(), "Local preference")
        self.assertEqual(m.git(self.fx.remote, "show",
                               f"main:projects/{PROJECT}/memory/MEMORY.md").stdout, "Remote preference")
        self.assertIn("projects/github.com/org/web/memory/MEMORY.md", self.remote_files())

    def test_live_learning_catches_up_without_auto_approving_history_or_ambiguous_text(self):
        self.settings(global_rule_patterns={"fn-*.md": "both"})
        self.cli("learning", "enable", "--auto-global", "--cwd", str(self.root))
        path, sid = self.fx.transcript(0, "placeholder")
        with path.open("w") as stream:
            for text, old in (("Decision [project:old]: Keep history local", True),
                              ("Decision [project:pagination]: Use cursors", False),
                              ("Decisión [global:reviews]: Escribir comentarios en inglés", False),
                              ("Prefiero usar PostgreSQL", False)):
                event = dict(type="user", sessionId=sid, cwd=str(self.root),
                             timestamp="2020-01-01T00:00:00Z" if old else datetime.now(timezone.utc).isoformat(),
                             message=dict(role="user", content=text))
                stream.write(json.dumps(event) + "\n")
        result = self.sync()
        self.assertEqual(result["learning_pending"], 1)
        self.assertEqual(self.remote_files(), {
            "README.md", "global/rules/fn-learned-reviews.md",
            f"projects/{PROJECT}/memory/MEMORY.md", f"projects/{PROJECT}/memory/review-pagination.md"})
        self.assertEqual(self.sync()["learning_pending"], 1)
        pending, = self.cli("learning", "list", "--cwd", str(self.root))
        self.assertEqual(pending["text"], "Prefiero usar PostgreSQL")

    def test_memory_only_does_not_publish_a_previous_unpushed_rule_commit(self):
        (self.rules / "custom.md").write_text("Rule awaiting retry")
        self.fx.rules(0, "custom.md")
        with patch.object(m, "push", side_effect=m.SyncError("offline")), self.assertRaises(m.SyncError):
            self.fx.sync_rules(0)
        self.assertNotEqual(self.fx.git_head(self.repo), self.initial)
        (self.mem / "MEMORY.md").write_text("Native")
        self.sync("--memory-only", code=3)
        self.assertEqual(self.fx.git_head(self.fx.remote), self.initial)
        self.sync()
        self.assertIn("global/rules/custom.md", self.remote_files())
        self.assertIn(f"projects/{PROJECT}/memory/MEMORY.md", self.remote_files())

    def test_unreadable_session_key_does_not_leak_details_or_block_project_memory(self):
        self.fx.setup_sessions(0)
        path, sid = self.fx.transcript(0, "Private conversation text")
        self.enqueue(path)
        (self.data / "age.key").chmod(0o644)
        (self.mem / "MEMORY.md").write_text("Keep publishing notes")
        report = self.cli("sync-all", code=3)
        self.assertFalse(report["ok"])
        self.assertNotIn("Private conversation text", json.dumps(report))
        self.assertNotIn(str(self.data / "age.key"), json.dumps(report))
        self.assertIn(f"projects/{PROJECT}/memory/MEMORY.md", self.remote_files())
        self.assertEqual(self.jobs(), [sid])
        self.assertFalse(any(sid in p for p in self.remote_files()))

    def test_missing_transcript_is_not_a_confirmed_queue_transfer(self):
        self.fx.setup_sessions(0)
        path, sid = self.fx.transcript(0, "Removed before transfer")
        self.enqueue(path)
        path.unlink()
        result = self.sync(code=3)
        self.assertEqual((result["queued"], result["sessions_uploaded"]), (1, 0))
        self.assertEqual(self.jobs(), [sid])
        self.assertEqual(self.fx.git_head(self.fx.remote), self.initial)

    def test_global_conflict_does_not_block_project_notes(self):
        local = self.rules / "fn-shared.md"
        remote = self.fx.clients[1][1] / "rules" / local.name
        remote.parent.mkdir()
        local.write_text("Local instructions")
        remote.write_text("Remote instructions")
        self.fx.rules(0, local.name)
        self.fx.rules(1, local.name)
        self.fx.sync_rules(1)
        (self.mem / "MEMORY.md").write_text("Independent")
        result = self.sync(code=3)
        self.assertEqual(result["conflicts"], 1)
        self.assertEqual(local.read_text(), "Local instructions")
        self.assertEqual(m.git(self.fx.remote, "show", "main:global/rules/" + local.name).stdout,
                         "Remote instructions")
        self.assertIn(f"projects/{PROJECT}/memory/MEMORY.md", self.remote_files())

    def test_ambiguous_claude_folder_cannot_publish_an_excluded_siblings_data(self):
        root, memory = self.extra("other.api")
        sibling = root.parent / "other-api"
        sibling.mkdir()
        self.fx.run_git(sibling, "init")
        self.fx.run_git(sibling, "remote", "add", "origin", "git@github.com:org/other-api.git")
        self.assertEqual(m.slug(root), m.slug(sibling))
        self.fx.setup_sessions(0)
        self.settings(excluded=["github.com/org/other-api"])
        (memory / "MEMORY.md").write_text("Ambiguous project memory")
        (memory.parent / (SECOND + ".jsonl")).write_text('{"type":"user","message":"private"}\n')
        report = self.cli("sync-all", code=3)
        self.assertFalse(report["ok"])
        self.assertGreater(report["summary"]["errors"], 0)
        self.assertEqual(self.fx.git_head(self.fx.remote), self.initial)
        self.assertFalse((self.repo / "sessions").exists())
        self.assertFalse((self.repo / "projects").exists())

    def test_offline_prepare_marks_only_session_authorized_checkouts_unchecked(self):
        self.extra("web")
        cfg = self.fx.setup_sessions(0)
        cfg["sessions"].update(all_authorized_projects=False, allowed=[PROJECT])
        self.settings(sessions=cfg["sessions"])
        self.fx.transcript(0, "Pending comparison")
        with patch.object(m, "prepare", side_effect=m.SyncError("offline")):
            report = self.cli("sync-all", code=3)
        self.assertFalse(report["ok"])
        self.assertEqual(report["summary"]["sessions_unchecked"], 1)
        self.assertEqual(self.fx.git_head(self.fx.remote), self.initial)

    def test_multiple_clones_share_one_learning_review_count(self):
        self.extra("second-clone", "git@github.com:org/API.git")
        self.cli("learning", "enable", "--review-only", "--cwd", str(self.root))
        path, sid = self.fx.transcript(0, "placeholder")
        event = dict(type="user", sessionId=sid, cwd=str(self.root),
                     timestamp=datetime.now(timezone.utc).isoformat(),
                     message=dict(role="user", content="Decision [project:pagination]: Use cursors"))
        path.write_text(json.dumps(event) + "\n")
        result = self.sync()
        self.assertEqual(result["projects"], 2)
        self.assertEqual(result["learning_pending"], 1)
        self.assertEqual(self.sync("--dry-run")["learning_pending"], 1)
        self.assertEqual(self.fx.git_head(self.fx.remote), self.initial)
