"""Bounded reads, path safety and retry behavior without clock-dependent tests."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import test_sync as fixtures

m = fixtures.m
s = m.session_sync
FIRST = b'{"message":"first"}\n'
NEXT = b'{"message":"more"}\n'


class LiveReadTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.sid = "12345678-1234-1234-1234-123456789abc"
        self.path = Path(tmp.name).resolve() / (self.sid + ".jsonl")
        self.path.write_bytes(FIRST)

    def append(self, data):
        with self.path.open("ab") as f:
            f.write(data)

    def capture(self):
        return s.read_transcript(m, self.path, self.sid)

    def test_first_record_finishes_on_second_attempt(self):
        self.path.write_bytes(FIRST[:-1])
        with patch.object(s.time, "sleep", side_effect=lambda _: self.append(b"\n")) as sleep:
            self.assertEqual(self.capture()[0], FIRST)
        sleep.assert_called_once_with(0.1)

    def test_unfinished_first_record_stops_after_three_attempts(self):
        self.path.write_bytes(FIRST[:-1])
        with patch.object(s.time, "sleep") as sleep:
            with self.assertRaises(s.BusyTranscript):
                self.capture()
        self.assertEqual([item.args[0] for item in sleep.call_args_list], [0.1, 0.3])

    def test_active_prefix_rechecked_before_commit(self):
        data, info = self.capture()
        self.append(NEXT)
        self.assertEqual(s._verify_capture(m, self.path, info, data).st_size, len(FIRST + NEXT))
        self.path.write_bytes(NEXT * 3)
        with self.assertRaisesRegex(s.SessionError, "Divergent"):
            s._verify_capture(m, self.path, info, data)

    def test_replacement_truncation_and_symlink_cannot_be_treated_as_appends(self):
        data, info = self.capture()
        self.path.write_bytes(FIRST[:-1])
        with self.assertRaisesRegex(s.SessionError, "truncated"):
            s._verify_capture(m, self.path, info, data)
        other = self.path.with_suffix(".other")
        other.write_bytes(FIRST + NEXT)
        os.replace(other, self.path)
        with self.assertRaisesRegex(s.SessionError, "replaced"):
            s._verify_capture(m, self.path, info, data)
        self.path.rename(other)
        self.path.symlink_to(other)
        with self.assertRaises(m.SyncError):
            self.capture()

    def test_invalid_complete_record_and_oversize_are_not_retried(self):
        self.append(b'{"bad":}\n{"open":')
        with patch.object(s.time, "sleep") as sleep:
            with self.assertRaisesRegex(s.SessionError, "JSONL"):
                self.capture()
            with self.assertRaisesRegex(s.SessionError, "exceeds"):
                s.read_transcript(m, self.path, self.sid, limit=len(FIRST))
        sleep.assert_not_called()

    def test_growth_since_inventory_preserves_the_published_prefix(self):
        info = self.path.stat()
        self.append(NEXT)
        current = s._match_prefix(m, self.path, info, FIRST)
        self.assertEqual(current.st_size, len(FIRST + NEXT))

    def test_retry_after_transient_metadata_change(self):
        real = s._open_local
        path = self.path
        opens = []

        def changing(m, name):
            stream = real(m, name)
            opens.append(name)
            if len(opens) == 1:
                read = stream.read
                def touch(size):
                    data = read(size)
                    info = path.stat()
                    os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns + 1000000000))
                    return data
                stream.read = touch
            return stream

        with patch.object(s, "_open_local", changing), patch.object(s.time, "sleep") as delay:
            matched = s._match_prefix(m, path, path.stat(), FIRST)
        self.assertEqual(matched.st_size, len(FIRST))
        self.assertEqual(len(opens), 2)
        delay.assert_called_once_with(0.1)
