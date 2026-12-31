"""Opt-in encrypted transcript snapshots. No native session files are modified."""
import io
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
import zlib

# Keep automated work bounded. Explicit CLI transfers have a separate budget
# with room for the encrypted envelope under GitHub's per-blob limit.
HOOK_LIMIT = 16 * 1024 * 1024
MAX_SESSION = 512 * 1024 * 1024
PART_SIZE = 16 * 1024 * 1024
MAX_CIPHER = PART_SIZE + 256 * 1024
TRANSFER_TIMEOUT = 180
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
        raise SessionError("Session synchronization not authorized for this project. Run memory-sync sessions allow in the checkout to opt in.")
    device_id(s.get("device"))
    return s

def validate_transcript(data):
    if not data or len(data)>MAX_SESSION or not data.endswith(b"\n"):
        raise SessionError("Transcript empty, oversized or incomplete; retry after the response ends")
    # Never publish truncated or malformed JSONL. The format is Claude-owned.
    try:
        for line in io.BytesIO(data):
            if line.strip() and not isinstance(json.loads(line),dict):
                raise ValueError()
    except (ValueError,UnicodeError,RecursionError):
        raise SessionError("Invalid or incomplete transcript JSONL") from None

def read_transcript(m,path,session,limit=MAX_SESSION):
    p=m.safe_path(path)
    if p.name != sid(session)+".jsonl" or not p.is_file():
        raise SessionError("Native session transcript not found")
    with p.open("rb") as f:
        before=os.fstat(f.fileno())
        if not stat.S_ISREG(before.st_mode):
            raise SessionError("Session transcript is not a regular file")
        if before.st_size > limit:
            hint = f". Run memory-sync sessions sync {session} manually" if limit == HOOK_LIMIT else ""
            raise SessionError(f"Session transcript is {before.st_size} bytes and exceeds the {limit // 1048576} MiB limit" + hint)
        data=f.read(limit+1)
        after=os.fstat(f.fileno())
        if len(data)!=before.st_size or (before.st_size,before.st_mtime_ns,before.st_ino)!=(after.st_size,after.st_mtime_ns,after.st_ino):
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
    except (ValueError,UnicodeError,RecursionError):
        raise SessionError("Invalid session snapshot metadata") from None
    if not sep or not isinstance(meta,dict) or type(meta.get("schema")) is not int or meta["schema"] not in (1, 2) or (meta.get("project"),meta.get("session"),meta.get("device"))!=(ident,session,device):
        raise SessionError("Snapshot project/session/device mismatch")
    revision=meta.get("revision")
    if revision is not None and (not isinstance(revision,str) or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}",revision)):
        raise SessionError("Invalid snapshot revision")
    return meta,data

def encrypted_file(m, path):
    p=m.safe_path(path)
    if not p.is_file() or p.stat().st_size>MAX_CIPHER:
        raise SessionError("Missing or oversized encrypted snapshot or part")
    with p.open("rb") as stream:
        ciphertext=stream.read(MAX_CIPHER+1)
    if len(ciphertext)>MAX_CIPHER or not ciphertext.startswith(HEADER):
        raise SessionError("Snapshot is not an age encrypted file")
    return ciphertext

def seal(payload, identity_path, recipient):
    encrypted=age_run(["age","-r",recipient],payload)
    if not encrypted.startswith(HEADER) or len(encrypted)>MAX_CIPHER:
        raise SessionError("Invalid encryption output")
    if age_run(["age","-d","-i",str(identity_path)],encrypted)!=payload:
        raise SessionError("Encryption roundtrip failed")
    return encrypted

def compressed_blocks(data):
    """Bound the input to each age process even for incompressible logs."""
    compressor=zlib.compressobj(3, zlib.DEFLATED, 31)  # gzip
    buffer=bytearray()
    view=memoryview(data)
    step=1024*1024
    for offset in range(0,len(data),step):
        buffer.extend(compressor.compress(view[offset:offset+step]))
        if len(buffer)>=PART_SIZE:
            yield bytes(buffer[:PART_SIZE])
            del buffer[:PART_SIZE]
    buffer.extend(compressor.flush())
    for offset in range(0,len(buffer),PART_SIZE):
        yield bytes(buffer[offset:offset+PART_SIZE])

def encode_snapshot(m, ident, session, device, revision, data, identity_path, recipient):
    # Keep schema 1 byte-compatible for ordinary sessions. Schema 2 stores the
    # first gzip block and an ordered list of ciphertext hashes inside age.
    if len(data)<=HOOK_LIMIT:
        return seal(pack(ident,session,device,revision,data),identity_path,recipient), []
    blocks=compressed_blocks(data)
    first=next(blocks)
    parts=[seal(block,identity_path,recipient) for block in blocks]
    meta={"schema":2, "project":ident, "session":session, "device":device,
          "revision":revision, "codec":"gzip", "bytes":len(data), "sha256":m.digest(data),
          "parts":[m.digest(part) for part in parts]}
    payload=json.dumps(meta,sort_keys=True).encode()+b"\n"+first
    return seal(payload,identity_path,recipient), parts

def expand_snapshot(m, path, identity_path, meta, first):
    size=meta.get("bytes")
    hashes=meta.get("parts")
    if (meta.get("codec")!="gzip" or type(size) is not int or not 0<size<=MAX_SESSION
            or not isinstance(hashes,list) or len(hashes)>MAX_SESSION//PART_SIZE+1
            or not 0<len(first)<=PART_SIZE):
        raise SessionError("Invalid compressed session metadata")
    directory=path.parent/(meta["device"]+".parts")
    stream=zlib.decompressobj(31)
    out=io.BytesIO()
    block=first
    for index in range(len(hashes)+1):
        if index:
            encrypted=encrypted_file(m,directory/f"{index:04d}.age")
            if m.digest(encrypted)!=hashes[index-1]:
                raise SessionError("Encrypted session part does not match the manifest")
            block=age_run(["age","-d","-i",str(identity_path)],encrypted)
        if not block or len(block)>PART_SIZE:
            raise SessionError("Invalid compressed block size")
        try:
            # Avoid allocating the full declared output size for an invalid stream.
            while block:
                out.write(stream.decompress(block,min(1024*1024,size-out.tell()+1)))
                if out.tell()>size or stream.unused_data:
                    raise SessionError("Compressed session exceeds its declared length")
                block=stream.unconsumed_tail
        except zlib.error:
            raise SessionError("Invalid compressed session") from None
    data=out.getvalue()
    if not stream.eof or len(data)!=size or m.digest(data)!=meta.get("sha256"):
        raise SessionError("Incomplete or corrupt compressed session")
    return data

def decrypt(m,cfg,path,ident,session,device):
    ciphertext=encrypted_file(m,path)
    identity_path,_=key(m,cfg)
    payload=age_run(["age","-d","-i",str(identity_path)],ciphertext)
    meta,data=unpack(payload,ident,session,device)
    if meta["schema"]==2:
        data=expand_snapshot(m,path,identity_path,meta,data)
    validate_transcript(data)
    return meta,data

def snapshot(m,repo,cfg,root,ident,session,event=None):
    s=authorize(cfg,ident)
    session=sid(session)
    device=device_id(s["device"])
    path=native_path(m,root,session,event)
    if not path.exists():
        raise SessionError("Native transcript does not exist yet")
    dest=m.safe_path(repo/"sessions"/ident/session/(device+".jsonl.age"))
    data=read_transcript(m,path,session,HOOK_LIMIT if event is not None else MAX_SESSION)
    p=m.git(root,"rev-parse","--verify","HEAD",check=False)
    revision=p.stdout.strip() if p.returncode==0 else None
    identity_path,recipient=key(m,cfg)
    meta={}
    if dest.exists():
        meta,old=decrypt(m,cfg,dest,ident,session,device)
        if old==data and meta.get("revision")==revision:
            return {"session":session,"device":device,"changed":False}
        if old.startswith(data) and old!=data:
            raise SessionError("Local transcript is older than published snapshot; use a fork")
        if not data.startswith(old):
            raise SessionError("Divergent local transcript; keep existing snapshot, resume as a fork")
        del old
    # Check the complete encrypted set before writing to the private clone.
    encrypted,parts=encode_snapshot(m,ident,session,device,revision,data,identity_path,recipient)
    del data
    paths=[dest.relative_to(repo).as_posix()]
    parts_dir=m.safe_path(dest.parent/(device+".parts"))
    previous=len(meta.get("parts",[])) if meta.get("schema")==2 else 0
    changes=[]
    for i in range(1,max(previous,len(parts))+1):
        part=m.safe_path(parts_dir,f"{i:04d}.age")
        if i>previous and part.exists():
            raise SessionError("Unexpected file at session part path")
        paths.append(part.relative_to(repo).as_posix())
        changes.append(part)
    for i,part in enumerate(changes):
        if i<len(parts):
            m.atomic(part,parts[i])
        else:
            part.unlink()
    m.atomic(dest,encrypted)
    m.commit_scope(repo,paths,"session: "+ident+" "+session)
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
            device=p.name.removesuffix(".jsonl.age")
            size=p.stat().st_size
            directory=m.safe_path(d/(device+".parts"))
            if directory.is_dir():
                for part in directory.iterdir():
                    if re.fullmatch(r"[0-9]{4}\.age",part.name) and m.safe_path(part).is_file():
                        size+=part.stat().st_size
            found.append({"session":d.name,"device":device,"encrypted_bytes":size})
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

def allow_project(m, cfg, ident):
    """Extend session consent without enabling global access or resetting settings."""
    s = cfg.get("sessions", {})
    if not s.get("enabled"):
        raise SessionError("Sessions disabled. First run memory-sync sessions enable --help")
    device_id(s.get("device"))
    key(m, cfg)
    allowed = s.get("allowed", [])
    changed = not s.get("all_authorized_projects") and ident not in allowed
    if changed:
        s["allowed"] = sorted(set(allowed) | {ident})
        m.save_json(m.CONFIG, cfg)
    return {"project": ident, "authorized": True, "changed": changed}

def local_sessions(m, root):
    """Inventory filenames and sizes only. native_path rejects ambiguous uploads."""
    found = {}
    for folder in sorted(project_dirs(m, root)):
        m.safe_path(folder)
        if not folder.exists():
            continue
        if not folder.is_dir():
            raise SessionError("Invalid native session directory")
        for path in folder.iterdir():
            if path.suffix != ".jsonl" or not ID.fullmatch(path.stem):
                continue
            try:
                info = path.lstat()
            except FileNotFoundError:
                continue
            if stat.S_ISREG(info.st_mode):
                found[path.stem] = (info.st_mtime_ns, info.st_size)
    return [{"session": session, "bytes": found[session][1]}
            for session in sorted(found, key=lambda name: (found[name][0], name))]

def remote_sessions(m, repo, cfg, ident, *, fetch):
    """Count committed remote snapshots, even after an interrupted local push."""
    if fetch:
        m.verify_destination(repo, cfg)
        m.git(repo, "fetch", "--no-tags", "origin", cfg["branch"], timeout=TRANSFER_TIMEOUT)
    # Both fetch and prepare's pull update FETCH_HEAD. Never count unpublished HEAD.
    return tracked_sessions(m, repo, ident, "FETCH_HEAD")

def tracked_sessions(m, repo, ident, ref):
    prefix = f"sessions/{ident}/"
    tree = m.git(repo, "ls-tree", "-rzl", ref, "--", prefix).stdout
    found = set()
    for record in tree.split("\0"):
        header, _, path = record.partition("\t")
        if not path.startswith(prefix):
            continue
        session, _, filename = path[len(prefix):].partition("/")
        device = filename.removesuffix(".jsonl.age")
        if not (ID.fullmatch(session) and DEVICE.fullmatch(device)
                and filename == device + ".jsonl.age"):
            continue
        mode, kind, _, size = header.split()
        if mode not in ("100644", "100755") or kind != "blob" or not 0 < int(size) <= MAX_CIPHER:
            raise SessionError(f"Invalid snapshot in remote tree for {session}")
        found.add((session, device))
    return found

def inventory(local, remote, device):
    missing = [item for item in local if (item["session"], device) not in remote]
    return {"local": len(local), "remote": len({session for session, _ in remote}),
            "pending": len(missing), "pending_sessions": missing}

def session_status(m, cfg, cwd):
    # Preserve the old JSON fields for shell integrations, even outside a repo.
    result = dict(cfg.get("sessions", {}))
    result.setdefault("enabled", False)
    result.update(project=None, authorized=False, local=None, remote=None,
                  pending=None, pending_sessions=None)
    try:
        root, ident = m.project(cwd, cfg)
        result["project"] = ident
        s = authorize(cfg, ident)
        result["authorized"] = True
        local = local_sessions(m, root)
        result["local"] = len(local)
        remote = remote_sessions(m, Path(cfg["clone"]).resolve(), cfg, ident, fetch=True)
        result.update(inventory(local, remote, s["device"]))
    except (m.SyncError, SessionError, OSError, ValueError) as exc:
        # A missing connection or unavailable project must not look like zero pending.
        result["error"] = str(exc)
    return result

def sync_all(m, cfg, repo, root, ident, dry_run):
    device = authorize(cfg, ident)["device"]
    local = local_sessions(m, root)
    if not dry_run:
        m.prepare(repo, cfg, timeout=TRANSFER_TIMEOUT)
    remote = remote_sessions(m, repo, cfg, ident, fetch=dry_run)
    counts = inventory(local, remote, device)
    result = dict(counts, project=ident, device=device, dry_run=dry_run, uploaded=0,
                  skipped=len(local)-counts["pending"], failed=0, errors=[])
    if dry_run or not counts["pending"]:
        return result
    # Only retry unpushed commits for this project, device, and pending set.
    # Inspect every commit, including intermediate versions hidden by a later diff.
    queued = m.git(repo, "log", "-m", "--no-renames", "--no-show-signature",
                   "--name-only", "--format=", "-z", "FETCH_HEAD..HEAD").stdout
    allowed = {f"sessions/{ident}/{row['session']}/{device}" for row in counts["pending_sessions"]}
    for name in queued.split("\0"):
        if not name:
            continue
        prefix = re.sub(r"(?:\.jsonl\.age|\.parts/[0-9]{4}\.age)$", "", name)
        if prefix == name or prefix not in allowed:
            raise SessionError("Unpublished commits outside this batch. Review the private clone before retrying.")
    committed = tracked_sessions(m, repo, ident, "HEAD")
    for item in counts["pending_sessions"]:
        session = item["session"]
        try:
            if (session, device) in committed:
                # Validate the queued copy without rewriting its commit.
                dest=repo/"sessions"/ident/session/(device+".jsonl.age")
                decrypt(m, cfg, dest, ident, session, device)
            else:
                snapshot(m, repo, cfg, root, ident, session)
        except SessionError as exc:
            if (session, device) in committed:
                raise  # A damaged queued commit must never be published.
            result["errors"].append({"session": session, "error": str(exc)})
            continue
        result["uploaded"] += 1
    if result["uploaded"]:
        # Report post-push counts. Check that Git actually tracked the snapshots.
        staged = tracked_sessions(m, repo, ident, "HEAD")
        if len(staged - remote) != result["uploaded"]:
            raise SessionError("Unexpected snapshot count in the private clone. Review Git status and ignore rules.")
        m.git(repo, "push", "origin", "HEAD:refs/heads/"+cfg["branch"], timeout=TRANSFER_TIMEOUT)
        result.update(inventory(local, staged, device))
    result["failed"] = len(result["errors"])
    return result

def register(parser):
    p=parser.add_parser("sessions",help="Encrypted, opt-in Claude transcripts")
    sub=p.add_subparsers(dest="action",required=True)
    on=sub.add_parser("enable")
    on.add_argument("--identity",required=True)
    on.add_argument("--authorize-all",action="store_true")
    on.add_argument("--allow",action="append",default=[])
    on.add_argument("--confirm-sensitive",required=True,action="store_true")
    sub.add_parser("disable")
    for action,help_text in (
        ("allow","Authorize this project while preserving prior grants and the current key"),
        ("status","Show configuration and project counts for local, remote and pending sessions"),
        ("sync-all","Upload missing encrypted sessions from this device for this project only"),
    ):
        q=sub.add_parser(action,help=help_text,description=help_text)
        q.add_argument("--cwd",default=os.getcwd(),help="Project checkout (default: current directory)")
        if action=="sync-all":
            q.add_argument("--dry-run",action="store_true",help="Fetch counts and preview pending IDs and sizes without publishing")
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
    if args.action in ("enable","disable","status","allow"):
        with m.locked(3):
            cfg=m.read_json(m.CONFIG)
            s=cfg.get("sessions",{})
            if args.action=="status":
                s=session_status(m,cfg,args.cwd)
            elif args.action=="allow":
                _, ident=m.project(args.cwd,cfg)
                s=allow_project(m,cfg,ident)
            elif args.action=="enable":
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
        if args.action=="sync-all":
            result=sync_all(m,cfg,repo,root,ident,getattr(args,"dry_run",False))
            print(json.dumps(result,indent=2))
            return 3 if result["failed"] else 0
        m.prepare(repo,cfg,timeout=TRANSFER_TIMEOUT)
        if args.action=="list":
            print(json.dumps(entries(m,repo,ident),indent=2))
            return
        if args.action=="sync":
            result=snapshot(m,repo,cfg,root,ident,args.session)
            m.git(repo,"push","origin","HEAD:refs/heads/"+cfg["branch"],timeout=TRANSFER_TIMEOUT)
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
