#!/bin/sh
set -eu

command -v mise >/dev/null 2>&1 || {
	echo "mise is unavailable; skipping configured global tools" >&2
	exit 0
}

# WORKAROUND: build the pinned fork selected by mise before installing tools.
# Revert by selecting the official npm release and removing this invocation.
repo_root=$(CDPATH='' cd -- "$(dirname -- "$0")/../../.." && pwd)
"$repo_root/files/mise/build-opencode-fork.sh"

# Global runtimes and npm CLIs are declared in files/mise/config.toml.
# @types/bun remains a local dev dependency because TypeScript language servers
# resolve declaration packages from the current project, not global npm installs.
mise install
