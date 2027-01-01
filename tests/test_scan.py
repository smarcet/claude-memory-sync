import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_sync import m
import learning_scan as scan


class TranscriptScanner(unittest.TestCase):
    session = "cccccccc-1111-2222-3333-444444444444"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name).resolve() / (self.session + ".jsonl")
        mock = patch.object(scan.learning_extract, "extract",
                            side_effect=lambda _, row: {"text": row["message"]["content"]})
        self.extract = mock.start()
        self.addCleanup(mock.stop)

    def row(self, text="a", **fields):
        obj = {"sessionId": self.session, "type": "user", "message": {"content": text}}
        obj.update(fields)
        return (json.dumps(obj, ensure_ascii=False) + "\n").encode()

    def read(self, cursor=None, **kwargs):
        return scan.scan(m, self.path, self.session, cursor, **kwargs)

    def test_incremental_with_partial_utf8_tail(self):
        first, second = self.row("first"), self.row("decisión")
        split = second.index("ó".encode()) + 1
        self.path.write_bytes(first + second[:split])
        page = self.read()
        self.assertEqual(page["candidates"], [{"text": "first", "session": self.session, "offset": 0}])
        self.assertEqual(page["cursor"]["offset"], len(first))
        self.assertFalse(page["more"])
        with self.path.open("ab") as stream:
            stream.write(second[split:])
        page = self.read(json.loads(json.dumps(page["cursor"])))
        self.assertEqual(page["candidates"], [{"text": "decisión", "session": self.session, "offset": len(first)}])
        self.assertEqual(page["bytes_read"], len(second))
        self.assertEqual(self.read(page["cursor"])["bytes_read"], 0)
        self.assertEqual(self.extract.call_count, 2)

    def test_replaced_truncated_and_rewritten_files(self):
        self.path.write_bytes(self.row("old"))
        first = self.read()["cursor"]
        self.path.write_bytes(self.row("changed") + self.row("more"))
        page = self.read(first)
        self.assertEqual([c["text"] for c in page["candidates"]], ["changed", "more"])
        self.path.write_bytes(self.row("short"))
        page = self.read(page["cursor"])
        self.assertEqual(page["candidates"][0]["text"], "short")
        other = self.path.with_suffix(".tmp")
        other.write_bytes(self.row("short") + self.row("more"))
        other.replace(self.path)
        self.assertEqual(len(self.read(page["cursor"])["candidates"]), 2)

    def test_ignores_foreign_malformed_and_oversized_records(self):
        data = (self.row(sessionId="other") + self.row(type="assistant")
                + b'{"type":"user"}\n\xff\n{bad}\n'
                + self.row("x" * (4 * scan.MAX_LINE)) + self.row("last"))
        self.path.write_bytes(data)
        page = self.read()
        self.assertEqual(page["skipped"], 5)
        self.assertEqual(page["bytes_read"], len(data))
        self.assertEqual(self.extract.call_count, 1)
        self.assertEqual(page["candidates"][0]["text"], "last")

    def test_live_capture_requires_valid_timestamp_at_or_after_cutoff(self):
        self.path.write_bytes(self.row("unknown") + self.row(timestamp="wrong")
                              + self.row(timestamp="1970-01-01T00:00:01.999Z")
                              + self.row("right", timestamp="1970-01-01T00:00:02Z")
                              + self.row("later", timestamp="1970-01-01T02:00:03+02:00"))
        self.assertEqual([c["text"] for c in self.read(since=2)["candidates"]], ["right", "later"])
        self.assertEqual(len(self.read()["candidates"]), 5)

    def test_pages_resume_exactly_once(self):
        self.path.write_bytes(b"".join(self.row(str(i)) for i in range(7)))
        texts, cursor = [], None
        with patch.object(scan, "PAGE_SIZE", 3):
            for expected_more in (True, True, False):
                page = self.read(cursor)
                self.assertEqual(page["more"], expected_more)
                cursor = page["cursor"]
                texts.extend(c["text"] for c in page["candidates"])
        self.assertEqual(texts, list("0123456"))

    def test_refuses_symlinks_devices_and_name_mismatch(self):
        other = self.path.with_suffix(".tmp")
        other.write_bytes(self.row("not mine"))
        with self.assertRaises(m.SyncError):
            scan.scan(m, other, self.session)
        self.path.symlink_to(other)
        with self.assertRaises(m.SyncError):
            self.read()
        self.path.unlink()
        os.mkfifo(self.path)
        with self.assertRaises(m.SyncError):
            self.read()

    def test_replacing_in_flight_discards_candidates(self):
        self.path.write_bytes(self.row("before"))
        self.extract.side_effect = lambda *_: m.atomic(self.path, self.row("after"))
        with self.assertRaises(m.SyncError):
            self.read()
