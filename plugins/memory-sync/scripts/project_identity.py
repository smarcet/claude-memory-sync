"""Source checkout identities. Never change a source repo or infer a local grant."""
import json
from pathlib import Path
import re
import sys


LOCAL = re.compile(r"local/[a-z0-9][a-z0-9_-]{0,63}")
DRIFT = "Registered project changed. Review projects status and projects list before removing the mapping."


def local_id(m, name):
    ident = "local/" + name
    if not LOCAL.fullmatch(ident):
        raise m.SyncError("Use --local NAME with 1-64 lowercase letters, digits, _ or -, starting with a letter or digit.")
    return ident


def grant(m, value):
    """Local labels are grant arguments only, never valid Git remote URLs."""
    if value.startswith("local/"):
        return local_id(m, value[6:])
    return m.remote_id(value)


def _inside(m, cfg, root):
    if not any(m.within(root, Path(r).expanduser().resolve()) for r in cfg["roots"]):
        raise m.SyncError("Project outside authorized roots")
    if m.within(root, Path(cfg["clone"]).resolve()):
        raise m.SyncError("Memory repository excluded")


def checkout(m, cfg, cwd):
    path = Path(cwd).expanduser().resolve()
    root = Path(m.git(path, "rev-parse", "--show-toplevel").stdout.rstrip("\n")).resolve()
    _inside(m, cfg, root)
    main = m.main_checkout(root)
    _inside(m, cfg, main)
    if (root / ".git").is_symlink() or (main / ".git").is_symlink():
        raise m.SyncError("Symlink refused in Git checkout")
    return root, main


def _names(m, root):
    return m.git(root, "remote").stdout.splitlines()


def _network(m, cfg, root, name):
    # Use the effective fetch URL, including Git insteadOf mappings. Never log URLs.
    urls = m.git(root, "remote", "get-url", "--all", "--", name).stdout.splitlines()
    if len(urls) != 1:
        raise m.SyncError("Expected one fetch URL for the selected Git remote")
    try:
        ident = m.remote_id(urls[0])
    except ValueError:
        raise m.SyncError("Invalid Git remote URL") from None
    if ident == cfg["destination_id"]:
        raise m.SyncError("Memory repository excluded")
    return ident


def _automatic(m, cfg, root, names):
    if not names:
        raise m.SyncError("No Git remotes. Register this local repository with memory-sync projects add PATH.")
    if "origin" not in names and len(names) != 1:
        raise m.SyncError("Multiple Git remotes without origin. Use memory-sync projects add PATH --remote NAME.")
    name = "origin" if "origin" in names else names[0]
    return _network(m, cfg, root, name), name


def _resolve(m, cfg, root, main, entry):
    names = _names(m, root)
    if entry is None:
        return _automatic(m, cfg, root, names)
    # A checkout replaced at the same absolute path must not inherit the binding.
    if entry["inode"] != (main / ".git").stat().st_ino:
        raise m.SyncError(DRIFT)
    ident, name = entry["project"], entry["remote"]
    if name is None:
        if names or not LOCAL.fullmatch(ident):
            raise m.SyncError(DRIFT)
    elif "origin" in names or name not in names or _network(m, cfg, root, name) != ident:
        raise m.SyncError(DRIFT)
    return ident, name


def identity(m, cfg, root, main):
    entry = cfg.get("project_bindings", {}).get(str(main))
    ident, name = _resolve(m, cfg, root, main, entry)
    # Worktree-specific Git configuration must never select another project's
    # shared Claude directory, including when running from a hook.
    if main != root and _resolve(m, cfg, main, main, entry)[0] != ident:
        raise m.SyncError("Worktree and main checkout have different project identities")
    return ident, name


def authorize(m, cfg, ident):
    if ident == cfg["destination_id"]:
        raise m.SyncError("Memory repository excluded")
    if ident in cfg.get("excluded", []):
        raise m.SyncError("Project excluded")
    if not cfg.get("all_under_roots") and ident not in cfg.get("allowed", []):
        raise m.SyncError("Project is not authorized")


def project(m, cwd, cfg):
    root, main = checkout(m, cfg, cwd)
    ident, _ = identity(m, cfg, root, main)
    authorize(m, cfg, ident)
    return root, ident


def check_local_push(m, cfg, ident):
    """Recheck local grants even for unpublished commits pushed by another scope."""
    if not LOCAL.fullmatch(ident):
        return
    matches = [p for p, item in cfg.get("project_bindings", {}).items() if item["project"] == ident]
    if len(matches) != 1 or project(m, matches[0], cfg) != (Path(matches[0]), ident):
        raise m.SyncError("Unpublished local project no longer registered. Review the private clone.")


def describe(main, entry):
    return dict(main=str(main), project=entry["project"], remote=entry["remote"])


def status(m, cfg, cwd):
    root, main = checkout(m, cfg, cwd)
    row = dict(checkout=str(root), main=str(main), registered=str(main) in cfg.get("project_bindings", {}),
               project=None, remote=None, authorized=False)
    try:
        row["project"], row["remote"] = identity(m, cfg, root, main)
        authorize(m, cfg, row["project"])
        row["authorized"] = True
    except m.SyncError as exc:
        row["reason"] = str(exc)
    return row


def _add(m, cfg, path, label, remote):
    root, main = checkout(m, cfg, path)
    if root != path:
        raise m.SyncError("Specify the Git checkout root, not a subdirectory")
    names = _names(m, main)
    if remote is None:
        if names:
            raise m.SyncError("Local IDs require a Git repository without remotes. Inspect projects status.")
        ident = local_id(m, main.name if label is None else label)
    else:
        if "origin" in names or remote not in names:
            raise m.SyncError("Select an existing remote in a project without origin")
        ident = _network(m, cfg, main, remote)
    bindings = cfg.setdefault("project_bindings", {})
    if remote is None and any(p != str(main) and v["project"] == ident for p, v in bindings.items()):
        raise m.SyncError("Local ID already registered to another checkout. Use a distinct --local NAME.")
    item = dict(project=ident, remote=remote, inode=(main / ".git").stat().st_ino)
    if str(main) in bindings and bindings[str(main)] != item:
        raise m.SyncError("Existing registration differs. Review projects list before using projects remove.")
    bindings[str(main)] = item
    if not cfg.get("all_under_roots"):
        cfg["allowed"] = sorted(set(cfg.get("allowed", [])) | {ident})
    # Apply all checks, including exclusions and worktree-local overrides,
    # before any part of this multi-path command is persisted.
    if project(m, root, cfg) != (root, ident):
        raise m.SyncError(DRIFT)
    return describe(main, item)


def _check_folders(m, cfg, paths):
    """Refuse to enroll a checkout that collides with another Claude folder."""
    def key(root):
        name = m.slug(root)
        return name.casefold() if sys.platform == "darwin" else name

    owners = {}
    def check(root):
        if owners.setdefault(key(root), root) != root:
            raise m.SyncError("Ambiguous Claude project folder. Check colliding checkout paths.")

    for path in paths:
        check(path)
    for root in m.discover(cfg["roots"], exclude=Path(cfg["clone"]).resolve()):
        if key(root) in owners:
            check(root)


def _remove(m, cfg, path):
    bindings = cfg.get("project_bindings", {})
    # An exact registration can still be forgotten after the checkout moves.
    main = path
    if str(main) not in bindings:
        root, main = checkout(m, cfg, path)
        if root != path:
            raise m.SyncError("Specify the registered checkout root")
    item = bindings.pop(str(main), None)
    if not item:
        raise m.SyncError("No registration here. See memory-sync projects list.")
    return describe(main, item)


def register(sub):
    parser = sub.add_parser("projects", help="Inspect or register Git source identities on this machine")
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("status", help="Show source identity and base access").add_argument("path", nargs="?", default=".")
    actions.add_parser("list", help="List saved registrations")
    add = actions.add_parser("add", help="Register local repositories or select a named source remote")
    add.add_argument("paths", metavar="PATH", nargs="+")
    opts = add.add_mutually_exclusive_group()
    opts.add_argument("--local", metavar="NAME", help="Stable ID shared by this local project on both machines")
    opts.add_argument("--remote", metavar="NAME", help="Pin an existing remote when origin is absent")
    remove = actions.add_parser("remove", help="Forget a mapping. Automatic remote detection can resume.")
    remove.add_argument("paths", metavar="PATH", nargs="+")


def command(m, args):
    code = 0
    if args.action in ("status", "list"):
        cfg = m.read_json(m.safe_path(m.CONFIG))
        if args.action == "status":
            result = status(m, cfg, args.path)
            code = 0 if result["authorized"] else 3
        else:
            result = [describe(p, entry) for p, entry in sorted(cfg.get("project_bindings", {}).items())]
    else:
        with m.locked(m.RULE_CLI_WAIT):
            cfg = m.read_json(m.safe_path(m.CONFIG))
            paths = [Path(p).expanduser().resolve() for p in args.paths]
            if args.action == "add":
                if len(paths) > 1 and (args.local is not None or args.remote is not None):
                    raise m.SyncError("Use one path with --local or --remote")
                result = {"added": [_add(m, cfg, p, args.local, args.remote) for p in paths]}
                _check_folders(m, cfg, paths + [Path(e["main"]) for e in result["added"]])
            else:
                result = {"removed": [_remove(m, cfg, p) for p in paths]}
            m.save_json(m.CONFIG, cfg)
            if args.action == "remove":
                m.session_queue.revoke(m, cfg)
    print(json.dumps(result, indent=2))
    return code
