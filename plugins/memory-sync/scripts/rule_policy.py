"""Local discovery and ownership checks for Claude's global Markdown rules."""
import os
from pathlib import Path
import re
import stat
import unicodedata


# Fallback for Pilot Shell installations without a manifest. Exact root names
# from maxritter/qualitylayer at v10.0.0 and v11.0.10, pilot/rules/*.md.
PILOT = frozenset(name + ".md" for name in (
    "browser-automation", "cli-tools", "code-review-reception", "development-practices",
    "documentation-sync", "mcp-servers", "mobile-development", "response-shape",
    "standards-backend", "standards-blazor", "standards-dotnet", "standards-frontend",
    "standards-golang", "standards-python", "standards-typescript", "task-and-workflow",
    "testing", "verification",
))
LEGACY = re.compile(r"[a-z0-9][a-z0-9_-]{0,119}\.md")


def key(name):
    """Compare exclusions and ownership conservatively on case-insensitive macOS."""
    return unicodedata.normalize("NFC", name).casefold()


def valid(name):
    return (isinstance(name, str) and name.endswith(".md")
            and all(part and not part.startswith(".") and not part.endswith(".")
                    and part == part.strip() and part.isprintable()
                    and not any(c in part for c in "\\:*?[]")
                    and len(part.encode()) <= 255 for part in name.split("/")))


def broad(m, cfg):
    # An alternate CLAUDE_CONFIG_DIR must never inherit broad discovery.
    return str(m.config_dir()) in cfg.get("global_rule_profiles", [])


def _manifest(m, path):
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(mode) or path.stat().st_size > 16 * 1024 * 1024:
        raise ValueError
    obj = m.read_json(m.safe_path(path))
    if not isinstance(obj, dict):
        raise ValueError
    return obj


def ownership(m):
    """Never infer ownership from prose in the rule itself or execute installers."""
    config = m.config_dir()
    managed = set(PILOT)
    try:
        pilot = _manifest(m, config / ".pilot-manifest.json")
        if pilot is not None:
            if not isinstance(pilot["files"], list):
                raise ValueError
            for path in pilot["files"]:
                if not isinstance(path, str):
                    raise ValueError
                path = os.path.normpath(path)
                if key(path).startswith("rules/"):
                    managed.add(key(path[6:]))
        # Quality Layer records absolute file and symlink paths, including
        # installations outside the default state directory.
        homes = {m.HOME / ".qualitylayer"}
        override = Path(os.environ.get("QUALITYLAYER_HOME", ""))
        if override.is_absolute():
            homes.add(override)
        root = key(os.path.normpath(config / "rules"))
        for home in homes:
            manifest = _manifest(m, home / "manifest.json")
            if manifest is None:
                continue
            if manifest["schema"] not in (1, 2) or not isinstance(manifest["entries"], list):
                raise ValueError
            for item in manifest["entries"]:
                path = item["path"]
                if not isinstance(path, str) or not os.path.isabs(path):
                    raise ValueError
                absolute = key(os.path.normpath(path))
                if absolute == root:
                    raise ValueError
                if absolute.startswith(root + "/"):
                    managed.add(absolute[len(root) + 1:])
    except (KeyError, TypeError, ValueError, OSError, RecursionError, m.SyncError):
        raise m.SyncError("Cannot verify Pilot or Quality Layer manifest. Global rules paused.") from None
    return managed


def protected(reserved, name):
    parts = key(name).split("/")
    return any("/".join(parts[:i]) in reserved for i in range(1, len(parts) + 1))


class Policy:
    def __init__(self, m, cfg):
        self.m = m
        self.cfg = cfg
        self.all = broad(m, cfg)
        self.reserved = ownership(m)
        self.excluded = {key(n) for n in cfg.get("global_rule_excluded", [])}
        self.exact = {m.rule_name(n) for n in cfg.get("global_rules", [])}

    def protects(self, name):
        return protected(self.reserved, name)

    def permits(self, name):
        return (valid(name) and key(name) not in self.excluded and not self.protects(name)
                and (self.all or name in self.exact or self.m.matches_rule_pattern(self.cfg, name)))


def _walk(m, root, recursive):
    m.safe_path(root)
    if not root.exists():
        return
    if not root.is_dir():
        raise m.SyncError("Rules path is not a directory")

    def fail(exc):
        raise exc

    for parent, dirs, files in os.walk(root, onerror=fail, followlinks=False):
        dirs[:] = [d for d in dirs if recursive and not d.startswith(".")
                   and not (Path(parent) / d).is_symlink()]
        for filename in files:
            if filename.endswith(".md") and not filename.startswith("."):
                yield (Path(parent) / filename).relative_to(root).as_posix()


def check_path(m, root, name, cache):
    """Check every component, including paths missing on the receiving client."""
    current = m.safe_path(root)
    for part in name.split("/"):
        if current not in cache:
            entries = {}
            if current.exists():
                if not current.is_dir():
                    raise m.SyncError("Non-directory in rule path")
                for entry in current.iterdir():
                    entries.setdefault(key(entry.name), set()).add(entry.name)
            cache[current] = entries
        if cache[current].get(key(part), set()) - {part}:
            raise m.SyncError("Rule filename collision")
        current = m.safe_path(current, part)
    return current


def read_rule(m, path):
    if not path.exists():
        return None
    if not path.is_file() or path.stat().st_size > m.MAX_FILE:
        raise m.SyncError("Invalid or oversized rule")
    data = path.read_bytes()
    if len(data) > m.MAX_FILE or m.SECRET.search(data) or b"\0" in data:
        raise m.SyncError("Oversized rule, binary data or possible credential")
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        raise m.SyncError("Non-UTF8 rule") from None
    return data


class Inventory:
    """Combine both copies and the baseline without following links or importing content."""
    def __init__(self, m, cfg, shared, statepath):
        policy = Policy(m, cfg)
        local = m.config_dir() / "rules"
        mode = m.rule_pattern_mode(cfg)
        left = set(_walk(m, local, policy.all))
        right = set(_walk(m, shared, policy.all))
        previous = m.read_json(m.safe_path(statepath)) if statepath.exists() else {}
        self.protected = sorted(n for n in left | right if policy.protects(n))
        self.skipped = {}
        self.names = []
        self.preserve = {}
        candidates = left | policy.exact | set(previous)
        if policy.all or mode == "both":
            candidates |= right
        cache = {}
        total = 0
        for name in sorted(candidates):
            if policy.all and not valid(name):
                self.skipped[name] = "Unsupported rule path"
                continue
            if not policy.permits(name):
                continue
            try:
                sizes = []
                for root in (local, shared):
                    path = check_path(m, root, name, cache)
                    if policy.all:
                        sizes.append(len(read_rule(m, path) or b""))
                    elif path.is_symlink() or (path.exists() and not path.is_file()):
                        raise m.SyncError("Nonregular rule")
            except (m.SyncError, OSError) as exc:
                if not policy.all and name in policy.exact:
                    raise
                self.skipped[name] = str(exc) if isinstance(exc, m.SyncError) else "Unreadable rule"
                if name in previous:
                    self.preserve[name] = previous[name]
                continue
            self.names.append(name)
            # Bound the merged set too, even if each client holds a different half.
            total += max(sizes, default=0)
            if len(self.names) > m.MAX_FILES or total > 20 * 1024 * 1024:
                raise m.SyncError("Too many authorized rules or more than 20 MiB of rules")
        self.local = sorted(left.intersection(self.names))
        self.remote = sorted(right.intersection(self.names))
