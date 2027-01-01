"""Review local learning ledgers and publish only the selected Markdown paths."""
from collections import defaultdict
from contextlib import ExitStack
import json
from pathlib import Path
from types import SimpleNamespace

import learning
import session_sync
import unified_sync


class Hold(Exception):
    """A decision needs individual review. Other topics may still be approved."""


def projects(m, args, cfg):
    if not args.all:
        root, ident = m.project(args.cwd, cfg)
        if not learning.policy(m, cfg, ident):
            raise m.SyncError("Learning disabled for this project")
        return {ident: root}
    # Reuse discovery, including the ambiguous-folder guard. No queue access,
    # session inventory, network or Markdown sync occurs during discovery.
    batch = unified_sync.Batch(m, SimpleNamespace(memory_only=True, dry_run=True))
    batch.discover()
    if batch.errors or batch.cfg != cfg:
        raise m.SyncError("Incomplete discovery. Check roots and ambiguous Claude project folders.")
    result = {}
    for root, row in batch.rows.items():
        if learning.policy(m, cfg, row["project"]):
            result.setdefault(row["project"], root)  # One ledger per canonical origin.
    return result


def pending(state):
    return sorted((item for item in state["records"].values() if item["status"] in ("ready", "pending")),
                  key=lambda item: (item["date"], item["session"], item["offset"], item["id"]))


def ledgers(m, cfg, roots, locks=None):
    # Acquire scan locks in stable order, before the shared Git lock, as in
    # learning.run(). Lock only projects that have work, then reread the file.
    result = {}
    for ident in sorted(roots):
        directory = learning.location(m, cfg, ident)
        path = m.safe_path(directory, "decisions.json")
        if not path.exists():
            continue
        state = m.read_json(path)
        if locks is not None and pending(state):
            locks.enter_context(learning.serial(m, directory, False))
            state = m.read_json(path)
        if any(token != item.get("id") for token, item in state["records"].items()):
            raise m.SyncError("Invalid learning ledger. Review local state.")
        if pending(state):
            result[ident] = (path, state)
    return result


def check(m, cfg, roots, ledgers):
    if m.read_json(m.CONFIG) != cfg:
        raise m.SyncError("Permissions changed during review. Run the preview again.")
    for ident in ledgers:
        learning.recheck(m, roots[ident], ident, learning.policy(m, cfg, ident))


class Plan:
    """Simulate all decisions in order, including cumulative memory index limits."""
    def __init__(self, m, cfg):
        self.m = m
        self.cfg = cfg
        self.repo = m.safe_path(Path(cfg["clone"]))
        self.before = {}
        self.writes = {}
        self.bases = {}
        self.updates = defaultdict(dict)
        self.folders = {}

    def folders_for(self, root, ident, scope):
        m = self.m
        key = ident if scope == "project" else None
        if key not in self.folders:
            if key:
                local = m.safe_path(m.native_memory(root))
                remote = self.repo / "projects" / ident / "memory"
                state = m.DATA / "state" / (m.digest((ident + "\0" + str(local)).encode()) + ".json")
            else:
                local = m.config_dir() / "rules"
                remote = self.repo / "global/rules"
                state = m.global_state(self.cfg)
            if m.within(local, self.repo) or m.within(self.repo, local):
                raise m.SyncError("Keep native Claude data separate from the private clone")
            m.safe_path(state)
            self.bases[state] = m.read_json(state) if state.exists() else {}
            self.folders[key] = (local, remote, state)
        return self.folders[key]

    def read(self, path):
        if path in self.writes:
            return self.writes[path]
        if path not in self.before:
            self.m.safe_path(path)
            if path.parent.is_dir() and any(p.name.casefold() == path.name.casefold() and p.name != path.name
                                            for p in path.parent.iterdir()):
                raise Hold("Filename case collision")
            self.before[path] = learning.read_note(self.m, path)
        return self.before[path]

    def pair(self, folders, name):
        local, remote, state = folders
        a, b = self.read(local / name), self.read(remote / name)
        # After a failed push the clone can have appended links while the
        # native index is still at the last confirmed baseline. Preserve both.
        if (name == "MEMORY.md" and a is not None and b is not None and b.startswith(a)
                and self.m.digest(a) == self.bases[state].get(name)):
            return b
        # Batch approval must never resolve a deletion or choose between edits.
        if a != b and ((a is not None and b is not None) or self.bases[state].get(name) is not None):
            raise Hold("Copies differ. Sync and review this file first")
        if a is None and b is None and self.bases[state].get(name) is not None:
            raise Hold("Previously tracked file missing. Review manually")
        return a if a is not None else b

    def add(self, root, ident, item):
        m = self.m
        if item.get("explicit") is not True:
            raise Hold("Uncertain decision. Review individually")
        if item.get("replaces"):
            raise Hold("Replacement requires individual approval")
        content = learning.render(m, item)
        if not learning.authorized(m, self.cfg, item):
            raise Hold("Global rule is not authorized")
        folders = self.folders_for(root, ident, item["scope"])
        local, remote, state = folders
        name = learning.filename(item)
        old = self.pair(folders, name)
        if old is not None:
            previous = learning.existing_id(m, old)
            if previous != item["id"]:
                raise Hold("Existing decision or manually managed file")
            if self.read(local / name) is None and old != content:
                raise Hold("Review the existing remote copy first")
            content = old
        changes = {name: content}
        if item["scope"] == "project":
            index = learning.extend_index(self.pair(folders, "MEMORY.md"), name, item["topic"])
            if index is None:
                raise Hold("Memory index full")
            changes["MEMORY.md"] = index
        for filename, data in changes.items():
            self.writes[local / filename] = self.writes[remote / filename] = data
            self.updates[state][filename] = m.digest(data)

    def write(self, path, content):
        m = self.m
        if learning.read_note(m, path) != self.before[path]:
            raise m.SyncError("Concurrent edit. Review the decision files and retry.")
        if content == self.before[path]:
            return
        if self.before[path] is not None:
            dest = m.safe_path(m.DATA, "learning/backups/" + m.digest(self.before[path]) + ".md")
            m.backup(dest, self.before[path])
        m.atomic(path, content)

    def publish(self, roots, states):
        m, repo = self.m, self.repo
        paths = {p.relative_to(repo).as_posix(): p for p in self.writes if m.within(p, repo)}
        # A previous push failure is retryable, but this command should not send
        # unrelated commits, unreviewed rules, or session data.
        queued = m.git(repo, "log", "-m", "--no-renames", "--no-show-signature", "--format=",
                       "--name-only", "-z", "FETCH_HEAD..HEAD").stdout
        if (set(queued.split("\0")) - {""}) - set(paths):
            raise m.SyncError("Other unpublished commits found. Review the private clone before retrying.")
        check(m, self.cfg, roots, states)
        for path in self.writes:
            if learning.read_note(m, path) != self.before[path]:
                raise m.SyncError("Concurrent edit. Run the preview again.")
        for path in paths.values():
            self.write(path, self.writes[path])
        m.commit_scope(repo, sorted(paths), "memory: approve reviewed decisions")
        check(m, self.cfg, roots, states)
        m.push(repo, self.cfg, timeout=session_sync.TRANSFER_TIMEOUT)
        # A failed push leaves the ledger pending. Local state follows delivery.
        for path, content in self.writes.items():
            if not m.within(path, repo):
                self.write(path, content)
        for path, changes in self.updates.items():
            m.save_json(path, {**self.bases[path], **changes})


def evaluate(m, plan, roots, states, items):
    groups = defaultdict(set)
    rows = []
    for ident, (_, state) in states.items():
        for item in pending(state):
            key = (ident if item["scope"] == "project" else None, item["topic"])
            groups[key].add(item["id"])
            rows.append((ident, item, key))
    for ident, item, key in rows:
        result = dict(project=ident, checkout=str(roots[ident]), id=item["id"],
                      scope=item["scope"], topic=item["topic"], status="eligible")
        try:
            if len(groups[key]) > 1:
                raise Hold("Different decisions for the same topic")
            plan.add(roots[ident], ident, item)
        except (Hold, m.SyncError, session_sync.SessionError) as exc:
            result.update(status="held", hold=str(exc))
        items.append(result)


def approve(m, args, cfg):
    items, errors, roots = [], [], {}
    try:
        roots = projects(m, args, cfg)
        with ExitStack() as locks:
            states = ledgers(m, cfg, roots, None if args.dry_run else locks)
            plan = Plan(m, cfg)
            if states and not args.dry_run:
                locks.enter_context(m.locked(120))
                check(m, cfg, roots, states)
                m.prepare(plan.repo, cfg, timeout=session_sync.TRANSFER_TIMEOUT)
            evaluate(m, plan, roots, states, items)
            if not args.dry_run and items:
                if plan.writes:
                    plan.publish(roots, states)
                for result in items:
                    record = states[result["project"]][1]["records"][result["id"]]
                    if result["status"] == "held":
                        learning.hold(record, result["hold"], record.get("replaces"))
                    else:
                        record.update(status="accepted", hold=None, replaces=None)
                for path, state in states.values():
                    m.save_json(path, state)
                for result in items:
                    if result["status"] == "eligible":
                        result["status"] = "approved"
    except (m.SyncError, session_sync.SessionError, OSError, ValueError, KeyError, TypeError) as exc:
        errors.append(unified_sync._failure(m, exc))
    held = sum(i["status"] == "held" for i in items)
    summary = dict(projects=len(roots), candidates=len(items), eligible=len(items) - held,
                   approved=sum(i["status"] == "approved" for i in items), held=held, errors=len(errors))
    return dict(ok=not errors, dry_run=args.dry_run, summary=summary, items=items, errors=errors)


def command(m, args):
    cfg = m.read_json(m.CONFIG)
    if args.action == "list":
        roots = projects(m, args, cfg)
        states = ledgers(m, cfg, roots)
        result = [dict(item, project=ident, checkout=str(roots[ident]))
                  for ident, (_, state) in states.items() for item in pending(state)]
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    result = approve(m, args, cfg)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if result["ok"] else 3
