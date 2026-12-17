"""Versions of a saved report and the deliveries of each approved version."""

from sqlalchemy import text

from api.routes import evidence_packs
from database.connection import db_manager
from src.infrastructure.email.resend_service import email_service
from tests.test_system_assurance_schedule_api import PREFIX, scope  # noqa: F401  (scope is a fixture)


def _approve(owner, definition, month: str) -> dict:
    preview = owner.post(f"{PREFIX}/preview", json={
        "system_id": definition["systemId"], "assignment_id": definition["assignmentId"],
        "date_from": f"2026-{month}-01", "date_to": f"2026-{month}-28", "definition_id": definition["id"],
    })
    assert preview.status_code == 200, preview.text
    approved = owner.post(f"{PREFIX}/{preview.json()['id']}/approve", json={"revision": preview.json()["revision"]})
    assert approved.status_code == 200, approved.text
    return approved.json()


def _row(report_id: str):
    with db_manager.SessionLocal() as db:
        return tuple(db.execute(text("SELECT * FROM governance_audit_reports WHERE id = :id"), {"id": report_id}).one())


def test_versions_list_only_approved_rows_of_this_org_and_definition(scope):
    owner, viewer, stranger, definition = scope
    first, second = _approve(owner, definition, "08"), _approve(owner, definition, "09")
    unapproved = owner.post(f"{PREFIX}/preview", json={
        "system_id": definition["systemId"], "assignment_id": definition["assignmentId"],
        "date_from": "2026-10-01", "date_to": "2026-10-28", "definition_id": definition["id"],
    }).json()
    url = f"{PREFIX}/definitions/{definition['id']}/versions"
    versions = viewer.get(url).json()
    assert [(v["id"], v["number"], v["current"]) for v in versions] == [(second["id"], 2, True), (first["id"], 1, False)]
    assert unapproved["id"] not in {v["id"] for v in versions}
    assert versions[0]["counts"].keys() == {"controls", "evidence", "findings"} and versions[0]["approvedBy"]
    assert stranger.get(url).status_code == 404


def test_deliveries_are_org_isolated_and_mutator_only(scope):
    owner, viewer, stranger, definition = scope
    report = _approve(owner, definition, "08")
    url = f"{PREFIX}/versions/{report['id']}/deliveries"
    assert viewer.post(url, json={"email": "auditor@acme.test"}).status_code == 403
    assert owner.post(url, json={"email": "not-an-address"}).status_code == 422
    created = owner.post(url, json={"email": "auditor@acme.test"})
    assert created.status_code == 200, created.text
    assert viewer.get(url).json() == [created.json()]
    assert stranger.get(url).status_code == 404
    assert stranger.post(url, json={"email": "x@acme.test"}).status_code == 404
    assert stranger.post(f"{PREFIX}/deliveries/{created.json()['id']}/retry").status_code == 404
    assert owner.post(url, json={"email": "AUDITOR@acme.test"}).status_code == 409


def test_unconfigured_email_fails_visibly_and_retry_resends_the_same_version(scope, monkeypatch):
    owner, viewer, _, definition = scope
    report = _approve(owner, definition, "08")
    before = _row(report["id"])
    monkeypatch.setattr(email_service, "api_key", None)
    url = f"{PREFIX}/versions/{report['id']}/deliveries"
    failed = owner.post(url, json={"email": "auditor@acme.test"}).json()
    assert (failed["status"], failed["reason"], failed["deliveredAt"]) == ("failed", "Email is not configured", None)
    assert viewer.post(f"{PREFIX}/deliveries/{failed['id']}/retry").status_code == 403

    sent = []

    async def fake_send(to, subject, html, filename, pdf):
        sent.append((to, filename, pdf[:4]))

    monkeypatch.setattr(email_service, "api_key", "test-key")
    monkeypatch.setattr(email_service, "send_report_pdf", fake_send)
    retried = owner.post(f"{PREFIX}/deliveries/{failed['id']}/retry").json()
    assert retried["id"] == failed["id"] and retried["status"] == "delivered" and retried["reason"] is None and retried["deliveredAt"]
    assert sent == [("auditor@acme.test", f"system-assurance-{report['id']}.pdf", b"%PDF")]
    assert _row(report["id"]) == before
    assert owner.post(f"{PREFIX}/deliveries/{failed['id']}/retry").status_code == 409


def test_auditor_pack_delivery_links_the_pack(scope, monkeypatch):
    owner, viewer, stranger, definition = scope
    report = _approve(owner, definition, "08")
    url = f"{PREFIX}/versions/{report['id']}/auditor-pack"
    assert viewer.post(url).status_code == 403
    assert stranger.post(url).status_code == 404
    # The fixture's framework is outside the clause map: the pack API refuses and no delivery is left behind.
    assert owner.post(url).status_code == 422
    assert owner.get(f"{PREFIX}/versions/{report['id']}/deliveries").json() == []
    monkeypatch.setattr(evidence_packs, "clause_frameworks", lambda: [{"key": "schedule-api-test"}])
    made = owner.post(url)
    assert made.status_code == 200, made.text
    delivery = made.json()["delivery"]
    assert (delivery["channel"], delivery["status"], delivery["packId"]) == ("auditor_pack", "shared", made.json()["packId"])
    assert made.json()["token"] and viewer.get(f"{PREFIX}/versions/{report['id']}/deliveries").json() == [delivery]


def test_recipient_addresses_are_checked_without_a_regex():
    from api.routes.report_versions import _is_email

    assert _is_email("risk@acme.example")
    for bad in ("", "acme.example", "a@b", "a@@b.c", "a b@c.d", "a@b.", "a@.b", "a@b.c,d@e.f", "!@!." + "!." * 50000):
        assert not _is_email(bad), bad
