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
import time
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

class BusyTranscript(SessionError):
    """Only transient local read races are eligible for short retries."""


def _retry_read(operation):
    for delay in (0.1, 0.3):
        try:
            return operation()
        except BusyTranscript:
            time.sleep(delay)
    return operation()


def _check_file(info, previous=None, limit=None):
    if limit is None:
        limit = MAX_SESSION
    if not stat.S_ISREG(info.st_mode):
        raise SessionError("Session transcript is not a regular file")
    if info.st_size > limit:
        raise SessionError(f"Session transcript is {info.st_size} bytes and exceeds the {limit // 1048576} MiB limit")
    if previous is not None:
        if not os.path.samestat(previous, info):
            raise SessionError("Transcript replaced during sync; inspect the source")
        if info.st_size < previous.st_size:
            raise SessionError("Transcript truncated during sync; inspect the source")
    return info


def _open_local(m, path):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    return os.fdopen(os.open(m.safe_path(path), flags), "rb")


def _match_prefix(m, path, info, data):
    # Do not make a growing writer race remote Git, age or a full-file read.
    # Compare exactly the pinned bytes. If the file moves during the read,
    # verify those bytes again without allocating a second large transcript.
    def compare():
        previous = info
        with _open_local(m, path) as source:
            for _ in range(2):
                before = _check_file(os.fstat(source.fileno()), previous)
                if before.st_size < len(data):
                    raise SessionError("Local transcript is shorter than the published snapshot")
                source.seek(0)
                view = memoryview(data)
                step = 1024 * 1024
                for offset in range(0, len(data), step):
                    block = view[offset:offset+step]
                    if source.read(len(block)) != block:
                        raise SessionError("Divergent local transcript; keep existing snapshot, resume as a fork")
                after = _check_file(m.safe_path(path).lstat(), before)
                if fingerprint(after) == fingerprint(before):
                    return after
                if after.st_size == before.st_size:
                    raise BusyTranscript("Transcript changed during comparison; retry")
                previous = after
            return after  # Both passes matched while the same file grew.
    return _retry_read(compare)


def read_transcript(m, path, session, limit=None):
    """Capture a fixed, validated JSONL prefix. Never edit the live file."""
    if limit is None:
        limit = MAX_SESSION
    p = m.safe_path(path)
    if p.name != sid(session) + ".jsonl" or not p.is_file():
        raise SessionError("Native session transcript not found")
    initial = _check_file(p.lstat(), limit=limit)

    def capture():
        with _open_local(m, p) as source:
            before = _check_file(os.fstat(source.fileno()), initial, limit)
            data = source.read(before.st_size)
            after = _check_file(m.safe_path(p).lstat(), before, limit)
            if len(data) != before.st_size or (after.st_size == before.st_size
                                               and fingerprint(before) != fingerprint(after)):
                raise BusyTranscript("Transcript changed during snapshot; retry")
        end = data.rfind(b"\n") + 1
        data = data[:end]
        if not data or data.isspace():
            raise BusyTranscript("Transcript empty or incomplete; waiting for a complete record")
        validate_transcript(data)
        return data, before

    return _retry_read(capture)


def _verify_capture(m, path, before, data):
    current = _check_file(m.safe_path(path).lstat(), before)
    if fingerprint(current) != fingerprint(before):
        current = _match_prefix(m, path, before, data)
    return current


def project_dirs(m,root):
    if os.environ.get("CLAUDE_CODE_PROJECT_DIR_NAME"):
        raise SessionError("Custom Claude project directory not supported for sessions")
    cfg=m.config_dir()
    m.safe_path(cfg)
    main=m.main_checkout(root)
    return {cfg/"projects"/m.slug(root),cfg/"projects"/m.slug(main)}

def native_path(m,root,session):
    # Finds the transcript of a session in the directories of this project.
    session=sid(session)
    dirs=project_dirs(m,root)
    matching=[d/(session+".jsonl") for d in dirs if (d/(session+".jsonl")).exists()]
    if len(matching)!=1:
        raise SessionError("Native transcript missing or ambiguous")
    return m.safe_path(matching[0])

def hook_transcript_path(m,root,session,event):
    # The path a hook names, accepted only inside the directories of this project.
    session=sid(session)
    dirs=project_dirs(m,root)
    raw=event.get("transcript_path")
    if not isinstance(raw,str) or not raw:
        raise SessionError("No native transcript path in hook")
    p=Path(raw).expanduser()
    if not p.is_absolute() or p.parent not in dirs or p.name!=session+".jsonl":
        raise SessionError("Transcript path does not match authorized Git project")
    return m.safe_path(p)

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

def encode_snapshot(m, ident, session, device, revision, data, identity_path, recipient,
                    published_blocks, published_parts):
    # Keep schema 1 byte-compatible for ordinary sessions. Schema 2 stores the
    # first gzip block and an ordered list of ciphertext hashes inside age.
    # published_blocks and published_parts describe the multipart copy already
    # published: the SHA-256 of each stored gzip block and the ciphertext hash
    # of each part. Both are empty when there is none.
    # Returns the manifest, the parts to write by number, and how many parts
    # the copy has.
    if len(data)<=HOOK_LIMIT:
        return seal(pack(ident,session,device,revision,data),identity_path,recipient), {}, 0
    blocks=compressed_blocks(data)
    first=next(blocks)
    # A transcript that only grows keeps its leading gzip blocks. Their
    # ciphertext is already published, and age never repeats its output, so
    # encrypting them again would store the same content under new Git blobs.
    # Compare against the blocks actually decrypted from the published copy:
    # another zlib build may compress the same text differently.
    sealed,hashes={},[]
    for number,block in enumerate(blocks,1):
        if (number<len(published_blocks) and number<=len(published_parts)
                and published_blocks[number]==m.digest(block)):
            hashes.append(published_parts[number-1])  # The published file stays as it is.
        else:
            sealed[number]=seal(block,identity_path,recipient)
            hashes.append(m.digest(sealed[number]))
    meta={"schema":2, "project":ident, "session":session, "device":device,
          "revision":revision, "codec":"gzip", "bytes":len(data), "sha256":m.digest(data),
          "parts":hashes}
    payload=json.dumps(meta,sort_keys=True).encode()+b"\n"+first
    return seal(payload,identity_path,recipient), sealed, len(hashes)

def expand_snapshot(m, path, identity_path, meta, first, reader=encrypted_file):
    # Returns the transcript and the SHA-256 of each stored gzip block: the
    # one inside the manifest first, then one for each part.
    blocks=[]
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
            encrypted=reader(m,directory/f"{index:04d}.age")
            if m.digest(encrypted)!=hashes[index-1]:
                raise SessionError("Encrypted session part does not match the manifest")
            block=age_run(["age","-d","-i",str(identity_path)],encrypted)
        if not block or len(block)>PART_SIZE:
            raise SessionError("Invalid compressed block size")
        blocks.append(m.digest(block))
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
    return data,blocks

def _open_snapshot(m,cfg,path,ident,session,device,reader):
    # The steps decrypt() and decrypt_with_blocks() share. A copy in one file
    # has no stored gzip blocks.
    ciphertext=reader(m,path)
    identity_path,_=key(m,cfg)
    payload=age_run(["age","-d","-i",str(identity_path)],ciphertext)
    meta,data=unpack(payload,ident,session,device)
    blocks=[]
    if meta["schema"]==2:
        data,blocks=expand_snapshot(m,path,identity_path,meta,data,reader)
    validate_transcript(data)
    return meta,data,blocks

def decrypt(m,cfg,path,ident,session,device,reader=encrypted_file):
    meta,data,_=_open_snapshot(m,cfg,path,ident,session,device,reader)
    return meta,data

def decrypt_with_blocks(m,cfg,path,ident,session,device):
    # Also returns the SHA-256 of each stored gzip block, for snapshot() to
    # tell which published parts the next update can keep.
    return _open_snapshot(m,cfg,path,ident,session,device,encrypted_file)

def source_revision(m, root):
    p = m.git(root, "rev-parse", "--verify", "HEAD", check=False)
    return p.stdout.strip() if p.returncode == 0 else None

def snapshot(m,repo,cfg,root,ident,session,job=None,expected=None):
    # For the CLI and the queue worker: a transcript of any supported size,
    # found by its session id.
    device=device_id(authorize(cfg,ident)["device"])
    session=sid(session)
    path = native_path(m, root, session)
    if expected is not None and path != expected:
        raise SessionError("Transcript path changed during sync-all. Retry.")
    return _publish_snapshot(m,repo,cfg,root,ident,session,device,path,MAX_SESSION,job)

def snapshot_from_hook(m,repo,cfg,root,ident,event,job):
    # For Stop and SessionEnd: the transcript the hook names, and only when it
    # fits in one file. A larger one belongs to the queue.
    device=device_id(authorize(cfg,ident)["device"])
    session=sid(event.get("session_id"))
    return _publish_snapshot(m,repo,cfg,root,ident,session,device,hook_transcript_path(m,root,session,event),HOOK_LIMIT,job)

def _publish_snapshot(m,repo,cfg,root,ident,session,device,path,limit,job):
    if not path.exists():
        raise SessionError("Native transcript does not exist yet")
    dest=m.safe_path(repo/"sessions"/ident/session/(device+".jsonl.age"))
    data, before = read_transcript(m, path, session, limit)
    result = dict(session=session, device=device, changed=False, snapshot_bytes=len(data))
    # The source checkout can move while a worker waits for the network.
    revision = job["revision"] if job and "revision" in job else source_revision(m, root)
    identity_path,recipient=key(m,cfg)
    meta={}
    published=[]
    if dest.exists():
        meta,old,published=decrypt_with_blocks(m,cfg,dest,ident,session,device)
        if old == data and (meta.get("revision") == revision or len(data) < before.st_size):
            result["_source"] = _verify_capture(m, path, before, data)
            return result
        if old.startswith(data) and old!=data:
            raise SessionError("Local transcript is older than published snapshot; use a fork")
        if not data.startswith(old):
            raise SessionError("Divergent local transcript; keep existing snapshot, resume as a fork")
        del old
    # Check the complete encrypted set before writing to the private clone.
    previous_parts=meta["parts"] if meta.get("schema")==2 else []
    encrypted,sealed,count=encode_snapshot(m,ident,session,device,revision,data,identity_path,recipient,
                                           published,previous_parts)
    result["_source"] = _verify_capture(m, path, before, data)
    del data
    paths=[dest.relative_to(repo).as_posix()]
    parts_dir=m.safe_path(dest.parent/(device+".parts"))
    previous=len(previous_parts)
    changes=[]
    for i in range(1,max(previous,count)+1):
        part=m.safe_path(parts_dir,f"{i:04d}.age")
        if i>previous and part.exists():
            raise SessionError("Unexpected file at session part path")
        paths.append(part.relative_to(repo).as_posix())
        changes.append(part)
    for number,part in enumerate(changes,1):
        if number>count:
            part.unlink()
        elif number in sealed:
            m.atomic(part,sealed[number])
    m.atomic(dest,encrypted)
    m.commit_scope(repo,paths,"session: "+ident+" "+session)
    m.log("Session snapshot committed locally: "+ident+" "+session)
    result["changed"] = True
    return result

def after_push(m, cfg, root, ident, result, job):
    """Single-session paths check again after encryption and the network trip."""
    session = result["session"]
    path = native_path(m, root, session)
    before = result.pop("_source")
    current = _check_file(path.lstat(), before)
    if current.st_size == before.st_size and fingerprint(current) != fingerprint(before):
        raise BusyTranscript("Transcript changed during snapshot; retry")
    result["deferred"] = current.st_size > result["snapshot_bytes"]
    if result["deferred"]:
        m.session_queue.follow_up(m, cfg, root, ident, session, current, result["snapshot_bytes"], job)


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

def fingerprint(info):
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns]

def local_sessions(m, root):
    """Collect regular native transcripts, sorted oldest first for --latest."""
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
                # Duplicates across a worktree and its main checkout are ambiguous.
                found[path.stem] = (info, None if path.stem in found else path)
    order = sorted(found, key=lambda name: (found[name][0].st_mtime_ns, name))
    return [(name, *found[name]) for name in order]

def remote_sessions(m, repo, cfg, ident, *, fetch):
    """Count committed remote snapshots, even after an interrupted local push."""
    if fetch:
        m.verify_destination(repo, cfg)
        m.git(repo, "fetch", "--no-tags", "origin", cfg["branch"], timeout=TRANSFER_TIMEOUT)
    # Both fetch and prepare's pull update FETCH_HEAD. Never count unpublished HEAD.
    return tracked_sessions(m, repo, ident, "FETCH_HEAD")

def tracked_sessions(m, repo, ident, ref):
    """Map (session, device) to encrypted Git blobs, including all sidecars."""
    prefix = f"sessions/{ident}/"
    tree = m.git(repo, "ls-tree", "-rzl", ref, "--", prefix).stdout
    files = {}
    for record in tree.split("\0"):
        header, _, path = record.partition("\t")
        if not path.startswith(prefix):
            continue
        session, _, name = path[len(prefix):].partition("/")
        device, _, suffix = name.partition(".")
        if not (ID.fullmatch(session) and DEVICE.fullmatch(device)
                and (suffix == "jsonl.age" or re.fullmatch(r"parts/[0-9]{4}\.age", suffix))):
            continue
        mode, kind, oid, size = header.split()
        if mode not in ("100644", "100755") or kind != "blob" or not 0 < int(size) <= MAX_CIPHER:
            raise SessionError(f"Invalid snapshot in remote tree for {session}")
        files.setdefault((session, device), {})[name] = oid
    return {pair: blobs for pair, blobs in files.items() if pair[1]+".jsonl.age" in blobs}

def compare_session(m, cfg, repo, ident, session, device, blobs, path, info):
    """Compare against the fetched Git tree, never a potentially unpublished checkout."""
    identity_path, _ = key(m, cfg)
    info = _check_file(m.safe_path(path).lstat(), info)
    stamp = fingerprint(info)
    # Only the comparison result and metadata persist. A changed key, inode,
    # timestamp, manifest or encrypted part invalidates the previous result.
    cache_name = m.digest((ident+"\0"+session+"\0"+device+"\0"+str(path)).encode())
    cache = m.safe_path(m.DATA/"session-index"/(cache_name+".json"))
    signature = {"file": stamp, "identity": fingerprint(identity_path.stat()), "blobs": blobs}
    if cache.is_file():
        try:
            old = m.read_json(cache)
            if (isinstance(old, dict) and old.get("signature") == signature
                    and old.get("result") in ("synced", "updated")):
                return old["result"]
        except (OSError, ValueError):
            pass

    def read_blob(m, relative):
        oid = blobs.get(relative.as_posix())
        if not oid:
            raise SessionError("Encrypted session part missing from Git")
        payload = m.git(repo, "cat-file", "blob", oid, binary=True).stdout
        if len(payload) > MAX_CIPHER or not payload.startswith(HEADER):
            raise SessionError("Invalid encrypted Git blob")
        return payload

    _, remote = decrypt(m, cfg, Path(device+".jsonl.age"), ident, session, device, read_blob)
    current = _match_prefix(m, path, info, remote)
    result = "updated" if current.st_size > len(remote) else "synced"
    signature["file"] = fingerprint(current)
    try:
        m.save_json(cache, {"signature": signature, "result": result})
    except OSError:
        pass  # An unavailable cache must not turn a verified comparison into an error.
    return result

def inventory(m, cfg, repo, ident, local, remote, confirmed=None):
    device = cfg["sessions"]["device"]
    counts = {"local": len(local), "remote": len({session for session, _ in remote}),
              "new": 0, "updated": 0, "synced": 0, "unknown": 0,
              "pending_sessions": [], "unknown_sessions": []}
    for session, info, path in local:
        item = {"session": session, "bytes": info.st_size}
        try:
            if path is None:
                raise SessionError("Ambiguous transcript in main checkout and worktree")
            blobs = remote.get((session, device))
            state = "new" if blobs is None else compare_session(
                m, cfg, repo, ident, session, device, blobs, path, info)
        except (SessionError, m.SyncError, OSError, ValueError, KeyError) as exc:
            state = "unknown"
            message = str(exc) if isinstance(exc, (SessionError, m.SyncError)) else "Could not compare session"
            counts["unknown_sessions"].append(dict(item, error=message))
        if state in ("new", "updated"):
            counts["pending_sessions"].append(dict(item, reason=state))
        if confirmed is not None and state == "synced":
            confirmed.add(session)
        counts[state] += 1
    counts["pending"] = counts["new"] + counts["updated"]
    return counts

def session_status(m, cfg, cwd, busy=False):
    # Preserve the old JSON fields for shell integrations, even outside a repo.
    result = dict(cfg.get("sessions", {}))
    result.setdefault("enabled", False)
    result.update(project=None, authorized=False, local=None, remote=None,
                  pending=None, pending_sessions=None, new=None, updated=None,
                  synced=None, unknown=None, unknown_sessions=None)
    try:
        root, ident = m.project(cwd, cfg)
        result["project"] = ident
        authorize(cfg, ident)
        result["authorized"] = True
        local = local_sessions(m, root)
        result["local"] = len(local)
        if busy:
            raise SessionError("Sync in progress. Remote counts are temporarily unavailable.")
        repo = Path(cfg["clone"]).resolve()
        remote = remote_sessions(m, repo, cfg, ident, fetch=True)
        result.update(inventory(m, cfg, repo, ident, local, remote))
    except (m.SyncError, SessionError, OSError, ValueError) as exc:
        # A missing connection or unavailable project must not look like zero pending.
        result["error"] = str(exc)
    if result["authorized"]:
        result.update(m.session_queue.summary(m, result["project"], result.get("device")))
    else:
        result.update(queued=None, queue=None)
    return result

def check_queued_paths(m, repo, allowed):
    """Only retry unpublished commits for sessions in the current batch."""
    queued = m.git(repo, "log", "-m", "--no-renames", "--no-show-signature",
                   "--name-only", "--format=", "-z", "FETCH_HEAD..HEAD").stdout
    prefixes = set()
    for name in queued.split("\0"):
        if not name:
            continue
        prefix = re.sub(r"(?:\.jsonl\.age|\.parts/[0-9]{4}\.age)$", "", name)
        if prefix == name or prefix not in allowed:
            raise SessionError("Unpublished commits outside this batch. Review the private clone before retrying.")
        prefixes.add(prefix)
    return prefixes

def selected_sessions(m, root, selection):
    """Recheck a batch's sources without picking up a sibling's sessions."""
    local = local_sessions(m, root)
    if selection is None:
        return local
    chosen = [item for item in local if item[0] in selection]
    if {sid: path for sid, _, path in chosen} != selection:
        raise SessionError("Transcript paths changed during sync-all. Retry.")
    return chosen

def sync_all(m, cfg, repo, root, ident, dry_run, jobs=None, confirmed=None, selection=None, published=None):
    device = authorize(cfg, ident)["device"]
    local = selected_sessions(m, root, selection)
    if not dry_run:
        m.prepare(repo, cfg, timeout=TRANSFER_TIMEOUT)
    remote = remote_sessions(m, repo, cfg, ident, fetch=dry_run)
    if confirmed is None:
        confirmed = set()
    counts = inventory(m, cfg, repo, ident, local, remote, confirmed)
    result = dict(counts, project=ident, device=device, dry_run=dry_run, uploaded=0,
                  skipped=counts["synced"], failed=0, errors=[], deferred=0, deferred_sessions=[])
    if dry_run:
        return result
    result["errors"] = list(counts["unknown_sessions"])
    result["failed"] = len(result["errors"])
    if not counts["pending"]:
        return result
    allowed = {f"sessions/{ident}/{row['session']}/{device}" for row in counts["pending_sessions"]}
    queued = check_queued_paths(m, repo, allowed)
    uploaded = set()
    snapshots = {}
    for item in counts["pending_sessions"]:
        session = item["session"]
        try:
            # snapshot validates the existing copy and only extends matching
            # history. It reuses an identical local commit after a failed push.
            snapshots[session] = snapshot(m, repo, cfg, root, ident, session,
                                          job=(jobs or {}).get(session), expected=(selection or {}).get(session))
        except SessionError as exc:
            if f"sessions/{ident}/{session}/{device}" in queued:
                raise  # Never push a damaged or divergent queued copy.
            result["errors"].append({"session": session, "error": str(exc)})
            continue
        if snapshots[session]["changed"] or f"sessions/{ident}/{session}/{device}" in queued:
            uploaded.add((session, device))
        else:
            result["skipped"] += 1
    staged = remote
    if uploaded:
        staged = tracked_sessions(m, repo, ident, "HEAD")
        changed = {pair for pair in set(staged) | set(remote)
                   if staged.get(pair) != remote.get(pair)}
        if changed != uploaded or not uploaded.issubset(staged):
            raise SessionError("Unexpected snapshots in the private clone. Review Git status and ignore rules.")
        m.push(repo, cfg, timeout=TRANSFER_TIMEOUT)
        result["uploaded"] = len(uploaded)
        if published is not None:
            published.update(sid for sid, _ in uploaded)
    if snapshots:
        # Already-synced sessions can grow while another upload is in flight.
        captured = {name: (info, info.st_size) for name, info, _ in local if name in confirmed}
        captured.update({name: (row["_source"], row["snapshot_bytes"]) for name, row in snapshots.items()})
        confirmed.clear()
        latest = selected_sessions(m, root, selection)
        result.update(inventory(m, cfg, repo, ident, latest, staged, confirmed))
        # A valid published prefix is progress, even with a newer local tail.
        # Only queue updated copies whose published history was verified.
        by_id = {name: (info, path) for name, info, path in latest}
        for item in result["pending_sessions"]:
            name = item["session"]
            if item["reason"] != "updated" or name not in captured:
                continue
            before, size = captured[name]
            current = _check_file(m.safe_path(by_id[name][1]).lstat(), before)
            m.session_queue.follow_up(m, cfg, root, ident, name, current, size, (jobs or {}).get(name))
            result["deferred_sessions"].append(name)
        result["deferred"] = len(result["deferred_sessions"])
        if result["deferred"]:
            m.session_queue.start(m)
        previous_errors = {row["session"] for row in result["errors"]}
        result["errors"].extend(row for row in result["unknown_sessions"] if row["session"] not in previous_errors)
        for name in captured.keys() - by_id.keys():
            result["errors"].append(dict(session=name, error="Transcript disappeared after upload"))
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
        ("flush","Process queued sessions for the current authorized project now"),
        ("status","Show configuration and project counts for local, remote and pending sessions"),
        ("sync-all","Upload new and extended sessions from this device for this project only"),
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
    if args.action=="flush":
        return m.session_queue.flush(m,args.cwd)
    if args.action=="status":
        try:
            with m.locked(1):
                status=session_status(m, m.read_json(m.CONFIG), args.cwd)
        except m.SyncError:
            # The queue can be inspected during a lengthy transfer. Do not
            # fetch or compete with the active process for FETCH_HEAD.
            status=session_status(m, m.read_json(m.CONFIG), args.cwd, busy=True)
        print(json.dumps(status, indent=2))
        return
    if args.action in ("enable","disable","allow"):
        with m.locked(3):
            cfg=m.read_json(m.CONFIG)
            s=cfg.get("sessions",{})
            if args.action=="allow":
                _, ident=m.project(args.cwd,cfg)
                s=allow_project(m,cfg,ident)
            elif args.action=="enable":
                if not args.authorize_all and not args.allow:
                    raise SessionError("Choose --authorize-all or one or more --allow URLs or local/NAME IDs")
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
                   "allowed":sorted({m.project_grant(x) for x in args.allow})}
                cfg["sessions"]=s
                m.save_json(m.CONFIG,cfg)
                m.session_queue.revoke(m,cfg)
            elif args.action=="disable":
                s["enabled"]=False
                cfg["sessions"]=s
                m.save_json(m.CONFIG,cfg)
                m.session_queue.revoke(m,cfg)
            print(json.dumps(s,indent=2))
        return
    restore=None
    with m.locked(3):
        cfg=m.read_json(m.CONFIG)
        root,ident=m.project(args.cwd,cfg)
        authorize(cfg,ident)
        repo=Path(cfg["clone"]).resolve()
        jobs = {}
        if args.action in ("sync","sync-all") and not getattr(args,"dry_run",False):
            jobs = {job["session"]:job for job in m.session_queue.for_checkout(m, cfg, root, ident)}
        if args.action=="sync-all":
            confirmed = set()
            result=sync_all(m,cfg,repo,root,ident,getattr(args,"dry_run",False),jobs,confirmed)
            for session in confirmed.intersection(jobs):
                m.session_queue.finish(m,jobs[session])
            print(json.dumps(result,indent=2))
            return 3 if result["failed"] else 0
        m.prepare(repo,cfg,timeout=TRANSFER_TIMEOUT)
        if args.action=="list":
            print(json.dumps(entries(m,repo,ident),indent=2))
            return
        if args.action=="sync":
            result=snapshot(m,repo,cfg,root,ident,args.session,job=jobs.get(args.session))
            m.push(repo, cfg, timeout=TRANSFER_TIMEOUT)
            after_push(m, cfg, root, ident, result, jobs.get(args.session))
            if result["deferred"]:
                m.session_queue.start(m)
            elif args.session in jobs:
                m.session_queue.finish(m,jobs[args.session])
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
