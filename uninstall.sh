#!/usr/bin/env bash
set -euo pipefail
claude plugin uninstall memory-sync@local-memory-sync --scope user
echo "Plugin removed. Memory, repository, local configuration and backups are preserved."
