"""Authorization, inventory, and project-scoped session backfill."""
import io
import itertools
import json
import os
from pathlib import Path
import random
import sys
import unittest
from unittest.mock import patch
import zlib

import test_sync as fixtures

m = fixtures.m
PROJECT = "github.com/org/api"
OTHER = "github.com/org/other"
FIRST = "f0000000-0000-4000-8000-000000000001"
SECOND = "10000000-0000-4000-8000-000000000002"
THIRD = "30000000-0000-4000-8000-000000000003"


class SessionBulkTests(unittest.TestCase):
    def setUp(self):
        # Compose the existing bare Git fixture without inheriting its tests.
        self.fx = fixtures.GitIntegration()
        self.addCleanup(self.fx.doCleanups)
        self.fx.setUp()
        self.cfg = self.fx.setup_sessions(0)
        self.fx.setup_sessions(1)
        self.root, self.claude, mem, data = self.fx.clients[0]
        self.folder = mem.parent
        self.config = data / "config.json"
        self.repo = data / "repo"

    def status(self, local, remote, pending, client=0):
        text, _ = self.fx.session_cmd(client, "status")
        result = json.loads(text)
        self.assertEqual(result["project"], PROJECT)
        self.assertTrue(result["authorized"])
        self.assertEqual((result["local"], result["remote"], result["pending"]),
                         (local, remote, pending))

    def backfill(self, uploaded, skipped=0, failed=0):
        text, code = self.fx.session_cmd(0, "sync-all", dry_run=False)
        self.assertEqual(bool(code), bool(failed))
        result = json.loads(text)
        self.assertEqual((result["uploaded"], result["skipped"], result["failed"]),
                         (uploaded, skipped, failed))
        return text

    def test_allow_adds_one_project_without_resetting_settings(self):
        self.cfg["global_rules"] = ["custom.md"]
        self.cfg["sessions"].update(allowed=[OTHER], all_authorized_projects=False)
        m.save_json(self.config, self.cfg)
        with patch.object(m, "git", wraps=m.git) as git:
            text, _ = self.fx.session_cmd(0, "status")
            status = json.loads(text)
            self.assertFalse(status["authorized"])
            self.assertEqual(status["project"], PROJECT)
            self.assertIsNone(status["remote"])
            for name, value in self.cfg["sessions"].items():
                self.assertEqual(status[name], value)
            with self.assertRaises(m.session_sync.SessionError):
                self.fx.session_cmd(0, "sync-all", dry_run=False)
            self.fx.session_cmd(0, "allow")
            self.fx.session_cmd(0, "allow")
            self.assertFalse(any(c.args[1] in ("fetch", "pull", "push") for c in git.call_args_list))
        self.cfg["sessions"]["allowed"] = sorted([OTHER, PROJECT])
        self.assertEqual(m.read_json(self.config), self.cfg)
        self.status(0, 0, 0)

    def test_allow_preserves_all_projects_mode(self):
        self.fx.session_cmd(0, "allow")
        self.assertEqual(m.read_json(self.config), self.cfg)

    def test_allow_cannot_bypass_base_scope_or_enable_sessions(self):
        for change in ({"excluded": [PROJECT]}, {"roots": []},
                       {"all_under_roots": False}, {"sessions": {"enabled": False}}):
            with self.subTest(change=change):
                cfg = dict(self.cfg, **change)
                m.save_json(self.config, cfg)
                with self.assertRaises((m.SyncError, m.session_sync.SessionError)):
                    self.fx.session_cmd(0, "allow")
                self.assertEqual(m.read_json(self.config), cfg)

    def test_status_outside_git_preserves_legacy_fields_without_network(self):
        with patch.object(m, "git") as git, patch.object(
                m, "project", side_effect=m.SyncError("not a Git checkout")):
            text, _ = self.fx.session_cmd(0, "status")
            git.assert_not_called()
        status = json.loads(text)
        for name, value in self.cfg["sessions"].items():
            self.assertEqual(status[name], value)
        self.assertIsNone(status.get("project"))
        self.assertFalse(status.get("authorized"))

    def test_dry_run_and_backfill_are_project_scoped_and_preserve_hooks(self):
        older, _ = self.fx.transcript(0, "first message", FIRST)
        newer, _ = self.fx.transcript(0, "later message", SECOND)
        os.utime(older, (100, 100))
        os.utime(newer, (200, 200))
        (self.folder / (THIRD + ".jsonl")).symlink_to(older)
        for folder in (self.folder / FIRST / "subagents", self.folder.parent / "-other"):
            folder.mkdir(parents=True)
            (folder / (THIRD + ".jsonl")).write_bytes(older.read_bytes())
        (self.folder / "misc.jsonl").write_bytes(older.read_bytes())

        # Changes to memory, global rules or a separate plugin's hooks must
        # never be imported or published by a manual session command.
        (self.claude / "rules").mkdir()
        (self.claude / "rules/standards-python.md").write_text("Quality Layer")
        (self.claude / "settings.json").write_text('{"hooks":{"Stop":[{"matcher":"quality"}]}}')
        (self.folder / "memory/MEMORY.md").write_text("local only")
        self.cfg["global_rules"] = ["standards-python.md"]
        m.save_json(self.config, self.cfg)

        def native_files():
            return {p: p.read_bytes() for p in self.claude.rglob("*") if p.is_file()}

        before = native_files()
        original = self.fx.git_head(self.fx.remote)
        self.status(2, 0, 2)
        data, env = self.fx.session_env(0)
        argv = ["memory-sync", "sessions", "sync-all", "--cwd", str(self.root), "--dry-run"]
        with data, env, patch.object(sys, "argv", argv), patch.object(m, "verify_destination"), \
                patch.object(m.session_sync, "age_run") as age, patch("sys.stdout", io.StringIO()) as out:
            self.assertFalse(m.main())
            age.assert_not_called()
            preview = json.loads(out.getvalue())
            self.assertEqual(preview["uploaded"], 0)
            self.assertEqual(preview["pending_sessions"], [
                {"session": FIRST, "bytes": older.stat().st_size, "reason": "new"},
                {"session": SECOND, "bytes": newer.stat().st_size, "reason": "new"},
            ])
        self.assertEqual(self.fx.git_head(self.fx.remote), original)
        self.assertFalse((self.repo / "sessions").exists())
        self.backfill(2)
        self.status(2, 2, 0)
        self.status(0, 2, 0, client=1)
        self.assertEqual(native_files(), before)
        self.assertFalse((self.repo / "global").exists())
        self.assertFalse((self.repo / "projects").exists())
        with patch("sys.stderr", io.StringIO()):
            text, _ = self.fx.session_cmd(1, "restore", latest=True, device=None)
        self.assertEqual(Path(text.strip()).read_bytes(), newer.read_bytes())

    def test_pending_is_per_device_and_remote_counts_distinct_sessions(self):
        source, _ = self.fx.transcript(1, "from mac", FIRST)
        self.fx.session_hook(1, source, FIRST)
        local, _ = self.fx.transcript(0, "from ubuntu", FIRST)
        self.status(1, 1, 1)
        self.backfill(1)
        self.status(1, 1, 0)
        self.assertEqual(len(json.loads(self.fx.session_cmd(1, "list")[0])), 2)
        committed = self.fx.git_head(self.fx.remote)
        with local.open("a") as stream:
            stream.write('{"type":"assistant","message":"new turn"}\n')
        self.status(1, 1, 1)
        self.backfill(1)
        self.assertNotEqual(self.fx.git_head(self.fx.remote), committed)
        committed = self.fx.git_head(self.fx.remote)
        self.backfill(0, skipped=1)
        self.assertEqual(self.fx.git_head(self.fx.remote), committed)

    def test_stop_and_session_end_never_run_a_bulk_upload(self):
        self.fx.transcript(0, "historical conversation", FIRST)
        active, _ = self.fx.transcript(0, "active conversation", SECOND)
        for event in ("Stop", "SessionEnd"):
            self.fx.session_hook(0, active, SECOND, event)
            self.status(2, 1, 1)
            rows = json.loads(self.fx.session_cmd(1, "list")[0])
            self.assertEqual([row["session"] for row in rows], [SECOND])
        self.backfill(1, skipped=1)
        self.status(2, 2, 0)

    def test_manual_backfill_has_a_separate_size_limit(self):
        small, _ = self.fx.transcript(0, "fits manual limit", FIRST)
        large, _ = self.fx.transcript(0, "too large for manual transfer", SECOND)
        # Lower the budgets for this test to avoid allocating large fixtures.
        with patch.object(m.session_sync, "HOOK_LIMIT", 16), \
                patch.object(m.session_sync, "MAX_SESSION", small.stat().st_size):
            self.assertGreater(large.stat().st_size, m.session_sync.MAX_SESSION)
            self.fx.session_hook(0, small, FIRST, "Stop")
            self.status(2, 0, 2)
            self.backfill(1, failed=1)
        rows = json.loads(self.fx.session_cmd(1, "list")[0])
        self.assertEqual([row["session"] for row in rows], [FIRST])

    def test_multipart_backfill_is_one_session_and_requires_every_part(self):
        source, _ = self.fx.transcript(0, bytes(range(256)).hex(), FIRST)
        device = self.cfg["sessions"]["device"]
        with patch.object(m.session_sync, "HOOK_LIMIT", 16), \
                patch.object(m.session_sync, "PART_SIZE", 64):
            self.backfill(1)
            self.status(0, 1, 0, client=1)
            with patch("sys.stderr", io.StringIO()):
                text, _ = self.fx.session_cmd(1, "restore", latest=True, device=None)
            self.assertEqual(Path(text.strip()).read_bytes(), source.read_bytes())
            folder = self.repo / "sessions" / PROJECT / FIRST
            parts = sorted((folder / (device + ".parts")).glob("*.age"))
            self.assertGreater(len(parts), 1)
            for part in parts:
                self.assertTrue(part.read_bytes().startswith(m.session_sync.HEADER))
            last = parts[-1]
            imports = self.fx.clients[1][3] / "session-imports"
            before = set(imports.rglob("*"))
            for damage in ("replace", "remove"):
                with self.subTest(damage=damage):
                    if damage == "replace":
                        last.write_bytes(parts[0].read_bytes())
                    else:
                        last.unlink()
                    m.commit_scope(self.repo, [last.relative_to(self.repo).as_posix()], damage + " part")
                    self.fx.run_git(self.repo, "push", "origin", "main")
                    with self.assertRaises(m.session_sync.SessionError):
                        self.fx.session_cmd(1, "restore", session=FIRST, device=device)
                    self.assertEqual(set(imports.rglob("*")), before)
                    self.assertEqual(Path(text.strip()).read_bytes(), source.read_bytes())

    def test_multipart_update_reuses_unchanged_encrypted_parts(self):
        rng = random.Random(7)
        source = self.folder / (FIRST + ".jsonl")
        source.write_text("".join(json.dumps({"n": i, "blob": "%064x" % rng.getrandbits(256)}) + "\n"
                                  for i in range(2500)))
        device = self.cfg["sessions"]["device"]
        parts_dir = self.repo / "sessions" / PROJECT / FIRST / (device + ".parts")
        plain = self.fx.fake_age
        serial = itertools.count()

        # age never produces the same ciphertext twice. The plain double does,
        # which would hide a part that was encrypted again.
        def salted(args, data=b""):
            if "-r" in args:
                return plain(args, b"%d\n" % next(serial) + data)
            if "-d" in args:
                return plain(args, data).partition(b"\n")[2]
            return plain(args, data)

        def files():
            return {part.name: part.read_bytes() for part in parts_dir.glob("*.age")}

        with patch.object(self.fx, "fake_age", salted), \
                patch.object(m.session_sync, "HOOK_LIMIT", 1024), \
                patch.object(m.session_sync, "PART_SIZE", 16 * 1024):
            self.backfill(1)
            # The second update starts from a manifest whose hashes were carried
            # over by the first one, not computed from a part it sealed.
            for turn in ("first", "second"):
                old = list(m.session_sync.compressed_blocks(source.read_bytes()))
                before = files()
                with source.open("a") as stream:
                    stream.write(json.dumps({"type": "assistant", "message": turn + " new turn"}) + "\n")
                new = list(m.session_sync.compressed_blocks(source.read_bytes()))
                self.backfill(1)
                after = files()
                # Block 0 travels inside the manifest. Part N holds block N.
                changed = {f"{i:04d}.age" for i in range(1, len(new)) if i >= len(old) or old[i] != new[i]}
                self.assertLess(len(changed), len(after), "fixture must leave stable blocks")
                self.assertEqual({name for name in after if before.get(name) != after[name]}, changed)
            with patch("sys.stderr", io.StringIO()):
                text, _ = self.fx.session_cmd(1, "restore", latest=True, device=None)
            self.assertEqual(Path(text.strip()).read_bytes(), source.read_bytes())

    def test_multipart_update_seals_again_what_another_zlib_compressed(self):
        rng = random.Random(11)
        source = self.folder / (FIRST + ".jsonl")
        source.write_text("".join(json.dumps({"n": i, "blob": "%064x" % rng.getrandbits(256)}) + "\n"
                                  for i in range(2500)))
        device = self.cfg["sessions"]["device"]
        parts_dir = self.repo / "sessions" / PROJECT / FIRST / (device + ".parts")
        size = 16 * 1024

        # Stands for a zlib build that compresses the same text to other bytes.
        def other_zlib(data):
            compressor = zlib.compressobj(9, zlib.DEFLATED, 31)
            stream = compressor.compress(data) + compressor.flush()
            return (stream[offset:offset + size] for offset in range(0, len(stream), size))

        def files():
            return {part.name: part.read_bytes() for part in parts_dir.glob("*.age")}

        with patch.object(m.session_sync, "HOOK_LIMIT", 1024), \
                patch.object(m.session_sync, "PART_SIZE", size):
            with patch.object(m.session_sync, "compressed_blocks", other_zlib):
                stored = list(other_zlib(source.read_bytes()))
                self.backfill(1)
            before = files()
            with source.open("a") as stream:
                stream.write('{"type":"assistant","message":"new turn"}\n')
            new = list(m.session_sync.compressed_blocks(source.read_bytes()))
            self.assertTrue(all(i >= len(stored) or stored[i] != block for i, block in enumerate(new)),
                            "fixture must publish blocks this zlib would not produce")
            self.backfill(1)
            after = files()
            # The text of the leading blocks did not change, but their stored bytes
            # are not the ones this update produces, so no published part can stay.
            self.assertEqual(len(after), len(new) - 1)
            self.assertEqual({name for name in after if before.get(name) != after[name]}, set(after))
            with patch("sys.stderr", io.StringIO()):
                text, _ = self.fx.session_cmd(1, "restore", latest=True, device=None)
            self.assertEqual(Path(text.strip()).read_bytes(), source.read_bytes())

    def test_retry_after_failed_push_publishes_existing_local_commit(self):
        self.fx.transcript(0, "not published yet", FIRST)
        git = m.git

        def fail_push(where, action, *args, **kwargs):
            if action == "push":
                raise m.SyncError("simulated push failure")
            return git(where, action, *args, **kwargs)

        with patch.object(m, "git", fail_push), self.assertRaises(m.SyncError):
            self.fx.session_cmd(0, "sync-all", dry_run=False)
        local_head = self.fx.git_head(self.repo)
        self.assertNotEqual(local_head, self.fx.git_head(self.fx.remote))
        self.status(1, 0, 1)
        self.assertNotEqual(local_head, self.fx.git_head(self.fx.remote))
        _, code = self.fx.session_cmd(0, "sync-all", dry_run=False)
        self.assertFalse(code)
        self.assertEqual(local_head, self.fx.git_head(self.fx.remote))
        self.status(1, 1, 0)

    def test_invalid_transcript_does_not_stop_others_and_can_be_retried(self):
        bad, _ = self.fx.transcript(0, "broken", FIRST)
        bad.write_bytes(b'{"message":"private incomplete transcript')
        os.utime(bad, (100, 100))
        self.fx.transcript(0, "valid", SECOND)
        self.status(2, 0, 2)
        text = self.backfill(1, failed=1)
        self.assertNotIn("private incomplete transcript", text)
        self.status(2, 1, 1)
        self.assertFalse((self.repo / "sessions" / PROJECT / FIRST).exists())
        self.fx.transcript(0, "now complete", FIRST)
        self.backfill(1, skipped=1)
        self.status(2, 2, 0)

    def test_noop_and_pending_upload_preserve_queued_work_from_other_projects(self):
        before = self.fx.git_head(self.fx.remote)
        path = "projects/github.com/org/other/memory/MEMORY.md"
        m.atomic(self.repo / path, b"private change")
        m.commit_scope(self.repo, [path], "unpublished change")
        self.backfill(0)
        self.assertEqual(self.fx.git_head(self.fx.remote), before)
        self.fx.transcript(0, "new session", FIRST)
        with self.assertRaisesRegex(m.session_sync.SessionError, "outside this batch"):
            self.fx.session_cmd(0, "sync-all", dry_run=False)
        self.assertEqual(self.fx.git_head(self.fx.remote), before)
        self.assertFalse((self.repo / "sessions").exists())

    def test_partial_summary_counts_only_remaining_uuids_after_push(self):
        for session in (FIRST, SECOND, THIRD):
            path, _ = self.fx.transcript(0, "valid", session)
        path.write_bytes(b'{"missing":"newline"}')
        result = json.loads(self.backfill(2, failed=1))
        self.assertEqual((result["local"], result["remote"], result["pending"]), (3, 2, 1))
        self.assertEqual(result["pending_sessions"], [{"session": THIRD, "bytes": path.stat().st_size, "reason": "new"}])
        self.assertEqual(result["errors"][0]["session"], THIRD)
        self.fx.transcript(0, "repaired", THIRD)
        result = json.loads(self.backfill(1, skipped=2))
        self.assertEqual((result["remote"], result["pending"]), (3, 0))
        self.assertEqual(result["pending_sessions"], [])
