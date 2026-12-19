"""Tests for scripts/check_write_paths.py: the catalogue result and hand-made graphs."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import check_write_paths as cwp  # noqa: E402


def step(sid, kind, nxt=(), permission="None"):
    return {
        "id": sid,
        "kind": kind,
        "permission": permission,
        "runsWithoutApproval": "Yes",
        "next": [{"to": t, "label": lab} for t, lab in nxt],
    }


EXT = "Write (external, scoped to approved change, time-bound)"


def only_write(wf):
    (w,) = [w for w in cwp.check_workflow(wf)["writes"] if w["class"] == "external"]
    return w


def test_classify():
    assert cwp.classify(EXT) == "external"
    assert cwp.classify("Write (scoped to the approved change)") == "external"
    assert cwp.classify("Write (FairMind records only)") == "internal"
    assert cwp.classify("Read (scoped, short-lived)") == "none"


def test_gated_branch_and_ungated_bypass():
    wf = {"id": "w", "steps": [
        step("t", "trigger", [("s", None)]),
        step("s", "suggest", [("ask", "needs review"), ("act", "fast path")]),
        step("ask", "ask", [("act", "approved"), ("f", "rejected")]),
        step("act", "act", [("f", None)], EXT),
        step("f", "file"),
    ]}
    w = only_write(wf)
    assert w["paths"] == 2
    assert [p["route"] for p in w["ungated_paths"]] == [["t", "s", "act"]]
    assert w["gated_exit_labels"] == ["approved"]


def test_cycle_terminates_and_stays_gated():
    wf = {"id": "w", "steps": [
        step("t", "trigger", [("ask", None)]),
        step("ask", "ask", [("act", "approved"), ("revise", "changes"), ("esc", "sla")]),
        step("revise", "suggest", [("ask", None)]),
        step("esc", "escalate", [("ask", None)]),
        step("act", "act", [("ask", "loop back")], EXT),
    ]}
    w = only_write(wf)
    assert w["paths"] == 1 and not w["ungated_paths"]


def test_rejected_exit_to_write_is_ungated():
    wf = {"id": "w", "steps": [
        step("t", "trigger", [("ask", None)]),
        step("ask", "ask", [("act", "approved"), ("cleanup", "rejected: reasons recorded")]),
        step("cleanup", "act", [], EXT),
        step("act", "act", [], EXT),
    ]}
    r = cwp.check_workflow(wf)
    by_step = {w["step"]: w for w in r["writes"]}
    assert not by_step["act"]["ungated_paths"]
    (p,) = by_step["cleanup"]["ungated_paths"]
    assert p["gated"] and not p["approved"] and p["last_gate_exit"] == "rejected: reasons recorded"
    assert cwp.derive_claims([r])["permission_rule"]["external_writes_with_ungated_path"] == ["w/cleanup"]


def test_permission_and_flag_rules_disagree():
    steps = [
        step("t", "trigger", [("ask", None)]),
        step("ask", "ask", [("act", "approved")]),
        step("act", "act", [], "Write (scoped to the approved change)"),
    ]
    flagged = cwp.check_workflow({"id": "a", "externalWrite": True, "steps": steps})
    unflagged = cwp.check_workflow({"id": "b", "externalWrite": False, "steps": steps})
    c = cwp.derive_claims([flagged, unflagged])
    assert c["permission_rule"]["external_write_steps"] == 2
    assert c["flag_rule"]["external_write_steps"] == 1
    assert c["rule_disagreements"] == [{
        "workflow": "b", "step": "act", "permission": "Write (scoped to the approved change)",
        "externalWrite_flag": False, "permission_rule": "external", "flag_rule": "internal",
    }]


def test_write_before_gate_is_ungated():
    wf = {"id": "w", "steps": [
        step("t", "trigger", [("act", None)]),
        step("act", "act", [("ask", None)], EXT),
        step("ask", "ask", [("t", "again")]),
    ]}
    assert len(only_write(wf)["ungated_paths"]) == 1


def test_dangling_edge_flagged_and_unreachable_write_has_no_paths():
    wf = {"id": "w", "steps": [
        step("t", "trigger", [("gone", None)]),
        step("act", "act", [], EXT),
    ]}
    r = cwp.check_workflow(wf)
    assert r["dangling_edges"] == [{"from": "t", "to": "gone", "label": None}]
    assert r["writes"][0]["paths"] == 0
    assert cwp.derive_claims([r])["permission_rule"]["external_writes_with_ungated_path"] == ["w/act"]


def test_catalogue():
    report = cwp.run(json.loads(cwp.CATALOGUE.read_text())["workflows"])
    c = report["claims"]
    # No size pin: adding a workflow without writes must not fail this test. The dated report keeps the totals.
    assert report["dangling_edges"] == []
    perm, flag = c["permission_rule"], c["flag_rule"]
    assert (perm["external_write_steps"], perm["external_writes_all_paths_gated"]) == (14, 13)
    assert (flag["external_write_steps"], flag["external_writes_all_paths_gated"]) == (9, 8)
    assert perm["external_writes_with_ungated_path"] == flag["external_writes_with_ungated_path"] == [
        "ai_incident_response/act"
    ]
    assert sorted(d["workflow"] for d in c["rule_disagreements"]) == [
        "agent_runaway_containment", "ai_red_teaming_programme", "deepfake_impersonation_defence",
        "inter_agent_trust_review", "llm_output_handling_review",
    ]
    assert len(c["workflows_with_ungated_internal_record_write_and_exception_gate"]) == 9
