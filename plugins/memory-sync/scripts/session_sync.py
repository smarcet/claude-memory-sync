"""Opt-in encrypted transcript snapshots. No native session files are modified."""
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import uuid

MAX_SESSION = 16 * 1024 * 1024
MAX_CIPHER = MAX_SESSION + 128 * 1024
ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
DEVICE = re.compile(r"[0-9a-f]{32}")
RECIPIENT = re.compile(r"age1[0-9a-z]{58}|age1pq1[0-9a-z]{100,3000}")
HEADER = b"age-encryption.org/v1\n"

class SessionError(Exception):
    pass

def sid(value):
    if not isinstance(value,str) or not ID.fullmatch(value):
        raise SessionError("Expected a canonical Claude session UUID")
    return value

def device_id(value):
    if not isinstance(value,str) or not DEVICE.fullmatch(value):
        raise SessionError("Invalid session device ID")
    return value

def age_run(args,data=b""):
    if not shutil.which(args[0]):
        raise SessionError("Install age and age-keygen; sessions skipped")
    try:
        p=subprocess.run(args,input=data,capture_output=True,timeout=8)
    except (OSError,subprocess.TimeoutExpired):
        raise SessionError("age command could not complete") from None
    if p.returncode:
        raise SessionError("age encryption/decryption or identity verification failed")
    return p.stdout

def identity(m,cfg,path):
    p=Path(path).expanduser().absolute()
    m.safe_path(p)
    if not p.is_file() or stat.S_IMODE(p.stat().st_mode)&0o077:
        raise SessionError("Age identity must be a regular private file (chmod 600)")
    if p.stat().st_uid != os.getuid():
        raise SessionError("Age identity must be owned by current user")
    if m.within(p.resolve(),Path(cfg["clone"]).resolve()) or any(m.within(p.resolve(),Path(x).expanduser().resolve()) for x in cfg["roots"]):
        raise SessionError("Keep the age identity outside all Git project roots and the memory clone")
    return p

def key(m,cfg):
    s=cfg.get("sessions",{})
    p=identity(m,cfg,s["identity"])
    if not RECIPIENT.fullmatch(s["recipient"]):
        raise SessionError("Invalid age recipient")
    return p,s["recipient"]

def authorize(cfg,ident):
    s=cfg.get("sessions",{})
    if not s.get("enabled"):
        raise SessionError("Session synchronization disabled")
    if not s.get("all_authorized_projects") and ident not in s.get("allowed",[]):
        raise SessionError("Session synchronization not authorized for this project")
    device_id(s.get("device"))
    return s

def validate_transcript(data):
    if not data or len(data)>MAX_SESSION or not data.endswith(b"\n"):
        raise SessionError("Transcript empty, oversized or incomplete; retry after the response ends")
    # Never publish truncated or malformed JSONL. The format is Claude-owned.
    try:
        for line in data.splitlines():
            if line.strip() and not isinstance(json.loads(line),dict):
                raise ValueError()
    except (ValueError,UnicodeError):
        raise SessionError("Invalid or incomplete transcript JSONL") from None

def read_transcript(m,path,session):
    p=m.safe_path(path)
    if p.name != sid(session)+".jsonl" or not p.is_file():
        raise SessionError("Native session transcript not found")
    with p.open("rb") as f:
        before=os.fstat(f.fileno())
        if not stat.S_ISREG(before.st_mode) or before.st_size>MAX_SESSION:
            raise SessionError("Session transcript exceeds 16 MiB or is not regular")
        data=f.read(MAX_SESSION+1)
        after=os.fstat(f.fileno())
    if (before.st_size,before.st_mtime_ns,before.st_ino)!=(after.st_size,after.st_mtime_ns,after.st_ino):
        raise SessionError("Transcript changed during snapshot; retry on next hook")
    validate_transcript(data)
    return data

def project_dirs(m,root):
    if os.environ.get("CLAUDE_CODE_PROJECT_DIR_NAME"):
        raise SessionError("Custom Claude project directory not supported for sessions")
    cfg=m.config_dir()
    m.safe_path(cfg)
    main=root
    common=Path(m.git(root,"rev-parse","--git-common-dir").stdout.strip())
    if not common.is_absolute():
        common=root/common
    common=common.resolve()
    if common.name==".git":
        main=common.parent
    return {cfg/"projects"/m.slug(root),cfg/"projects"/m.slug(main)}

def native_path(m,root,session,event=None):
    session=sid(session)
    dirs=project_dirs(m,root)
    if event is not None:
        raw=event.get("transcript_path")
        if not isinstance(raw,str) or not raw:
            raise SessionError("No native transcript path in hook")
        p=Path(raw).expanduser()
        if not p.is_absolute() or p.parent not in dirs or p.name!=session+".jsonl":
            raise SessionError("Transcript path does not match authorized Git project")
        return m.safe_path(p)
    matching=[d/(session+".jsonl") for d in dirs if (d/(session+".jsonl")).exists()]
    if len(matching)!=1:
        raise SessionError("Native transcript missing or ambiguous")
    return m.safe_path(matching[0])

def pack(ident,session,device,revision,data):
    return json.dumps({"schema":1,"project":ident,"session":session,"device":device,"revision":revision},sort_keys=True).encode()+b"\n"+data

def unpack(payload,ident,session,device):
    if len(payload)>MAX_CIPHER:
        raise SessionError("Decrypted snapshot exceeds limit")
    header,sep,data=payload.partition(b"\n")
    try:
        meta=json.loads(header)
    except (ValueError,UnicodeError):
        raise SessionError("Invalid session snapshot metadata") from None
    if not sep or not isinstance(meta,dict) or meta.get("schema")!=1 or (meta.get("project"),meta.get("session"),meta.get("device"))!=(ident,session,device):
        raise SessionError("Snapshot project/session/device mismatch")
    revision=meta.get("revision")
    if revision is not None and (not isinstance(revision,str) or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}",revision)):
        raise SessionError("Invalid snapshot revision")
    validate_transcript(data)
    return meta,data

def decrypt(m,cfg,path,ident,session,device):
    p=m.safe_path(path)
    if not p.is_file() or p.stat().st_size>MAX_CIPHER:
        raise SessionError("Invalid or oversized encrypted snapshot")
    ciphertext=p.read_bytes()
    if len(ciphertext)>MAX_CIPHER or not ciphertext.startswith(HEADER):
        raise SessionError("Snapshot is not an age encrypted file")
    identity_path,_=key(m,cfg)
    return unpack(age_run(["age","-d","-i",str(identity_path)],ciphertext),ident,session,device)

def snapshot(m,repo,cfg,root,ident,session,event=None):
    s=authorize(cfg,ident)
    session=sid(session)
    device=device_id(s["device"])
    path=native_path(m,root,session,event)
    if not path.exists():
        raise SessionError("Native transcript does not exist yet")
    dest=m.safe_path(repo/"sessions"/ident/session/(device+".jsonl.age"))
    data=read_transcript(m,path,session)
    p=m.git(root,"rev-parse","--verify","HEAD",check=False)
    revision=p.stdout.strip() if p.returncode==0 else None
    identity_path,recipient=key(m,cfg)
    if dest.exists():
        meta,old=decrypt(m,cfg,dest,ident,session,device)
        if old==data and meta.get("revision")==revision:
            return {"session":session,"device":device,"changed":False}
        if old.startswith(data) and old!=data:
            raise SessionError("Local transcript is older than published snapshot; use a fork")
        if not data.startswith(old):
            raise SessionError("Divergent local transcript; keep existing snapshot, resume as a fork")
    encrypted=age_run(["age","-r",recipient],pack(ident,session,device,revision,data))
    if not encrypted.startswith(HEADER) or len(encrypted)>MAX_CIPHER:
        raise SessionError("Invalid encryption output")
    # Verify encryption/identity before any Git write. No plaintext written to clone.
    if age_run(["age","-d","-i",str(identity_path)],encrypted)!=pack(ident,session,device,revision,data):
        raise SessionError("Encryption roundtrip failed")
    m.atomic(dest,encrypted)
    m.commit_scope(repo,[dest.relative_to(repo).as_posix()],"session: "+ident+" "+session)
    m.log("Session snapshot synchronized: "+ident+" "+session)
    return {"session":session,"device":device,"changed":True}

def entries(m,repo,ident):
    base=m.safe_path(repo/"sessions"/ident)
    if not base.exists():
        return []
    if not base.is_dir():
        raise SessionError("Invalid session repository layout")
    found=[]
    for d in sorted(base.iterdir()):
        if not ID.fullmatch(d.name):
            continue
        if d.is_symlink() or not d.is_dir():
            raise SessionError("Invalid session directory")
        for p in sorted(d.glob("*.jsonl.age")):
            if not DEVICE.fullmatch(p.name.removesuffix(".jsonl.age")):
                continue
            m.safe_path(p)
            if not p.is_file() or p.stat().st_size>MAX_CIPHER:
                continue
            found.append({"session":d.name,"device":p.name.removesuffix(".jsonl.age"),"encrypted_bytes":p.stat().st_size})
    return found

def choose(m,repo,ident,session,device):
    session=sid(session)
    options=[x for x in entries(m,repo,ident) if x["session"]==session]
    if device:
        options=[x for x in options if x["device"]==device_id(device)]
    if len(options)!=1:
        raise SessionError("Snapshot missing or multiple device copies; use sessions list and --device")
    d=options[0]["device"]
    return repo/"sessions"/ident/session/(d+".jsonl.age"),d

def latest_snapshot(m, repo, ident, device=None):
    """Find the last surviving snapshot in the synced project's Git history."""
    if device is not None:
        device = device_id(device)
    prefix = f"sessions/{ident}/"
    glob = f":(glob){prefix}*/{device or '*'}.jsonl.age"
    # The plugin commits one snapshot at a time. First-parent order is
    # independent of clock skew and treats a merge as one publication.
    # Page past removed files without reading a busy project's entire log.
    skip = 0
    while True:
        paths = m.git(repo, "log", "--first-parent", "-m", "--no-renames",
                      "--no-show-signature", "--no-color", "--format=", "-z",
                      "--name-only", "--diff-filter=AMT", "--max-count=32",
                      f"--skip={skip}", "HEAD", "--", glob).stdout
        if not paths:
            raise SessionError("No synchronized session found for this project and device filter")
        for name in paths.split("\0"):
            if not name.startswith(prefix):
                continue
            session, _, filename = name[len(prefix):].partition("/")
            source = filename.removesuffix(".jsonl.age")
            if not ID.fullmatch(session) or not DEVICE.fullmatch(source):
                continue
            if filename != source + ".jsonl.age" or (device and source != device):
                continue
            path = m.safe_path(repo / name)
            if path.exists():
                # Let decrypt() validate this exact file. Never silently open
                # an older conversation on a key, integrity or size error.
                return path, session, source
        skip += 32

def check_revision(m, root, meta, args):
    current = m.git(root, "rev-parse", "--verify", "HEAD", check=False)
    local = current.stdout.strip() if current.returncode == 0 else None
    saved = meta.get("revision")
    if local == saved:
        return
    detail = (f"Source Git revision differs (session {(saved or 'unavailable')[:12]}, "
              f"local {(local or 'unavailable')[:12]})")
    if getattr(args, "strict_revision", False):
        raise SessionError(detail + ". Omit --strict-revision to continue.")
    if not getattr(args, "allow_revision_mismatch", False):
        print("Memory sync: warning: " + detail +
              ". Continuing without changing the checkout. Verify context before editing.",
              file=sys.stderr)

def register(parser):
    p=parser.add_parser("sessions",help="Encrypted, opt-in Claude transcripts")
    sub=p.add_subparsers(dest="action",required=True)
    on=sub.add_parser("enable")
    on.add_argument("--identity",required=True)
    on.add_argument("--authorize-all",action="store_true")
    on.add_argument("--allow",action="append",default=[])
    on.add_argument("--confirm-sensitive",required=True,action="store_true")
    sub.add_parser("disable")
    sub.add_parser("status")
    for action in ("list","sync","restore","resume"):
        q=sub.add_parser(action)
        q.add_argument("--cwd",default=os.getcwd())
        if action=="sync":
            q.add_argument("session")
        if action in ("restore","resume"):
            selector = q.add_mutually_exclusive_group(required=True)
            selector.add_argument("session", nargs="?", metavar="UUID", help="Specific session UUID")
            selector.add_argument("--latest", action="store_true",
                                  help="Most recently updated snapshot in this project's Git history")
            q.add_argument("--device", help="Limit selection to this device ID")
            policy = q.add_mutually_exclusive_group()
            policy.add_argument("--strict-revision", action="store_true",
                                help="Stop if the project commit differs (default: warn and continue)")
            policy.add_argument("--allow-revision-mismatch", action="store_true",
                                help="Continue without a revision warning (compatible with 1.2.0)")

def command(m,args):
    if args.action in ("enable","disable","status"):
        with m.locked(3):
            cfg=m.read_json(m.CONFIG)
            s=cfg.get("sessions",{})
            if args.action=="enable":
                if not args.authorize_all and not args.allow:
                    raise SessionError("Choose --authorize-all or one or more --allow Git remotes")
                p=identity(m,cfg,args.identity)
                if not shutil.which("age"):
                    raise SessionError("Install age and age-keygen first")
                recipient=age_run(["age-keygen","-y",str(p)]).decode("ascii").strip()
                if not RECIPIENT.fullmatch(recipient):
                    raise SessionError("Expected a native age identity (age-keygen)")
                if s.get("recipient") and s["recipient"]!=recipient:
                    raise SessionError("Identity changed; cannot silently rotate session encryption key")
                s={"enabled":True,"identity":str(p),"recipient":recipient,
                   "device":s.get("device") or uuid.uuid4().hex,
                   "all_authorized_projects":args.authorize_all,
                   "allowed":sorted({m.remote_id(x) for x in args.allow})}
                cfg["sessions"]=s
                m.save_json(m.CONFIG,cfg)
            elif args.action=="disable":
                s["enabled"]=False
                cfg["sessions"]=s
                m.save_json(m.CONFIG,cfg)
            print(json.dumps(s,indent=2))
        return
    restore=None
    with m.locked(3):
        cfg=m.read_json(m.CONFIG)
        root,ident=m.project(args.cwd,cfg)
        authorize(cfg,ident)
        repo=Path(cfg["clone"]).resolve()
        m.prepare(repo,cfg)
        if args.action=="list":
            print(json.dumps(entries(m,repo,ident),indent=2))
            return
        if args.action=="sync":
            result=snapshot(m,repo,cfg,root,ident,args.session)
            m.git(repo,"push","origin","HEAD:refs/heads/"+cfg["branch"],timeout=12)
            print(json.dumps(result,indent=2))
            return
        if getattr(args, "latest", False):
            p, session, device = latest_snapshot(m, repo, ident, args.device)
        else:
            session = args.session
            p, device = choose(m, repo, ident, session, args.device)
        meta, data = decrypt(m, cfg, p, ident, session, device)
        check_revision(m, root, meta, args)
        if getattr(args, "latest", False):
            print(f"Memory sync: latest session {session} (device {device})", file=sys.stderr)
        folder=m.DATA/"session-imports"
        m.safe_path(folder)
        if m.within(folder.resolve(),Path(cfg["clone"]).resolve()) or any(m.within(folder.resolve(),Path(x).expanduser().resolve()) for x in cfg["roots"]):
            raise SessionError("Keep session imports outside all Git repositories")
        folder.mkdir(mode=0o700,exist_ok=True)
        restore=Path(tempfile.mkdtemp(prefix="session-",dir=folder))
        restored=restore/(session+".jsonl")
        m.atomic(restored,data)
    if args.action=="restore":
        # Print only the path for safe shell substitution. Never import into ~/.claude.
        print(restored)
        return
    try:
        return subprocess.call(["claude","--resume",str(restored),"--fork-session"],cwd=root)
    finally:
        shutil.rmtree(restore)
