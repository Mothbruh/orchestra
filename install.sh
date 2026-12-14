#!/bin/sh
# Installs the ticket orchestration workflow for Herdr and Rex. See README.md.
#   ./install.sh [--root DIR] [--yes]
set -e
command -v python3 >/dev/null 2>&1 || { echo "install.sh: python3 is required (macOS: xcode-select --install, or brew install python)"; exit 1; }
exec python3 "$(cd "$(dirname "$0")" && pwd)/install.py" "$@"
