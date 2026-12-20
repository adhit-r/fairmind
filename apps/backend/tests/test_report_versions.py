"""Versions of a saved report and the deliveries of each approved version."""

import csv
import io
import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import text

from scripts.setup_db import AIUC_WORKBOOK, OECD_PRINCIPLES
from src.application.services.evidence_pack_service import verify_manifest
from src.application.services.framework_catalog_service import FrameworkCatalogService
from src.application.services.governance_assurance_service import GovernanceAssuranceService
from tests.test_report_routes import AIG, _exec, _org_of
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


def test_unsupported_framework_does_not_create_a_delivery(scope):
    owner, viewer, stranger, definition = scope
    report = _approve(owner, definition, "08")
    url = f"{PREFIX}/versions/{report['id']}/auditor-pack"
    assert viewer.post(url).status_code == 403
    assert stranger.post(url).status_code == 404
    assert owner.post(url).status_code == 422
    assert owner.get(f"{PREFIX}/versions/{report['id']}/deliveries").json() == []


def _catalogue_report(scope, key="iso-42001"):
    owner, _, _, definition = scope
    sid = definition["systemId"]
    with db_manager.SessionLocal() as db:
        catalogue = FrameworkCatalogService(db)
        if key == "aiuc-1":
            version = catalogue.import_workbook_bytes(AIUC_WORKBOOK.read_bytes(), source_filename=AIUC_WORKBOOK.name, actor_id="test")
        elif key == "oecd-ai":
            version = catalogue.import_principles_json(OECD_PRINCIPLES, actor_id="test")
        else:
            version = catalogue.import_catalogue_framework(key, actor_id="test")
        assignment, _ = GovernanceAssuranceService(db).assign_framework(_org_of(sid), sid, version.version_id)
    saved = owner.post(f"{PREFIX}/definitions", json={
        "title": "Quarterly inspection", "system_id": sid, "assignment_id": assignment["id"],
    })
    assert saved.status_code == 201, saved.text
    return _approve(owner, saved.json(), "08")


@pytest.mark.parametrize(("key", "catalogue"), [("iso-42001", "ISO42001"), ("aiuc-1", "AIUC1"), ("oecd-ai", "OECDAI")])
def test_approved_pack_freezes_real_report_and_share_lifecycle(scope, key, catalogue):
    owner, viewer, _, _ = scope
    report = _catalogue_report(scope, key)
    before = _row(report["id"])
    base = f"{PREFIX}/versions/{report['id']}"
    # A live rebuild would export a different system and later evidence outside this period.
    _exec("UPDATE governance_ai_systems SET name = 'Renamed after signoff' WHERE id = :id", id=report["systemId"])
    made = owner.post(f"{base}/auditor-pack")
    assert made.status_code == 200, made.text
    result = made.json()
    pid = result["packId"]
    url = f"{AIG}/packs/{pid}"
    public = f"/api/v1/public/packs/{pid}"
    response = viewer.get(public, params={"t": result["token"]})
    assert response.status_code == 200, response.text
    document = response.json()
    manifest = document["manifest"]
    assert manifest["frameworks"] == [catalogue]
    assert manifest["approvedReport"] == report
    assert manifest["approvedReport"]["data"]["controls"]
    assert "Renamed after signoff" not in json.dumps(manifest)
    assert "organisation" not in manifest and "ledger" not in manifest
    assert verify_manifest(manifest, document["manifestHash"])["intact"]
    assert viewer.get(f"{url}/download").json()["manifest"] == manifest
    rows = list(csv.DictReader(io.StringIO(viewer.get(f"{url}/download?format=csv").content.decode("utf-8-sig"))))
    assert rows[0]["sha256"] == report["sha256"]
    assert sum(r["section"] == "controls" for r in rows) == len(report["data"]["controls"])
    assert viewer.get(f"{base}/deliveries").json() == [result["delivery"]]
    assert owner.post(f"{base}/auditor-pack").status_code == 409
    assert owner.delete(f"{url}/share").status_code == 200
    assert viewer.get(public, params={"t": result["token"]}).status_code == 404
    assert viewer.get(f"{base}/deliveries").json()[0]["status"] == "revoked"
    renewed = owner.post(f"{base}/auditor-pack")
    assert renewed.status_code == 200
    renewal = renewed.json()
    # An old pack must not reactivate a second link through the generic share route.
    assert owner.post(f"{url}/share").status_code == 409
    _exec("UPDATE governance_evidence_packs SET share_expires_at = '2000-01-01T00:00:00+00:00' WHERE id = :id", id=renewal["packId"])
    assert viewer.get(f"/api/v1/public/packs/{renewal['packId']}", params={"t": renewal["token"]}).status_code == 410
    assert viewer.get(f"{base}/deliveries").json()[-1]["status"] == "expired"
    assert owner.post(f"{url}/share").status_code == 200
    assert owner.post(f"{url}/share").status_code == 200  # rotate this one link
    assert _row(report["id"]) == before


def test_two_simultaneous_send_attempts_create_only_one_shared_pack(scope):
    owner, _, _, _ = scope
    report = _catalogue_report(scope)
    base = f"{PREFIX}/versions/{report['id']}"
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: owner.post(f"{base}/auditor-pack"), range(2)))
    assert sorted(r.status_code for r in responses) == [200, 409]
    assert len(owner.get(f"{base}/deliveries").json()) == 1


def test_delivery_failure_rolls_back_pack_and_link(scope, monkeypatch):
    from api.routes import report_versions

    owner, _, _, _ = scope
    report = _catalogue_report(scope)
    base = f"{PREFIX}/versions/{report['id']}"
    before = owner.get(f"{AIG}/packs").json()
    insert = report_versions.insert_pack

    def interrupt(*args, **kwargs):
        insert(*args, **kwargs)
        from fastapi import HTTPException
        raise HTTPException(status_code=503, detail="Delivery interrupted")

    monkeypatch.setattr(report_versions, "insert_pack", interrupt)
    assert owner.post(f"{base}/auditor-pack").status_code == 503
    assert owner.get(f"{AIG}/packs").json() == before
    assert owner.get(f"{base}/deliveries").json() == []


def test_invalid_approved_digest_never_exports(scope):
    owner, _, _, _ = scope
    report = _catalogue_report(scope)
    _exec("UPDATE governance_audit_reports SET narrative = 'Changed' WHERE id = :id", id=report["id"])
    base = f"{PREFIX}/versions/{report['id']}"
    assert owner.post(f"{base}/auditor-pack").status_code == 409
    assert owner.get(f"{base}/deliveries").json() == []


def test_recipient_addresses_are_checked_without_a_regex():
    from api.routes.report_versions import _is_email

    assert _is_email("risk@acme.example")
    for bad in ("", "acme.example", "a@b", "a@@b.c", "a b@c.d", "a@b.", "a@.b", "a@b.c,d@e.f", "!@!." + "!." * 50000):
        assert not _is_email(bad), bad
