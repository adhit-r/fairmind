#!/usr/bin/env python3
"""Register the worker identity a worker host's service token is minted for.

    uv run python scripts/register_worker_identity.py --org-id <org> --subject <subject> \
        --worker-type fairmind_worker --created-by <operator user id>

Operator-only, like mint_worker_token.py: it needs database credentials and has no
HTTP surface. Claims match the identity's worker type against each suite's worker
type. It refuses an unknown worker type and an existing identity for that subject.
Prints the new identity id.
"""

import argparse
import hashlib
import sys
import uuid
from datetime import timezone
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(BACKEND), str(BACKEND / "src" / "infrastructure" / "db")]

from sqlalchemy import text  # noqa: E402
from sqlalchemy.exc import IntegrityError  # noqa: E402


class RegisterRefused(Exception):
    pass


def register_worker_identity(
    session_factory, *, org_id: str, subject: str, worker_type: str, created_by: str
) -> str:
    from src.domain.assurance.evaluation_v2 import WORKER_TYPES, canonical_json

    for value in (org_id, subject, created_by):
        if not value or value != value.strip() or len(value) > 200:
            raise RegisterRefused("organization, subject and created-by must be non-empty and trimmed")
    if worker_type not in WORKER_TYPES:
        raise RegisterRefused(f"--worker-type must be one of {sorted(WORKER_TYPES)}")
    capabilities = canonical_json({"workerType": worker_type})
    identity_id = str(uuid.uuid4())
    with session_factory() as session:
        try:
            session.execute(
                text(
                    "INSERT INTO governance_evaluation_worker_identities "
                    "(id, org_id, principal_subject, worker_type, capabilities_json, "
                    "capabilities_hash, status, created_by, created_at) "
                    "VALUES (:id, :org_id, :subject, :worker_type, :capabilities, "
                    ":capabilities_hash, 'active', :created_by, :created_at)"
                ),
                {
                    "id": identity_id,
                    "org_id": org_id,
                    "subject": subject,
                    "worker_type": worker_type,
                    "capabilities": capabilities,
                    "capabilities_hash": hashlib.sha256(capabilities.encode("utf-8")).hexdigest(),
                    "created_by": created_by,
                    "created_at": session.scalar(text("SELECT clock_timestamp()"))
                    .astimezone(timezone.utc).isoformat(),
                },
            )
            session.commit()
        except IntegrityError as error:
            raise RegisterRefused(
                "refused by the database (unknown organization or subject already registered)"
            ) from error
    return identity_id


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--org-id", required=True)
    parser.add_argument("--subject", required=True)
    parser.add_argument("--worker-type", required=True)
    parser.add_argument("--created-by", required=True)
    args = parser.parse_args(argv)

    from api.composition.evaluation_worker_jobs import build_worker_session_factory_from_settings

    factory = build_worker_session_factory_from_settings()
    try:
        identity_id = register_worker_identity(
            factory, org_id=args.org_id, subject=args.subject,
            worker_type=args.worker_type, created_by=args.created_by,
        )
    except RegisterRefused as error:
        print(f"refused: {error}", file=sys.stderr)
        return 2
    finally:
        factory.kw["bind"].dispose()
    print(identity_id)
    return 0


if __name__ == "__main__":
    sys.exit(main())
