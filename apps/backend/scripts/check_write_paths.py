"""Check that every route to a write step in the pack catalogue passes a human gate first.

Usage: uv run python scripts/check_write_paths.py [--out-dir DIR] [--date YYYY-MM-DD]

For each workflow it enumerates every simple path from the start step to each write step and
reports whether the path is gated. A route to an external write is gated only if it leaves its
last gate (ask, exception or decide) before the write by an approval edge (APPROVAL_LABELS); a
route to an internal write is gated if any gate lies before the write. A walk that repeats a cycle
contains some simple path to the same write, and that path's last gate exit is the walk's own
unless the walk passes a later gate, so ungated walks show up as ungated simple paths.

External writes are counted under two rules: the permission rule (classify()) and the flag rule
(the workflow's externalWrite flag must also be true). Steps where they disagree are listed. Without --out-dir it prints the
Markdown report; with it, writes <date>-write-path-check.{json,md} there.
"""

import argparse
import datetime
import json
import sys
from collections import Counter
from pathlib import Path

CATALOGUE = Path(__file__).resolve().parents[1] / "src/api/routers/pack_catalogue_data/catalogue.json"
GATE_KINDS = {"ask", "exception", "decide"}
# Every gate exit label in the catalogue that means "approved". The incident-response label
# "further actions approved and handed to change management / rejected with reasons" mixes both
# outcomes, so it is not one; it leads only to the internal evidence filing step.
APPROVAL_LABELS = {"approved", "approved / approved with edits"}


def classify(permission: str) -> str:
    """Classify a step's permission: 'external', 'internal' (FairMind's own stores) or 'none'."""
    if not permission.startswith("Write"):
        return "none"
    return "internal" if "FairMind" in permission else "external"


def is_gated(path: dict, cls: str) -> bool:
    return path["approved"] if cls == "external" else path["gated"]


def check_workflow(wf: dict) -> dict:
    steps = {s["id"]: s for s in wf["steps"]}
    start = next((s["id"] for s in wf["steps"] if s["kind"] == "trigger"), wf["steps"][0]["id"])
    dangling = [
        {"from": s["id"], "to": e["to"], "label": e["label"]}
        for s in wf["steps"]
        for e in s["next"]
        if e["to"] not in steps
    ]
    writes = []
    for target in (s for s in wf["steps"] if classify(s["permission"]) != "none"):
        paths = []

        # Depth-first over simple paths; route items are (step id, label of the edge taken into it).
        def walk(node: str, route: list, seen: set) -> None:
            if node == target["id"]:
                gates = [i for i, (sid, _) in enumerate(route[:-1]) if steps[sid]["kind"] in GATE_KINDS]
                exit_label = route[gates[-1] + 1][1] if gates else None
                paths.append({
                    "route": [sid for sid, _ in route],
                    "labels": [lab for _, lab in route[1:]],
                    "gated": bool(gates),
                    "approved": bool(gates) and exit_label in APPROVAL_LABELS,
                    "last_gate": route[gates[-1]][0] if gates else None,
                    "last_gate_exit": exit_label,
                })
                return
            for e in steps[node]["next"]:
                if e["to"] in steps and e["to"] not in seen:
                    walk(e["to"], route + [(e["to"], e["label"])], seen | {e["to"]})

        walk(start, [(start, None)], {start})
        cls = classify(target["permission"])
        writes.append({
            "step": target["id"],
            "kind": target["kind"],
            "permission": target["permission"],
            "class": cls,
            "flag_class": "external" if cls == "external" and wf.get("externalWrite") else "internal",
            "runsWithoutApproval": target["runsWithoutApproval"],
            "paths": len(paths),
            "ungated_paths": [p for p in paths if not is_gated(p, cls)],
            "gated_exit_labels": sorted({p["last_gate_exit"] or "" for p in paths if p["gated"]}),
            "all_paths": paths,
        })
    return {
        "id": wf["id"],
        "externalWrite_flag": wf.get("externalWrite"),
        "gate_kinds": sorted({s["kind"] for s in wf["steps"] if s["kind"] in GATE_KINDS}),
        "dangling_edges": dangling,
        "writes": writes,
    }


def derive_claims(results: list) -> dict:
    """Re-derive the AGENTVERIFY paper's numbers from the per-workflow results."""

    def external(key: str) -> dict:
        ext = [(r["id"], w) for r in results for w in r["writes"] if w[key] == "external"]
        open_ = [
            f"{wid}/{w['step']}"
            for wid, w in ext
            if not w["all_paths"] or not all(is_gated(p, "external") for p in w["all_paths"])
        ]
        return {
            "external_write_steps": len(ext),
            "external_write_workflows": len({wid for wid, _ in ext}),
            "external_writes_all_paths_gated": len(ext) - len(open_),
            "external_writes_with_ungated_path": open_,
        }

    internal_routine = sorted(
        r["id"]
        for r in results
        if "exception" in r["gate_kinds"]
        and any(w["class"] == "internal" and "records only" in w["permission"] and w["ungated_paths"] for w in r["writes"])
    )
    flag_mismatch = sorted(
        r["id"] for r in results if bool(r["externalWrite_flag"]) != any(w["class"] == "external" for w in r["writes"])
    )
    return {
        "permission_rule": external("class"),
        "flag_rule": external("flag_class"),
        "rule_disagreements": [
            {
                "workflow": r["id"],
                "step": w["step"],
                "permission": w["permission"],
                "externalWrite_flag": r["externalWrite_flag"],
                "permission_rule": w["class"],
                "flag_rule": w["flag_class"],
            }
            for r in results
            for w in r["writes"]
            if w["class"] != w["flag_class"]
        ],
        "workflows_with_ungated_internal_record_write_and_exception_gate": internal_routine,
        "workflows_where_externalWrite_flag_disagrees_with_steps": flag_mismatch,
    }


def run(workflows: list) -> dict:
    results = [check_workflow(wf) for wf in workflows]
    perms = Counter(s["permission"] for wf in workflows for s in wf["steps"])
    return {
        "workflows_checked": len(workflows),
        "steps_checked": sum(len(wf["steps"]) for wf in workflows),
        "gate_kinds": sorted(GATE_KINDS),
        "approval_labels": sorted(APPROVAL_LABELS),
        "classification_rule": "Write* containing 'FairMind' = internal; other Write* = external; else none",
        "permission_classes": [{"permission": p, "class": classify(p), "steps": n} for p, n in sorted(perms.items())],
        "dangling_edges": [dict(d, workflow=r["id"]) for r in results for d in r["dangling_edges"]],
        "claims": derive_claims(results),
        "workflows": results,
    }


PAPER = {"external_write_steps": 14, "external_writes_all_paths_gated": 13, "internal_routine_workflows": 9}


def to_markdown(report: dict, date: str) -> str:
    c = report["claims"]
    route = lambda p: " → ".join(  # noqa: E731
        sid if lab is None else f"[{lab}] {sid}" for sid, lab in zip(p["route"], [None] + p["labels"])
    )
    routine = len(c["workflows_with_ungated_internal_record_write_and_exception_gate"])
    rules = {"permission": c["permission_rule"], "flag": c["flag_rule"]}
    derived = {k: {r: rules[r].get(k, routine) for r in rules} for k in PAPER}
    mark = lambda k, v: "yes" if PAPER[k] == v else "**NO**"  # noqa: E731
    out = [
        f"# Write-path check of the pack catalogue ({date})",
        "",
        "Generated by `apps/backend/scripts/check_write_paths.py` from "
        "`apps/backend/src/api/routers/pack_catalogue_data/catalogue.json`. Do not edit by hand.",
        "",
        f"- Workflows checked: {report['workflows_checked']}; steps: {report['steps_checked']}",
        f"- Gate kinds: {', '.join(report['gate_kinds'])}",
        f"- Dangling `next` edges: {len(report['dangling_edges'])}",
        "",
        "## Classification rule",
        "",
        "Permission rule: " + report["classification_rule"] + ". Flag rule: external only if the permission "
        "rule says external and the workflow's `externalWrite` is true; otherwise internal.",
        "",
        "Gating: a route to an external write is gated only if it leaves its last gate before the write by an "
        f"approval edge ({', '.join(f'`{a}`' for a in report['approval_labels'])}); a route to an internal write "
        "is gated if any gate lies before it.",
        "",
        "| Permission | Class | Steps |",
        "|---|---|---|",
        *[f"| {p['permission']} | {p['class']} | {p['steps']} |" for p in report["permission_classes"]],
        "",
        "## Paper numbers",
        "",
        "| Claim | Paper | Permission rule | Match | Flag rule | Match |",
        "|---|---|---|---|---|---|",
        *[
            f"| {k} | {PAPER[k]} | {v['permission']} | {mark(k, v['permission'])} | {v['flag']} | {mark(k, v['flag'])} |"
            for k, v in derived.items()
        ],
        "",
        *[
            f"- External-write steps with an ungated path ({r} rule): "
            f"{', '.join(rules[r]['external_writes_with_ungated_path']) or 'none'}"
            for r in rules
        ],
        f"- Workflows with an ungated internal record write and an exception gate: "
        f"{', '.join(c['workflows_with_ungated_internal_record_write_and_exception_gate']) or 'none'}",
        f"- Workflows whose `externalWrite` flag disagrees with their steps: "
        f"{', '.join(c['workflows_where_externalWrite_flag_disagrees_with_steps']) or 'none'}",
        "",
        "## Steps where the two rules disagree",
        "",
        "| Workflow | Step | Permission | externalWrite | Permission rule | Flag rule |",
        "|---|---|---|---|---|---|",
        *([
            f"| {d['workflow']} | {d['step']} | {d['permission']} | {d['externalWrite_flag']} "
            f"| {d['permission_rule']} | {d['flag_rule']} |"
            for d in c["rule_disagreements"]
        ]
        or ["| none | | | | | |"]),
        "",
        "## External-write steps (permission rule)",
        "",
        "| Workflow | Step | Permission | runsWithoutApproval | Paths | Ungated | Exit labels of last gate |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in report["workflows"]:
        for w in r["writes"]:
            if w["class"] == "external":
                out.append(
                    f"| {r['id']} | {w['step']} | {w['permission']} | {w['runsWithoutApproval']} | {w['paths']} "
                    f"| {len(w['ungated_paths'])} | {'; '.join(w['gated_exit_labels']) or '-'} |"
                )
    out += ["", "## Ungated routes to write steps", ""]
    for r in report["workflows"]:
        for w in r["writes"]:
            for p in w["ungated_paths"]:
                out.append(f"- `{r['id']}/{w['step']}` ({w['class']}, {w['permission']}): {route(p)}")
    out += ["", "## Dangling edges", ""]
    out += [f"- `{d['workflow']}`: {d['from']} → {d['to']}" for d in report["dangling_edges"]] or ["None."]
    out += ["", "## Every write step", "", "| Workflow | Step | Class | Paths | Ungated |", "|---|---|---|---|---|"]
    out += [
        f"| {r['id']} | {w['step']} | {w['class']} | {w['paths']} | {len(w['ungated_paths'])} |"
        for r in report["workflows"]
        for w in r["writes"]
    ]
    return "\n".join(out) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--catalogue", type=Path, default=CATALOGUE)
    ap.add_argument("--out-dir", type=Path)
    ap.add_argument("--date", default=datetime.date.today().isoformat())
    args = ap.parse_args()
    report = run(json.loads(args.catalogue.read_text())["workflows"])
    md = to_markdown(report, args.date)
    if args.out_dir:
        stem = args.out_dir / f"{args.date}-write-path-check"
        stem.with_suffix(".json").write_text(json.dumps(report, indent=1) + "\n")
        stem.with_suffix(".md").write_text(md)
        print(f"wrote {stem}.json and {stem}.md")
    else:
        print(md)
    # Ungated writes are findings listed in the report; only a broken graph fails the run.
    return 1 if report["dangling_edges"] else 0


if __name__ == "__main__":
    sys.exit(main())
