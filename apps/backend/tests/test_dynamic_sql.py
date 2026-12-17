"""SQL builders reject unsupported identifiers before any database round trip."""

from uuid import uuid4

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session

from api.routes import agent, agent_traces, ai_governance, evaluation_runs, org_scope, shadow_ai
from database import governance_models as models
from src.application.services.eval_engines import stored
from src.infrastructure.db.repositories.evaluation_worker_queue_repository import _worker_timeouts


def test_creation_replay_only_looks_up_scoped_entities():
    with Session() as db, pytest.raises(ValueError, match="creation table"):
        ai_governance._already_created(db, "governance_policies", str(uuid4()), str(uuid4()))


def test_membership_id_expression_only_accepts_the_member_join_columns():
    assert "CAST(id AS TEXT)" in org_scope.plain_id("id")
    assert "CAST(m.user_id AS TEXT)" in org_scope.ORG_MEMBER_USER_IDS
    assert "CAST(m.org_id AS TEXT)" in org_scope.ORG_MEMBER_USER_IDS
    with pytest.raises(ValueError, match="membership column"):
        org_scope.plain_id("m.role")


def test_job_progress_cannot_reassign_a_job():
    with Session() as db, pytest.raises(ValueError, match="job fields"):
        evaluation_runs._update_job(db, str(uuid4()), done=1, system_id=str(uuid4()))


def test_shadow_state_updates_cannot_move_a_finding():
    with Session() as db, pytest.raises(ValueError, match="finding fields"):
        shadow_ai._set_state(db, str(uuid4()), uuid4().hex, None, status="open", org_id=str(uuid4()))


def test_trace_readers_cannot_choose_arbitrary_columns():
    with Session() as db, pytest.raises(ValueError, match="projection"):
        agent_traces._tool_steps(db, str(uuid4()), "t.trace_id, s.input")


def test_trace_context_counts_only_the_text_fields():
    assert agent_traces._length("input", "error") == (
        "COALESCE(length(input), 0) + COALESCE(length(error), 0)"
    )
    with pytest.raises(ValueError, match="trace text columns"):
        agent_traces._length("input", "trace_id")


def test_stored_evaluation_reader_requires_a_scoped_source():
    with pytest.raises(ValueError, match="evaluation source"):
        stored._exists("FROM autopilot_events")


def test_osquery_only_uses_catalogued_app_lists():
    for platform in ("darwin", "windows"):
        assert " IN (" in agent.schedule(platform)["fm_ai_started"]["query"]
    with pytest.raises(ValueError, match="catalogue"):
        agent._sql_list([uuid4().hex])


@pytest.mark.parametrize("domain", ["company%.test", "company_name.test", "company's.test", "two words.test"])
def test_osquery_validates_every_company_domain_at_query_construction(domain):
    valid = "fairmind.xyz"
    query = agent.account_tables([valid], "darwin")["fm_cursor_account"]["query"]
    assert f"= '{valid}'" in query and f"LIKE '%.{valid}'" in query
    with pytest.raises(ValueError, match="company domains"):
        agent.account_tables([valid, domain], "darwin")


@pytest.mark.parametrize(
    "builder, valid, other",
    [
        (models._lower_hex64, "content_hash", "created_at"),
        (models._canonical_envelope_nonce, "envelope_nonce", "content_hash"),
        (models._canonical_utc_timestamp, "created_at", "envelope_nonce"),
    ],
)
def test_check_constraints_only_accept_their_own_schema_columns(builder, valid, other):
    assert valid in builder(valid)
    with pytest.raises(ValueError, match="column"):
        builder(other)


def test_worker_timeouts_are_bound_as_text_without_changing_the_statement():
    dialect = postgresql.dialect()
    first = _worker_timeouts(4100, 1200).compile(dialect=dialect)
    second = _worker_timeouts(5700, 800).compile(dialect=dialect)
    assert str(first) == str(second)
    assert first.params == {"statement_ms": "4100", "lock_ms": "1200"}
    assert second.params == {"statement_ms": "5700", "lock_ms": "800"}
