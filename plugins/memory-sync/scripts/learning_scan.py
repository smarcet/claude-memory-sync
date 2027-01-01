"""Read complete, local Claude JSONL records in bounded pages."""
from datetime import datetime
import json
import os
from pathlib import Path
import stat

import learning_extract
import session_sync


MAX_LINE = 1024 * 1024
PAGE_SIZE = 512


def _anchor(m, stream, offset):
    # Check the head and the bytes immediately before the checkpoint. A full
    # hash would rescan hundreds of MiB after every append.
    stream.seek(0)
    head = stream.read(min(4096, offset))
    stream.seek(max(len(head), offset - 4096))
    return m.digest(head + stream.read(offset - stream.tell()))


def _resume(m, stream, info, session, cursor):
    if not isinstance(cursor, dict):
        return 0
    offset = cursor.get("offset")
    if (type(offset) is not int or not 0 < offset <= info.st_size
            or cursor.get("session") != session
            or cursor.get("file") != [info.st_dev, info.st_ino]
            or (cursor.get("size") == info.st_size and cursor.get("mtime") != info.st_mtime_ns)
            or cursor.get("anchor") != _anchor(m, stream, offset)):
        return 0
    return offset


def _recent(value, since):
    if not isinstance(value, str) or len(value) > 40:
        return False
    try:
        if value.endswith("Z"):  # Python 3.9 needs the numeric UTC offset.
            value = value[:-1] + "+00:00"
        stamp = datetime.fromisoformat(value)
        return stamp.tzinfo is not None and stamp.timestamp() >= since
    except (ValueError, OverflowError, OSError):
        return False


def _belongs(m, root, directory):
    # Different paths may encode to the same Claude folder. Check the source
    # directory as well and reject nested checkouts of other repositories.
    if not isinstance(directory, str) or not Path(directory).is_absolute():
        return False
    try:
        cwd = Path(directory).resolve()
        if not m.within(cwd, root):
            return False
        while cwd != root:
            if (cwd / ".git").exists():
                return False
            cwd = cwd.parent
    except (RuntimeError, ValueError, OSError):
        return False
    return True


def scan(m, path, session, cursor=None, *, since=0, root=None):
    """Scan one snapshot, from a prior checkpoint or the beginning for backfill.

    Persist the returned cursor only after handling the candidates. Repeat
    while 'more' is true. An unterminated final record waits for a later scan.
    """
    path = m.safe_path(path)
    if path.name != session_sync.sid(session) + ".jsonl" or not path.is_file():
        raise m.SyncError("Expected a regular native session transcript")
    candidates = []
    skipped = 0
    more = False
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise m.SyncError("Expected a regular native session transcript")
        start = offset = _resume(m, stream, info, session, cursor)
        stream.seek(start)
        while offset < info.st_size:
            line = stream.readline(min(MAX_LINE + 1, info.st_size - offset))
            oversized = len(line) > MAX_LINE
            while line and not line.endswith(b"\n") and stream.tell() < info.st_size:
                line = stream.readline(min(MAX_LINE, info.st_size - stream.tell()))
            if not line.endswith(b"\n"):
                break
            row_start, offset = offset, stream.tell()
            if oversized:
                skipped += 1
                continue
            try:
                row = json.loads(line.decode("utf-8"))
            except (ValueError, RecursionError):
                skipped += 1
                continue
            if not isinstance(row, dict) or row.get("type") != "user":
                continue
            if row.get("sessionId") != session or (since and not _recent(row.get("timestamp"), since)):
                skipped += 1
                continue
            item = learning_extract.extract(m, row)
            if item is not None and root is not None:
                if "cwd" not in row:
                    item["explicit"] = False
                elif not _belongs(m, root, row["cwd"]):
                    skipped += 1
                    continue
            if item is not None:
                candidates.append(dict(item, session=session, offset=row_start))
                if len(candidates) == PAGE_SIZE:
                    more = offset < info.st_size
                    break
        scanned = stream.tell() - start
        checkpoint = {"session": session, "file": [info.st_dev, info.st_ino], "size": info.st_size,
                      "mtime": info.st_mtime_ns, "offset": offset, "anchor": _anchor(m, stream, offset)}
        after = path.lstat()
        if (not os.path.samestat(info, after) or after.st_size < info.st_size
                or (info.st_size == after.st_size and info.st_mtime_ns != after.st_mtime_ns)):
            raise m.SyncError("Session changed while scanning, retry later")
    return {"cursor": checkpoint, "candidates": candidates, "bytes_read": scanned,
            "skipped": skipped, "more": more}
