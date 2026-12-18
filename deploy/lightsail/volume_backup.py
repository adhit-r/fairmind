"""Snapshot the running backend's three volumes or verify a remote copy in isolation."""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

VOLUMES = ("uploads", "datasets", "models")
STAMP = "volumes-%Y%m%dT%H%M%SZ.tar"


def read(*command):
    return subprocess.check_output(command, text=True).strip()


def sha256(stream):
    digest = hashlib.sha256()
    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
        digest.update(chunk)
    return digest.hexdigest()


def check_archive(path, restore=None):
    """Only materialize ordinary files and directories inside a fresh temp dir."""
    roots = set()
    counts = dict.fromkeys(VOLUMES, 0)
    with tarfile.open(path, "r:") as archive:
        for entry in archive:
            parts = Path(entry.name).parts
            if not parts or parts[0] not in VOLUMES or ".." in parts:
                raise ValueError("Unexpected path in volume backup")
            if entry.isdir():
                if len(parts) == 1:
                    roots.add(parts[0])
                if restore:
                    (restore / entry.name).mkdir()
                continue
            if not entry.isfile() or len(parts) < 2:
                raise ValueError("Unsupported link or special file in volume backup")
            counts[parts[0]] += 1
            if restore:
                target = restore / entry.name
                with archive.extractfile(entry) as src, target.open("xb") as dest:
                    shutil.copyfileobj(src, dest)
                with target.open("rb") as restored, archive.extractfile(entry) as src:
                    if sha256(restored) != sha256(src):
                        raise ValueError("Restored file checksum mismatch")
    if roots != set(VOLUMES):
        raise ValueError("Incomplete volume backup")
    return counts


def snapshot(remote, scratch):
    container = read("docker", "compose", "ps", "-q", "--status", "running", "backend")
    if not container or "\n" in container:
        raise RuntimeError("Expected one running backend")
    mounts = json.loads(
        read("docker", "inspect", "--format", "{{json .Mounts}}", container)
    )
    names = {
        m["Name"]
        for m in mounts
        if m["Type"] == "volume" and m["Destination"] in {f"/app/{v}" for v in VOLUMES}
    }
    if len(names) != len(VOLUMES):
        raise RuntimeError("Missing expected backend volumes")
    image = read("docker", "inspect", "--format", "{{.Image}}", container)
    name = datetime.now(UTC).strftime(STAMP)
    path = scratch / name
    # Read the exact mounts from the running container. A misspelled volume name
    # passed to docker run -v could create an empty replacement behind our back.
    with path.open("xb") as output:
        subprocess.run(
            [
                "docker",
                "run",
                "--rm",
                "--network",
                "none",
                "--read-only",
                "--volumes-from",
                container + ":ro",
                "--entrypoint",
                "tar",
                image,
                "--hard-dereference",
                "-C",
                "/app",
                "-cf",
                "-",
                *VOLUMES,
            ],
            stdout=output,
            check=True,
        )
    check_archive(path)
    with path.open("rb") as stream:
        digest = sha256(stream)
    obj = f"{remote}/{name}"
    subprocess.run(["rclone", "copyto", path, obj, "--immutable"], check=True)
    with subprocess.Popen(["rclone", "cat", obj], stdout=subprocess.PIPE) as proc:
        if sha256(proc.stdout) != digest or proc.wait() != 0:
            raise RuntimeError("Remote volume backup readback failed")
    marker = scratch / "marker"
    marker.write_text(digest + "\n")
    subprocess.run(
        ["rclone", "copyto", marker, obj + ".sha256", "--immutable"], check=True
    )
    print(f"Verified {name} ({path.stat().st_size} bytes, sha256 {digest})")


def verify(remote, scratch):
    listing = read(
        "rclone", "lsf", remote, "--files-only", "--include", "volumes-*.tar.sha256"
    )
    marker = max(
        (
            item
            for item in listing.splitlines()
            if re.fullmatch(r"volumes-[0-9]{8}T[0-9]{6}Z\.tar\.sha256", item)
        ),
        default=None,
    )
    if not marker:
        raise RuntimeError("No complete remote volume backup")
    name = marker.removesuffix(".sha256")
    stamp = datetime.strptime(name, STAMP).replace(tzinfo=UTC)
    age = (datetime.now(UTC) - stamp).total_seconds()
    if not 0 <= age <= int(os.getenv("MAX_BACKUP_AGE_HOURS", "30")) * 3600:
        raise RuntimeError(f"Volume backup age outside required window ({age:.0f}s)")
    digest = read("rclone", "cat", f"{remote}/{marker}")
    path = scratch / name
    with path.open("xb") as output:
        subprocess.run(["rclone", "cat", f"{remote}/{name}"], stdout=output, check=True)
    with path.open("rb") as stream:
        if sha256(stream) != digest:
            raise RuntimeError("Remote volume backup checksum mismatch")
    counts = check_archive(path, restore=scratch)
    print(f"Restored {name}, age {age:.0f}s, sha256 {digest}")
    for volume, count in counts.items():
        print(f"{volume}: {count} files verified")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("snapshot", "verify"))
    args = parser.parse_args()
    remote = os.getenv("VOLUME_BACKUP_REMOTE", "").rstrip("/")
    if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*:.+", remote):
        parser.error("Set VOLUME_BACKUP_REMOTE to an off-host rclone destination")
    os.umask(0o077)
    started = time.monotonic()
    with tempfile.TemporaryDirectory() as scratch:
        operation = snapshot if args.mode == "snapshot" else verify
        operation(remote, Path(scratch))
    print(f"{args.mode} completed in {time.monotonic() - started:.1f}s")
