#!/usr/bin/env python3
"""Mint the service token an evaluation worker host presents to the :8100 worker API.

    uv run python scripts/mint_worker_token.py --org-id <org> --subject <subject> --ttl-hours 168

Operator-only: it needs the API's JWT_SECRET and database credentials, and has no
HTTP surface. It refuses unless an active worker identity is registered for exactly
that organization and subject. The token goes to stdout only; nothing logs it.
Rotation is manual: mint a new token before the old one expires.
"""

import argparse
import sys
from datetime import timedelta
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(BACKEND), str(BACKEND / "src" / "infrastructure" / "db")]

from sqlalchemy import text  # noqa: E402

MAX_TTL_HOURS = 720


class MintRefused(Exception):
    pass


def mint_worker_token(session_factory, *, org_id: str, subject: str, ttl_hours: int) -> str:
    from config.auth import PrincipalKind, TokenType, UserRole, auth_manager
    from src.api.evaluation_permissions import EVALUATION_WORKER_PERMISSION

    for value in (org_id, subject):
        if not value or value != value.strip() or len(value) > 200:
            raise MintRefused("organization and subject must be non-empty and trimmed")
    if not 1 <= ttl_hours <= MAX_TTL_HOURS:
        raise MintRefused(f"--ttl-hours must be between 1 and {MAX_TTL_HOURS}")
    with session_factory() as session:
        status = session.scalar(
            text(
                "SELECT status FROM governance_evaluation_worker_identities "
                "WHERE org_id=:org_id AND principal_subject=:subject"
            ),
            {"org_id": org_id, "subject": subject},
        )
    if status != "active":
        raise MintRefused("no active worker identity is registered for that subject")
    return auth_manager.jwt_manager.create_token(
        {
            "sub": subject,
            "user_id": subject,
            "email": subject,  # verify_token requires the claim; services have no mailbox
            "roles": [UserRole.API_USER.value],
            "permissions": [EVALUATION_WORKER_PERMISSION],
            "token_type": TokenType.ACCESS.value,
            "principal_kind": PrincipalKind.SERVICE.value,
            "organization_id": org_id,
        },
        timedelta(hours=ttl_hours),
    )


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--org-id", required=True)
    parser.add_argument("--subject", required=True)
    parser.add_argument("--ttl-hours", required=True, type=int)
    args = parser.parse_args(argv)

    from api.composition.evaluation_worker_jobs import build_worker_session_factory_from_settings

    factory = build_worker_session_factory_from_settings()
    try:
        token = mint_worker_token(
            factory, org_id=args.org_id, subject=args.subject, ttl_hours=args.ttl_hours
        )
    except MintRefused as error:
        print(f"refused: {error}", file=sys.stderr)
        return 2
    finally:
        factory.kw["bind"].dispose()
    print(token)
    return 0


if __name__ == "__main__":
    sys.exit(main())
