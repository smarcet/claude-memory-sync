"""Local, read-only health check and private sync-all receipts."""
import json
from datetime import datetime, timezone
from pathlib import Path
import re
import shutil
import time
from types import SimpleNamespace
import uuid


LIMIT = 50
RUN_FILE = re.compile(r"[0-9]{19,20}-[a-f0-9]{12}\.json")
TOTALS = ("projects unique_projects skipped sessions_unchecked memory_changes rule_changes "
          "sessions_local sessions_shared sessions_ambiguous sessions_uploaded sessions_pending sessions_deferred queued "
          "learning_pending conflicts errors")
SCOPES = {
    "discovery": "Check configured roots, authorizations and colliding checkout paths.",
    "rules": "Inspect memory-sync rules status and any protected files.",
    "memory": "Run memory-sync status in the checkout and inspect conflicts.",
    "learning": "Inspect memory-sync learning status in the checkout.",
    "sessions": "Inspect memory-sync sessions status in the checkout.",
    "queue": "Check the source checkout and memory-sync sessions status.",
    "batch": "Check memory-sync status and the private clone.",
}


def _utc(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="seconds")


def _ref(m, path):
    return m.digest(str(path).encode())[:16]


def _directory(m):
    return m.safe_path(m.DATA / "history" / m.digest(str(m.config_dir()).encode()))


def _runs(directory):
    return sorted((p for p in directory.glob("*.json")
                   if RUN_FILE.fullmatch(p.name) and not p.is_symlink() and p.is_file()),
                  reverse=True)


def _counts(values, names):
    return {k: values[k] for k in names.split() if type(values.get(k)) is int}


def _issue(m, error):
    # Do not persist exception text, including pathnames, remotes or tool output.
    scope = error.get("scope")
    if scope not in SCOPES:
        scope = "batch"
    text = str(error.get("error", "")).lower()
    action = SCOPES[scope]
    for marker, message in (
        ("another memory sync", "Wait for the current sync to finish and retry."),
        ("timed out", "A Git operation timed out. Check connectivity and retry."),
        ("transcript changed", "Wait for the active turn to finish before retrying."),
        ("incomplete transcript", "Inspect the local transcript format after the turn finishes."),
        ("divergent local transcript", "Keep both copies. Resume the published session as a fork."),
        ("local transcript is shorter", "The remote snapshot is longer. Check sessions status before resuming."),
        ("exceeds the 512", "The transcript exceeds the session size limit."),
        ("push", "Check write access and unpublished commits in the private clone."),
        ("pull", "Check read access and branch divergence in the private clone."),
        ("fetch", "Check the network and read access to the private clone."),
        ("ambiguous session", "Inspect duplicate transcript IDs in this project's checkouts."),
        ("ambiguous", "Resolve ambiguous Claude project paths before retrying."),
        ("age identity", "Check the configured age key, permissions and recipient."),
        ("cannot scan", "Check configured root permissions."),
        ("uncommitted", "Inspect uncommitted changes in the private clone."),
        ("unavailable", "Check configured roots with memory-sync status."),
    ):
        if marker in text:
            action = message
            break
    issue = {"scope": scope, "action": action}
    if error.get("checkout"):
        issue["ref"] = _ref(m, error["checkout"])
    return issue


def record(m, result, started):
    """One atomic receipt per invocation. Only explicit numeric fields and safe actions."""
    directory = _directory(m)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    run = f"{time.time_ns()}-{uuid.uuid4().hex[:12]}"
    rows = []
    for row in result.get("projects", []):
        memory = row.get("memory", {})
        rows.append({
            "ref": _ref(m, row.get("checkout", "")),
            "memory": dict(_counts(memory, "changes local"), conflicts=len(memory.get("conflicts", []))),
            "sessions": _counts(row.get("sessions", {}), "local shared ambiguous new updated pending "
                                "synced unknown queued uploaded retried deferred"),
            "learning": _counts(row.get("learning", {}), "pending ready accepted failed"),
            "failed": [s for s in ("memory", "sessions", "learning") if row.get(s, {}).get("error")],
        })
    data = {"run": run, "version": m.VERSION, "started": _utc(started), "finished": _utc(time.time()),
            "dry_run": bool(result.get("dry_run")), "memory_only": bool(result.get("memory_only")),
            "ok": bool(result.get("ok")), "summary": _counts(result.get("summary", {}), TOTALS),
            "projects": rows, "errors": [_issue(m, e) for e in result.get("errors", [])]}
    m.save_json(directory / (run + ".json"), data)
    for old in _runs(directory)[LIMIT:]:
        old.unlink(missing_ok=True)
    return run


def _history(m, report, check, limit):
    for file in _runs(_directory(m))[:LIMIT]:
        try:
            entry = m.read_json(file)
            if (not isinstance(entry, dict) or entry.get("run") != file.stem
                    or not isinstance(entry.get("summary"), dict)
                    or not isinstance(entry.get("errors"), list)
                    or not all(isinstance(e, dict) and e.get("scope") in SCOPES and
                               isinstance(e.get("action"), str) for e in entry["errors"])):
                raise ValueError()
        except (OSError, ValueError, TypeError):
            check("warning", "history", "Unreadable sync-all record skipped.")
            continue
        if len(report["history"]) < limit:
            report["history"].append(entry)
        if not entry.get("dry_run") and not report["last_sync"]:
            report["last_sync"] = entry
            if not entry.get("ok"):
                check("warning", "history", "Last non-preview sync-all failed. Review its errors and conflicts.")
        if len(report["history"]) >= limit and report["last_sync"]:
            break


def _clone(m, cfg, report, check):
    repo = m.safe_path(Path(cfg["clone"]))
    if not m.safe_path(repo, ".git").is_dir():
        check("error", "clone", "Private clone missing. Check the installation.")
        return
    m.verify_destination(repo, cfg)
    dirty = m.git(repo, "--no-optional-locks", "-c", "core.fsmonitor=false",
                  "status", "--porcelain", "--ignore-submodules=all").stdout.strip()
    report["clone"] = {"destination": cfg["destination_id"], "branch": cfg["branch"], "clean": not dirty}
    # The tracking ref is a local observation. Never imply the server was contacted.
    tracking = "refs/remotes/origin/" + cfg["branch"]
    counts = m.git(repo, "rev-list", "--left-right", "--count", "HEAD..." + tracking, check=False)
    if counts.returncode:
        check("warning", "clone", "No local tracking reference. Remote state is unknown.")
    else:
        ahead, behind = map(int, counts.stdout.split())
        report["clone"].update(ahead=ahead, behind=behind)
        if ahead or behind:
            check("warning", "clone", f"Compared with the last fetched branch: {ahead} ahead, {behind} behind.")
    if dirty:
        check("error", "clone", "Inspect uncommitted changes in the private clone before syncing.")
    else:
        check("ok", "clone", "Private clone origin, push destination, branch and working tree OK.")


def _key(m, cfg, check):
    settings = cfg.get("sessions", {})
    if not settings.get("enabled"):
        check("info", "sessions", "Session sync disabled. See memory-sync sessions status.")
        return
    if not all(shutil.which(tool) for tool in ("age", "age-keygen")):
        check("error", "sessions", "Install age and age-keygen on PATH.")
        return
    m.session_sync.device_id(settings.get("device"))
    identity, recipient = m.session_sync.key(m, cfg)
    if m.session_sync.age_run(["age-keygen", "-y", str(identity)]).decode("ascii").strip() != recipient:
        check("error", "sessions", "The age key does not match the configured recipient.")
    else:
        check("ok", "sessions", "age tools, device and identity match the session configuration.")


def _rules(m, cfg, report, check):
    inventory = m.rule_inventory(cfg, m.safe_path(Path(cfg["clone"])) / "global/rules", m.global_state(cfg))
    report["rules"] = dict(enabled=m.rules_enabled(cfg), allow_all=m.rule_policy.broad(m, cfg),
                           local=len(inventory.local), protected=len(inventory.protected),
                           skipped=len(inventory.skipped))
    if inventory.skipped:
        check("warning", "rules", "Some rules were skipped. See memory-sync rules status.")


def _queue(m, cfg, report, check):
    jobs = [j for j in m.session_queue.read_jobs(m, m.safe_path(m.DATA / "queue"))
            if j["config_dir"] == str(m.config_dir())]
    eligible = [j for j in jobs if m.session_queue.eligible(cfg, j)]
    report["summary"].update(queued=len(eligible), blocked=sum(bool(j.get("blocked")) for j in eligible),
                             ineligible=len(jobs) - len(eligible))
    if jobs:
        check("warning", "queue", "Queued jobs exist. Check memory-sync sessions status in the source checkout.")


def _projects(m, batch, report, check):
    batch.discover()
    cfg = batch.cfg
    settings = cfg.get("sessions", {})
    roots = {p: r["project"] for p, r in batch.rows.items() if settings.get("enabled")
             and (settings.get("all_authorized_projects") or r["project"] in settings.get("allowed", []))}
    plan, errors = m.unified_sync.session_plan(m, cfg, roots)
    for error in batch.errors:
        check("error", "discovery", _issue(m, error)["action"])
    report["skipped"] = list(batch.skipped_details)
    for root, row in batch.rows.items():
        info = plan.get(root, {})
        counts = dict(enabled=root in roots, local=len(info.get("local", [])), shared=info.get("shared", 0),
                      ambiguous=info.get("ambiguous", 0))
        ref = _ref(m, root)
        if root in errors or counts["ambiguous"]:
            check("error", "sessions", f"Check transcript paths for checkout {ref} with memory-sync sessions status.")
        report["projects"].append(dict(project=row["project"], checkout=str(root), ref=ref, remote=row["remote"],
                                       worktree=m.main_checkout(root) != root,
                                       learning=bool(m.learning.policy(m, cfg, row["project"])), sessions=counts))
    rows = report["projects"]
    summary = report["summary"]
    summary.update(projects=len(rows), unique_projects=len({r["project"] for r in rows}),
                   worktrees=sum(r["worktree"] for r in rows), skipped=batch.skipped,
                   sessions_authorized=len(roots), learning_authorized=sum(r["learning"] for r in rows))
    for k in ("local", "shared", "ambiguous"):
        summary["sessions_" + k] = sum(r["sessions"][k] for r in rows)
    if not rows:
        check("warning", "discovery", "No authorized checkouts found. See memory-sync status.")
    if batch.skipped:
        check("warning", "discovery", "Some checkouts were skipped. Run memory-sync doctor --json for reasons.")
    if summary["sessions_shared"]:
        check("info", "sessions", "Duplicate transcript references in related checkouts are counted once.")


def _report(m, limit):
    report = dict(version=m.VERSION, offline=True, checks=[], summary={}, projects=[], skipped=[],
                  missing_roots=[], grants={}, clone=None, rules={}, history=[], last_sync=None)
    expected = (m.SyncError, m.session_sync.SessionError, OSError, ValueError, TypeError, KeyError, AttributeError)

    def check(level, name, message):
        report["checks"].append(dict(level=level, check=name, message=message))

    try:
        _history(m, report, check, limit)
    except expected:
        check("warning", "history", "Cannot inspect local sync-all history.")
    try:
        m.safe_path(m.CONFIG)
        batch = m.unified_sync.Batch(m, SimpleNamespace(dry_run=True, memory_only=True))
        cfg = batch.cfg
        settings = cfg.get("sessions", {})
        report["grants"] = dict(all_under_roots=bool(cfg.get("all_under_roots")),
                                allowed=len(cfg.get("allowed", [])), excluded=len(cfg.get("excluded", [])),
                                sessions_enabled=bool(settings.get("enabled")),
                                all_sessions=bool(settings.get("all_authorized_projects")),
                                sessions_allowed=len(settings.get("allowed", [])))
        report["missing_roots"] = [p for p in cfg["roots"] if not Path(p).expanduser().is_dir()]
    except expected:
        check("error", "config", "Missing or invalid configuration. Check memory-sync init --help.")
    else:
        for name, run, hint in (
            ("clone", lambda: _clone(m, cfg, report, check), "Check the private clone, Git, origin and branch."),
            ("sessions", lambda: _key(m, cfg, check), "Check the age identity path, owner, mode 600 and device."),
            ("rules", lambda: _rules(m, cfg, report, check),
             "Check memory-sync rules status, rule permissions and the Pilot or Quality Layer manifest."),
            ("queue", lambda: _queue(m, cfg, report, check), "Check the local session queue and permissions."),
            ("discovery", lambda: _projects(m, batch, report, check), "Check Git, project roots and authorizations."),
        ):
            try:
                run()
            except expected:
                check("error", name, hint)
    report["ok"] = all(c["level"] != "error" for c in report["checks"])
    return report


def _print(report):
    print("memory-sync", report["version"], "— offline check, remote state not verified")
    for c in report["checks"]:
        print(f'{c["level"].upper()} {c["check"]}: {c["message"]}')
    for name in ("grants", "summary", "rules"):
        if report[name]:
            print(name, " ".join(f"{k}={v}" for k, v in report[name].items()))
    # Resolve only for this display. Persist hashes, never checkout paths.
    paths = {row["ref"]: row["checkout"] for row in report["projects"]}
    runs = list(report["history"])
    if report["last_sync"] and report["last_sync"] not in runs:
        runs.append(report["last_sync"])
    for run in runs:
        flags = (" --dry-run" if run.get("dry_run") else "") + (" --memory-only" if run.get("memory_only") else "")
        print(run.get("finished"), "sync-all" + flags, "OK" if run.get("ok") else "FAILED",
              "uploaded", run["summary"].get("sessions_uploaded", "?"),
              "deferred", run["summary"].get("sessions_deferred", 0), "conflicts", run["summary"].get("conflicts", "?"))
        for error in run["errors"]:
            ref = error.get("ref", "")
            path = json.dumps(paths[ref], ensure_ascii=False) if isinstance(ref, str) and ref in paths else ref
            print(" ", error["scope"], path, error["action"])
    if not report["last_sync"]:
        print("No recorded non-preview sync-all in retained history.")
    print("Per-checkout details: memory-sync doctor --json")


def register(sub):
    parser = sub.add_parser("doctor", help="Inspect local configuration and sync-all history offline")
    parser.add_argument("--json", action="store_true", help="Include checkout paths and diagnostic details")
    parser.add_argument("--history", type=int, default=1, choices=range(1, LIMIT + 1), metavar="1-50",
                        help="Recent sync-all runs to show (default 1)")


def command(m, args):
    report = _report(m, args.history)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        _print(report)
    return 0 if report["ok"] else 3
