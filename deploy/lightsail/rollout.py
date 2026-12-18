"""Promote a tested pair on the Lightsail host. Invoked by auto-deploy.sh."""

import argparse
import fcntl
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

REGISTRY = os.getenv("FAIRMIND_IMAGE_REGISTRY", "ghcr.io/adhit-r")
ORIGIN = os.getenv("FAIRMIND_HEALTH_ORIGIN", "https://app.fairmind.xyz").rstrip("/")
SERVICES = ("backend", "frontend", "worker-api", "cloudflared")
MARKER = Path(".deployed")
RELEASE = Path(".release.json")
PREVIOUS = Path(".previous.json")
FAILED = Path(".failed")
LOCK = Path(".admission.lock")

# Executed inside a one-off container, using the same connection as the app.
# A slow provider can leave a live job without progress for several minutes.
# Only the worker protocol has an authoritative expiry time.
ACTIVITY = '''
from sqlalchemy import text
from database.connection import db_manager
with db_manager.engine.connect() as db:
    row = db.execute(text("""
        SELECT
          (SELECT count(*) FROM governance_evaluation_jobs WHERE status = 'running'),
          (SELECT count(*) FROM governance_evaluation_suite_attempts
           WHERE technical_status IN ('leased','running') AND lease_expires_at::timestamptz > clock_timestamp())
    """)).one()
    print(*row)
'''

# Import both listeners and check the application's database pool with its real
# settings. Avoid starting a second set of background tasks on the production DB.
PREFLIGHT = """
import asyncio
from api.main import SKIPPED_ROUTERS, init_database, close_database, health_service
from api.worker_main import app
if SKIPPED_ROUTERS:
    raise SystemExit(f"Missing candidate routers: {SKIPPED_ROUTERS}")
async def check():
    await init_database()
    try:
        if (await health_service.get_readiness_status())["status"] != "ready":
            raise SystemExit("Candidate database readiness check failed")
    finally:
        await close_database()
asyncio.run(check())
"""


def run(*command, **kwargs):
    return subprocess.run(
        command, check=True, text=True, stdout=subprocess.PIPE, **kwargs
    ).stdout.strip()


def write(path, body):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(body + "\n")
    tmp.replace(path)


def approved_pair(sha):
    """Missing manifest is expected during CI. Transport errors must surface."""
    ref = f"{REGISTRY}/fairmind-backend:release-{sha}"
    try:
        run("docker", "pull", "--quiet", ref, stderr=subprocess.PIPE)
    except subprocess.CalledProcessError as error:
        if (
            "manifest unknown" in error.stderr.lower()
            or f"{ref}: not found" in error.stderr
        ):
            return None
        print(error.stderr, file=sys.stderr)
        raise
    labels = json.loads(
        run("docker", "image", "inspect", "--format", "{{json .Config.Labels}}", ref)
    )
    digests = {app: labels["io.fairmind." + app] for app in ("backend", "frontend")}
    if labels["org.opencontainers.image.revision"] != sha or any(
        not re.fullmatch("sha256:[0-9a-f]{64}", digest) for digest in digests.values()
    ):
        raise ValueError(
            "Release manifest does not match requested revision and image pair"
        )
    return digests


def running_images():
    ids = {}
    for name in SERVICES:
        container = run("docker", "compose", "ps", "-q", "--status", "running", name)
        if not container or "\n" in container:
            raise RuntimeError(f"Expected one running {name}")
        image_id = run("docker", "inspect", "--format", "{{.Image}}", container)
        if not re.fullmatch("sha256:[0-9a-f]{64}", image_id):
            raise RuntimeError(f"Cannot establish the image for {name}")
        ids[name] = image_id
    return ids


def check_ready(images):
    def get(url):
        return run("curl", "-fsS", "--max-time", "4", url)

    def payload(image):
        # Compose may reuse a container if a new index wraps an identical image.
        return run(
            "docker",
            "image",
            "inspect",
            "--format",
            "{{json .RootFS.Layers}} {{json .Config}}",
            image,
        )

    ids = running_images()
    for service in ("frontend", "backend", "worker-api"):
        desired = images["backend" if service == "worker-api" else service]
        if payload(ids[service]) != payload(desired):
            raise RuntimeError(f"{service} does not match the approved image")
    if "FairMind" not in get(ORIGIN + "/login"):
        raise RuntimeError("Login page unavailable")
    status = json.loads(get(ORIGIN + "/api/proxy/health"))
    if status.get("status") != "healthy" or status.get("skipped_routers") != []:
        raise RuntimeError("Unhealthy API or missing routers")
    if json.loads(get(ORIGIN + "/api/proxy/health/ready")).get("status") != "ready":
        raise RuntimeError("Database unavailable")
    if json.loads(get("http://127.0.0.1:8100/health/ready")).get("status") not in (
        "ready",
        "disabled",
    ):
        raise RuntimeError("Worker supervisor has no recent successful contact")
    return ids


def rollout(sha, pair, previous):
    obsolete = (
        json.loads(PREVIOUS.read_text()).get("digests", {}) if PREVIOUS.exists() else {}
    )
    snapshot = {}
    images = {
        app: f"{REGISTRY}/fairmind-{app}@{digest}" for app, digest in pair.items()
    }
    run("git", "merge-base", "--is-ancestor", "HEAD", sha)
    for image in images.values():
        run("docker", "pull", "--quiet", image)

    with LOCK.open("rb") as drain:
        try:
            fcntl.flock(drain, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("Evaluation admission in progress, deferring deployment")
            return
        migration = ["docker", "compose", "run", "--rm", "--no-deps", "-T", "migrate"]
        env = dict(os.environ, FAIRMIND_MIGRATION_IMAGE=images["backend"])
        if previous:
            last = run(*migration, "python", "-", env=env, input=ACTIVITY).splitlines()[
                -1
            ]
            if not re.fullmatch(r"[0-9]+ [0-9]+", last):
                raise RuntimeError("Cannot verify evaluation activity")
            if last != "0 0":
                print(f"Active jobs and leases: {last}, deferring deployment")
                return
            if not RELEASE.exists() and not PREVIOUS.exists():
                write(
                    PREVIOUS,
                    json.dumps({"revision": previous, "images": running_images()}),
                )
        run("git", "merge", "--ff-only", "--quiet", sha)
        # Failures and interrupted attempts require investigation before retry.
        # A newer approved commit may still fix forward.
        write(FAILED, sha)
        print(f"Checking migration for {sha}", flush=True)
        subprocess.run(migration, check=True, env=env)
        print(f"Checking candidate startup for {sha}", flush=True)
        subprocess.run([*migration, "python", "-c", PREFLIGHT], check=True, env=env)
        if previous:
            snapshot = json.loads(
                (RELEASE if RELEASE.exists() else PREVIOUS).read_text()
            )
            if snapshot["revision"] != previous:
                raise RuntimeError("Prior deployment marker and receipt disagree")
            for app in ("backend", "frontend"):
                run(
                    "docker", "tag", snapshot["images"][app], f"fairmind-{app}:previous"
                )
            write(PREVIOUS, json.dumps(snapshot))
        for app, image in images.items():
            run("docker", "tag", image, f"fairmind-{app}")
        # Never let Compose recreate the serving backend before migrate succeeds.
        print(f"Switching services to {sha}", flush=True)
        run("docker", "compose", "up", "-d", "--no-deps", "--no-build", *SERVICES)

    # Release admission first. The new worker must see an actual poll or heartbeat.
    for _ in range(int(os.getenv("READY_TRIES", "36"))):
        try:
            ids = check_ready(images)
        except (RuntimeError, subprocess.CalledProcessError, ValueError) as exc:
            print(f"Waiting for readiness: {exc}", file=sys.stderr)
            time.sleep(float(os.getenv("READY_PAUSE", "5")))
            continue
        write(RELEASE, json.dumps({"revision": sha, "digests": pair, "images": ids}))
        write(MARKER, sha)
        FAILED.unlink()
        print(f"deployed {sha}")
        # Keep both the serving and rollback images. Releases can share payloads.
        for app in pair:
            old = obsolete.get(app)
            if old and old not in (pair[app], snapshot.get("digests", {}).get(app)):
                subprocess.run(
                    ["docker", "image", "rm", f"{REGISTRY}/fairmind-{app}@{old}"],
                    check=False,
                )
        return True
    raise RuntimeError(
        "Deployment failed readiness. Inspect .failed and .previous.json before recovery."
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--bootstrap",
        action="store_true",
        help="first installation in a maintenance window",
    )
    args = parser.parse_args()
    previous = MARKER.read_text().strip() if MARKER.exists() else ""
    if args.bootstrap:
        LOCK.touch(mode=0o644, exist_ok=True)
        LOCK.chmod(0o644)
    if not LOCK.is_file() or (not args.bootstrap and not previous):
        raise RuntimeError("Use --bootstrap for the initial installation")
    run("git", "diff", "--quiet", "HEAD")
    run("git", "fetch", "--quiet", "origin", "main")
    newest = run("git", "rev-parse", "origin/main")
    if newest == previous:
        return
    candidates = (
        [newest]
        if args.bootstrap
        else run(
            "git",
            "rev-list",
            "--first-parent",
            "--max-count=12",
            f"{previous}..origin/main",
        ).splitlines()
    )
    for sha in candidates:
        if FAILED.exists() and FAILED.read_text().strip() == sha:
            raise RuntimeError(
                f"Deployment of {sha} previously failed. Inspect the journal before retrying."
            )
        pair = approved_pair(sha)
        if pair:
            accepted = rollout(sha, pair, previous)
            if not accepted and args.bootstrap:
                raise RuntimeError("Bootstrap deferred until active evaluations finish")
            return
    print(f"Waiting for an approved release through {newest}")
    if args.bootstrap:
        raise RuntimeError("First installation needs an approved main revision")


if __name__ == "__main__":
    with Path(".deploy.lock").open("a") as mutex:
        try:
            fcntl.flock(mutex, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            sys.exit("Deployment already running")
        main()
