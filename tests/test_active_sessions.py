"""Exercise in-flight appends at deterministic points in real local Git transfers."""
from contextlib import contextmanager
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import test_sync as fixtures

m = fixtures.m
q = m.session_queue
s = m.session_sync
NEXT = b'{"type":"assistant","message":"next turn"}\n'
PARTIAL = b'{"message":"private marker \xc3'
REST = b'\xb1"}\n'


class ActiveSessionTests(unittest.TestCase):
    def setUp(self):
        self.fx = fixtures.GitIntegration()
        self.addCleanup(self.fx.doCleanups)
        self.fx.setUp()
        self.fx.setup_sessions(0)
        self.fx.setup_sessions(1)
        self.root, self.claude, _, self.data = self.fx.clients[0]
        self.path, self.sid = self.fx.transcript(0, "private marker")
        self.first = self.path.read_bytes()
        self.event = dict(hook_event_name="Stop", cwd=str(self.root),
                          session_id=self.sid, transcript_path=str(self.path))
        # The local bare remote and framing double replace GitHub and age.
        # Run queued jobs explicitly, never launch a background process.
        for override in (*self.fx.session_env(0), patch.object(m, "verify_destination"),
                         patch.object(s, "age_run", self.fx.fake_age), patch.object(q, "start")):
            override.start()
            self.addCleanup(override.stop)

    def cli(self, *args, code=0):
        argv = ["memory-sync", *args]
        if args[0] == "sessions":
            argv += ["--cwd", str(self.root)]
        with patch.object(sys, "argv", argv), patch.object(sys, "stdout", io.StringIO()) as out:
            result = m.main()
        self.assertEqual(result or 0, code, out.getvalue())
        self.assertNotIn("private marker", out.getvalue())
        return json.loads(out.getvalue())

    def append(self, data):
        with self.path.open("ab") as stream:
            stream.write(data)

    def restore(self):
        path, _ = self.fx.session_cmd(1, "restore", session=self.sid, device=None,
                                      allow_revision_mismatch=True)
        return Path(path.strip()).read_bytes()

    def jobs(self):
        return [m.read_json(p) for p in (self.data / "queue").glob("*.json")]

    def retry(self):
        jobs = self.jobs()
        self.assertEqual(len(jobs), 1)
        job = jobs[0]
        self.assertEqual(job["session"], self.sid)
        self.assertFalse(job.get("blocked"))
        self.assertNotIn("private marker", json.dumps(job))
        self.assertTrue(q.run_job(m, job))
        self.assertEqual(self.jobs(), [])
        self.assertEqual(self.restore(), self.path.read_bytes())

    @contextmanager
    def growing_push(self, supersede=False):
        real_push = m.push
        newer = []

        def push(*args, **kwargs):
            real_push(*args, **kwargs)
            self.append(NEXT)
            if supersede:
                newer.append(q.enqueue(m, self.event))

        with patch.object(m, "push", push):
            yield newer

    def test_growth_while_decrypting_is_updated_and_preview_stays_read_only(self):
        self.cli("sessions", "sync", self.sid)
        head = self.fx.git_head(self.fx.remote)
        self.append(NEXT)  # Invalidate any metadata cached by the first upload.
        reads = []

        def grow(args, data=b""):
            if "-d" in args:
                reads.append(self.path.stat().st_size)
                self.append(NEXT)
            return self.fx.fake_age(args, data)

        with patch.object(s, "age_run", grow):
            for args in (("status",), ("sync-all", "--dry-run")):
                self.append(NEXT)
                count = len(reads)
                result = self.cli("sessions", *args)
                self.assertGreater(len(reads), count)
                self.assertEqual((result["updated"], result["unknown"], result["pending"]), (1, 0, 1))
        self.assertEqual(self.fx.git_head(self.fx.remote), head)
        self.assertEqual(self.jobs(), [])
        self.assertEqual(self.cli("sessions", "sync-all")["uploaded"], 1)
        self.assertEqual(self.restore(), self.path.read_bytes())

    def test_partial_utf8_tail_shares_only_complete_rows_and_retries_without_another_stop(self):
        self.append(PARTIAL)
        self.cli("sessions", "sync-all", "--dry-run")
        self.assertEqual(self.jobs(), [])
        result = self.cli("sessions", "sync-all")
        self.assertEqual((result["uploaded"], result["deferred"], result["failed"]), (1, 1, 0))
        self.assertEqual(self.restore(), self.first)
        self.assertEqual(self.path.read_bytes(), self.first + PARTIAL)
        head = self.fx.git_head(self.fx.remote)
        again = self.cli("sessions", "sync-all")
        self.assertEqual((again["uploaded"], again["deferred"], again["pending"]), (0, 1, 1))
        one = self.cli("sessions", "sync", self.sid)
        self.assertIs(one["deferred"], True)
        self.assertFalse(one["changed"])
        self.assertEqual(self.fx.git_head(self.fx.remote), head)
        self.append(REST)
        self.retry()
        self.assertEqual(self.restore(), self.first + PARTIAL + REST)
        self.assertEqual(self.cli("sessions", "sync-all")["uploaded"], 0)

    def test_direct_sync_queues_append_during_push_even_without_an_existing_job(self):
        with self.growing_push():
            result = self.cli("sessions", "sync", self.sid)
        self.assertTrue(result["changed"])
        self.assertIs(result["deferred"], True)
        q.start.assert_called()
        self.assertEqual(self.restore(), self.first)
        self.retry()

    def test_worker_cannot_acknowledge_bytes_added_during_push(self):
        with patch.object(s, "HOOK_LIMIT", 16):
            job = q.enqueue(m, self.event)
            with self.growing_push():
                q.run_job(m, job)
            self.assertEqual(self.restore(), self.first)
            self.retry()

    def test_inline_stop_preserves_quality_layer_and_retries_append_during_push(self):
        settings = self.claude / "settings.json"
        rule = self.claude / "rules/verification.md"
        rule.parent.mkdir()
        settings.write_text('{"hooks":{"Stop":[{"hooks":[]}]}}')
        rule.write_text("Quality Layer")
        protected = {path: path.read_bytes() for path in (settings, rule)}
        with self.growing_push():
            self.fx.session_hook(0, self.path, self.sid, "Stop")
        self.assertEqual(self.restore(), self.first)
        self.retry()
        self.assertEqual({p: p.read_bytes() for p in protected}, protected)

    def test_worker_cannot_overwrite_newer_stop_during_push(self):
        job = q.enqueue(m, self.event)
        with self.growing_push(supersede=True) as newer:
            q.run_job(m, job)
        self.assertEqual(len(newer), 1)
        self.assertNotEqual(newer[0]["generation"], job["generation"])
        self.assertEqual(self.jobs(), newer)
        self.retry()

    def test_unified_batch_reports_deferred_tail_then_catches_up(self):
        self.append(PARTIAL)
        self.cli("sync-all", "--dry-run")
        self.assertEqual(self.jobs(), [])
        report = self.cli("sync-all")
        self.assertTrue(report["ok"])
        self.assertEqual(report["errors"], [])
        summary = report["summary"]
        self.assertEqual((summary["sessions_deferred"], summary["sessions_pending"],
                          summary["sessions_uploaded"], summary["queued"]), (1, 1, 1, 1))
        self.assertEqual(self.restore(), self.first)
        self.append(REST)
        summary = self.cli("sync-all")["summary"]
        self.assertEqual((summary["sessions_deferred"], summary["sessions_pending"],
                          summary["sessions_uploaded"], summary["queued"]), (0, 0, 1, 0))
        self.assertEqual(self.restore(), self.path.read_bytes())
        self.assertEqual(self.cli("sync-all")["summary"]["sessions_uploaded"], 0)

    def test_previously_synced_session_can_grow_during_another_upload(self):
        self.cli("sessions", "sync", self.sid)
        self.fx.transcript(0, "additional session", "11111111-1111-4000-8000-111111111111")
        with self.growing_push():
            report = self.cli("sessions", "sync-all")
        self.assertEqual((report["uploaded"], report["deferred"], report["pending"]), (1, 1, 1))
        self.assertEqual(report["deferred_sessions"], [self.sid])
        self.assertEqual(self.restore(), self.first)
        self.retry()

    def linked_checkout(self):
        linked = self.root.parent / "api-fix"
        self.fx.run_git(self.root, "-c", "user.name=Test", "-c", "user.email=test@example.com",
                        "commit", "--allow-empty", "-m", "base")
        self.fx.run_git(self.root, "worktree", "add", "--detach", str(linked), "HEAD")
        return linked

    def test_active_worktree_job_is_shared_once_and_keeps_its_original_checkout(self):
        linked = self.linked_checkout()
        self.append(PARTIAL)
        q.enqueue(m, dict(self.event, cwd=str(linked)))
        result = self.cli("sync-all")["summary"]
        self.assertEqual((result["sessions_local"], result["sessions_shared"]), (1, 1))
        self.assertEqual((result["sessions_uploaded"], result["sessions_deferred"], result["queued"]),
                         (1, 1, 1))
        self.assertEqual(self.jobs()[0]["root"], str(linked))
        self.append(REST)
        self.retry()

    def test_two_worktree_jobs_for_the_same_active_file_need_only_one_retry(self):
        linked = self.linked_checkout()
        self.append(PARTIAL)
        q.enqueue(m, dict(self.event, cwd=str(linked)))
        q.enqueue(m, self.event)
        self.assertEqual(len(self.jobs()), 2)
        report = self.cli("sync-all")
        self.assertTrue(report["ok"])
        summary = report["summary"]
        self.assertEqual((summary["sessions_uploaded"], summary["sessions_deferred"],
                          summary["sessions_pending"], summary["queued"]), (1, 1, 1, 1))
        self.append(REST)
        self.retry()

    def test_one_deferred_tail_does_not_excuse_an_unrelated_blocked_job(self):
        other, sid = self.fx.transcript(0, "missing", "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
        job = q.enqueue(m, dict(self.event, session_id=sid, transcript_path=str(other)))
        other.unlink()
        self.assertFalse(q.run_job(m, job))
        self.append(PARTIAL)
        report = self.cli("sync-all", code=3)
        self.assertFalse(report["ok"])
        self.assertEqual(report["summary"]["sessions_deferred"], 1)
        self.assertEqual(report["summary"]["queued"], 2)
        self.assertIn("queue", {err["scope"] for err in report["errors"]})

    def test_no_complete_record_fails_without_publishing(self):
        head = self.fx.git_head(self.fx.remote)
        self.path.write_bytes(PARTIAL)
        result = self.cli("sessions", "sync-all", code=3)
        self.assertEqual((result["failed"], result["uploaded"]), (1, 0))
        self.assertEqual(self.fx.git_head(self.fx.remote), head)

    def test_divergent_complete_rows_cannot_be_hidden_by_a_partial_tail(self):
        self.cli("sessions", "sync", self.sid)
        head = self.fx.git_head(self.fx.remote)
        self.path.write_bytes(NEXT * 4 + PARTIAL)
        result = self.cli("sessions", "sync-all", code=3)
        self.assertEqual((result["failed"], result["uploaded"]), (1, 0))
        self.assertEqual(self.fx.git_head(self.fx.remote), head)
        self.assertEqual(self.jobs(), [])
        self.assertEqual(self.restore(), self.first)

    def test_large_stop_burst_has_a_deadline(self):
        with patch.object(s, "HOOK_LIMIT", 16), patch.object(q.time, "time") as now:
            for offset in (0, 60, 120, 180, 230):
                now.return_value = 1000 + offset
                self.append(NEXT)
                job = q.enqueue(m, self.event)
                self.assertEqual(job["due"], min(now.return_value + 120, 1240))
            self.assertEqual(self.jobs(), [job])

    def test_stalled_tail_uses_backoff_and_stops_on_invalid_complete_line(self):
        self.append(PARTIAL)
        with patch.object(q.time, "time", return_value=1000):
            self.cli("sessions", "sync-all")
            for delay in (15, 30, 60):
                job, = self.jobs()
                self.assertEqual(job["due"], 1000 + delay)
                self.assertTrue(q.run_job(m, job))
            self.append(b'\n')
            self.assertFalse(q.run_job(m, self.jobs()[0]))
            self.assertTrue(self.jobs()[0]["blocked"])
        self.assertEqual(self.restore(), self.first)

    def test_large_active_retry_survives_a_burst_of_stop_events(self):
        self.append(PARTIAL)
        with patch.object(s, "HOOK_LIMIT", 16), patch.object(q.time, "time", return_value=1000) as now:
            self.cli("sessions", "sync-all")
            for sec in (2, 6, 11):
                now.return_value = 1000 + sec
                job = q.enqueue(m, self.event)
                self.assertEqual(job["due"], 1015)
            self.append(REST)
            self.retry()
