"""Durable session jobs with two isolated Git clones and a controlled clock."""
import contextlib
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import test_sync as fixtures

m = fixtures.m
q = m.session_queue
PROJECT = "github.com/org/api"


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.fx = fixtures.GitIntegration()
        self.addCleanup(self.fx.doCleanups)
        self.fx.setUp()
        self.cfg = self.fx.setup_sessions(0)
        self.fx.setup_sessions(1)
        self.root, self.claude, _, self.data = self.fx.clients[0]
        self.repo = self.data / "repo"
        self.transcript, self.sid = self.fx.transcript(0, "private example")
        self.device = self.cfg["sessions"]["device"]
        self.before = self.fx.git_head(self.fx.remote)

    def event(self, name="Stop"):
        return dict(hook_event_name=name, cwd=str(self.root), session_id=self.sid,
                    transcript_path=str(self.transcript))

    def jobs(self):
        if not (self.data / "queue").exists():
            return []
        with q.guard(m) as directory:
            return q.read_jobs(m, directory)

    @contextlib.contextmanager
    def active(self, large=True):
        data, env = self.fx.session_env(0)
        limit = 16 if large else 16*1024*1024
        with data, env, patch.object(m.session_sync, "HOOK_LIMIT", limit), \
                patch.object(m.session_sync, "age_run", self.fx.fake_age), \
                patch.object(m, "verify_destination"), patch.object(q, "start"):
            yield

    def test_debounce_close_and_stale_callback(self):
        with self.active(), patch.object(q.time, "time", return_value=1000) as now:
            old = q.enqueue(m, self.event())
            self.assertEqual(old["due"], 1120)
            now.return_value = 1060
            newer = q.enqueue(m, self.event())
            self.assertEqual(newer["due"], 1180)
            q.finish(m, old)
            self.assertEqual(self.jobs(), [newer])
            closing = q.enqueue(m, self.event("SessionEnd"))
            self.assertEqual(closing["due"], 1060)
            self.assertEqual(q.enqueue(m, self.event()), closing)
            self.assertEqual(self.jobs(), [closing])
            self.assertTrue(q.run_job(m, old))
            self.assertEqual(self.jobs(), [closing])
            self.assertEqual(self.fx.git_head(self.fx.remote), self.before)
            path, = (self.data / "queue").glob("*.json")
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertNotIn("private example", path.read_text())

    def test_close_returns_before_git_and_worker_restores_exactly(self):
        with self.active(), patch.object(m, "prepare", side_effect=AssertionError("hook contacted remote")) as prepare:
            self.fx.session_hook(0, self.transcript, self.sid, "SessionEnd")
            prepare.assert_not_called()
            self.assertEqual(len(self.jobs()), 1)
        with self.active():
            q.worker(m)
            self.assertEqual(self.jobs(), [])
        text, _ = self.fx.session_cmd(1, "restore", session=self.sid, device=None)
        self.assertEqual(Path(text.strip()).read_bytes(), self.transcript.read_bytes())

    def test_network_failure_retries_silently_after_restart_and_caps_delay(self):
        with self.active(), patch.object(q.time, "time", return_value=1000):
            first = q.enqueue(m, self.event())
            with patch.object(m, "prepare", side_effect=m.SyncError("offline")):
                self.assertFalse(q.run_job(m, first))
                retry, = self.jobs()
                self.assertEqual((retry["due"], retry["attempts"]), (1015, 1))
                for _ in range(9):
                    self.assertFalse(q.run_job(m, self.jobs()[0]))
                self.assertEqual(self.jobs()[0]["due"], 1900)
            with patch.object(q.time, "time", return_value=1901):
                q.worker(m)
            self.assertEqual(self.jobs(), [])
            self.assertNotEqual(self.fx.git_head(self.fx.remote), self.before)

    def test_offline_small_hook_durably_retries_and_revoked_commit_stays_local(self):
        git = m.git

        def offline(where, op, *args, **kwargs):
            if op == "push":
                raise m.SyncError("offline")
            return git(where, op, *args, **kwargs)

        with self.active(False), patch.object(m, "git", offline):
            self.fx.session_hook(0, self.transcript, self.sid, "Stop")
            self.assertEqual(self.jobs()[0]["attempts"], 1)
            self.assertNotEqual(self.fx.git_head(self.repo), self.before)
        self.fx.session_cmd(0, "disable")
        with self.active(False):
            self.assertEqual(self.jobs(), [])
            with self.assertRaisesRegex(m.SyncError, "no longer authorized"):
                m.sync(self.root)
        self.assertEqual(self.fx.git_head(self.fx.remote), self.before)

    def test_stop_while_git_lock_busy_still_saves_large_job(self):
        with self.active(), m.locked():
            self.fx.session_hook(0, self.transcript, self.sid, "Stop")
            self.assertTrue(self.jobs()[0]["large"])
            self.assertEqual(self.fx.git_head(self.fx.remote), self.before)

    def test_flush_and_status_preserve_normal_hooks_and_reject_divergence(self):
        with self.active():
            q.enqueue(m, self.event())
            status = json.loads(self.fx.session_cmd(0, "status")[0])
            self.assertEqual((status["new"], status["queued"]), (1, 1))
            argv = ["memory-sync", "sessions", "flush", "--cwd", str(self.root)]
            with patch.object(sys, "argv", argv), patch("sys.stdout", io.StringIO()) as log:
                self.assertEqual(m.main(), 0)
            self.assertEqual(json.loads(log.getvalue())["queued"], 0)
            uploaded = self.fx.git_head(self.fx.remote)
            self.transcript.write_bytes(b'{"type":"user","message":"different history"}\n')
            q.enqueue(m, self.event())
            out, code = self.fx.session_cmd(0, "flush")
            self.assertEqual(code, 3)
            self.assertTrue(json.loads(out)["queue"][0]["blocked"])
            self.assertEqual(self.fx.git_head(self.fx.remote), uploaded)
            q.worker(m)
            self.assertEqual(len(self.jobs()), 1)

    def test_manual_batch_confirms_pending_job_and_never_requeues_it(self):
        with self.active():
            q.enqueue(m, self.event())
            self.fx.session_cmd(0, "sync-all", dry_run=True)
            self.assertEqual(len(self.jobs()), 1)
            out, code = self.fx.session_cmd(0, "sync-all")
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(out)["uploaded"], 1)
            self.assertEqual(self.jobs(), [])

    def test_worker_keeps_turn_revision_when_branch_moves_before_close(self):
        def commit(message):
            self.fx.run_git(self.root, "-c", "user.name=Test", "-c", "user.email=test@example.com",
                            "commit", "--allow-empty", "-m", message)
        with self.active():
            commit("turn")
            expected = self.fx.git_head(self.root)
            q.enqueue(m, self.event())
            commit("different checkout")
            closing = q.enqueue(m, self.event("SessionEnd"))
            self.assertTrue(q.run_job(m, closing))
            dest = self.repo / "sessions" / PROJECT / self.sid / (self.device + ".jsonl.age")
            meta, _ = m.session_sync.decrypt(m, self.cfg, dest, PROJECT, self.sid, self.device)
            self.assertEqual(meta["revision"], expected)
            self.assertNotEqual(meta["revision"], self.fx.git_head(self.root))

    def test_sync_all_does_not_discard_missing_transcript_job(self):
        with self.active():
            job = q.enqueue(m, self.event())
            self.transcript.unlink()
            self.assertFalse(q.run_job(m, job))
            self.fx.session_cmd(0, "sync-all")
            self.assertTrue(self.jobs()[0]["blocked"])

    def test_blocked_closing_transcript_does_not_suppress_project_memory(self):
        with self.active():
            (self.fx.clients[0][2] / "MEMORY.md").write_text("independent memory")
            job = q.enqueue(m, self.event("SessionEnd"))
            self.transcript.unlink()
            self.assertFalse(q.run_job(m, job))
            self.assertTrue(self.jobs()[0]["blocked"])
            self.fx.sync(1)
            self.assertEqual((self.fx.clients[1][2] / "MEMORY.md").read_text(), "independent memory")

    def test_worker_rechecks_origin_and_does_not_upload_another_project(self):
        with self.active():
            job = q.enqueue(m, self.event())
            self.fx.run_git(self.root, "remote", "set-url", "origin", "git@github.com:acme/other.git")
            self.assertFalse(q.run_job(m, job))
            self.assertTrue(self.jobs()[0]["blocked"])
            self.assertEqual(self.fx.git_head(self.fx.remote), self.before)

    def test_worker_is_detached_no_terminal_or_hook_output(self):
        data, env = self.fx.session_env(0)
        with data, env, patch.object(q.subprocess, "Popen") as launch:
            q.start(m)
            launch.assert_not_called()
        with self.active():
            q.enqueue(m, self.event())
        data, env = self.fx.session_env(0)
        with data, env, patch.object(q.subprocess, "Popen") as launch:
            q.start(m)
            launch.assert_called_once()
            options = launch.call_args.kwargs
            self.assertTrue(options["start_new_session"])
            self.assertTrue(options["close_fds"])
            for channel in ("stdin", "stdout", "stderr"):
                self.assertEqual(options[channel], q.subprocess.DEVNULL)

    def test_busy_status_is_available_without_fetch_and_counts_stay_unknown(self):
        with self.active(), m.locked():
            q.enqueue(m, self.event())
            with patch.object(m.session_sync, "remote_sessions") as fetch:
                status = json.loads(self.fx.session_cmd(0, "status")[0])
                fetch.assert_not_called()
            self.assertEqual(status["queued"], 1)
            self.assertEqual(status["local"], 1)
            self.assertIsNone(status["pending"])
            self.assertIsNone(status["remote"])
            self.assertIn("in progress", status["error"])

    def test_failed_push_for_multiple_sessions_and_memory_recovers_in_one_flush(self):
        git = m.git

        def offline(where, op, *args, **kwargs):
            if op == "push":
                raise m.SyncError("offline")
            return git(where, op, *args, **kwargs)

        with self.active(False):
            other, sid = self.fx.transcript(0, "another", "11111111-1111-4000-8000-111111111111")
            (self.fx.clients[0][2] / "MEMORY.md").write_text("local edit")
            with patch.object(m, "git", offline):
                self.fx.session_hook(0, self.transcript, self.sid, "Stop")
                self.fx.session_hook(0, other, sid, "Stop")
            self.assertEqual(len(self.jobs()), 2)
            self.assertEqual(self.fx.git_head(self.fx.remote), self.before)
            out, code = self.fx.session_cmd(0, "flush")
            self.assertEqual((code, json.loads(out)["queued"]), (0, 0))
            self.assertEqual(len(json.loads(self.fx.session_cmd(1, "list")[0])), 2)
            self.assertTrue((self.fx.clients[1][3] / "repo/projects" / PROJECT / "memory/MEMORY.md").exists())
