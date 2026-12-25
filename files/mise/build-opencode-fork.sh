#!/bin/sh
# Build the temporary VibeGuard-compatible OpenCode fork for mise's path tool.
# Revert by selecting the official npm:@opencode/cli version in config.toml.
set -eu

version=2.0.32-vg2
# Pinned commit from the fork's v2 mainline; update deliberately after testing.
revision=cda5b9dcad4c6d786d55948371fa5348236f5ff1
target="$HOME/.local/share/opencode-fork/$version"

if [ -x "$target/bin/opencode" ] && [ -x "$target/bin/opencode2" ]; then
	exit 0
fi
if [ -e "$target" ]; then
	echo "Refusing to overwrite incomplete installation: $target" >&2
	exit 1
fi

scratch_base=${TMPDIR:-/tmp/opencode}
mkdir -p "$scratch_base" "$(dirname "$target")"
scratch=$(mktemp -d "$scratch_base/opencode-fork.XXXXXXXX")
stage=$(mktemp -d "$(dirname "$target")/.${version}.XXXXXXXX")
trap 'rm -rf "$scratch" "$stage"' EXIT HUP INT TERM

git init -q "$scratch/source"
git -C "$scratch/source" fetch --depth 1 https://github.com/viktorashi/opencode.git "$revision"
git -C "$scratch/source" checkout --detach FETCH_HEAD
actual=$(git -C "$scratch/source" rev-parse HEAD)
if [ "$actual" != "$revision" ]; then
	echo "Unexpected fork revision (expected $revision, got $actual)." >&2
	exit 1
fi

mise install bun@1.4.2 node@26.15.0
(
	cd "$scratch/source"
	mise exec bun@1.4.2 node@26.15.0 -- bun install --frozen-lockfile
	OPENCODE_CHANNEL=latest OPENCODE_VERSION=2.0.32+vibeguard.2 \
		mise exec bun@1.4.2 node@26.15.0 -- bun run --cwd packages/cli build --single --skip-install --outdir="$scratch/build"
)
set -- "$scratch"/build/cli-*/bin/opencode
if [ "$#" -ne 1 ] || [ ! -f "$1" ]; then
	echo 'Expected exactly one OpenCode build artifact.' >&2
	exit 1
fi
mkdir -p "$stage/bin"
install -m 755 "$1" "$stage/bin/opencode"
ln -s opencode "$stage/bin/opencode2"
mv "$stage" "$target"
