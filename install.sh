#!/usr/bin/env bash
set -euo pipefail
umask 077
HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
DATA="${CLAUDE_MEMORY_SYNC_HOME:-$HOME/.local/share/claude-memory-sync}"
command -v python3 >/dev/null || { echo "Python 3.9+ required"; exit 1; }
python3 -c 'import sys; assert sys.version_info >= (3,9), "Python 3.9+ required"'
command -v git >/dev/null
command -v claude >/dev/null || { echo "Claude Code must be in PATH"; exit 1; }
if [ "$#" -eq 0 ]; then
  echo "Usage: bash install.sh --upgrade | --remote git@github.com:OWNER/PRIVATE_REPO.git --root ~/git --authorize-all --confirm-private"
  exit 2
fi
mkdir -p "$DATA"
chmod 700 "$DATA"
UPGRADE=0
if [ "$1" = "--upgrade" ]; then
  [ "$#" = 1 ] || { echo "--upgrade must be used alone"; exit 2; }
  python3 "$HERE/plugins/memory-sync/scripts/memory_sync.py" status >/dev/null
  UPGRADE=1
else
  python3 "$HERE/plugins/memory-sync/scripts/memory_sync.py" init "$@"
fi
# Same marketplace and plugin ID; never edit Claude/QualityLayer settings directly.
mkdir -p "$DATA/marketplace/.claude-plugin" "$DATA/marketplace/plugins/memory-sync"
cp "$HERE/.claude-plugin/marketplace.json" "$DATA/marketplace/.claude-plugin/"
cp -R "$HERE/plugins/memory-sync/.claude-plugin" "$HERE/plugins/memory-sync/hooks" "$HERE/plugins/memory-sync/scripts" "$DATA/marketplace/plugins/memory-sync/"
if [ "$UPGRADE" = 1 ]; then
  claude plugin marketplace update local-memory-sync
  claude plugin update memory-sync@local-memory-sync
else
  claude plugin marketplace add "$DATA/marketplace"
  claude plugin install memory-sync@local-memory-sync --scope user
fi
# Wrapper is a real executable, not a symlink that breaks cli.sh's sibling lookup.
mkdir -p "$HOME/.local/bin"
WRAPPER="$HOME/.local/bin/memory-sync"
CLI="$DATA/marketplace/plugins/memory-sync/scripts/cli.sh"
if [ ! -e "$WRAPPER" ] && [ ! -L "$WRAPPER" ] || { [ -L "$WRAPPER" ] && [ "$(readlink "$WRAPPER")" = "$CLI" ]; }; then
  python3 - "$WRAPPER" "$CLI" <<'PY'
import os, shlex, sys, tempfile
from pathlib import Path
path, cli = sys.argv[1:]
fd, tmp = tempfile.mkstemp(prefix=".memory-sync-", dir=str(Path(path).parent))
with os.fdopen(fd,"w") as f:
    f.write("#!/usr/bin/env bash\nexec bash "+shlex.quote(cli)+' "$@"\n')
os.chmod(tmp,0o700)
os.replace(tmp,path)
PY
else
  echo "Existing wrapper preserved: $WRAPPER"
fi
echo "Installed marketplace version 1.2.4-rc.1. Restart Claude Code, check claude plugin list."
echo "CLI: bash '$CLI' status"
echo "Add ~/.local/bin to PATH if needed. Global rules and encrypted sessions require explicit authorization."
