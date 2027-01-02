"""Opt-in decision capture. Only reviewed or explicit decisions become Markdown."""
import argparse
import contextlib
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

import learning_extract
import learning_scan
import session_sync


def register(sub):
    actions = sub.add_parser("learning", help="Capture review decisions locally").add_subparsers(
        dest="action", required=True)
    for verb in ("enable", "disable", "status", "list", "history", "approve", "approve-all", "reject", "sync", "backfill"):
        cmd = actions.add_parser(verb)
        cmd.add_argument("--cwd", default=os.getcwd())
        if verb == "enable":
            cmd.add_argument("--authorize-all", action="store_true", help="All authorized memory projects")
            mode = cmd.add_mutually_exclusive_group()
            mode.add_argument("--review-only", action="store_true", help="Hold all decisions for review")
            mode.add_argument("--auto-global", action="store_true", help="Also publish explicit authorized global decisions")
        if verb in ("approve", "reject"):
            cmd.add_argument("id")
        if verb == "approve":
            cmd.add_argument("--replace", metavar="OLD_ID")
        if verb in ("list", "approve-all"):
            cmd.add_argument("--all", action="store_true", help="All authorized projects with learning enabled")
        if verb == "approve-all":
            cmd.add_argument("--dry-run", action="store_true", help="Preview explicit decisions locally without writes")
        if verb == "backfill":
            cmd.add_argument("--dry-run", action="store_true")
            source = cmd.add_mutually_exclusive_group()
            source.add_argument("--session", metavar="UUID")
            source.add_argument("--all", action="store_true", help="Scan all eligible checkouts")


def profile(m, cfg):
    return m.digest((cfg["destination_id"] + "\0" + str(m.config_dir())).encode())


def policy(m, cfg, ident):
    prefs = cfg.get("learning", {})
    if prefs.get("profile") == profile(m, cfg):
        return prefs.get("projects", {}).get(ident, prefs.get("default"))


def configure(m, args):
    with m.locked(120):
        cfg = m.read_json(m.CONFIG)
        if args.action == "disable":
            cfg.pop("learning", None)
            m.save_json(m.CONFIG, cfg)
            return {"enabled": False}
        root, ident = m.project(args.cwd, cfg)
        m.safe_path(m.native_memory(root))
        prefs = cfg.get("learning", {})
        if prefs.get("profile") != profile(m, cfg) or args.authorize_all:
            prefs = {"profile": profile(m, cfg), "projects": {}}
        old = policy(m, cfg, ident) or {}
        opts = {"since": time.time(), "auto_global": args.auto_global, "review_only": args.review_only}
        # Repeating the same grant must not drop turns missed while offline.
        if args.authorize_all:
            previous = cfg.get("learning", {})
            # Removing even one review-only override creates a fresh consent boundary.
            old = previous.get("default", {}) if old and not previous.get("projects") else {}
        if all(old.get(k) == opts[k] for k in ("auto_global", "review_only")):
            opts["since"] = old["since"]
        if args.authorize_all:
            prefs["default"] = opts
        else:
            prefs["projects"][ident] = opts
        cfg["learning"] = prefs
        m.save_json(m.CONFIG, cfg)
        return dict(opts, project=ident, enabled=True, all_authorized_projects=args.authorize_all,
                    storage="Accepted decisions sync as plaintext Markdown")


def identifier(m, item):
    key = [item["scope"], item["topic"], item["text"].casefold().rstrip(".!")]
    return m.digest(json.dumps(key).encode())[:16]


def filename(item):
    prefix = "fn-learned-" if item["scope"] == "global" else "review-"
    return prefix + item["topic"] + ".md"


def render(m, item):
    # Do not render any unvalidated transcript metadata or local filesystem paths.
    if (not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,47}", item["topic"])
            or item["scope"] not in ("project", "global")
            or not learning_extract.safe_text(m, item["text"])
            or any(v and not learning_extract.safe_text(m, v) for v in (item["reason"], item["reference"]))
            or not re.fullmatch(r"(?:[0-9]{4}-[0-9]{2}-[0-9]{2})?", item["date"])
            or identifier(m, item) != item["id"]):
        raise m.SyncError("Invalid decision data")
    session = session_sync.sid(item["session"])
    lines = []
    if item["scope"] == "project":
        lines.extend(["---", "name: review-" + item["topic"],
                      "description: Review decision on " + item["topic"], "type: project", "---", ""])
    lines.extend(["# Review decision on " + item["topic"], "", item["text"], ""])
    for name, field in (("Why", "reason"), ("Reference", "reference"), ("Date", "date")):
        if item[field]:
            lines.append("- " + name + " — " + item[field])
    lines.extend(["- Claude session — " + session, "", ""])
    body = "\n".join(lines).encode()
    return body + ("<!-- memory-sync decision " + item["id"] + " " + m.digest(body) + " -->\n").encode()


def existing_id(m, data):
    if data is not None:
        marker = re.search(rb"<!-- memory-sync decision ([a-f0-9]{16}) ([a-f0-9]{64}) -->\n\Z", data)
        if marker and m.digest(data[:marker.start()]) == marker[2].decode():
            return marker[1].decode()
    return None


def read_note(m, path):
    m.safe_path(path)
    if not path.exists():
        return None
    if not path.is_file() or path.stat().st_size > m.MAX_FILE:
        raise m.SyncError("Unsafe memory file")
    data = path.read_bytes()
    data.decode("utf-8")
    if len(data) > m.MAX_FILE or m.SECRET.search(data):
        raise m.SyncError("Unsafe memory content")
    return data


def authorized(m, cfg, item):
    if item["scope"] == "project":
        return True
    return m.rule_authorized(cfg, filename(item))


def hold(item, why, previous=None):
    item.update(status="pending", hold=why, replaces=previous)


def extend_index(before, name, topic):
    after = before or b""
    if ("(" + name + ")").encode() not in after:
        link = "- [Review decision on " + topic + "](" + name + ")\n"
        after += (b"\n" if after and not after.endswith(b"\n") else b"") + link.encode()
        if len(after) > 25000 or len(after.splitlines()) > 200:
            return None
    return after


def apply(m, cfg, root, ledger, item, replace=None):
    """Run under the Git lock after reconciliation. Never guess at file ownership."""
    content = render(m, item)
    if not authorized(m, cfg, item):
        return hold(item, "Rule authorization required for " + filename(item))
    project = item["scope"] == "project"
    folder = m.native_memory(root) if project else m.config_dir() / "rules"
    dest = m.safe_path(folder, filename(item))
    old = read_note(m, dest)
    prior = existing_id(m, old)
    if old is not None and not prior:
        return hold(item, "Existing file is unmanaged or manually edited")
    if prior != item["id"] and replace != prior:
        return hold(item, "Review the current decision before replacement", prior)
    if replace and replace != prior:
        return hold(item, "Replacement target changed", prior)
    if project:
        index = m.safe_path(folder, "MEMORY.md")
        before = read_note(m, index)
        after = extend_index(before, dest.name, item["topic"])
        if after is None:
            return hold(item, "Review the full memory index before adding a link")
    if read_note(m, dest) != old or (project and read_note(m, index) != before):
        return hold(item, "Concurrent memory edit")
    if item["id"] != prior:
        if old is not None:
            m.backup(m.safe_path(m.DATA, "learning/backups/" + m.digest(old) + ".md"), old)
        m.atomic(dest, content)
    if project and before != after:
        if read_note(m, index) != before:
            return hold(item, "Concurrent index edit, check the new note")
        m.atomic(index, after)
    if prior and prior != item["id"] and prior in ledger:
        ledger[prior].update(status="superseded", superseded_by=item["id"])
    item.update(status="accepted", hold=None, replaces=prior if prior != item["id"] else None)


def location(m, cfg, ident):
    return m.safe_path(m.DATA, "learning/" + profile(m, cfg) + "/" + m.digest(ident.encode()))


@contextlib.contextmanager
def serial(m, directory, readonly):
    # Separate from the plugin Git lock. A long backfill cannot block regular hooks.
    if readonly:
        yield
        return
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with m.safe_path(directory, "scan.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def collect(m, root, opts, state, args, event=None):
    history = args.action == "backfill"
    if event:
        sid = session_sync.sid(event["session_id"])
        files = [(sid, None, session_sync.hook_transcript_path(m, root, sid, event))]
    elif history and args.session:
        sid = session_sync.sid(args.session)
        files = [(sid, None, session_sync.native_path(m, root, sid))]
    else:
        files = session_sync.local_sessions(m, root)
    stats = dict(sessions=len(files), bytes_read=0, skipped=0, added=0, duplicates=0, failed=0)
    records = state["records"]
    for sid, _, path in files:
        if path is None:
            stats["failed"] += 1
            continue
        key = m.digest(str(path).encode())
        cursor = None if history else state["cursors"].get(key)
        while True:
            try:
                page = learning_scan.scan(m, path, sid, cursor, root=root,
                                          since=0 if history else opts["since"])
            except (m.SyncError, OSError, ValueError):
                stats["failed"] += 1
                break
            stats["bytes_read"] += page["bytes_read"]
            stats["skipped"] += page["skipped"]
            for item in page["candidates"]:
                token = identifier(m, item)
                if token in records:
                    stats["duplicates"] += 1
                    continue
                auto = (not history and item["explicit"] and not opts["review_only"]
                        and (item["scope"] == "project" or opts["auto_global"]))
                item.update(id=token, status="ready" if auto else "pending",
                            origin="backfill" if history else "live", activation=opts["since"])
                records[token] = item
                stats["added"] += 1
            cursor = page["cursor"]
            if not history:
                state["cursors"][key] = cursor
            if not page["more"]:
                break
    return stats


def synchronize(m, root, scopes):
    result = {}
    if "project" in scopes:
        result["project"] = m.sync(root, wait=120)
    if "global" in scopes:
        result["global"] = m.sync(None, global_only=True, wait=120)["global"]
    if any(r["conflicts"] for r in result.values()):
        raise m.SyncError("Resolve Markdown conflicts, then retry learning sync or approval")
    return result


def recheck(m, root, ident, opts):
    cfg = m.read_json(m.CONFIG)
    if m.project(root, cfg) != (root, ident) or policy(m, cfg, ident) != opts:
        raise m.SyncError("Learning authorization changed, retry from the project")
    m.safe_path(m.native_memory(root))
    return cfg


def publish(m, root, ident, opts, path, state, args, manual_sync):
    records = state["records"]
    approve = args.action == "approve"
    batch = [records[args.id]] if approve else [r for r in records.values() if r["status"] == "ready"]
    cfg = recheck(m, root, ident, opts)
    scopes = set()
    for item in batch:
        if not approve and item["activation"] != opts["since"]:
            hold(item, "Review after learning settings changed")
        elif not authorized(m, cfg, item):
            hold(item, "Rule authorization required for " + filename(item))
        else:
            scopes.add(item["scope"])
    # A network failure leaves ready items and cursors together on disk.
    m.save_json(path, state)
    if manual_sync:
        scopes.add("project")
        if m.rules_enabled(cfg):
            scopes.add("global")
    result = synchronize(m, root, scopes)
    changed = set()
    with m.locked(120):
        cfg = recheck(m, root, ident, opts)
        for item in batch:
            if item["scope"] not in scopes or (not approve and item["status"] != "ready"):
                continue
            apply(m, cfg, root, records, item, args.replace if approve else None)
            if item["status"] == "accepted":
                changed.add(item["scope"])
        m.save_json(path, state)
    result.update(synchronize(m, root, changed))
    if approve and batch[0]["status"] != "accepted":
        raise m.SyncError(batch[0]["hold"] + ". Inspect learning list and retry.")
    return result


def counts(records):
    return {key: sum(r["status"] == key for r in records.values())
            for key in ("ready", "pending", "accepted", "superseded", "rejected")}


def run(m, args, cwd, event=None):
    cfg = m.read_json(m.CONFIG)
    root, ident = m.project(cwd, cfg)
    opts = policy(m, cfg, ident)
    action = args.action
    readonly = action in ("status", "list", "history") or getattr(args, "dry_run", False)
    if not opts and action not in ("status", "list", "history"):
        raise m.SyncError("Learning disabled for this project. Run memory-sync learning enable first.")
    directory = location(m, cfg, ident)
    path = m.safe_path(directory, "decisions.json")
    with serial(m, directory, readonly):
        state = m.read_json(path) if path.exists() else {"records": {}, "cursors": {}}
        records = state["records"]
        if action == "status":
            prefs = cfg.get("learning", {})
            return dict(opts or {}, enabled=bool(opts), project=ident,
                        all_authorized_projects=bool(opts and prefs.get("default")), **counts(records))
        if action in ("list", "history"):
            return sorted((r for r in records.values() if action == "history" or r["status"] in ("pending", "ready")),
                          key=lambda r: (r["date"], r["session"], r["offset"]))
        recheck(m, root, ident, opts)
        if action in ("approve", "reject"):
            if args.id not in records or records[args.id]["status"] not in ("pending", "ready"):
                raise m.SyncError("Unknown or already reviewed decision ID")
            if action == "reject":
                records[args.id]["status"] = "rejected"
                m.save_json(path, state)
            else:
                publish(m, root, ident, opts, path, state, args, False)
            return records[args.id]
        stats = collect(m, root, opts, state, args, event)
        if not readonly:
            recheck(m, root, ident, opts)
            m.save_json(path, state)
        # The unified command has already reconciled existing Markdown.
        # As in a hook, only publish scopes with newly actionable decisions.
        manual = action == "sync" and not event
        if manual or (action in ("sync", "catch-up") and any(r["status"] == "ready" for r in records.values())):
            stats["sync"] = publish(m, root, ident, opts, path, state, args, manual)
        return dict(stats, project=ident, dry_run=readonly, **counts(records))


def backfill_all(m, args):
    cfg = m.read_json(m.CONFIG)
    m.project(args.cwd, cfg)
    from types import SimpleNamespace
    batch = m.unified_sync.Batch(m, SimpleNamespace(memory_only=True, dry_run=True))
    batch.discover()
    if batch.errors or batch.cfg != cfg:
        raise m.SyncError("Incomplete discovery. Check roots and ambiguous Claude project folders.")
    results = []
    for root, row in batch.rows.items():
        ident = row["project"]
        if not policy(m, cfg, ident):
            continue
        try:
            results.append(run(m, args, root))
        except (m.SyncError, session_sync.SessionError, OSError, ValueError, KeyError) as exc:
            results.append(dict(project=ident, failed=1, error=type(exc).__name__))
    if not results:
        raise m.SyncError("No eligible checkouts. Enable learning in the relevant projects first.")
    return dict(projects=results, added=sum(r.get("added", 0) for r in results),
                failed=sum(r["failed"] for r in results))


def command(m, args):
    if args.action == "approve-all" or (args.action == "list" and getattr(args, "all", False)):
        import learning_batch
        return learning_batch.command(m, args)
    if args.action in ("enable", "disable"):
        result = configure(m, args)
    elif args.action == "backfill" and args.all:
        result = backfill_all(m, args)
    else:
        result = run(m, args, args.cwd)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    if isinstance(result, dict) and result.get("failed"):
        return 3
    return 0


def start(m, event):
    """The detached process receives only the locator, never a transcript or prompt."""
    if not m.CONFIG.is_file() or not m.read_json(m.CONFIG).get("learning"):
        return
    locator = {k: event[k] for k in ("cwd", "session_id", "transcript_path")}
    session_sync.sid(locator["session_id"])
    if any(not isinstance(locator[k], str) or not Path(locator[k]).is_absolute()
           for k in ("cwd", "transcript_path")):
        return
    env = dict(os.environ, CLAUDE_MEMORY_SYNC_HOME=str(m.DATA), CLAUDE_CONFIG_DIR=str(m.config_dir()),
               MEMORY_SYNC_LEARNING_EVENT=json.dumps(locator))
    subprocess.Popen([sys.executable, "-B", str(Path(__file__).resolve()), "--worker"],
                     cwd=m.DATA, env=env, start_new_session=True, close_fds=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def worker(m, event):
    try:
        cfg = m.read_json(m.CONFIG)
        root, ident = m.project(event["cwd"], cfg)
        if policy(m, cfg, ident):
            stats = run(m, argparse.Namespace(action="sync"), root, event)
            if stats["failed"]:
                m.log("Learning scan incomplete. Retry learning sync.")
    except Exception as exc:
        m.log("Learning deferred: " + type(exc).__name__ + ". Check learning list and retry learning sync.")


if __name__ == "__main__" and sys.argv[1:] == ["--worker"]:
    import memory_sync
    worker(memory_sync, json.loads(os.environ.pop("MEMORY_SYNC_LEARNING_EVENT")))
