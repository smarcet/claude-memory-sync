"""Content-aware per-device session inventory, cache and update retries."""
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

import test_sync as fixtures

m = fixtures.m
PROJECT = "github.com/org/api"
FIRST = "10000000-0000-4000-8000-000000000001"
SECOND = "20000000-0000-4000-8000-000000000002"
THIRD = "30000000-0000-4000-8000-000000000003"


class SessionInventoryTests(unittest.TestCase):
    def setUp(self):
        self.fx = fixtures.GitIntegration()
        self.addCleanup(self.fx.doCleanups)
        self.fx.setUp()
        self.settings = self.fx.setup_sessions(0)["sessions"]
        self.fx.setup_sessions(1)
        self.data = self.fx.clients[0][3]
        self.repo = self.data / "repo"

    def command(self, action="status", code=0, **args):
        text, result = self.fx.session_cmd(0, action, **args)
        self.assertEqual(result or 0, code)
        return json.loads(text)

    def publish(self, session=FIRST):
        path, _ = self.fx.transcript(0, "initial content", session)
        self.command("sync", session=session)
        return path

    def assertCounts(self, result, new, updated, synced, unknown):
        fields = ("new", "updated", "synced", "unknown")
        self.assertEqual(tuple(result[f] for f in fields), (new, updated, synced, unknown))
        self.assertEqual(result["local"], new + updated + synced + unknown)
        self.assertEqual(result["pending"], new + updated)

    def test_dry_run_identifies_append_and_upload_skips_unchanged_history(self):
        path = self.publish()
        self.publish(SECOND)
        self.assertCounts(self.command(), 0, 0, 2, 0)
        with path.open("ab") as f:
            f.write(b'{"type":"assistant","message":"append marker"}\n')
        self.fx.transcript(0, "new", THIRD)
        before = self.fx.git_head(self.repo)
        preview = self.command("sync-all", dry_run=True)
        self.assertCounts(preview, 1, 1, 1, 0)
        self.assertEqual({row["session"]: row["reason"] for row in preview["pending_sessions"]},
                         {FIRST: "updated", THIRD: "new"})
        self.assertEqual(before, self.fx.git_head(self.repo))
        self.assertEqual(before, self.fx.git_head(self.fx.remote))
        result = self.command("sync-all")
        self.assertCounts(result, 0, 0, 3, 0)
        self.assertEqual((result["uploaded"], result["skipped"]), (2, 1))
        text, _ = self.fx.session_cmd(1, "restore", session=FIRST, device=None)
        self.assertEqual(Path(text.strip()).read_bytes(), path.read_bytes())
        self.assertEqual(self.command("sync-all")["uploaded"], 0)

    def test_no_cached_plaintext_and_unchanged_copy_needs_no_decryption(self):
        self.publish()
        self.assertCounts(self.command(), 0, 0, 1, 0)
        with patch.object(self.fx, "fake_age", side_effect=AssertionError("cached status used age")):
            self.assertCounts(self.command(), 0, 0, 1, 0)
            self.assertCounts(self.command("sync-all", dry_run=True), 0, 0, 1, 0)
        cache, = (self.data / "session-index").glob("*.json")
        self.assertEqual(cache.stat().st_mode & 0o777, 0o600)
        self.assertNotIn(b"initial content", cache.read_bytes())
        cache.write_bytes(b"invalid json")
        self.assertCounts(self.command(), 0, 0, 1, 0)

    def test_replacement_with_same_size_and_mtime_is_not_synced(self):
        path = self.publish()
        self.assertCounts(self.command(), 0, 0, 1, 0)
        original = path.stat()
        replacement = path.with_suffix(".tmp")
        replacement.write_bytes(path.read_bytes().replace(b"initial", b"private"))
        os.utime(replacement, ns=(original.st_atime_ns, original.st_mtime_ns))
        replacement.replace(path)
        before = self.fx.git_head(self.fx.remote)
        unknown = self.command()
        self.assertCounts(unknown, 0, 0, 0, 1)
        self.assertEqual(unknown["unknown_sessions"][0]["session"], FIRST)
        self.assertNotIn("private content", json.dumps(unknown))
        self.assertEqual(self.command("sync-all", code=3)["failed"], 1)
        self.assertEqual(before, self.fx.git_head(self.fx.remote))

    def test_missing_key_or_stale_copy_cannot_hide_or_rewrite_remote_content(self):
        path = self.publish()
        self.assertCounts(self.command(), 0, 0, 1, 0)
        key = Path(self.settings["identity"])
        key.chmod(0o644)
        self.assertCounts(self.command(), 0, 0, 0, 1)
        key.chmod(0o600)
        before = self.fx.git_head(self.fx.remote)
        path.write_bytes(b'{"message":"older"}\n')
        self.assertCounts(self.command(), 0, 0, 0, 1)
        result = self.command("sync-all", code=3)
        self.assertEqual((result["failed"], result["uploaded"]), (1, 0))
        self.assertEqual(before, self.fx.git_head(self.fx.remote))

    def test_offline_status_is_not_a_zero_pending_claim(self):
        self.publish()
        git = m.git

        def offline(repo, op, *args, **kwargs):
            if op == "fetch":
                raise m.SyncError("fetch unavailable")
            return git(repo, op, *args, **kwargs)

        with patch.object(m, "git", offline):
            result = self.command()
        self.assertEqual(result["local"], 1)
        self.assertIn("fetch unavailable", result["error"])
        for field in ("remote", "pending", "new", "updated", "synced", "unknown"):
            self.assertIsNone(result[field])

    def test_failed_append_push_stays_updated_until_retry(self):
        path = self.publish()
        self.assertCounts(self.command(), 0, 0, 1, 0)
        with path.open("ab") as f:
            f.write(b'{"type":"assistant","message":"later"}\n')
        git = m.git

        def fail_push(repo, op, *args, **kwargs):
            if op == "push":
                raise m.SyncError("failed push")
            return git(repo, op, *args, **kwargs)

        with patch.object(m, "git", fail_push), self.assertRaises(m.SyncError):
            self.command("sync-all")
        queued_head = self.fx.git_head(self.repo)
        self.assertNotEqual(queued_head, self.fx.git_head(self.fx.remote))
        self.assertCounts(self.command(), 0, 1, 0, 0)
        self.assertCounts(self.command("sync-all", dry_run=True), 0, 1, 0, 0)
        self.assertCounts(self.command("sync-all"), 0, 0, 1, 0)
        self.assertEqual(self.fx.git_head(self.fx.remote), queued_head)

    def test_remote_part_deletion_invalidates_cache_without_importing(self):
        with patch.object(m.session_sync, "HOOK_LIMIT", 16), \
                patch.object(m.session_sync, "PART_SIZE", 64):
            self.fx.transcript(0, bytes(range(256)).hex(), FIRST)
            self.command("sync", session=FIRST)
            self.assertCounts(self.command(), 0, 0, 1, 0)
            original = self.fx.git_head(self.repo)
            self.fx.session_cmd(1, "list")
            other = self.fx.clients[1][3] / "repo"
            part = other / "sessions" / PROJECT / FIRST / (self.settings["device"] + ".parts/0001.age")
            part.unlink()
            m.commit_scope(other, [part.relative_to(other).as_posix()], "missing sidecar")
            self.fx.run_git(other, "push", "origin", "main")
            self.assertCounts(self.command(), 0, 0, 0, 1)
            self.assertEqual(self.fx.git_head(self.repo), original)
            self.assertTrue((self.repo / part.relative_to(other)).is_file())
