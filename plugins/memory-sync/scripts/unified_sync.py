"""One explicit, foreground sync of the current profile's authorized scopes."""
import json
import sys
import time
from collections import defaultdict
from pathlib import Path
from types import SimpleNamespace

import learning
import project_identity
import session_queue as queue
import session_sync as sessions


def _failure(m, exc):
    # Never return subprocess output, local paths, keys, or transcript text.
    return str(exc) if isinstance(exc, (m.SyncError, sessions.SessionError)) else type(exc).__name__


def _jobs(m, cfg):
    if not cfg.get("sessions", {}).get("enabled") or not (m.DATA / "queue").is_dir():
        return []
    with queue.guard(m) as directory:
        return [job for job in queue.read_jobs(m, directory)
                if job["config_dir"] == str(m.config_dir()) and queue.eligible(cfg, job)]


def _check_retry(m, repo, projects, memory_only, planned):
    """A push would also publish commits left behind by a previous failed transfer."""
    paths = m.git(repo, "log", "-m", "--no-renames", "--no-show-signature", "--format=",
                  "--name-only", "-z", "FETCH_HEAD..HEAD").stdout
    retry = set()
    for name in set(paths.split("\0")) - {""}:
        if name.startswith("projects/") and any(name.startswith(f"projects/{p}/memory/") for p in projects):
            continue
        if not memory_only and name.startswith("global/rules/"):
            continue
        if not memory_only and name.startswith("sessions/"):
            components = name.split("/")
            tail = 3 if components[-2].endswith(".parts") else 2
            if len(components) > tail + 1:
                key = ("/".join(components[1:-tail]), components[-tail])
                if key in planned:
                    retry.add(key)
                    continue
        raise m.SyncError("Unpublished commits outside this sync. Review the private clone before retrying.")
    return retry


def session_plan(m, cfg, roots, jobs=()):
    """Assign each project's snapshot to exactly one checkout before any uploads."""
    plan = {root: dict(local=[], shared=0, ambiguous=0, jobs={}) for root in roots}
    errors = {}
    sources = defaultdict(list)
    for root, ident in roots.items():
        try:
            sessions.authorize(cfg, ident)
            for sid, info, path in sessions.local_sessions(m, root):
                sources[ident, sid].append((root, info, path))
        except (m.SyncError, sessions.SessionError, OSError, ValueError, KeyError) as exc:
            errors[root] = _failure(m, exc)
    queued = {(j["root"], j["project"], j["session"]): j for j in jobs}
    for (ident, sid), entries in sources.items():
        paths = {path for _, _, path in entries}
        if None in paths or len(paths) != 1:
            # Never let another checkout publish one side of an ambiguous ID.
            plan[entries[0][0]]["ambiguous"] += 1
            continue
        owner, info, path = min(entries, key=lambda e: (e[2].parent.name != m.slug(e[0]), e[0]))
        group = plan[owner]
        group["local"].append((sid, info, path))
        for root, _, _ in entries:
            if root != owner:
                plan[root]["shared"] += 1
            job = queued.get((str(root), ident, sid))
            if job:
                group["jobs"].setdefault(sid, []).append(job)
    for group in plan.values():
        group["local"].sort(key=lambda entry: (entry[1].st_mtime_ns, entry[0]))
    return plan, errors


class Batch:
    def __init__(self, m, args):
        self.m = m
        self.cfg = m.read_json(m.CONFIG)
        self.repo = Path(self.cfg["clone"]).resolve()
        self.dry = args.dry_run
        self.memory_only = args.memory_only
        self.rows = {}
        self.plan = {}
        self.retried = defaultdict(set)
        self.published = defaultdict(set)
        self.deferred = set()
        self.rules = {"enabled": not self.memory_only and m.rules_enabled(self.cfg)}
        self.skipped_details = []
        self.skipped = 0
        self.errors = []
        self.remote = None
        self.exceptions = (m.SyncError, sessions.SessionError, OSError, ValueError, KeyError, TypeError)

    def error(self, scope, exc, project=None, checkout=None):
        detail = {"scope": scope, "error": _failure(self.m, exc)}
        if project:
            detail["project"] = project
        if checkout:
            detail["checkout"] = str(checkout)
        self.errors.append(detail)
        return detail["error"]

    def check(self, root=None, ident=None):
        m = self.m
        if m.read_json(m.CONFIG) != self.cfg:
            raise m.SyncError("Configuration changed during sync-all. Retry with current permissions.")
        if root is not None and m.project(root, self.cfg) != (root, ident):
            raise m.SyncError("Checkout identity changed during sync-all")

    def skip(self, root, reason):
        self.skipped += 1
        self.skipped_details.append(dict(checkout=str(root), reason=reason))

    def discover(self):
        m, cfg = self.m, self.cfg
        roots = []
        for entry in cfg["roots"]:
            root = Path(entry).expanduser().resolve()
            if root.is_dir():
                roots.append(root)
            else:
                self.error("discovery", m.SyncError("Configured root unavailable. Check memory-sync status."), checkout=root)

        def unreadable(exc):
            self.error("discovery", m.SyncError("Cannot scan directory. Check local permissions."),
                       checkout=exc.filename)

        candidates = set(m.discover(roots, exclude=self.repo, onerror=unreadable))
        # Claude's path encoding is lossy. Include excluded and unconfigured
        # siblings in this check so their data cannot cross a grant boundary.
        owners = {}
        ambiguous = set()
        for root in candidates:
            slug = m.slug(root)
            if sys.platform == "darwin":
                slug = slug.casefold()
            previous = owners.setdefault(slug, root)
            if previous != root:
                ambiguous.update((root, previous))
        for root in sorted(candidates):
            try:
                actual, main = project_identity.checkout(m, cfg, root)
                ident, remote = project_identity.identity(m, cfg, actual, main)
                project_identity.authorize(m, cfg, ident)
                if actual != root:
                    raise m.SyncError("Unexpected checkout root")
            except (m.SyncError, ValueError, OSError) as exc:
                self.skip(root, _failure(m, exc))
                continue
            try:
                if main not in candidates:
                    raise m.SyncError("Main checkout is outside discovery or has a different identity.")
                if root in ambiguous or main in ambiguous:
                    raise m.SyncError("Ambiguous Claude project folder. Check colliding checkout paths.")
            except (m.SyncError, ValueError, OSError) as exc:
                self.skip(root, self.error("discovery", exc, ident, root))
                continue
            settings = cfg.get("sessions", {})
            share = bool(not self.memory_only and settings.get("enabled") and
                         (settings.get("all_authorized_projects") or ident in settings.get("allowed", [])))
            learn = bool(not self.memory_only and learning.policy(m, cfg, ident))
            self.rows[root] = dict(project=ident, checkout=str(root), remote=remote, memory={},
                                   sessions={"enabled": share},
                                   learning={"enabled": learn})

    def markdown(self):
        """One pull and push for existing notes and rules, even with many checkouts."""
        m, cfg, repo = self.m, self.cfg, self.repo
        if not self.rows and not self.rules["enabled"]:
            return
        with m.locked(m.RULE_CLI_WAIT):
            self.check()
            if not self.dry:
                m.prepare(repo, cfg, timeout=sessions.TRANSFER_TIMEOUT)
                planned = {(self.rows[p]["project"], sid): p for p, group in self.plan.items()
                           for sid, _, _ in group["local"]}
                retry = _check_retry(m, repo, {row["project"] for row in self.rows.values()},
                                     self.memory_only, planned)
            if self.rules["enabled"]:
                try:
                    if self.dry:
                        names = m.rule_scope(cfg, repo / "global/rules", m.global_state(cfg))
                        self.rules["local"] = len(m.rules_tree(m.config_dir() / "rules", names))
                    else:
                        self.rules.update(m.global_scope(repo, cfg))
                except self.exceptions as exc:
                    self.rules["error"] = self.error("rules", exc)
            memory_seen = set()
            for root, row in self.rows.items():
                ident = row["project"]
                try:
                    self.check(root, ident)
                    local = m.native_memory(root)
                    if (ident, local) in memory_seen:
                        row["memory"].update(shared=True, local=0)
                        continue
                    memory_seen.add((ident, local))
                    if self.dry:
                        row["memory"]["local"] = len(m.tree(local))
                    else:
                        result = m.project_memory_scope(repo, ident, local)
                        row["memory"].update(changes=result.get("changes", 0), imported=result.get("imported", False),
                                             conflicts=result.get("conflicts", []))
                except self.exceptions as exc:
                    row["memory"]["error"] = self.error("memory", exc, ident, root)
            if not self.dry:
                self.check()
                if m.git(repo, "status", "--porcelain").stdout.strip():
                    raise m.SyncError("Private clone has uncommitted changes. Inspect it before retrying.")
                m.push(repo, cfg, timeout=sessions.TRANSFER_TIMEOUT)
                for key in retry:
                    self.retried[planned[key]].add(key[1])
                # This exact commit is known to have reached the server. Never
                # treat a later unpushed HEAD as a confirmed session inventory.
                self.remote = m.git(repo, "rev-parse", "HEAD").stdout.strip()

    def plan_sessions(self):
        roots = {p: r["project"] for p, r in self.rows.items() if r["sessions"]["enabled"]}
        self.plan, errors = session_plan(self.m, self.cfg, roots, _jobs(self.m, self.cfg))
        for root, group in self.plan.items():
            row = self.rows[root]
            report = row["sessions"]
            report.update(local=len(group["local"]), deferred=0, shared=group["shared"], ambiguous=group["ambiguous"])
            if root in errors or group["ambiguous"]:
                message = errors.get(root, "Ambiguous session ID across transcripts. Inspect the project's checkouts.")
                report["error"] = self.error("sessions", self.m.SyncError(message), row["project"], root)

    def transcripts(self, root, row):
        m, cfg, repo = self.m, self.cfg, self.repo
        ident, report = row["project"], row["sessions"]
        with m.locked(m.RULE_CLI_WAIT):
            self.check(root, ident)
            sessions.authorize(cfg, ident)
            group = self.plan[root]
            local = group["local"]
            if not local:
                if not report.get("error"):
                    report.update(new=0, updated=0, synced=0, unknown=0, pending=0, uploaded=0)
                return
            selection = {sid: path for sid, _, path in local}
            local = sessions.selected_sessions(m, root, selection)
            jobs = {sid: max(items, key=lambda j: j.get("stamp", [0, 0])[-1])
                    for sid, items in group["jobs"].items()}
            if self.remote is None:
                # Preview fetches at most once. Only Git metadata and the
                # existing, content-free comparison cache may be refreshed.
                m.verify_destination(repo, cfg)
                m.git(repo, "fetch", "--no-tags", "origin", cfg["branch"], timeout=sessions.TRANSFER_TIMEOUT)
                self.remote = m.git(repo, "rev-parse", "FETCH_HEAD").stdout.strip()
            remote = sessions.tracked_sessions(m, repo, ident, self.remote)
            confirmed = set()
            counts = sessions.inventory(m, cfg, repo, ident, local, remote, confirmed)
            keys = ("local", "new", "updated", "pending", "unknown", "synced")
            report.update({k: counts[k] for k in keys}, uploaded=0)
            if self.dry:
                if counts["unknown"]:
                    raise m.SyncError(counts["unknown_sessions"][0]["error"])
                return
            if counts["pending"]:
                # Use the single-project uploader's fresh comparison and checked
                # push, append-only validation, original queued revision and age.
                confirmed.clear()
                result = sessions.sync_all(m, cfg, repo, root, ident, False, jobs, confirmed,
                                           selection=selection, published=self.published[root])
                report.update({k: result[k] for k in keys}, uploaded=result["uploaded"], deferred=result["deferred"])
                for sid in result["deferred_sessions"]:
                    source = jobs.get(sid, {}).get("root", str(root))
                    self.deferred.add((source, ident, sid))
                    # The plan already proved all references name the same
                    # transcript. Keep just the selected durable continuation.
                    for other in group["jobs"].get(sid, []):
                        if other["root"] != source:
                            queue.finish(m, other)
                if result["failed"]:
                    report["failed"] = result["failed"]
                    for problem in dict.fromkeys(e["error"] for e in result["errors"]):
                        report["error"] = self.error("sessions", m.SyncError(problem), ident, root)
            for sid in confirmed.intersection(jobs):
                for job in group["jobs"][sid]:
                    queue.finish(m, job)  # Checks the job generation again.
            if (report["pending"] > report["deferred"] or report["unknown"]) and not report.get("failed"):
                problem = (counts["unknown_sessions"][0]["error"] if counts["unknown_sessions"]
                           else "Unconfirmed sessions remain. Inspect sessions status.")
                report["error"] = self.error("sessions", m.SyncError(problem), ident, root)

    def decisions(self, root, row):
        self.check(root, row["project"])
        args = SimpleNamespace(action="status" if self.dry else "catch-up")
        info = learning.run(self.m, args, root)
        report = row["learning"]
        report.update({k: info[k] for k in ("added", "ready", "pending", "failed") if k in info})
        if info.get("failed") or (not self.dry and info["ready"]):
            report["error"] = self.error("learning", self.m.SyncError("Learning incomplete. Inspect learning status."),
                                         row["project"], root)
        for scope, change in info.get("sync", {}).items():
            target = self.rules if scope == "global" else row["memory"]
            target["changes"] = target.get("changes", 0) + change["changes"]

    def remaining(self):
        jobs = _jobs(self.m, self.cfg) if not self.memory_only else []
        for root, row in self.rows.items():
            if row["sessions"]["enabled"]:
                row["sessions"]["queued"] = sum(j["root"] == str(root) and j["project"] == row["project"]
                                                for j in jobs)
        # A confirmed prefix can have a healthy background continuation.
        # Never hide unrelated, blocked or failed jobs in the same checkout.
        if not self.dry and any(j.get("blocked") or j.get("error") or
                                (j["root"], j["project"], j["session"]) not in self.deferred for j in jobs):
            self.error("queue", self.m.SyncError("Queued transfers remain. Inspect sessions status in the source checkout."))
        return len(jobs)

    def run(self):
        try:
            self.discover()
            if not self.memory_only:
                self.plan_sessions()
            self.markdown()
            if not self.memory_only:
                for root, row in self.rows.items():
                    for scope, process in (("sessions", self.transcripts), ("learning", self.decisions)):
                        if row[scope]["enabled"]:
                            try:
                                process(root, row)
                            except self.exceptions as exc:
                                row[scope]["error"] = self.error(scope, exc, row["project"], root)
        except self.exceptions as exc:
            self.error("batch", exc)
        try:
            queued = self.remaining()
        except self.exceptions as exc:
            queued = None
            self.error("queue", exc)
        # A retry and an append to the same session may both have reached Git.
        for root in self.retried.keys() | self.published.keys():
            report = self.rows[root]["sessions"]
            report.update(retried=len(self.retried[root]), uploaded=len(self.retried[root] | self.published[root]))
        rows = list(self.rows.values())
        # Multiple checkouts of one remote share a single decisions ledger.
        pending = {r["project"]: r["learning"]["pending"] for r in rows if "pending" in r["learning"]}
        unchecked = sum(1 for r in rows if r["sessions"]["enabled"] and
                        ("pending" not in r["sessions"] or r["sessions"].get("unknown") or r["sessions"].get("error")))
        summary = dict(projects=len(rows), skipped=self.skipped, sessions_unchecked=unchecked,
                       unique_projects=len({r["project"] for r in rows}),
                       sessions_local=sum(r["sessions"].get("local", 0) for r in rows),
                       sessions_shared=sum(r["sessions"].get("shared", 0) for r in rows),
                       sessions_ambiguous=sum(r["sessions"].get("ambiguous", 0) for r in rows),
                       memory_changes=sum(r["memory"].get("changes", 0) for r in rows),
                       rule_changes=self.rules.get("changes", 0),
                       sessions_uploaded=sum(r["sessions"].get("uploaded", 0) for r in rows),
                       sessions_deferred=len(self.deferred),
                       sessions_pending=sum(r["sessions"].get("pending", 0) for r in rows),
                       queued=queued, learning_pending=sum(pending.values()),
                       conflicts=len(self.rules.get("conflicts", [])) +
                       sum(len(r["memory"].get("conflicts", [])) for r in rows),
                       errors=len(self.errors))
        return {"ok": not self.errors and not summary["conflicts"], "dry_run": self.dry,
                "memory_only": self.memory_only, "global": self.rules, "projects": rows,
                "summary": summary, "errors": self.errors, "skipped_details": self.skipped_details}


def command(m, args):
    started = time.time()
    try:
        result = Batch(m, args).run()
        code = 0 if result["ok"] else 3
    except (OSError, ValueError, KeyError, TypeError, AttributeError, m.SyncError) as exc:
        code = 1
        result = dict(ok=False, dry_run=args.dry_run, memory_only=args.memory_only, projects=[],
                      summary={"errors": 1}, errors=[dict(scope="batch", error=_failure(m, exc))])
    try:
        result["run"] = m.diagnostics.record(m, result, started)
    except (OSError, ValueError, m.SyncError):
        result["warning"] = "Could not save local sync history. Check data directory permissions."
    print(json.dumps(result, indent=2))
    return code
