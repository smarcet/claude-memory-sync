"""Integration coverage for the project-scoped sessions resume --latest CLI."""
import io
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import test_sync as fixtures

m = fixtures.m
FIRST = "10000000-0000-4000-8000-000000000001"
SECOND = "f0000000-0000-4000-8000-000000000002"


class LatestSessionTests(unittest.TestCase):
    def setUp(self):
        # Compose the fixture so discovery doesn't run its test methods twice.
        self.fx = fixtures.GitIntegration()
        self.addCleanup(self.fx.doCleanups)
        self.fx.setUp()
        self.devices = [self.fx.setup_sessions(i)["sessions"]["device"] for i in (0, 1)]
        self.ubuntu, self.mac = self.fx.clients
        self.repo = self.ubuntu[3] / "repo"

    def publish(self, client, session, message):
        path, sid = self.fx.transcript(client, message, session)
        self.fx.session_hook(client, path, sid, "Stop")
        return path

    def resume(self, *args):
        root = self.mac[0]
        argv = ["memory-sync", "sessions", "resume", "--cwd", str(root), *args]
        data, env = self.fx.session_env(1)
        opened = []

        def launch(command, cwd):
            self.assertEqual(command[:2], ["claude", "--resume"])
            self.assertIn("--fork-session", command)
            self.assertEqual(cwd, root)
            opened.append(Path(command[2]).read_bytes())
            return 0

        self.stderr = io.StringIO()
        with data, env, patch.object(sys, "argv", argv), patch.object(sys, "stderr", self.stderr), \
                patch.object(m, "verify_destination"), patch.object(m.session_sync, "age_run", self.fx.fake_age), \
                patch.object(m.session_sync.subprocess, "call", launch):
            self.assertEqual(m.main(), 0)
        self.assertEqual(len(opened), 1)
        return opened[0]

    def commit_file(self, relative, content):
        path = self.repo / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        m.commit_scope(self.repo, [relative], "fixture change")
        self.fx.run_git(self.repo, "push", "origin", "main")

    def test_latest_tracks_updates_by_git_history_only(self):
        first = self.publish(0, FIRST, "original")
        second = self.publish(0, SECOND, "other")
        self.assertEqual(self.resume("--latest"), second.read_bytes())

        # Earlier clock, lower UUID, older local mtime, but a newer commit.
        with first.open("a") as stream:
            stream.write('{"type":"assistant","message":"updated"}\n')
        past = "2001-02-03T00:00:00+0000"
        with patch.dict(os.environ, GIT_AUTHOR_DATE=past, GIT_COMMITTER_DATE=past):
            self.fx.session_hook(0, first, FIRST, "Stop")
        self.fx.session_cmd(1, "list")
        folder = self.mac[3] / "repo/sessions/github.com/org/api"
        os.utime(folder / FIRST / (self.devices[0] + ".jsonl.age"), (100, 100))
        self.commit_file(f"sessions/github.com/org/api-other/{SECOND}/{self.devices[0]}.jsonl.age", b"unrelated")
        self.commit_file("projects/github.com/org/api/memory/MEMORY.md", b"unrelated")
        self.assertEqual(self.resume("--latest"), first.read_bytes())

    def test_latest_same_uuid_on_two_devices(self):
        ubuntu = self.publish(0, FIRST, "from Ubuntu")
        mac = self.publish(1, FIRST, "from macOS")
        self.assertEqual(self.resume("--latest"), mac.read_bytes())
        self.assertEqual(self.resume("--latest", "--device", self.devices[0]), ubuntu.read_bytes())
        with self.assertRaises(m.session_sync.SessionError):
            self.resume("--latest", "--device", "f" * 32)

    def test_empty_project(self):
        with self.assertRaises(m.session_sync.SessionError):
            self.resume("--latest")

    def test_changed_revision_resumes_unless_strict(self):
        source = self.publish(0, FIRST, "hello")
        self.fx.run_git(self.mac[0], "-c", "user.name=Test", "-c", "user.email=test@example.com",
                        "commit", "--allow-empty", "-m", "different revision")
        before = self.fx.git_head(self.mac[0])
        self.assertEqual(self.resume("--latest"), source.read_bytes())
        self.assertIn("warning", self.stderr.getvalue())
        self.assertIn(before[:12], self.stderr.getvalue())
        self.assertIn(FIRST, self.stderr.getvalue())
        self.assertEqual(self.resume(FIRST), source.read_bytes())
        self.assertIn("warning", self.stderr.getvalue())
        with self.assertRaisesRegex(m.session_sync.SessionError, "revision differs"):
            self.resume("--latest", "--strict-revision")
        self.assertEqual(self.resume("--latest", "--allow-revision-mismatch"), source.read_bytes())
        self.assertNotIn("warning", self.stderr.getvalue())
        self.assertEqual(self.fx.git_head(self.mac[0]), before)
        self.assertEqual(list((self.mac[3] / "session-imports").iterdir()), [])

    def test_latest_restore_path_and_matching_revision(self):
        source = self.publish(0, FIRST, "restore")
        with patch("sys.stderr", io.StringIO()) as err:
            text, _ = self.fx.session_cmd(1, "restore", latest=True, device=None, strict_revision=True)
        self.assertEqual(len(text.splitlines()), 1)
        restored = Path(text.strip())
        self.assertEqual(restored.name, FIRST + ".jsonl")
        self.assertEqual(restored.read_bytes(), source.read_bytes())
        self.assertNotIn("warning", err.getvalue())

    def test_latest_ignores_removed_snapshot(self):
        source = self.publish(0, FIRST, "survives")
        self.publish(0, SECOND, "removed")
        relative = f"sessions/github.com/org/api/{SECOND}/{self.devices[0]}.jsonl.age"
        (self.repo / relative).unlink()
        m.commit_scope(self.repo, [relative], "remove obsolete snapshot")
        self.fx.run_git(self.repo, "push", "origin", "main")
        self.assertEqual(self.resume("--latest"), source.read_bytes())

    def test_latest_requires_authorization_and_rejects_wrong_project(self):
        self.publish(0, FIRST, "original")
        dest = self.mac[3] / "config.json"
        cfg = m.read_json(dest)
        cfg["sessions"]["enabled"] = False
        m.save_json(dest, cfg)
        with self.assertRaisesRegex(m.session_sync.SessionError, "disabled"):
            self.resume("--latest")
        cfg["sessions"]["enabled"] = True
        cfg["excluded"] = ["github.com/org/api"]
        m.save_json(dest, cfg)
        with self.assertRaisesRegex(m.SyncError, "excluded"):
            self.resume("--latest")
        cfg["excluded"] = []
        m.save_json(dest, cfg)
        self.fx.run_git(self.mac[0], "remote", "set-url", "origin", "git@github.com:other/api.git")
        with self.assertRaisesRegex(m.session_sync.SessionError, "No synchronized session"):
            self.resume("--latest")

    def test_does_not_silently_open_an_older_session(self):
        self.publish(0, FIRST, "older")
        self.commit_file(f"sessions/github.com/org/api/{SECOND}/{self.devices[0]}.jsonl.age", b"corrupt")
        with self.assertRaises(m.session_sync.SessionError):
            self.resume("--latest")

    def test_resume_requires_exactly_one_selector(self):
        for args in [(), (FIRST, "--latest"), ("--latest", FIRST),
                     ("--latest", "--strict-revision", "--allow-revision-mismatch")]:
            with self.subTest(args=args), self.assertRaises(SystemExit) as error:
                self.resume(*args)
            self.assertEqual(error.exception.code, 2)
