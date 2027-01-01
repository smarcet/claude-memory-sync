"""One explicit, foreground sync of the current profile's authorized scopes."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import learning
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


def _check_retry(m, repo, projects, memory_only):
    """A push would also publish commits left behind by a previous failed transfer."""
    paths = m.git(repo, "log", "-m", "--no-renames", "--no-show-signature", "--format=",
                  "--name-only", "-z", "FETCH_HEAD..HEAD").stdout
    for name in set(paths.split("\0")) - {""}:
        if name.startswith("projects/") and any(name.startswith(f"projects/{p}/memory/") for p in projects):
            continue
        if not memory_only and name.startswith("global/rules/"):
            continue
        if not memory_only and name.startswith("sessions/"):
            components = name.split("/")
            tail = 3 if components[-2].endswith(".parts") else 2
            if "/".join(components[1:-tail]) in projects:
                continue
        raise m.SyncError("Unpublished commits outside this sync. Review the private clone before retrying.")


class Batch:
    def __init__(self, m, args):
        self.m = m
        self.cfg = m.read_json(m.CONFIG)
        self.repo = Path(self.cfg["clone"]).resolve()
        self.dry = args.dry_run
        self.memory_only = args.memory_only
        self.rows = {}
        self.rules = {"enabled": not self.memory_only and m.rules_enabled(self.cfg)}
        self.skipped = 0
        self.errors = []
        self.remote = None
        self.exceptions = (m.SyncError, sessions.SessionError, OSError, ValueError, KeyError, TypeError)

    def error(self, scope, exc, project=None):
        detail = {"scope": scope, "error": _failure(self.m, exc)}
        if project:
            detail["project"] = project
        self.errors.append(detail)
        return detail["error"]

    def check(self, root=None, ident=None):
        m = self.m
        if m.read_json(m.CONFIG) != self.cfg:
            raise m.SyncError("Configuration changed during sync-all. Retry with current permissions.")
        if root is not None and m.project(root, self.cfg) != (root, ident):
            raise m.SyncError("Checkout identity changed during sync-all")

    def discover(self):
        m, cfg = self.m, self.cfg
        roots = []
        for entry in cfg["roots"]:
            root = Path(entry).expanduser().resolve()
            if root.is_dir():
                roots.append(root)
            else:
                self.error("discovery", m.SyncError("Configured root unavailable. Check memory-sync status."))
        candidates = {p.resolve() for p in m.discover(roots)}
        if not self.memory_only:
            # Active queued worktrees may sit below a parent checkout.
            for job in _jobs(m, cfg):
                p = Path(job["root"])
                if p.is_dir() and p.resolve() == p and any(m.within(p, r) for r in roots):
                    try:
                        if m.project(p, cfg) == (p, job["project"]):
                            candidates.add(p)
                    except self.exceptions:
                        pass  # Unmatched jobs are reported at the end, never discarded.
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
                actual, ident = m.project(root, cfg)
                if actual != root:
                    raise m.SyncError("Unexpected checkout root")
            except (m.SyncError, ValueError, OSError):
                # Repositories without a usable origin, denied projects and the
                # destination clone are not authorized scopes.
                self.skipped += 1
                continue
            if root in ambiguous:
                self.skipped += 1
                self.error("discovery", m.SyncError("Ambiguous Claude project folder. Check colliding checkout paths."), ident)
                continue
            settings = cfg.get("sessions", {})
            share = bool(not self.memory_only and settings.get("enabled") and
                         (settings.get("all_authorized_projects") or ident in settings.get("allowed", [])))
            learn = bool(not self.memory_only and learning.policy(m, cfg, ident))
            self.rows[root] = dict(project=ident, memory={}, sessions={"enabled": share},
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
                _check_retry(m, repo, {row["project"] for row in self.rows.values()}, self.memory_only)
            if self.rules["enabled"]:
                try:
                    if self.dry:
                        names = m.rule_scope(cfg, repo / "global/rules", m.global_state(cfg))
                        self.rules["local"] = len(m.rules_tree(m.config_dir() / "rules", names))
                    else:
                        self.rules.update(m.global_scope(repo, cfg))
                except self.exceptions as exc:
                    self.rules["error"] = self.error("rules", exc)
            for root, row in self.rows.items():
                ident = row["project"]
                try:
                    self.check(root, ident)
                    local = m.native_memory(root)
                    if self.dry:
                        row["memory"]["local"] = len(m.tree(local))
                    else:
                        result = m.project_memory_scope(repo, ident, local)
                        row["memory"].update(changes=result.get("changes", 0), imported=result.get("imported", False),
                                             conflicts=result.get("conflicts", []))
                except self.exceptions as exc:
                    row["memory"]["error"] = self.error("memory", exc, ident)
            if not self.dry:
                self.check()
                if m.git(repo, "status", "--porcelain").stdout.strip():
                    raise m.SyncError("Private clone has uncommitted changes. Inspect it before retrying.")
                m.push(repo, cfg, timeout=sessions.TRANSFER_TIMEOUT)
                # This exact commit is known to have reached the server. Never
                # treat a later unpushed HEAD as a confirmed session inventory.
                self.remote = m.git(repo, "rev-parse", "HEAD").stdout.strip()

    def transcripts(self, root, row):
        m, cfg, repo = self.m, self.cfg, self.repo
        ident, report = row["project"], row["sessions"]
        with m.locked(m.RULE_CLI_WAIT):
            self.check(root, ident)
            sessions.authorize(cfg, ident)
            jobs = {j["session"]: j for j in queue.for_checkout(m, cfg, root, ident) if queue.eligible(cfg, j)}
            report["queued"] = len(jobs)
            local = sessions.local_sessions(m, root)
            report["local"] = len(local)
            if not local:
                report.update(pending=0, uploaded=0)
                return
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
                    raise m.SyncError("Session comparison incomplete. Inspect sessions status.")
                return
            if counts["pending"]:
                # Use the single-project uploader's fresh comparison and checked
                # push, append-only validation, original queued revision and age.
                confirmed.clear()
                result = sessions.sync_all(m, cfg, repo, root, ident, False, jobs, confirmed)
                report.update({k: result[k] for k in keys}, uploaded=result["uploaded"])
                if result["failed"]:
                    report["failed"] = result["failed"]
                    self.error("sessions", m.SyncError("Session transfer incomplete. Inspect sessions status."), ident)
            for sid in confirmed.intersection(jobs):
                queue.finish(m, jobs[sid])  # Checks the job generation again.
            if report["pending"] or report["unknown"]:
                if not report.get("failed"):
                    self.error("sessions", m.SyncError("Unconfirmed sessions remain. Inspect sessions status."), ident)

    def decisions(self, root, row):
        self.check(root, row["project"])
        args = SimpleNamespace(action="status" if self.dry else "catch-up")
        info = learning.run(self.m, args, root)
        report = row["learning"]
        report.update({k: info[k] for k in ("added", "ready", "pending", "failed") if k in info})
        if info.get("failed") or (not self.dry and info["ready"]):
            self.error("learning", self.m.SyncError("Learning incomplete. Inspect learning status."), row["project"])
        for scope, change in info.get("sync", {}).items():
            target = self.rules if scope == "global" else row["memory"]
            target["changes"] = target.get("changes", 0) + change["changes"]

    def remaining(self):
        jobs = _jobs(self.m, self.cfg) if not self.memory_only else []
        for root, row in self.rows.items():
            if row["sessions"]["enabled"]:
                row["sessions"]["queued"] = sum(j["root"] == str(root) and j["project"] == row["project"]
                                                for j in jobs)
        if jobs and not self.dry:
            self.error("queue", self.m.SyncError("Queued transfers remain. Inspect sessions status in the source checkout."))
        return len(jobs)

    def run(self):
        try:
            self.discover()
            self.markdown()
            if not self.memory_only:
                for root, row in self.rows.items():
                    for scope, process in (("sessions", self.transcripts), ("learning", self.decisions)):
                        if row[scope]["enabled"]:
                            try:
                                process(root, row)
                            except self.exceptions as exc:
                                row[scope]["error"] = self.error(scope, exc, row["project"])
        except self.exceptions as exc:
            self.error("batch", exc)
        try:
            queued = self.remaining()
        except self.exceptions as exc:
            queued = None
            self.error("queue", exc)
        rows = list(self.rows.values())
        # Multiple checkouts of one remote share a single decisions ledger.
        pending = {r["project"]: r["learning"]["pending"] for r in rows if "pending" in r["learning"]}
        unchecked = sum(1 for r in rows if r["sessions"]["enabled"] and
                        ("pending" not in r["sessions"] or r["sessions"].get("unknown")))
        summary = dict(projects=len(rows), skipped=self.skipped, sessions_unchecked=unchecked,
                       memory_changes=sum(r["memory"].get("changes", 0) for r in rows),
                       rule_changes=self.rules.get("changes", 0),
                       sessions_uploaded=sum(r["sessions"].get("uploaded", 0) for r in rows),
                       sessions_pending=sum(r["sessions"].get("pending", 0) for r in rows),
                       queued=queued, learning_pending=sum(pending.values()),
                       conflicts=len(self.rules.get("conflicts", [])) +
                       sum(len(r["memory"].get("conflicts", [])) for r in rows),
                       errors=len(self.errors))
        return {"ok": not self.errors and not summary["conflicts"], "dry_run": self.dry,
                "memory_only": self.memory_only, "global": self.rules, "projects": rows,
                "summary": summary, "errors": self.errors}


def command(m, args):
    result = Batch(m, args).run()
    print(json.dumps(result, indent=2))
    return 0 if result["ok"] else 3
