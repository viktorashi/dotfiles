# my-config

One tree, all machines.

There are no per-machine branches. Every machine checks out the same commit and
picks a *machine file* that says which packages it wants and where anything
unusual goes. Whatever differs between two machines is visible in one diff, in
one place.

Managed with [dotter](https://github.com/SuperCuber/dotter).

## Layout

```text
.dotter/
  global.toml          every package, and where each of its files goes
  machines/<name>.toml which packages this machine takes, and its overrides
  local.toml           generated, not tracked: names this machine
files/                 anything that gets placed somewhere
.hooks/<pkg>/          anything that gets run on deploy, if <pkg> is selected
```

Deployable files are claimed by an entry in `global.toml`. `files/certs-keys/`
also archives public certificates and signing keys for manual use; private keys
and trust decisions stay local. See `files/git/README.md` for the work identity
include that is enabled only in this arch-wsl machine's Git config.

If something is meant to be run rather than linked, it belongs in `.hooks/`, not
`files/`.

## Install

Nothing but a shell is required. The bootstrap installs `git` and `dotter`,
clones this repo to `~/.dotfiles`, and asks which machine this is.

```sh
curl -fsSL https://dot.viktorashi.dev | sh
```

PowerShell:

```powershell
irm https://dot.viktorashi.dev | iex
```

## Day to day

```sh
conf status          # git, against ~/.dotfiles
conflazygit          # lazygit, same
dot deploy           # apply the config
dot undeploy         # take it back off
dot watch            # redeploy on every change
```

Configs are linked, not copied, so editing `~/.zshrc` edits the file in the
repo. Whole directories that an app rewrites itself — `nvim`, `codex`,
`opencode`, `agents` — are linked as one unit on purpose: it is the only mode
where a file the app creates lands back in the repo without being asked.

## arch-wsl virtual storage

The desired virtual sizes for NB525004 live in
`files/wsl/arch-wsl-storage.json`, in whole GiB. They describe two
nested limits: Windows C: → WSL's ext4 VHD → the fast-cow XFS image.
They do **not** reserve physical Windows disk space.

From `~/.dotfiles` in WSL:

```sh
mise run storage-status    # read-only: desired and actual sizes
mise run storage-grow-xfs  # grow the existing mounted XFS to its desired size
```

Editing the JSON does not resize anything automatically. The XFS task verifies
the mount, loop device and image; it does not create, format or remount them.
It requires non-interactive sudo for an actual grow, and is safe to rerun after
an interrupted grow. To change the desired XFS cap, edit
fast_cow.virtual_size_gib, review mise run storage-status, then explicitly run
mise run storage-grow-xfs. A lower value is refused.

To grow the WSL VHD, run the following from **native Windows PowerShell**, not
from a WSL terminal. The first command is read-only. For -Apply, back up and
close all WSL work, then from a separate Windows terminal run wsl.exe --shutdown
(this stops ALL WSL distributions). The helper does not shut WSL down itself;
it checks that WSL is stopped, shows the exact VHD, and requires typing RESIZE
before calling wsl.exe --manage --resize. Reopen WSL and verify with mise run
storage-status.

To change the desired WSL virtual-disk cap, edit wsl.virtual_size_gib, run the
helper without -Apply to preview, then follow that explicit shutdown and
confirmation flow. Smaller targets are always refused by this helper.

```powershell
& '\\wsl.localhost\archlinux\home\istan\.dotfiles\scripts\wsl-vhd-resize.ps1'
# Apply only after reviewing the plan, saving WSL work, and running wsl.exe --shutdown:
& '\\wsl.localhost\archlinux\home\istan\.dotfiles\scripts\wsl-vhd-resize.ps1' -Apply
```

Both helpers refuse smaller configured sizes. XFS has no general in-place
shrink: reducing it requires a backup and migration to a newly created smaller
filesystem. Reducing the WSL ext4/VHD limit is a separate, offline, backup-first
operation; it is not implemented here. Never truncate a mounted XFS image.
Changing a virtual limit alone does not reclaim physical disk space.

## Adding a machine

1. Write `.dotter/machines/<name>.toml` — the package list, plus a `[files]`
   block for anything that lives somewhere else here.
2. Add `files/shell/machines/<name>.sh` and `.zsh` for `PATH` entries and
   anything else that is only true on that box. They are sourced at the end of
   `.profile` and `.zshrc`.
3. Deploy.

Machine-specific settings go in an include the app already understands, not in a
template. Only a format with no include mechanism gets templated.
