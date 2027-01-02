"""Durable, per-device transcript jobs. No transcript content in queue files."""
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import uuid

import project_identity
import session_sync as sessions

DEBOUNCE = 120
MAX_WAIT = 2 * DEBOUNCE
RETRY_BASE = 15
RETRY_CAP = 900
INLINE_GRACE = 45
POLL = 2
JOB_NAME = re.compile(r"[0-9a-f]{64}\.json")


@contextlib.contextmanager
def guard(m):
    # Never hold this lock while waiting for the Git lock, age, or the network.
    directory = m.safe_path(m.DATA / "queue")
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with m.safe_path(directory / "queue.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield directory


def path_for(directory, job):
    values = [job[k] for k in ("destination", "project", "root", "config_dir", "session", "device")]
    name = hashlib.sha256(json.dumps(values).encode()).hexdigest()
    return directory / (name + ".json")


def read_jobs(m, directory):
    jobs = []
    for path in directory.glob("*.json"):
        if not JOB_NAME.fullmatch(path.name) or path.is_symlink() or not path.is_file():
            continue
        try:
            job = m.read_json(path)
            if path_for(directory, job) != path:
                continue
            sessions.sid(job["session"])
            sessions.device_id(job["device"])
            if (not isinstance(job["due"], (int, float)) or not isinstance(job["attempts"], int)
                    or not isinstance(job["generation"], str)):
                continue
            jobs.append(job)
        except (OSError, ValueError, KeyError, TypeError, sessions.SessionError):
            continue
    return sorted(jobs, key=lambda item: (item["due"], item["session"]))


def same_job(m, path, job):
    return (not path.is_symlink() and path.is_file()
            and m.read_json(path).get("generation") == job["generation"])


def eligible(cfg, job):
    s = cfg.get("sessions", {})
    ident = job["project"]
    if project_identity.LOCAL.fullmatch(ident):
        if not any(entry["project"] == ident for entry in cfg.get("project_bindings", {}).values()):
            return False
    return (s.get("enabled") and s.get("device") == job["device"]
            and cfg.get("destination_id") == job["destination"]
            and ident not in cfg.get("excluded", [])
            and (cfg.get("all_under_roots") or ident in cfg.get("allowed", []))
            and (s.get("all_authorized_projects") or ident in s.get("allowed", [])))


def revoke(m, cfg):
    if not (m.DATA / "queue").is_dir():
        return
    with guard(m) as directory:
        for job in read_jobs(m, directory):
            if not eligible(cfg, job):
                path_for(directory, job).unlink(missing_ok=True)


def enqueue(m, event):
    cfg = m.read_json(m.CONFIG)
    if not cfg.get("sessions", {}).get("enabled"):
        return None
    root, project = m.project(event["cwd"], cfg)
    s = sessions.authorize(cfg, project)
    session = sessions.sid(event.get("session_id"))
    path = sessions.hook_transcript_path(m, root, session, event)
    if not path.is_file():
        return None
    stat = path.stat()
    if stat.st_size > sessions.MAX_SESSION:
        m.log(f"Session {session} exceeds the 512 MiB limit")
        return None
    large = stat.st_size > sessions.HOOK_LIMIT
    final = event["hook_event_name"] == "SessionEnd"
    now = time.time()
    delay = (0 if final else DEBOUNCE) if large else INLINE_GRACE
    job = dict(project=project, root=str(root), config_dir=str(m.config_dir()),
               revision=sessions.source_revision(m, root),
               destination=cfg["destination_id"], device=s["device"], session=session,
               generation=uuid.uuid4().hex, attempts=0, due=now+delay, large=large,
               final=final, stamp=[stat.st_size, stat.st_mtime_ns])
    if large and not final:
        job["deadline"] = now + MAX_WAIT
    with guard(m) as directory:
        if not eligible(m.read_json(m.CONFIG), job):
            return None
        target = m.safe_path(path_for(directory, job))
        if target.is_file():
            old = m.read_json(target)
            if large and not final and old.get("large") and not old.get("final"):
                # Continuous turns must not postpone a large upload forever.
                job["deadline"] = old.get("deadline", job["deadline"])
                if old.get("active") and not old.get("blocked"):
                    job["deadline"] = min(job["deadline"], old["due"])
                job["due"] = min(job["due"], job["deadline"])
            # Async Stop can arrive just after the closing event.
            if old.get("final") and not final and old.get("stamp") == job["stamp"]:
                return old
            if final and old.get("stamp") == job["stamp"] and "revision" in old:
                job["revision"] = old["revision"]
        m.save_json(target, job)
    return job


def summary(m, project, device):
    rows = []
    if (m.DATA / "queue").is_dir():
        with guard(m) as directory:
            for job in read_jobs(m, directory):
                if job["project"] == project and job["device"] == device:
                    rows.append({k: job[k] for k in ("session", "due", "attempts", "error", "blocked", "active")
                                 if k in job})
    return {"queued": len(rows), "queue": rows}


def retry_delay(attempts):
    return min(RETRY_CAP, RETRY_BASE * 2**min(8, attempts-1))


def follow_up(m, cfg, root, ident, session, info, watermark, job=None):
    """Keep a durable job for bytes beyond a verified, published JSONL prefix."""
    settings = sessions.authorize(cfg, ident)
    seed = job or dict(project=ident, root=str(root), config_dir=str(m.config_dir()),
                       revision=sessions.source_revision(m, root), destination=cfg["destination_id"],
                       device=settings["device"], session=session, final=False)
    with guard(m) as directory:
        if not eligible(m.read_json(m.CONFIG), seed):
            raise sessions.SessionError("Active session is no longer authorized")
        target = m.safe_path(path_for(directory, seed))
        if target.exists() and (job is None or not same_job(m, target, job)):
            # Another turn has already arranged the next upload.
            return
        if job is not None and not target.exists():
            raise sessions.SessionError("Session job removed during sync")
        attempts = seed.get("attempts", 0) + 1 if seed.get("watermark") == watermark else 1
        updated = dict(seed, generation=uuid.uuid4().hex, active=True, watermark=watermark,
                       attempts=attempts, due=time.time()+retry_delay(attempts),
                       large=info.st_size > sessions.HOOK_LIMIT, stamp=[info.st_size, info.st_mtime_ns])
        for name in ("error", "blocked", "deadline"):
            updated.pop(name, None)
        m.save_json(target, updated)


def finish(m, job, failure=None, blocked=False):
    with guard(m) as directory:
        path = path_for(directory, job)
        if not same_job(m, path, job):
            return  # A newer turn or a revocation won the race.
        if failure is None:
            path.unlink()
            return
        attempts = job["attempts"] + 1
        delay = retry_delay(attempts)
        updated = dict(job, attempts=attempts, due=time.time()+delay, error=failure,
                       blocked=blocked, generation=uuid.uuid4().hex)
        m.save_json(path, updated)


def complete_inline(m, job, success):
    finish(m, job, None if success else "Inline sync incomplete")


@contextlib.contextmanager
def use_config(directory):
    previous = os.environ.get("CLAUDE_CONFIG_DIR")
    os.environ["CLAUDE_CONFIG_DIR"] = directory
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop("CLAUDE_CONFIG_DIR", None)
        else:
            os.environ["CLAUDE_CONFIG_DIR"] = previous


def publish(m, job, wait=3):
    with m.locked(wait), use_config(job["config_dir"]):
        with guard(m) as directory:
            if not same_job(m, path_for(directory, job), job):
                return
        cfg = m.read_json(m.CONFIG)
        if not eligible(cfg, job):
            return
        root, ident = m.project(job["root"], cfg)
        if str(root) != job["root"] or ident != job["project"]:
            raise sessions.SessionError("Project changed since the job was queued")
        sessions.authorize(cfg, ident)
        session = job["session"]
        path = sessions.native_path(m, root, session)
        if not path.is_file():
            raise sessions.SessionError("Queued transcript is unavailable")
        if path.stat().st_size > sessions.MAX_SESSION:
            raise sessions.SessionError("Queued transcript exceeds 512 MiB")
        repo = Path(cfg["clone"]).resolve()
        m.prepare(repo, cfg, timeout=sessions.TRANSFER_TIMEOUT)
        # Interrupted hooks may have committed multiple snapshots and memory
        # changes before the connection failed. The shared push guard checks
        # consent for all of those commits so they cannot deadlock each other.
        with guard(m) as directory:
            if not same_job(m, path_for(directory, job), job):
                return
        result = sessions.snapshot(m, repo, cfg, root, ident, session, job=job)
        m.push(repo, cfg, timeout=sessions.TRANSFER_TIMEOUT)
        sessions.after_push(m, cfg, root, ident, result, job)
    final_memory_pass(m, job)


def final_memory_pass(m, job):
    # A blocked transcript must not suppress the last memory/rules pass.
    if job["large"] and job["final"]:
        try:
            with use_config(job["config_dir"]):
                cfg = m.read_json(m.CONFIG)
                root, ident = m.project(job["root"], cfg)
                if eligible(cfg, job) and str(root) == job["root"] and ident == job["project"]:
                    m.sync(root, wait=1, include_global=True)
        except Exception as exc:
            m.log("Final memory sync skipped: " + type(exc).__name__)


def run_job(m, job, wait=3):
    try:
        publish(m, job, wait)
    except Exception as exc:
        # Never log subprocess output, key paths or transcript text.
        error = str(exc) if isinstance(exc, (m.SyncError, sessions.SessionError)) else type(exc).__name__
        blocked = (isinstance(exc, sessions.SessionError) and not isinstance(exc, sessions.BusyTranscript)
                   and "timed out" not in error.lower())
        finish(m, job, error, blocked)
        m.log(f"Session queue {job['session']} {'paused' if blocked else 'retry'}: {error}")
        if blocked:
            final_memory_pass(m, job)
        return False
    finish(m, job)
    return True


def for_checkout(m, cfg, root, ident):
    if not (m.DATA / "queue").is_dir():
        return []
    with guard(m) as directory:
        return [job for job in read_jobs(m, directory)
                if job["project"] == ident and job["device"] == cfg["sessions"]["device"]
                and job["root"] == str(root) and job["config_dir"] == str(m.config_dir())]


def flush(m, cwd):
    cfg = m.read_json(m.CONFIG)
    root, ident = m.project(cwd, cfg)
    s = sessions.authorize(cfg, ident)
    jobs = for_checkout(m, cfg, root, ident)
    failed = sum(not run_job(m, job, sessions.TRANSFER_TIMEOUT) for job in jobs)
    print(json.dumps(dict(project=ident, processed=len(jobs), failed=failed,
                          **summary(m, ident, s["device"])), indent=2))
    start(m)
    return 3 if failed else 0


def try_lock(lock):
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except BlockingIOError:
        return False


def start(m):
    if not (m.DATA / "queue").is_dir():
        return
    with guard(m) as directory:
        if not any(not job.get("blocked") for job in read_jobs(m, directory)):
            return
        with m.safe_path(directory / "worker.lock").open("a") as lock:
            if not try_lock(lock):
                return
            fcntl.flock(lock, fcntl.LOCK_UN)
            env = dict(os.environ, CLAUDE_MEMORY_SYNC_HOME=str(m.DATA))
            # The child acquires its own lifetime lock. No inherited hook streams,
            # no waiting on Claude or a shell startup file, no resident OS service.
            subprocess.Popen([sys.executable, "-B", str(Path(__file__).resolve()), "--worker"],
                             env=env, cwd=m.DATA, start_new_session=True, close_fds=True,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def worker(m):
    with m.safe_path(m.DATA / "queue/worker.lock").open("a") as lock:
        if not try_lock(lock):
            return
        while True:
            with guard(m) as directory:
                jobs = [job for job in read_jobs(m, directory) if not job.get("blocked")]
                if not jobs:
                    # Release before the queue lock so an enqueue cannot miss our exit.
                    fcntl.flock(lock, fcntl.LOCK_UN)
                    return
                job = jobs[0]
            wait = job["due"] - time.time()
            if wait > 0:
                time.sleep(min(wait, POLL))
            else:
                run_job(m, job)


if __name__ == "__main__" and sys.argv[1:] == ["--worker"]:
    import memory_sync
    worker(memory_sync)
