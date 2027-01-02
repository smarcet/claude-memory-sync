"""Exercise sync-all against real Git worktrees, clones and nested checkouts."""
import io
import json
import os
import sys
import unittest
from unittest.mock import patch

import test_sync as fixtures

m = fixtures.m
API = "github.com/org/api"
OTHER = "github.com/org/other"


class WorktreeSyncTests(unittest.TestCase):
    def setUp(self):
        self.fx = fixtures.GitIntegration()
        self.addCleanup(self.fx.doCleanups)
        self.fx.setUp()
        self.root, self.claude, _, self.data = self.fx.clients[0]
        self.quality = self.fx.p / "quality-layer"
        for override in (patch.object(m, "HOME", self.fx.p),
                         patch.dict(os.environ, {"QUALITYLAYER_HOME": str(self.quality)})):
            override.start()
            self.addCleanup(override.stop)
        self.cfg = self.fx.setup_sessions(0)
        self.device = self.cfg["sessions"]["device"]
        self.initial = self.fx.git_head(self.fx.remote)

    def settings(self, **changes):
        self.cfg.update(changes)
        m.save_json(self.data / "config.json", self.cfg)

    def checkout(self, root, origin=API):
        root.mkdir(parents=True, exist_ok=True)
        self.fx.run_git(root, "init")
        if origin:
            self.fx.run_git(root, "remote", "add", "origin", "https://" + origin + ".git")
        return root

    def commit(self, root, title):
        self.fx.run_git(root, "-c", "user.name=Test", "-c", "user.email=test@example.com",
                        "commit", "--allow-empty", "-m", title)
        return self.fx.git_head(root)

    def worktree(self):
        self.commit(self.root, "initial")
        # This sorts before the main checkout, so the first path cannot be
        # assumed to own all the shared sessions.
        linked = self.root.parent / "a-linked"
        self.fx.run_git(self.root, "worktree", "add", "--detach", str(linked), "HEAD")
        self.commit(linked, "linked branch")
        return linked

    def transcript(self, root, number, message="Do not print"):
        path = self.claude / "projects" / m.slug(root) / f"aaaaaaaa-bbbb-cccc-dddd-{number:012d}.jsonl"
        m.atomic(path, (json.dumps({"type": "user", "message": message}) + "\n").encode())
        return path

    def enqueue(self, root, path):
        data, env = self.fx.session_env(0)
        with data, env:
            return m.session_queue.enqueue(m, dict(hook_event_name="Stop", cwd=str(root),
                                                    session_id=path.stem, transcript_path=str(path)))

    def run_sync(self, *flags, code=0):
        data, env = self.fx.session_env(0)
        # Local fixture transport and test framing. No connection to GitHub.
        with data, env, patch.object(m, "verify_destination"), \
                patch.object(m.session_sync, "age_run", self.fx.fake_age), \
                patch.object(sys, "argv", ["memory-sync", "sync-all", *flags]), \
                patch.object(sys, "stdout", new=io.StringIO()) as out:
            result = m.main()
        self.assertEqual(result or 0, code, out.getvalue())
        self.assertNotIn("Do not print", out.getvalue())
        return json.loads(out.getvalue())

    def snapshots(self):
        paths = m.git(self.fx.remote, "ls-tree", "-r", "--name-only", "main", "--", "sessions/").stdout
        return set(paths.splitlines())

    def location(self, project, path):
        return f"sessions/{project}/{path.stem}/{self.device}.jsonl.age"

    def test_shared_sessions_count_once_and_private_session_survives(self):
        linked = self.worktree()
        shared = [self.transcript(self.root, n) for n in (1, 2, 3)]
        private = self.transcript(linked, 4)
        before = {p: p.read_bytes() for p in shared + [private]}
        heads = {p: self.fx.git_head(p) for p in (self.root, linked)}
        with patch.object(m, "push", side_effect=AssertionError("Preview pushed")):
            preview = self.run_sync("--dry-run")
        self.assertEqual(self.fx.git_head(self.fx.remote), self.initial)
        self.assertEqual({p: p.read_bytes() for p in before}, before)
        self.assertEqual(preview["summary"]["sessions_pending"], 4)
        self.assertEqual(preview["summary"]["sessions_uploaded"], 0)
        rows = {row["checkout"]: row for row in preview["projects"]}
        self.assertEqual(set(rows), {str(self.root), str(linked)})
        self.assertEqual(preview["summary"]["unique_projects"], 1)
        self.assertEqual(preview["summary"]["projects"], 2)
        self.assertEqual(preview["summary"]["sessions_local"], 4)
        self.assertEqual(preview["summary"]["sessions_shared"], 3)
        self.assertEqual(sum(r["sessions"]["local"] for r in rows.values()), 4)
        self.assertEqual(sum(r["sessions"]["shared"] for r in rows.values()), 3)
        sent = self.run_sync()["summary"]
        self.assertEqual((sent["sessions_uploaded"], sent["sessions_pending"]), (4, 0))
        self.assertEqual(self.snapshots(), {self.location(API, p) for p in before})
        head = self.fx.git_head(self.fx.remote)
        again = self.run_sync()
        self.assertEqual(sum(row["sessions"]["synced"] for row in again["projects"]), 4)
        self.assertEqual(again["summary"]["sessions_uploaded"], 0)
        self.assertEqual(self.fx.git_head(self.fx.remote), head)
        history = sorted((self.data / "history").rglob("*.json"))
        self.assertEqual(len(history), 3)
        self.assertEqual([(m.read_json(f)["dry_run"], m.read_json(f)["summary"]["sessions_uploaded"])
                          for f in history], [(True, 0), (False, 4), (False, 0)])
        for record in history:
            text = record.read_text()
            for secret in (API, str(self.root), str(linked), self.device, private.stem,
                           "Do not print", "age.key"):
                self.assertNotIn(secret, text)
        self.assertEqual({p: p.read_bytes() for p in before}, before)
        self.assertEqual({p: self.fx.git_head(p) for p in heads}, heads)
        for root in heads:
            self.assertEqual(m.git(root, "status", "--porcelain").stdout, "")

    def test_linked_job_uses_captured_revision_and_is_acknowledged_once(self):
        linked = self.worktree()
        shared = self.transcript(self.root, 1)
        job = self.enqueue(linked, shared)
        self.commit(linked, "changed after Stop")
        preview = self.run_sync("--dry-run")["summary"]
        self.assertEqual((preview["sessions_pending"], preview["queued"]), (1, 1))
        sent = self.run_sync()["summary"]
        self.assertEqual((sent["sessions_uploaded"], sent["queued"]), (1, 0))
        data, env = self.fx.session_env(0)
        with data, env, patch.object(m.session_sync, "age_run", self.fx.fake_age):
            dest = self.data / "repo" / self.location(API, shared)
            meta, content = m.session_sync.decrypt(m, self.cfg, dest, API, shared.stem, self.device)
        self.assertEqual(meta["revision"], job["revision"])
        self.assertEqual(content, shared.read_bytes())
        self.assertFalse(list((self.data / "queue").glob("*.json")))

    def test_independent_clones_and_same_id_in_another_project(self):
        clone = self.checkout(self.root.parent / "clone")
        other = self.checkout(self.root.parent / "api-other", OTHER)
        first = self.transcript(self.root, 1)
        second = self.transcript(clone, 2)
        third = self.transcript(other, 1, "unrelated")
        preview = self.run_sync("--dry-run")["summary"]
        self.assertEqual((preview["projects"], preview["unique_projects"]), (3, 2))
        self.assertEqual((preview["sessions_pending"], preview["sessions_shared"]), (3, 0))
        self.assertEqual(self.run_sync()["summary"]["sessions_uploaded"], 3)
        self.assertEqual(self.snapshots(), {self.location(API, first), self.location(API, second),
                                            self.location(OTHER, third)})

    def test_two_files_with_one_project_and_id_are_not_silently_deduplicated(self):
        clone = self.checkout(self.root.parent / "clone")
        first = self.transcript(self.root, 1)
        self.transcript(clone, 1, "different history")
        for flags in (("--dry-run",), ()):
            result = self.run_sync(*flags, code=3)
            self.assertTrue(result["errors"])
            self.assertFalse(result["ok"])
            self.assertNotIn(self.location(API, first), self.snapshots())
        self.assertEqual(self.fx.git_head(self.fx.remote), self.initial)

    def test_interrupted_push_is_never_retried_with_an_ambiguous_session(self):
        shared = self.transcript(self.root, 1)
        original = m.git

        def offline(where, operation, *args, **kwargs):
            if operation == "push":
                raise m.SyncError("offline")
            return original(where, operation, *args, **kwargs)

        with patch.object(m, "git", offline):
            self.run_sync(code=3)
        self.assertNotEqual(self.fx.git_head(self.data / "repo"), self.initial)
        duplicate = self.transcript(self.checkout(self.root.parent / "second"), 1, "different")
        self.assertEqual(self.run_sync(code=3)["summary"]["sessions_ambiguous"], 1)
        self.assertEqual(self.snapshots(), set())
        duplicate.unlink()
        # The old snapshot and the new append both reach Git during this run.
        shared.write_bytes(shared.read_bytes() + b'{"type":"user","message":"Later"}\n')
        report = self.run_sync()
        self.assertEqual(report["summary"]["sessions_uploaded"], 1)
        self.assertEqual(sum(r["sessions"].get("retried", 0) for r in report["projects"]), 1)
        self.assertEqual(self.snapshots(), {self.location(API, shared)})
        self.assertEqual(self.run_sync()["summary"]["sessions_uploaded"], 0)

    def test_shared_memory_folder_is_reconciled_once(self):
        self.worktree()
        folder = self.claude / "projects" / m.slug(self.root) / "memory"
        m.atomic(folder / "MEMORY.md", b"Shared worktree notes")
        rows = self.run_sync("--dry-run")["projects"]
        self.assertEqual(sum(row["memory"]["local"] for row in rows), 1)
        with patch.object(m, "project_memory_scope", wraps=m.project_memory_scope) as sync:
            self.assertEqual(self.run_sync()["summary"]["memory_changes"], 1)
            sync.assert_called_once()

    def test_ambiguous_worktree_and_main_id_cannot_be_sent_by_main_alone(self):
        linked = self.worktree()
        self.transcript(self.root, 1)
        self.transcript(linked, 1, "private worktree version")
        self.run_sync(code=3)
        self.assertEqual(self.snapshots(), set())

    def test_nested_repo_in_excluded_parent_only_shares_authorized_files(self):
        parent = self.checkout(self.root.parent, "github.com/org/parent")
        nested = self.checkout(self.root / "packages" / "other", OTHER)
        self.cfg["sessions"].update(all_authorized_projects=False, allowed=[OTHER])
        self.settings(all_under_roots=False, allowed=[API, OTHER], excluded=[API],
                      global_rule_profiles=[str(self.claude)])
        self.transcript(parent, 1)
        self.transcript(self.root, 2)
        child = self.transcript(nested, 3)
        protected = {"settings.json": '{"hooks":{}}', "rules/verification.md": "Tool instructions",
                     "rules/other-managed.md": "Quality Layer",
                     ".pilot-manifest.json": '{"files":["rules/managed.md"]}', "rules/managed.md": "Tool"}
        for name, content in protected.items():
            m.atomic(self.claude / name, content.encode())
        manifest = self.quality / "manifest.json"
        m.save_json(manifest, {"schema": 1, "entries": [
            {"kind": "file", "path": str(self.claude / "rules/other-managed.md")}]})
        contents = manifest.read_bytes()
        m.atomic(self.claude / "rules/mine.md", b"Personal rule")
        before = {p: m.git(p, "status", "--porcelain").stdout for p in (parent, self.root, nested)}
        report = self.run_sync()
        self.assertEqual([row["checkout"] for row in report["projects"]], [str(nested)])
        skipped = {r["checkout"] for r in report["skipped_details"] if r["reason"]}
        self.assertTrue({str(parent), str(self.root)} <= skipped)
        self.assertEqual(self.snapshots(), {self.location(OTHER, child)})
        self.assertEqual(m.git(self.fx.remote, "ls-tree", "-r", "--name-only", "main", "--",
                               "global/rules").stdout.splitlines(), ["global/rules/mine.md"])
        self.assertEqual({name: (self.claude / name).read_text() for name in protected}, protected)
        self.assertEqual(manifest.read_bytes(), contents)
        self.assertEqual({p: m.git(p, "status", "--porcelain").stdout for p in before}, before)

    def test_nested_scan_prunes_ignored_directories_links_and_private_clone(self):
        for name in (".hidden", "node_modules", "vendor"):
            self.transcript(self.checkout(self.root / name / "ignored", OTHER), 1)
        via_link = self.checkout(self.fx.p / "outside" / "ignored", OTHER)
        (self.root / "link").symlink_to(via_link.parent, target_is_directory=True)
        self.transcript(via_link, 2)
        # Even with an additional root surrounding the destination, it is
        # never a source tree. Preview keeps the intentionally dirty clone local.
        self.settings(roots=[str(self.root.parent), str(self.data)])
        private = self.checkout(self.data / "repo" / "nested", OTHER)
        self.transcript(private, 3)
        report = self.run_sync("--dry-run")
        self.assertEqual([row["checkout"] for row in report["projects"]], [str(self.root)])
        self.assertEqual(report["summary"]["sessions_pending"], 0)
        self.assertEqual(self.fx.git_head(self.fx.remote), self.initial)
