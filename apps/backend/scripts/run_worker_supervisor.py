#!/usr/bin/env python3
"""Run the evaluation supervisor (P1 S5) on the worker host, as user ``fmworker``.

    python scripts/run_worker_supervisor.py                    # claim and run attempts until stopped
    python scripts/run_worker_supervisor.py --print-public-jwk # the issuer key's publicJwk, to register

Reads only its environment (systemd: EnvironmentFile=/etc/fairmind/worker.env), never the app's
.env, and never needs the API's secrets:

  FAIRMIND_WORKER_API_URL         http://127.0.0.1:8100 on the Lightsail host (worker-api's loopback port)
  FAIRMIND_WORKER_SERVICE_TOKEN   from scripts/mint_worker_token.py
  FAIRMIND_WORKER_ACCESS_CLIENT_ID / _SECRET   Cloudflare Access service token, only through a tunnel
  FAIRMIND_WORKER_KMS_KEY_ID      ARN of the ECC_NIST_EDWARDS25519 KMS key (needs kms:Sign, kms:GetPublicKey)
  FAIRMIND_WORKER_ISSUER_ID / _KEY_ID / _EVALUATOR_ID   the registered issuer key and evaluator
  AWS_DEFAULT_REGION, AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY  the IAM user that may sign
  SANDBOX_*                       docs/operations/rootless-docker-sandbox.md, step 11

Setup and kill switches: docs/operations/rootless-docker-sandbox.md.
"""

import argparse
import json
import logging
import os
import signal
import sys
import threading
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(BACKEND)]

POLL_SECONDS = 5.0


def _required(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        sys.exit(f"{name} is not set")
    return value


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--print-public-jwk", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

    import boto3
    import httpx
    from botocore.config import Config

    from config.sandbox_settings import SandboxSettings
    from src.infrastructure.sandbox.launcher import SandboxConfig, SandboxLauncher, SandboxUnavailable
    from src.infrastructure.worker.api_client import LeaseStop, WorkerApiClient, WorkerRetry
    from src.infrastructure.worker.signer import KmsEd25519Signer, public_jwk
    from src.application.evaluation_worker_adapters import ADAPTERS
    from src.infrastructure.worker.supervisor import SignerIdentity, Supervisor

    # Short timeouts: signing happens inside a 60 s lease.
    kms = boto3.client("kms", config=Config(connect_timeout=3, read_timeout=5,
                                            retries={"max_attempts": 2, "mode": "standard"}))
    signer = KmsEd25519Signer(kms, _required("FAIRMIND_WORKER_KMS_KEY_ID"))
    if args.print_public_jwk:
        print(json.dumps(public_jwk(signer.public_key)))
        return

    headers = {}
    if os.environ.get("FAIRMIND_WORKER_ACCESS_CLIENT_ID"):
        headers = {
            "CF-Access-Client-Id": _required("FAIRMIND_WORKER_ACCESS_CLIENT_ID"),
            "CF-Access-Client-Secret": _required("FAIRMIND_WORKER_ACCESS_CLIENT_SECRET"),
        }
    http = httpx.Client(base_url=_required("FAIRMIND_WORKER_API_URL"), headers=headers, timeout=30.0)
    launcher = SandboxLauncher(SandboxConfig.from_settings(SandboxSettings()))
    supervisor = Supervisor(
        WorkerApiClient(http, _required("FAIRMIND_WORKER_SERVICE_TOKEN")),
        launcher,
        signer,
        SignerIdentity(
            issuer_id=_required("FAIRMIND_WORKER_ISSUER_ID"),
            key_id=_required("FAIRMIND_WORKER_KEY_ID"),
            evaluator_id=_required("FAIRMIND_WORKER_EVALUATOR_ID"),
        ),
        adapters=ADAPTERS,
    )
    log = logging.getLogger("supervisor")
    # systemd stop (SIGTERM, KillMode=mixed) lets the attempt in hand finish, then exits.
    stopping = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stopping.set())
    while not stopping.is_set():
        wait = POLL_SECONDS
        try:
            if supervisor.run_once() is not None:
                wait = 0  # look for the next attempt straight away
        except SandboxUnavailable as error:  # checked before claiming, so nothing is leased
            log.error("sandbox unavailable, not claiming: %s", error)
            wait = 60
        except WorkerRetry as error:
            log.warning("worker API unavailable: %s", error)
        except LeaseStop as error:  # a claim refused: expired token, worker disabled, or API off
            log.error("claim refused: %s", error)
            wait = 60
        stopping.wait(wait)


if __name__ == "__main__":
    main()
