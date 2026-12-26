#!/usr/bin/env python3
"""Inspect and grow the configured arch-wsl XFS image; never shrink it."""

import argparse
import fcntl
import json
import os
import re
import shutil
import socket
import stat
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

GIB = 1024**3
DEFAULT_CONFIG = (
    Path(__file__).resolve().parent.parent / "files/wsl/arch-wsl-storage.json"
)


@dataclass(frozen=True)
class Snapshot:
    image: Path
    mountpoint: Path
    loop_device: str
    image_bytes: int
    image_allocated_bytes: int
    loop_bytes: int
    xfs_bytes: int
    xfs_block_bytes: int
    root_bytes: int


def positive_gib(value: object, key: str) -> int:
    if type(value) is not int or value < 1 or value > ((2**63 - 1) // GIB):
        raise ValueError(f"{key} must be a positive whole number of GiB")
    return value * GIB


def read_config(path: Path) -> dict:
    config = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(config, dict):
        raise TypeError("storage config must be a JSON object")
    try:
        machine = config["machine"]
        wsl = config["wsl"]
        xfs = config["fast_cow"]
        if not isinstance(machine, str) or not machine:
            raise ValueError("machine must be a non-empty hostname")
        if not isinstance(wsl["distribution"], str) or not wsl["distribution"]:
            raise ValueError("wsl.distribution must be non-empty")
        if not isinstance(wsl["windows_drive"], str) or not re.fullmatch(
            r"[A-Za-z]", wsl["windows_drive"]
        ):
            raise ValueError("wsl.windows_drive must be one Windows drive letter")
        wsl_bytes = positive_gib(wsl["virtual_size_gib"], "wsl.virtual_size_gib")
        xfs_bytes = positive_gib(xfs["virtual_size_gib"], "fast_cow.virtual_size_gib")
        for key in ("image", "mountpoint"):
            if not isinstance(xfs[key], str) or not Path(xfs[key]).is_absolute():
                raise ValueError(f"fast_cow.{key} must be an absolute path")
        if xfs_bytes >= wsl_bytes:
            raise ValueError("fast-cow image must be smaller than the WSL virtual disk")
    except (KeyError, TypeError) as error:
        raise ValueError(f"invalid storage config: {error}") from error
    return config


def output(*args: str) -> str:
    return subprocess.run(args, check=True, text=True, capture_output=True).stdout


def block_bytes(device: str) -> int:
    st = os.stat(device)
    if not stat.S_ISBLK(st.st_mode):
        raise ValueError(f"not a block device: {device}")
    sysfs = Path(f"/sys/dev/block/{os.major(st.st_rdev)}:{os.minor(st.st_rdev)}/size")
    return int(sysfs.read_text(encoding="utf-8").strip()) * 512


def inspect(config: dict) -> Snapshot:
    if socket.gethostname().casefold() != config["machine"].casefold():
        raise ValueError("hostname does not match the configured machine")
    if os.environ.get("WSL_DISTRO_NAME") != config["wsl"]["distribution"]:
        raise ValueError("WSL distribution does not match the configured machine")

    image = Path(config["fast_cow"]["image"])
    mountpoint = Path(config["fast_cow"]["mountpoint"])
    st = image.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
        raise ValueError(
            "backing image must be a regular, non-symlink file with one link"
        )

    mounts = json.loads(
        output(
            "findmnt", "-J", "-M", str(mountpoint), "-o", "TARGET,SOURCE,FSTYPE,OPTIONS"
        )
    )["filesystems"]
    if len(mounts) != 1:
        raise ValueError("expected exactly one matching XFS mount")
    mount = mounts[0]
    device = mount["source"]
    if Path(mount["target"]).resolve() != mountpoint.resolve():
        raise ValueError("configured mountpoint does not match the mounted filesystem")
    if mount["fstype"] != "xfs" or "rw" not in mount["options"].split(","):
        raise ValueError("configured mount must be writable XFS")
    if not re.fullmatch(r"/dev/loop[0-9]+", device):
        raise ValueError(f"configured mount is not backed by a loop device: {device}")
    device_mounts = json.loads(output("findmnt", "-J", "-S", device, "-o", "TARGET"))[
        "filesystems"
    ]
    if (
        len(device_mounts) != 1
        or Path(device_mounts[0]["target"]).resolve() != mountpoint.resolve()
    ):
        raise ValueError("expected exactly one mount of the loop device")

    loops = json.loads(
        output(
            "losetup",
            "-J",
            "-j",
            str(image),
            "-O",
            "NAME,BACK-FILE,OFFSET,SIZELIMIT,RO",
        )
    )["loopdevices"]
    if len(loops) != 1:
        raise ValueError("backing image must have exactly one loop attachment")
    loop = loops[0]
    if (
        loop["name"] != device
        or not os.path.samefile(image, loop["back-file"])
        or loop["offset"] != 0
        or loop["sizelimit"] != 0
        or loop["ro"]
    ):
        raise ValueError("loop attachment does not match the mounted writable image")

    info = output("xfs_info", str(mountpoint))
    geometry = re.search(r"^data\s*=\s*bsize=(\d+)\s+blocks=(\d+)", info, re.MULTILINE)
    if not geometry:
        raise ValueError("cannot determine XFS data geometry")
    block_size, blocks = map(int, geometry.groups())
    root = json.loads(output("findmnt", "-J", "-M", "/", "-o", "SOURCE,FSTYPE"))[
        "filesystems"
    ]
    if len(root) != 1 or root[0]["fstype"] != "ext4":
        raise ValueError("expected an ext4 WSL root filesystem")
    if st.st_dev != os.stat(root[0]["source"]).st_rdev:
        raise ValueError("backing image is not on the WSL root filesystem")

    return Snapshot(
        image=image,
        mountpoint=mountpoint,
        loop_device=device,
        image_bytes=st.st_size,
        image_allocated_bytes=st.st_blocks * 512,
        loop_bytes=block_bytes(device),
        xfs_bytes=block_size * blocks,
        xfs_block_bytes=block_size,
        root_bytes=block_bytes(root[0]["source"]),
    )


def growth_plan(snapshot: Snapshot, target: int) -> tuple[bool, bool, bool]:
    if snapshot.xfs_block_bytes <= 0:
        raise ValueError("invalid XFS block size")
    if (
        snapshot.xfs_bytes > snapshot.loop_bytes
        or snapshot.loop_bytes > snapshot.image_bytes
    ):
        raise ValueError(
            "XFS, loop and image sizes are inconsistent; refusing to modify them"
        )
    if target < snapshot.image_bytes:
        raise ValueError("refusing to shrink: XFS cannot generally be reduced in place")
    if target >= snapshot.root_bytes:
        raise ValueError("fast-cow target must fit inside the current WSL virtual disk")
    if target % snapshot.xfs_block_bytes:
        raise ValueError("fast-cow target is not aligned to the XFS block size")
    return (
        target > snapshot.image_bytes,
        target > snapshot.loop_bytes,
        target > snapshot.xfs_bytes,
    )


def report(config: dict, snapshot: Snapshot) -> None:
    xfs_target = positive_gib(
        config["fast_cow"]["virtual_size_gib"], "fast_cow.virtual_size_gib"
    )
    wsl_target = positive_gib(config["wsl"]["virtual_size_gib"], "wsl.virtual_size_gib")
    print(f"Machine: {config['machine']} / WSL {config['wsl']['distribution']}")
    print(
        f"WSL disk: desired {wsl_target // GIB} GiB; actual {snapshot.root_bytes / GIB:g} GiB"
    )
    print(
        f"XFS: desired {xfs_target // GIB} GiB; image {snapshot.image_bytes / GIB:g} GiB; "
        f"loop {snapshot.loop_bytes / GIB:g} GiB; filesystem {snapshot.xfs_bytes / GIB:g} GiB"
    )
    print(
        f"XFS mount: {snapshot.mountpoint} <- {snapshot.loop_device} <- {snapshot.image}"
    )
    print(f"WSL root free (guest-visible): {shutil.disk_usage('/').free / GIB:.1f} GiB")
    windows_mount = Path("/mnt") / config["wsl"]["windows_drive"].lower()
    if windows_mount.is_mount():
        print(
            f"Windows {config['wsl']['windows_drive'].upper()}: free (mounted view): "
            f"{shutil.disk_usage(windows_mount).free / GIB:.1f} GiB; "
            "the PowerShell helper reports the registered VHD file"
        )
    else:
        print("Windows host capacity is unavailable inside this WSL session.")
    print(
        f"Backing image allocated blocks (sparse estimate): {snapshot.image_allocated_bytes / GIB:.1f} GiB"
    )
    if wsl_target < snapshot.root_bytes:
        print(
            "WARNING: WSL target is smaller than the actual disk; shrinking is not supported here."
        )
    elif wsl_target > snapshot.root_bytes:
        print(
            "WSL growth is pending; use scripts/wsl-vhd-resize.ps1 from Windows PowerShell."
        )
    try:
        extend, refresh, grow = growth_plan(snapshot, xfs_target)
        print(
            "XFS action: "
            + ("grow required" if extend or refresh or grow else "already matches")
        )
    except ValueError as error:
        print(f"XFS action: REFUSED — {error}")
    print("Sizes are virtual limits, not reservations of physical Windows disk space.")


def privileged(*args: str) -> None:
    command = list(args) if os.geteuid() == 0 else ["sudo", "-n", *args]
    subprocess.run(command, check=True)


def run_with_fd(command: list[str], fd: int) -> None:
    if os.geteuid() == 0:
        subprocess.run(command, check=True, pass_fds=(fd,))
    else:
        subprocess.run(
            ["sudo", "-n", "--preserve-fds", str(fd), *command],
            check=True,
            pass_fds=(fd,),
        )


def grow(config: dict) -> None:
    image = Path(config["fast_cow"]["image"])
    target = positive_gib(
        config["fast_cow"]["virtual_size_gib"], "fast_cow.virtual_size_gib"
    )
    # Validate before opening and never follow a substituted final symlink.
    inspect(config)
    fd = os.open(image, os.O_RDWR | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK)
    loop_fd = -1
    mount_fd = -1
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("backing image changed to a non-regular file")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        before = inspect(config)
        opened = os.fstat(fd)
        current = image.lstat()
        if (opened.st_dev, opened.st_ino) != (current.st_dev, current.st_ino):
            raise ValueError("backing image changed during inspection")
        extend, refresh, resize = growth_plan(before, target)
        report(config, before)
        if not (extend or refresh or resize):
            return
        loop_fd = os.open(
            before.loop_device, os.O_RDONLY | os.O_CLOEXEC | os.O_NONBLOCK
        )
        mount_fd = os.open(
            before.mountpoint, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC
        )
        loop_stat = os.fstat(loop_fd)
        mount_stat = os.fstat(mount_fd)
        loop_source = os.stat(before.loop_device)
        if (loop_stat.st_rdev, mount_stat.st_dev, mount_stat.st_ino) != (
            loop_source.st_rdev,
            os.stat(before.mountpoint).st_dev,
            os.stat(before.mountpoint).st_ino,
        ):
            raise ValueError(
                "loop or mount identity changed while opening stable handles"
            )
        if os.geteuid() != 0:
            privileged(
                "true"
            )  # Refuse before touching the image if sudo is unavailable.
        for tool in ("losetup", "xfs_growfs"):
            if shutil.which(tool) is None:
                raise ValueError(f"required tool not found: {tool}")
        if shutil.disk_usage(image.parent).free < GIB:
            raise ValueError(
                "less than 1 GiB is free on the image's backing filesystem"
            )
        if extend:
            # Allocating just the final byte via posix_fallocate extends the
            # sparse image without filling its entire new virtual range. Unlike
            # ftruncate, this can't reduce the file if another actor grew it first.
            os.posix_fallocate(fd, target - 1, 1)
            if os.fstat(fd).st_size != target:
                raise ValueError(
                    "image size changed concurrently; refusing further resize"
                )
        current = inspect(config)
        if (os.fstat(fd).st_dev, os.fstat(fd).st_ino) != (
            current.image.lstat().st_dev,
            current.image.lstat().st_ino,
        ):
            raise ValueError("backing image was replaced during growth")
        if current.loop_device != before.loop_device or current.image_bytes != target:
            raise ValueError("loop attachment or backing image changed unexpectedly")
        if current.loop_bytes > target or current.xfs_bytes > target:
            raise ValueError(
                "refusing to resize a device or XFS already larger than target"
            )
        if current.loop_bytes < target:
            run_with_fd(["losetup", "-c", f"/proc/self/fd/{loop_fd}"], loop_fd)
        current = inspect(config)
        if current.loop_device != before.loop_device or current.loop_bytes != target:
            raise ValueError("loop capacity or backing image changed unexpectedly")
        if current.xfs_bytes < target:
            # -d only grows; unlike -D it cannot request an XFS shrink.
            run_with_fd(["xfs_growfs", "-d", f"/proc/self/fd/{mount_fd}"], mount_fd)
        after = inspect(config)
        if (
            after.image_bytes != target
            or after.loop_bytes != target
            or after.xfs_bytes != target
        ):
            raise ValueError(
                "grow verification failed; rerun status before taking action"
            )
        print("XFS grow verified.")
        report(config, after)
    finally:
        if mount_fd >= 0:
            os.close(mount_fd)
        if loop_fd >= 0:
            os.close(loop_fd)
        os.close(fd)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("status", "grow-xfs"))
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    args = parser.parse_args()
    try:
        config = read_config(args.config)
        if args.action == "status":
            report(config, inspect(config))
        else:
            grow(config)
        return 0
    except (
        OSError,
        ValueError,
        KeyError,
        subprocess.CalledProcessError,
        json.JSONDecodeError,
    ) as error:
        print(f"wsl-storage: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
