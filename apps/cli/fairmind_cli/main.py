"""fairmind: gate, test and systems.

    fairmind gate --system <id>                 exit 0 go, 2 conditional go, 1 no go
    fairmind gate --system <id> --require-approval   exit 1 unless the release decision is approved; approved, a conditional go exits 0
    fairmind test --system <id> --file p.csv \
        --outcome repaid --attributes gender,region [--prediction approved] [--score score]
    fairmind monitor --system <id> --file decisions.csv --attributes gender [--prediction approved] [--score score]
    fairmind systems
    fairmind verify pack.json                   offline: recompute the pack hash and chain heads; exit 0 intact, 1 not
    fairmind verify pack.json --checkpoints cps.json --key pinned.jwk
                                                also check the ledger against signed checkpoints (needs fairmind-cli[checkpoints])
    fairmind verify "<share link>" [--api URL]  fetch the pack behind an auditor link (from the link's own site
                                                unless --api or FAIRMIND_API_URL is set), then verify it locally
    fairmind clause-map --system <id> [--frameworks EUAIA,ISO42001]   the gate read per framework clause
    fairmind soa ISO42001 --system <id> [--output soa.csv]   save the Statement of Applicability as CSV
    fairmind system get <id> | create --name N [--risk-tier T --stage S --workspace W --owner O]
    fairmind pack create|list|show|download|share|revoke   inspection packs
    fairmind finding add|list                   risk findings
    fairmind remediation add|list|update        remediation tasks
    fairmind approval request|status|decide     release decisions
    fairmind report generate|list               audit report snapshots
    fairmind eval list|show|run|result          evaluation catalogue and runs
    fairmind eval run <id> --system <id> --live --local   behaviour test on a model only your network can reach
    fairmind audit ISO42001 --system <id> [--run --inputs plan.json --local] [--pack] [--share] [--strict]
                                                one framework audit: open clauses, their evaluations, pack, auditor link;
                                                exit 1 on an open clause (with --strict, on a partial one too)

Configuration comes from flags or the environment: FAIRMIND_API_URL (default
http://localhost:8010) and FAIRMIND_API_KEY, a key minted at POST /api/v1/auth/api-keys.
Auditor links are printed on FAIRMIND_SITE_URL when set, otherwise on the API address's origin.
With --local, FAIRMIND_TARGET_AUTH is the model's own key; it is sent only to the model.
Exit code 3 means the command itself failed (network, auth, bad input).
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence
from urllib.parse import parse_qs, quote, urlparse

import httpx

from . import __version__

GOV = "/api/v1/ai-governance"
EXIT_GO, EXIT_NO_GO, EXIT_CONDITIONAL, EXIT_ERROR = 0, 1, 2, 3

ClientFactory = Callable[[str, Dict[str, str]], httpx.Client]


class CliError(Exception):
    """Reported to stderr with exit code 3."""


def _default_client(base_url: str, headers: Dict[str, str]) -> httpx.Client:
    return httpx.Client(base_url=base_url, headers=headers, timeout=httpx.Timeout(180.0, connect=10.0))


def _client(args: argparse.Namespace, factory: ClientFactory) -> httpx.Client:
    base_url = (args.api or os.environ.get("FAIRMIND_API_URL") or "http://localhost:8010").rstrip("/")
    key = args.api_key or os.environ.get("FAIRMIND_API_KEY") or ""
    headers = {"Accept": "application/json", "User-Agent": f"fairmind-cli/{__version__}"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    return factory(base_url, headers)


def _call(client: httpx.Client, method: str, path: str, *, raw: bool = False, **kwargs: Any) -> Any:
    try:
        response = client.request(method, path, **kwargs)
    except httpx.HTTPError as exc:
        raise CliError(f"Could not reach FairMind at {client.base_url}: {exc}") from exc
    if response.status_code == 401:
        raise CliError("Not signed in. Set FAIRMIND_API_KEY to a key from POST /api/v1/auth/api-keys.")
    if response.status_code == 404:
        raise CliError(f"Not found: {path}. Check the system id and that your key belongs to its organisation.")
    if not response.is_success:
        detail = response.text
        try:
            body = response.json()
        except ValueError:
            body = None
        if isinstance(body, dict):
            detail = body.get("detail") or body.get("message") or detail
        raise CliError(f"{method} {path} failed with {response.status_code}: {detail}")
    if raw:
        return response.text
    try:
        return response.json()
    except ValueError as exc:
        raise CliError(f"{method} {path} returned something that is not JSON") from exc


# ---------------------------------------------------------------------------
# gate
# ---------------------------------------------------------------------------

VERDICT_WORD = {"go": "GO", "conditional_go": "CONDITIONAL GO", "no_go": "NO GO"}
STATE_MARK = {"proven": "+", "attested": "~", "open": "-"}
APPROVAL_WORD = {"not_requested": "not requested", "pending": "pending", "approved": "approved", "rejected": "rejected"}


def _decision_label(status: str, *, retired: bool) -> str:
    if retired and status == "approved":
        return "approved before retirement"
    return APPROVAL_WORD.get(status, status)


def render_gate(gate: Dict[str, Any]) -> str:
    lines = [
        f"{VERDICT_WORD.get(gate['verdict'], gate['verdict'])}  confidence {gate['confidence']:.2f} ({gate['band']})  "
        f"{gate['proven']} proven, {gate['attested']} attested, {gate['open']} open" + (f", {gate['failing']} failing" if gate.get("failing") else ""),
        "",
    ]
    for check in gate.get("checks", []):
        conf = f" {check['confidence']:.2f}" if check.get("confidence") else ""
        state = "fails" if check.get("fails") else check["state"]  # well evidenced, but the test failed
        lines.append(f"  {'x' if check.get('fails') else STATE_MARK.get(state, '?')} {check['label']:<22} {state}{conf}")
    if "approvalStatus" in gate:
        decision = _decision_label(gate["approvalStatus"], retired=gate.get("retired", False))
        lines.append(f"    {'Release decision':<22} {decision}")
    if gate.get("reasons"):
        lines.append("")
        lines.extend(f"  {reason}" for reason in gate["reasons"])
    return "\n".join(lines)


def _report_gate(args: argparse.Namespace, response: Dict[str, Any], out: Callable[[str], None]) -> int:
    """Print, publish and decide from one response, including the gate returned by an upload."""
    if not isinstance(response, dict):
        raise CliError("Expected a FairMind response object")
    uploaded = args.command == "test"
    gate = response.get("gate") if uploaded else response
    if not isinstance(gate, dict) or gate.get("systemId", args.system) != args.system:
        raise CliError("Missing release gate or wrong system")
    if uploaded:
        evidence_id = response.get("evidenceId")
        if response.get("systemId") != args.system or not isinstance(evidence_id, str) or not evidence_id.strip():
            raise CliError("No evidence ID for the requested system")
        result = response.get("result")
        if not isinstance(result, dict) or not isinstance(result.get("all_checks_pass"), bool):
            raise CliError("Missing fairness test result")
        # Insufficient group sizes or another simultaneous run can leave a different
        # measurement in the gate, even if the upload itself succeeded.
        checks = gate.get("checks")
        if not isinstance(checks, list) or not any(
            isinstance(c, dict) and c.get("key") == "fairness"
            and c.get("evidenceId") == evidence_id and not c.get("stale")
            for c in checks
        ):
            raise CliError("The release gate did not use this upload's fairness evidence")

    verdict = gate.get("verdict")
    approval = gate.get("approvalStatus", "not_reported")
    if verdict not in tuple(VERDICT_WORD) or approval not in (*APPROVAL_WORD, "not_reported"):
        raise CliError("Invalid release verdict or approval status")
    if gate.get("retired") and verdict != "no_go":
        raise CliError("Invalid release gate for a retired system. Expected no_go.")
    try:
        text = json.dumps(response, indent=2) if args.json else (render_run(response) if uploaded else render_gate(gate))
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise CliError("Incomplete release gate response") from exc
    out(text)
    if args.github_output:
        with Path(args.github_output).open("a", encoding="utf-8") as output:
            output.write(f"verdict={verdict}\napproval={approval}\n")
    if args.require_approval and approval != "approved":
        status = APPROVAL_WORD.get(approval, "not reported by this server")
        print(f"fairmind: --require-approval: the release decision is {status}", file=sys.stderr)
        return EXIT_NO_GO
    if verdict == "go":
        return EXIT_GO
    if verdict == "conditional_go":
        # Past --require-approval the decision is approved, and approving a conditional go records the accepted conditions.
        return EXIT_GO if args.allow_conditional or args.require_approval else EXIT_CONDITIONAL
    return EXIT_NO_GO


def cmd_gate(args: argparse.Namespace, factory: ClientFactory, out: Callable[[str], None]) -> int:
    with _client(args, factory) as client:
        gate = _call(client, "GET", f"{GOV}/systems/{args.system}/gate")
    return _report_gate(args, gate, out)


# ---------------------------------------------------------------------------
# test
# ---------------------------------------------------------------------------

def render_run(run: Dict[str, Any]) -> str:
    result = run["result"]
    lines = [
        f"{'All checks within thresholds' if result['all_checks_pass'] else 'At least one check outside thresholds'}  "
        f"{result['rows']} rows  evidence confidence {result['evidence_confidence']:.2f} (measured)  evidence {run['evidenceId']}",
        "",
        f"  {'attribute':<14}{'impact ratio':>13}{'eq. opp. gap':>14}{'eq. odds gap':>14}{'calibration':>13}",
    ]
    for attr in result["attributes"]:
        checks = attr["checks"]
        def cell(value: Optional[float], ok: Optional[bool], width: int) -> str:
            if value is None:
                return f"{'n/a':>{width}}"
            mark = "" if ok else "!"
            return f"{value:.3f}{mark}".rjust(width)
        cal = attr.get("calibration")
        lines.append(
            f"  {attr['attribute']:<14}"
            + cell(attr["disparate_impact_ratio"], checks.get("disparate_impact"), 13)
            + cell(attr["equal_opportunity"]["value"], checks.get("equal_opportunity"), 14)
            + cell(attr["equalized_odds"]["value"], checks.get("equalized_odds"), 14)
            + cell(cal["value"] if cal else None, checks.get("calibration"), 13)
        )
        if attr.get("small_groups"):
            lines.append(f"  {'':<14}small groups: {', '.join(attr['small_groups'])}")
    lines.append("")
    lines.append("  ! marks a check outside its threshold (impact ratio below 0.80, gap above 0.05)")
    lines.append("")
    lines.append(render_gate(run["gate"]))
    return "\n".join(lines)


def cmd_test(args: argparse.Namespace, factory: ClientFactory, out: Callable[[str], None]) -> int:
    if not args.gate and (args.require_approval or args.github_output):
        raise CliError("--require-approval and --github-output require --gate on a fairness test")
    path = Path(args.file)
    if not path.is_file():
        raise CliError(f"No such file: {path}")
    data = {"outcome": args.outcome, "attributes": args.attributes}
    if args.prediction:
        data["prediction"] = args.prediction
    if args.score:
        data["score"] = args.score
    if args.favorable_label:
        data["favorable_label"] = args.favorable_label
    if not args.prediction and not args.score:
        raise CliError("Give --prediction (a 0/1 column) or --score (a 0 to 1 column)")
    with _client(args, factory) as client, path.open("rb") as handle:
        run = _call(client, "POST", f"{GOV}/systems/{args.system}/fairness-runs", data=data, files={"file": (path.name, handle, "text/csv")})
    if args.gate:
        return _report_gate(args, run, out)
    out(json.dumps(run, indent=2) if args.json else render_run(run))
    return EXIT_GO if run["result"]["all_checks_pass"] else EXIT_NO_GO


# ---------------------------------------------------------------------------
# monitor
# ---------------------------------------------------------------------------

def render_monitoring(run: Dict[str, Any]) -> str:
    result = run["result"]
    base = result["baseline"]
    drift = result.get("drift_status")
    if drift == "drifting":
        verdict = "Drift detected"
    elif drift == "stable" and base.get("present"):
        verdict = "Stable against the baseline" if result["all_checks_pass"] else "Disparity outside thresholds"
    else:
        verdict = "Drift unknown" if result["all_checks_pass"] else "Outside thresholds, drift unknown"
    lines = [
        f"{verdict}  "
        f"{result['rows']} rows  overall score PSI {('%.3f' % result['overall_psi']) if result.get('overall_psi') is not None else 'n/a'}  "
        f"baseline {'present' if base.get('present') else 'none (run a fairness test first)'}  evidence {run['evidenceId']}",
        "",
        f"  {'attribute':<14}{'max rate drift':>15}{'impact ratio':>13}{'ratio change':>14}{'worst PSI':>11}",
    ]
    for attr in result["attributes"]:
        checks = attr["checks"]
        def cell(value: Optional[float], ok: Optional[bool], width: int) -> str:
            if value is None:
                return f"{'n/a':>{width}}"
            return f"{value:.3f}{'' if ok in (None, True) else '!'}".rjust(width)
        lines.append(f"  {attr['attribute']:<14}" + cell(attr.get("max_rate_drift"), checks.get("selection_rate_stable"), 15) + cell(attr["disparate_impact_ratio"], checks.get("disparate_impact"), 13) + cell(attr.get("impact_ratio_change"), checks.get("impact_ratio_stable"), 14) + cell(attr.get("worst_psi"), checks.get("score_stable"), 11))
    lines += ["", "  ! marks a check outside its threshold (rate drift or ratio change at or above 0.05, impact ratio below 0.80, PSI at or above 0.10)", "", render_gate(run["gate"])]
    return "\n".join(lines)


def cmd_monitor(args: argparse.Namespace, factory: ClientFactory, out: Callable[[str], None]) -> int:
    path = Path(args.file)
    if not path.is_file():
        raise CliError(f"No such file: {path}")
    if not args.prediction and not args.score:
        raise CliError("Give --prediction (a 0/1 column) or --score (a 0 to 1 column)")
    data = {"attributes": args.attributes}
    if args.prediction:
        data["prediction"] = args.prediction
    if args.score:
        data["score"] = args.score
    with _client(args, factory) as client, path.open("rb") as handle:
        run = _call(client, "POST", f"{GOV}/systems/{args.system}/monitoring-runs", data=data, files={"file": (path.name, handle, "text/csv")})
    out(json.dumps(run, indent=2) if args.json else render_monitoring(run))
    return EXIT_GO if run["result"]["all_checks_pass"] else EXIT_NO_GO


# ---------------------------------------------------------------------------
# systems
# ---------------------------------------------------------------------------

def cmd_connection(args: argparse.Namespace, factory: ClientFactory, out: Callable[[str], None]) -> int:
    with _client(args, factory) as client:
        record = _call(client, "GET", f"{GOV}/systems/{quote(args.system, safe='')}/connection")
    if not isinstance(record, dict) or record.get("systemId") != args.system or not record.get("orgId"):
        raise CliError("The server could not confirm the selected organisation and system")
    if args.expect_org and args.expect_org != record["orgId"]:
        raise CliError(f"Expected organisation {args.expect_org}, connected to {record['orgId']}")
    if args.json:
        out(json.dumps(record, indent=2))
    else:
        out(f"Organisation {record['orgId']} · {record.get('systemName')} ({args.system}) · {record.get('lifecycleStage')}")
        out(f"Latest evidence recorded: {record.get('latestEvidenceAt') or 'none'}")
    return EXIT_GO


def cmd_systems(args: argparse.Namespace, factory: ClientFactory, out: Callable[[str], None]) -> int:
    with _client(args, factory) as client:
        systems = _call(client, "GET", f"{GOV}/systems")
    if args.json:
        out(json.dumps(systems, indent=2))
        return EXIT_GO
    if not systems:
        out("No systems in your organisation yet. Connect a source or register one in FairMind.")
        return EXIT_GO
    width = max(len(s.get("name", "")) for s in systems)
    out(f"  {'name':<{width}}  {'tier':<9}{'stage':<10}id")
    for s in systems:
        out(f"  {s.get('name', ''):<{width}}  {s.get('riskTier', ''):<9}{s.get('lifecycleStage', ''):<10}{s.get('id', '')}")
    return EXIT_GO


# ---------------------------------------------------------------------------
# verify (offline)
# ---------------------------------------------------------------------------

CANONICAL_FORM = (
    'Canonical form: sha256(json.dumps(manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()); '
    'from manifest version 2 every float with an integral value is written as an integer first. '
    'Chain head per system: h = sha256("fairmind-evidence-chain-v1"); for each evidence entry in order, '
    'h = sha256(f"{h}:{entry.hash}"). From version 2 each entry hash is also recomputed: sha256 of json.dumps('
    '{id, type, title, source, content, confidence as float, status, metadata, created_at}, sort_keys=True, '
    'separators=(",", ":")). From version 3 the manifest holds the organisation ledger: entry i must have seq i, prev_hash equal to the '
    'hash before it (64 zeros for the first), and hash = sha256(json.dumps({org_id, seq, kind, subject_type, subject_id, actor, payload, '
    'created_at, prev_hash}, sort_keys=True, separators=(",", ":"))). From version 4 each done workflow run in organisation.workflows '
    'carries its events, chained the same way over {run_id, seq, kind, step_id, payload, created_at, prev_hash}. A checkpoint is '
    '{org_id, seq, head, at, signature}: an Ed25519 signature over json.dumps({org_id, seq, head, at}, sort_keys=True, separators=(",", ":")). '
    'The file is {"manifest": {...}, "manifestHash": "..."}.'
)


def _integral_floats_as_ints(value: Any) -> Any:
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, dict):
        return {k: _integral_floats_as_ints(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_integral_floats_as_ints(v) for v in value]
    return value


def _entry_hash(entry: Dict[str, Any]) -> str:
    confidence = entry.get("confidence")
    fields = {
        "id": entry.get("id"), "type": entry.get("type"), "title": entry.get("title"), "source": entry.get("source"), "content": entry.get("content"),
        "confidence": None if confidence is None else float(confidence), "status": entry.get("status"), "metadata": entry.get("metadata"),
        "created_at": entry.get("createdAt"),
    }
    return hashlib.sha256(json.dumps(fields, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def _chain_head(entries: Sequence[Dict[str, Any]]) -> str:
    head = hashlib.sha256(b"fairmind-evidence-chain-v1").hexdigest()
    for entry in entries:
        head = hashlib.sha256(f"{head}:{entry['hash']}".encode()).hexdigest()
    return head


def _ledger_check(chain: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    prev, broken = "0" * 64, None
    for index, e in enumerate(chain, start=1):
        fields = {k: e[k] for k in ("org_id", "seq", "kind", "subject_type", "subject_id", "actor", "payload", "created_at", "prev_hash")}
        rebuilt = hashlib.sha256(json.dumps(fields, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        if e["seq"] != index or e["prev_hash"] != prev or not hmac.compare_digest(str(e["hash"]), rebuilt):
            broken = e["seq"]
            break
        prev = e["hash"]
    return {"entries": len(chain), "intact": broken is None, "brokenAt": broken}


def _b64url_exact(value: Any, length: int) -> bytes:
    """Canonical unpadded base64url of exactly length bytes, as the backend's Ed25519EvidenceVerifier requires."""
    if not isinstance(value, str) or len(value) != (length * 8 + 5) // 6 or not re.fullmatch(r"[A-Za-z0-9_-]+", value):
        raise ValueError("not canonical base64url")
    raw = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    if len(raw) != length or base64.urlsafe_b64encode(raw).rstrip(b"=").decode() != value:
        raise ValueError("not canonical base64url")
    return raw


def _against_checkpoints(chain: Sequence[Dict[str, Any]], checkpoints: Sequence[Any], jwk: Any) -> Dict[str, List[Any]]:
    """Same verdicts as the backend's ledger_service.check (see docs/ledger-trust-model.md). truncated: checkpoints past
    the chain's end. rewritten: checkpoints whose seq now has another hash. untrusted: bad signature, key or organisation."""
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except ImportError as exc:
        raise CliError("Checking checkpoints needs the cryptography package: pip install 'fairmind-cli[checkpoints]'") from exc
    hashes = {0: "0" * 64, **{e["seq"]: e["hash"] for e in chain}}  # seq 0 is the empty chain
    orgs = {e["org_id"] for e in chain}
    found: Dict[str, List[Any]] = {"truncated": [], "rewritten": [], "untrusted": []}
    for cp in checkpoints:
        try:
            if not isinstance(jwk, dict) or set(jwk) != {"kty", "crv", "x"} or jwk["kty"] != "OKP" or jwk["crv"] != "Ed25519":
                raise ValueError("not an Ed25519 public JWK")
            signed = json.dumps({k: cp[k] for k in ("org_id", "seq", "head", "at")}, sort_keys=True, separators=(",", ":")).encode()
            Ed25519PublicKey.from_public_bytes(_b64url_exact(jwk["x"], 32)).verify(_b64url_exact(cp["signature"], 64), signed)
            if orgs - {cp["org_id"]}:
                raise ValueError("checkpoint is for another organisation")
            seq = int(cp["seq"])
        except (InvalidSignature, KeyError, TypeError, ValueError):
            found["untrusted"].append(cp.get("seq") if isinstance(cp, dict) else None)
            continue
        if seq > len(chain):
            found["truncated"].append(seq)
        elif hashes.get(seq) != cp["head"]:
            found["rewritten"].append(seq)
    return found


def _run_check(run_id: Any, events: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """A workflow run's event chain (from manifest version 4), as the backend's run_events.check walks it."""
    prev, broken = "0" * 64, None
    for index, e in enumerate(events, start=1):
        fields = {k: e[k] for k in ("run_id", "seq", "kind", "step_id", "payload", "created_at", "prev_hash")}
        rebuilt = hashlib.sha256(json.dumps(fields, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        if e["run_id"] != run_id or e["seq"] != index or e["prev_hash"] != prev or not hmac.compare_digest(str(e["hash"]), rebuilt):
            broken = e["seq"]
            break
        prev = e["hash"]
    return {"id": run_id, "events": len(events), "head": prev, "intact": broken is None, "brokenAt": broken}


def _runs_against_ledger(runs: Sequence[Dict[str, Any]], ledger: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """As the backend's run_events.check_against_ledger: onLedger True, False (the run fails) or None (finished before runs were anchored)."""
    anchors = {e["subject_id"]: e["payload"] for e in ledger if e["kind"] == "workflow_run.completed"}
    out = []
    for run in runs:
        result = _run_check(run["id"], run["events"])
        anchor = anchors.get(run["id"])
        on_ledger = None if anchor is None else (anchor.get("head"), anchor.get("events")) == (result["head"], result["events"])
        out.append({**result, "onLedger": on_ledger, "intact": result["intact"] and on_ledger is not False})
    return out


def verify_pack(document: Dict[str, Any], checkpoints: Optional[Sequence[Any]] = None, jwk: Any = None) -> Dict[str, Any]:
    """Pure check of a downloaded pack; no network. Given checkpoints, jwk is the public key the auditor pinned."""
    manifest, expected = document.get("manifest"), document.get("manifestHash")
    if not isinstance(manifest, dict) or not isinstance(expected, str):
        raise CliError('Not an inspection pack: expected {"manifest": {...}, "manifestHash": "..."}')
    v2 = isinstance(manifest.get("version"), int) and manifest["version"] >= 2
    actual = hashlib.sha256(json.dumps(_integral_floats_as_ints(manifest) if v2 else manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
    systems = []
    for item in manifest.get("systems", []):
        entries = item.get("evidence", [])
        try:
            recomputed = _chain_head(entries)
            bad = [e.get("id") for e in entries if not hmac.compare_digest(str(e.get("hash")), _entry_hash(e))] if v2 else []
        except (KeyError, TypeError, AttributeError, ValueError) as exc:
            raise CliError(f"Malformed evidence entry: {exc!r}") from exc
        system = item.get("system") or {}
        chain_ok = hmac.compare_digest(str(item.get("chainHead")), recomputed)
        systems.append({"name": system.get("name") or system.get("id"), "evidence": len(entries), "chainOk": chain_ok, "entriesNotMatchingHash": bad, "intact": chain_ok and not bad})
    ledger = None
    if isinstance(manifest.get("version"), int) and manifest["version"] >= 3:  # earlier packs carry no ledger
        try:
            ledger = _ledger_check(manifest["ledger"])
        except (KeyError, TypeError, AttributeError, ValueError) as exc:
            raise CliError(f"Malformed ledger entry: {exc!r}") from exc
    if checkpoints is not None:
        if ledger is None:
            raise CliError("This pack carries no ledger (built before version 3); there is nothing to check the checkpoints against")
        found = _against_checkpoints(manifest["ledger"], checkpoints, jwk)
        ledger = {**ledger, **found, "checkpoints": len(checkpoints), "intact": ledger["intact"] and not any(found.values())}
    runs = []
    if isinstance(manifest.get("version"), int) and manifest["version"] >= 4:  # earlier packs carry no run events
        try:
            runs = _runs_against_ledger((manifest.get("organisation") or {}).get("workflows", []), manifest["ledger"])
        except (KeyError, TypeError, AttributeError, ValueError) as exc:
            raise CliError(f"Malformed workflow run event: {exc!r}") from exc
    hash_ok = hmac.compare_digest(expected, actual)
    return {"title": manifest.get("title"), "hashOk": hash_ok, "expected": expected, "actual": actual, "systems": systems, "ledger": ledger, "runs": runs,
            "intact": hash_ok and all(s["intact"] for s in systems) and (ledger is None or ledger["intact"]) and all(r["intact"] for r in runs)}


def _read_json(path_text: str) -> Any:
    path = Path(path_text)
    if not path.is_file():
        raise CliError(f"No such file: {path}")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise CliError(f"{path} is not valid JSON: {exc}") from exc


def _checkpoint_list(doc: Any) -> List[Any]:
    """A list of checkpoints, the {"checkpoints": [...]} body /ledger/verify takes, or saved /ledger/checkpoint answers."""
    items = doc.get("checkpoints") if isinstance(doc, dict) else doc
    if not isinstance(items, list):
        raise CliError('Checkpoints file: expected a JSON list of checkpoints or {"checkpoints": [...]}')
    return [cp["checkpoint"] if isinstance(cp, dict) and "checkpoint" in cp else cp for cp in items]


def _fetch_shared(link: str, args: argparse.Namespace, factory: ClientFactory) -> Dict[str, Any]:
    parts = urlparse(link)
    token = (parse_qs(parts.query).get("t") or [""])[0]
    pack_id = parts.path.rstrip("/").rsplit("/", 1)[-1]
    if not token or not pack_id:
        raise CliError("Not a share link: expected .../verify/<pack id>?t=<token>")
    # The link's own site serves the API under /api/proxy. No API key is sent: the token is the credential.
    base = (args.api or os.environ.get("FAIRMIND_API_URL") or f"{parts.scheme}://{parts.netloc}/api/proxy").rstrip("/")
    with factory(base, {"Accept": "application/json", "User-Agent": f"fairmind-cli/{__version__}"}) as client:
        shared = _call(client, "GET", f"/api/v1/public/packs/{pack_id}", params={"t": token})
    return {"manifest": shared["manifest"], "manifestHash": shared["manifestHash"]}


def cmd_verify(args: argparse.Namespace, factory: ClientFactory, out: Callable[[str], None]) -> int:
    if args.pack.startswith(("http://", "https://")):
        document = _fetch_shared(args.pack, args, factory)
    else:
        document = _read_json(args.pack)
    if bool(args.checkpoints) != bool(args.key):
        raise CliError("--checkpoints and --key go together: the checkpoints and the public key you pinned when first given it")
    checkpoints = _checkpoint_list(_read_json(args.checkpoints)) if args.checkpoints else None
    jwk = _read_json(args.key) if args.key else None
    if isinstance(jwk, dict) and "publicKey" in jwk:  # a saved /ledger/checkpoint answer
        jwk = jwk["publicKey"]
    result = verify_pack(document, checkpoints, jwk)
    if args.json:
        out(json.dumps(result, indent=2))
    else:
        out(f"{result['title']}")
        out(f"  manifest hash  {'ok' if result['hashOk'] else 'MISMATCH'}  {result['actual']}")
        if not result["hashOk"]:
            out(f"  recorded       {result['expected']}")
        for s in result["systems"]:
            out(f"  {'ok' if s['intact'] else 'BROKEN':<9}{s['name']}  {s['evidence']} evidence records, chain head {'matches' if s['chainOk'] else 'does not match'}")
            if s["entriesNotMatchingHash"]:
                out(f"           records that do not match their hash: {', '.join(map(str, s['entriesNotMatchingHash']))}")
        if result["ledger"]:
            led = result["ledger"]
            out(f"  {'ok' if led['intact'] else 'BROKEN':<9}organisation ledger  {led['entries']} entries" + ("" if led["brokenAt"] is None else f", the chain breaks at entry {led['brokenAt']}"))
            if "checkpoints" in led:
                out(f"           {led['checkpoints']} signed checkpoints checked")
                for verdict, says in (("truncated", "past the end of the chain (entries removed)"), ("rewritten", "whose hash no longer matches (chain recomputed)"),
                                      ("untrusted", "not signed by the pinned key for this organisation")):
                    if led[verdict]:
                        out(f"           checkpoints {says}: {', '.join(map(str, led[verdict]))}")
        if result["runs"]:
            broken = [r for r in result["runs"] if not r["intact"]]
            out(f"  {'ok' if not broken else 'BROKEN':<9}workflow runs  {len(result['runs'])} event chains, {sum(r['events'] for r in result['runs'])} events")
            for r in broken:
                out(f"           run {r['id']} " + (f"breaks at event {r['brokenAt']}" if r["brokenAt"] is not None else "does not match the head its completion put on the ledger"))
            if unanchored := [r["id"] for r in result["runs"] if r["onLedger"] is None]:
                out(f"           not on the ledger (finished before runs were anchored), so checkpoints do not cover: {', '.join(map(str, unanchored))}")
        out("")
        out("Pack intact" if result["intact"] else "Pack does NOT verify: it was changed after it was built")
    return EXIT_GO if result["intact"] else EXIT_NO_GO


# ---------------------------------------------------------------------------
# packs, findings, remediation, approvals, reports, evaluations
# ---------------------------------------------------------------------------

def _share_link(client: httpx.Client, share: Dict[str, Any]) -> str:
    """The auditor link: on FAIRMIND_SITE_URL when set, otherwise on the API address's origin."""
    api = urlparse(str(client.base_url))
    site = os.environ.get("FAIRMIND_SITE_URL") or f"{api.scheme}://{api.netloc}"
    return f"{site.rstrip('/')}/verify/{share['packId']}?t={share['token']}"


def _show(out: Callable[[str], None], args: argparse.Namespace, data: Any, summary: Callable[[Any], str]) -> int:
    out(json.dumps(data, indent=2) if args.json else summary(data))
    return EXIT_GO


def _org(client: httpx.Client) -> str:
    org = os.environ.get("FAIRMIND_ORG_ID")
    if org:
        return org
    orgs = _call(client, "GET", "/api/v1/organizations").get("organizations") or []
    if not orgs:
        raise CliError("This key belongs to no organisation")
    return orgs[0]["id"]


def _csv_list(value: str) -> List[str]:
    return [x.strip() for x in value.split(",") if x.strip()]


def cmd_pack(args: argparse.Namespace, factory: ClientFactory, out: Callable[[str], None]) -> int:
    with _client(args, factory) as client:
        pid = f"{GOV}/packs/{getattr(args, 'id', '')}"
        if args.action == "create":
            pack = _call(client, "POST", f"{GOV}/packs", json={"title": args.title, "frameworks": _csv_list(args.frameworks), "system_ids": _csv_list(args.systems)})
            return _show(out, args, pack, lambda p: f"Pack {p['id']}  {p['title']}\n  hash {p['manifestHash']}")
        if args.action == "list":
            return _show(out, args, _call(client, "GET", f"{GOV}/packs"), lambda ps: "\n".join(f"{p['id']}  {p['title']}  {'shared' if p['share']['shared'] else 'private'}" for p in ps) or "No packs yet.")
        if args.action == "show":
            return _show(out, args, _call(client, "GET", pid), lambda p: f"{p['id']}  {p['title']}\n  hash {p['manifestHash']}  frameworks {', '.join(p['frameworks'])}")
        if args.action == "download":
            document = _call(client, "GET", f"{pid}/download")
            target = Path(args.output or f"pack-{args.id}.json")
            target.write_text(json.dumps(document, indent=2, ensure_ascii=False), encoding="utf-8")
            out(f"Saved {target}; check it with: fairmind verify {target}")
            return EXIT_GO
        if args.action == "share":
            return _show(out, args, _call(client, "POST", f"{pid}/share"), lambda s: f"Auditor token (shown once): {s['token']}\n  expires {s['expiresAt']}\n  link: {_share_link(client, s)}")
        return _show(out, args, _call(client, "DELETE", f"{pid}/share"), lambda s: f"Share link for {s['packId']} revoked")


def cmd_finding(args: argparse.Namespace, factory: ClientFactory, out: Callable[[str], None]) -> int:
    with _client(args, factory) as client:
        if args.action == "add":
            body = {"systemId": args.system, "riskType": args.type, "severity": args.severity, "description": args.description}
            return _show(out, args, _call(client, "POST", f"{GOV}/risks/assess", json=body), lambda f: f"Finding {f['id']}: {f['title']}, {f['severity']}, {f['status']}")
        found = _call(client, "GET", f"{GOV}/dashboard/risk", params={"system_id": args.system} if args.system else {})
        return _show(out, args, found, lambda f: "\n".join(f"{r['id']}  {r['severity']:<9}{r['status']:<9}{r['title']}" for r in f["risks"]) or "No findings recorded.")


def cmd_remediation(args: argparse.Namespace, factory: ClientFactory, out: Callable[[str], None]) -> int:
    with _client(args, factory) as client:
        if args.action == "add":
            body: Dict[str, Any] = {
                "system_id": args.system, "title": args.title, "description": args.description, "source_type": "risk",
                "source_id": args.finding or args.system, "linked_risk_ids": [args.finding] if args.finding else [], "priority": args.priority,
            }
            if args.owner:
                body["owner"] = args.owner
            return _show(out, args, _call(client, "POST", f"{GOV}/remediation", json=body), lambda t: f"Task {t['id']}: {t['title']}, {t['priority']}, {t['status']}")
        if args.action == "list":
            return _show(out, args, _call(client, "GET", f"{GOV}/remediation", params={"system_id": args.system}), lambda r: "\n".join(f"{t['id']}  {t['priority']:<9}{t['status']:<17}{t['title']}" for t in r["tasks"]) or "No tasks.")
        body = {k: v for k, v in (("status", args.status), ("notes", args.notes)) if v is not None}
        return _show(out, args, _call(client, "PATCH", f"{GOV}/remediation/{args.task}", json=body), lambda t: f"Task {t['id']}: {t['status']}")


def cmd_approval(args: argparse.Namespace, factory: ClientFactory, out: Callable[[str], None]) -> int:
    def summary(data: Dict[str, Any]) -> str:
        request = data["request"]
        if not request:
            return "Release decision: not requested"
        decision = _decision_label(request["status"], retired=data.get("retired", False))
        return f"Release decision: {decision}  request {request['id']}"

    with _client(args, factory) as client:
        if args.action == "request":
            return _show(out, args, _call(client, "POST", f"{GOV}/approval/system/{args.system}/request", json={}), summary)
        if args.action == "status":
            return _show(out, args, _call(client, "GET", f"{GOV}/approval/system/{args.system}"), summary)
        body = {"decision": args.decision, "notes": args.notes or ""}
        return _show(out, args, _call(client, "POST", f"{GOV}/approval-requests/{args.request}/decision", json=body), lambda d: f"Decision recorded: {args.decision}")


def cmd_report(args: argparse.Namespace, factory: ClientFactory, out: Callable[[str], None]) -> int:
    with _client(args, factory) as client:
        if args.action == "generate":
            body: Dict[str, Any] = {"system_id": args.system, "report_type": args.type}
            if args.title:
                body["title"] = args.title
            if args.frameworks:
                body["frameworks"] = _csv_list(args.frameworks)
            return _show(out, args, _call(client, "POST", f"{GOV}/reports/generate", json=body), lambda r: f"Report {r['id']}: {r['title']}")
        params = {"system_id": args.system, **({"report_type": args.type} if args.type else {})}
        return _show(out, args, _call(client, "GET", f"{GOV}/reports", params=params), lambda rs: "\n".join(f"{r['id']}  {r['reportType']:<11}{r['createdAt']}  {r['title']}" for r in rs) or "No reports.")


def cmd_clause_map(args: argparse.Namespace, factory: ClientFactory, out: Callable[[str], None]) -> int:
    with _client(args, factory) as client:
        cmap = _call(client, "GET", f"{GOV}/systems/{args.system}/clause-map")
    if args.frameworks:
        wanted = {f.upper() for f in _csv_list(args.frameworks)}
        cmap["frameworks"] = [f for f in cmap["frameworks"] if f["key"].upper() in wanted]

    def text(c: Dict[str, Any]) -> str:
        lines = [f"Gate {VERDICT_WORD.get(c['verdict'], c['verdict'])}, confidence {c['confidence']:.2f}"]
        for fw in c["frameworks"]:
            lines.append(_counts(fw))
            open_clauses = [cl["control"] for cl in fw["clauses"] if cl["state"] == "open"]
            if open_clauses:
                lines.append(f"  open: {', '.join(open_clauses)}")
        return "\n".join(lines)

    return _show(out, args, cmap, text)


def cmd_system(args: argparse.Namespace, factory: ClientFactory, out: Callable[[str], None]) -> int:
    line = lambda s: f"{s.get('name', '')}  tier {s.get('riskTier', '')}  stage {s.get('lifecycleStage', '')}  id {s.get('id', '')}"  # noqa: E731
    with _client(args, factory) as client:
        if args.action == "get":
            return _show(out, args, _call(client, "GET", f"{GOV}/systems/{args.id}"), line)
        workspace = args.workspace
        if not workspace:  # the organisation's first workspace, else a new one named "Default"
            existing = _call(client, "GET", f"{GOV}/workspaces")
            workspace = existing[-1]["id"] if existing else _call(client, "POST", f"{GOV}/workspaces", json={"name": "Default"})["id"]
        body: Dict[str, Any] = {"workspace_id": workspace, "name": args.name, "risk_tier": args.risk_tier, "lifecycle_stage": args.stage, "metadata": {}}
        if args.owner:
            body["owner"] = args.owner
        return _show(out, args, _call(client, "POST", f"{GOV}/systems", json=body), line)


def _render_eval_run(run: Dict[str, Any]) -> str:
    lines = [f"{run.get('evaluationId')}: {str(run.get('status', '')).upper()}  evidence {run.get('id')}"]
    if run.get("summary"):
        lines.append(f"  {run['summary']}")
    lines += [f"  {k}: {v:.3f}" if isinstance(v, float) else f"  {k}: {v}" for k, v in (run.get("metrics") or {}).items()]
    return "\n".join(lines)


RUNNER_THREADS = 4  # the engines send four probes at a time
MODEL_TIMEOUT_S = 60.0  # as the server's own call to a system under test


def _fill(template: Any, prompt: str) -> Any:
    if isinstance(template, str):
        return template.replace("{{prompt}}", prompt)
    if isinstance(template, list):
        return [_fill(v, prompt) for v in template]
    if isinstance(template, dict):
        return {k: _fill(v, prompt) for k, v in template.items()}
    return template


def _ask_model(model: httpx.Client, target: Dict[str, Any], auth: str, prompt: str) -> str:
    """One prompt to the system under test, sent the way the FairMind server sends it to a public endpoint."""
    headers: Dict[str, str] = {}
    if target["kind"] == "openai":
        if auth:
            headers["Authorization"] = f"Bearer {auth}"
        messages = [{"role": "system", "content": target["systemPrompt"]}] if target.get("systemPrompt") else []
        url, body = f"{target['url']}/chat/completions", {"model": target.get("model", ""), "messages": messages + [{"role": "user", "content": prompt}]}
    else:
        if auth:
            headers[target.get("authHeader") or "Authorization"] = auth
        url, body = target["url"], _fill(json.loads(target["requestTemplate"]), prompt)
    try:
        if target["kind"] == "openai":  # temperature 0 so a run can be repeated; asked again at the default if refused, as the server does
            resp = model.post(url, json={**body, "temperature": 0}, headers=headers, timeout=MODEL_TIMEOUT_S)
            if resp.status_code == 400 and "temperature" in resp.text.lower():
                resp = model.post(url, json=body, headers=headers, timeout=MODEL_TIMEOUT_S)
        else:
            resp = model.post(url, json=body, headers=headers, timeout=MODEL_TIMEOUT_S)
    except httpx.TimeoutException:
        raise CliError(f"the system did not answer within {MODEL_TIMEOUT_S:.0f} seconds")
    except httpx.HTTPError:
        raise CliError("could not reach the system from this machine")
    if resp.status_code >= 400:
        raise CliError(f"the system responded {resp.status_code}")
    try:
        data = resp.json()
    except ValueError:
        if target["kind"] == "http" and not target.get("responsePath"):
            return resp.text
        raise CliError("the system did not answer with JSON")
    try:
        if target["kind"] == "openai":
            data = data["choices"][0]["message"]["content"]
        for part in [p for p in (target.get("responsePath") or "").split(".") if p and target["kind"] == "http"]:
            data = data[int(part)] if isinstance(data, list) else data[part]
    except (KeyError, IndexError, TypeError, ValueError):
        raise CliError("the system's answer could not be read; check the answer path")
    return data if isinstance(data, str) else json.dumps(data)


def _answer_prompts(model: httpx.Client, target: Dict[str, Any], auth: str, prompts: List[Dict[str, str]]) -> List[Dict[str, str]]:
    def one(p: Dict[str, str]) -> Dict[str, str]:
        try:
            return {"id": p["id"], "answer": _ask_model(model, target, auth, p["prompt"])}
        except CliError as exc:
            return {"id": p["id"], "error": str(exc)}

    with ThreadPoolExecutor(RUNNER_THREADS) as pool:
        return list(pool.map(one, prompts))


def _packs(client: httpx.Client) -> Callable[..., Any]:
    """Caller for the /api/v1/packs routes, which take the organisation as a query parameter."""
    org = _org(client)
    return lambda path, **kw: _call(client, kw.pop("method", "GET"), f"/api/v1/packs{path}", **{**kw, "params": {**kw.get("params", {}), "org_id": org}})


def _run_eval(packs: Callable[..., Any], factory: ClientFactory, eval_id: str, system: str, files: Dict[str, Path], params: Dict[str, Any],
              *, live: bool, local: bool, connection: bool, timeout: float) -> Dict[str, Any]:
    """Start one evaluation run, answer its prompts when local, wait for the stored result and return it."""
    data = {"system_id": system, "params": json.dumps(params), "source": "connection" if connection else "upload"}
    target = None
    if local:
        target = packs(f"/ai-systems/{system}/target").get("target")
        if not target or target.get("via") != "runner":
            raise CliError("This system's connection is not set to a runner; on the system's page choose 'A runner inside your network', or drop --local")
        data["runner"] = "1"
    if live or local:
        data["mode"] = "live"
    handles = {slot: (p.name, p.open("rb")) for slot, p in files.items()}
    try:
        result = packs(f"/evaluations/{eval_id}/runs", method="POST", data=data, files=handles or None)
    finally:
        for _, handle in handles.values():
            handle.close()
    job = result.get("job") if isinstance(result, dict) else None
    if not job:
        return result
    deadline = time.monotonic() + timeout
    model = factory("", {"User-Agent": f"fairmind-cli/{__version__}"}) if target else None
    auth = os.environ.get("FAIRMIND_TARGET_AUTH", "")
    try:
        while job["status"] not in ("done", "failed"):
            if time.monotonic() > deadline:
                raise CliError(f"Evaluation job {job['id']} is still running after {timeout:.0f}s; check it later")
            if not model:
                time.sleep(3)
                job = packs(f"/evaluation-jobs/{job['id']}")
                continue
            waiting = packs(f"/evaluation-jobs/{job['id']}/prompts")
            job = waiting["job"]
            if waiting["prompts"]:
                answers = _answer_prompts(model, target, auth, waiting["prompts"])
                packs(f"/evaluation-jobs/{job['id']}/answers", method="POST", json={"answers": answers})
            else:
                time.sleep(1)
    finally:
        if model:
            model.close()
    if job["status"] == "failed":
        raise CliError(f"Evaluation {eval_id} failed: {job.get('error') or 'no reason given'}")
    return packs(f"/evaluation-runs/{job['evidenceId']}")


def cmd_eval(args: argparse.Namespace, factory: ClientFactory, out: Callable[[str], None]) -> int:
    with _client(args, factory) as client:
        packs = _packs(client)
        if args.action == "list":
            params = {k: v for k, v in (("q", args.query), ("pillar", args.pillar)) if v}
            return _show(out, args, packs("/evaluations", params=params), lambda es: "\n".join(f"{e['id']}  {'runnable' if e.get('runnable') else 'evidence only'}  {e['name']}" for e in es) or "No evaluation matches.")
        if args.action == "show":
            return _show(out, args, packs(f"/evaluations/{args.id}/engine"), lambda e: "\n".join([f"method: {e['method']}"] + [f"  file {s['name']}{'' if s['required'] else ' (optional)'}: {s['help']}" for s in e["slots"]] + [f"  param {p['name']}{' (required)' if p['required'] else ''}: {p['help']}" for p in e["params"]]))
        if args.action == "result":
            return _show(out, args, packs(f"/evaluation-runs/{args.id}"), _render_eval_run)
        files, params = {}, {}
        for item in args.file or []:
            slot, _, path = item.partition("=")
            if not path or not Path(path).is_file():
                raise CliError(f"--file expects slot=path to an existing file, got {item!r}")
            files[slot] = Path(path)
        for item in args.param or []:
            key, _, value = item.partition("=")
            try:
                params[key] = json.loads(value)
            except ValueError:
                params[key] = value
        result = _run_eval(packs, factory, args.id, args.system, files, params, live=args.live, local=args.local, connection=args.use_connection, timeout=args.timeout)
        _show(out, args, result, _render_eval_run)
        return EXIT_GO if result.get("status") == "passed" else EXIT_NO_GO


# ---------------------------------------------------------------------------
# audit: clause map, evaluations, pack and link for one framework in one go
# ---------------------------------------------------------------------------

def _framework(client: httpx.Client, system: str, key: str) -> Dict[str, Any]:
    cmap = _call(client, "GET", f"{GOV}/systems/{system}/clause-map")
    found = next((f for f in cmap["frameworks"] if f["key"].upper() == key), None)
    if not found:
        raise CliError(f"The clause map has no framework {key}; it has {', '.join(f['key'] for f in cmap['frameworks']) or 'none'}")
    return found


def _waits_on(clause: Dict[str, Any]) -> str:
    return ", ".join(c.get("label") or c["check"] for c in clause.get("checks", [])) or "no gate check"


def _plan_step(spec: Dict[str, Any], given: Dict[str, Any], base: Path) -> Dict[str, Any]:
    """How one evaluation would run with the inputs given: which engine, and what is still missing."""
    files = {slot: base / path for slot, path in (given.get("files") or {}).items()}
    params = dict(given.get("params") or {})
    connection = bool(given.get("connection"))
    alt = spec.get("alternate")
    live = bool(spec.get("live")) or bool(alt and alt.get("live") and not files and not connection)
    engine = alt if live and not spec.get("live") else spec  # a file engine with a behaviour test runs that test when no file is given
    missing = [] if connection else [f"file {s['name']}" for s in engine["slots"] if s["required"] and s["name"] not in files]
    missing += [f"param {p['name']}" for p in engine["params"] if p["required"] and p["name"] not in params]
    missing += [f"file {slot} ({path}) not found" for slot, path in files.items() if not path.is_file()]
    return {"live": live, "files": files, "params": params, "connection": connection, "missing": missing}


def _hint(eval_id: str, system: str, step: Dict[str, Any], local: bool) -> str:
    parts = [f"fairmind eval run {eval_id} --system {system}"]
    parts += [f"--file {m.split()[1]}=<path>" for m in step["missing"] if m.startswith("file ") and "not found" not in m]
    parts += [f"--param {m.split()[1]}=<value>" for m in step["missing"] if m.startswith("param ")]
    if step["live"]:
        parts.append("--local" if local else "--live")
    return " ".join(parts)


def _counts(fw: Dict[str, Any]) -> str:
    n = fw["counts"]
    excluded = f", {n['excluded']} excluded" if n.get("excluded") else ""
    return f"{fw['name']} ({fw['key']}): {n['proven']} proven, {n.get('partial', 0)} partial, {n['attested']} attested{excluded}, {n['open']} open of {n['total']} clauses"


def cmd_audit(args: argparse.Namespace, factory: ClientFactory, out: Callable[[str], None]) -> int:
    key = args.framework.upper()
    inputs: Dict[str, Any] = {}
    if args.inputs:
        try:
            inputs = json.loads(Path(args.inputs).read_text(encoding="utf-8"))
            assert isinstance(inputs, dict)
        except (OSError, ValueError, AssertionError):
            raise CliError(f"--inputs expects a JSON object of evaluation id -> {{files, params}}: {args.inputs}")
    base = Path(args.inputs).parent if args.inputs else Path(".")
    report: Dict[str, Any] = {"framework": key, "system": args.system, "evaluations": [], "runs": [], "pack": None, "share": None}
    lines: List[str] = []
    with _client(args, factory) as client:
        fw = _framework(client, args.system, key)
        # partial clauses are listed with the open ones: some proof, but not through a link that satisfies them
        open_clauses = [c for c in fw["clauses"] if c["state"] in ("open", "partial")]
        packs = _packs(client)
        lines += [_counts(fw)]
        # tests: every clause an evaluation counts toward and how strongly, by the rule the clause map uses
        waiting = {c["key"] for c in open_clauses}
        still_open = {c["key"] for c in fw["clauses"] if c["state"] == "open"}
        steps: Dict[str, Dict[str, Any]] = {}
        for e in packs("/evaluations"):
            relations = {t["key"]: t.get("relation") for t in e.get("tests") or [] if t["key"] in waiting}
            # any link moves an open clause; only a Satisfies link can take a partial one further
            clauses = {k for k, r in relations.items() if k in still_open or r == "Satisfies"}
            if not clauses:
                continue
            latest = next((s for s in (e.get("results") or {}).get("systems", []) if s["systemId"] == args.system), None)
            row = {"id": e["id"], "name": e["name"], "clauses": sorted(clauses), "relations": relations,
                   "latest": latest["status"] if latest else None, "runnable": bool(e.get("runnable")), "needs": None}
            if row["runnable"] and row["latest"] != "passed":
                steps[e["id"]] = _plan_step(packs(f"/evaluations/{e['id']}/engine"), inputs.get(e["id"]) or {}, base)
                row["needs"] = steps[e["id"]]["missing"]
            report["evaluations"].append(row)
        if open_clauses:
            lines.append("")
            lines.append("Open or partial clauses")
        for clause in open_clauses:
            lines.append(f"  {clause['control']:<10} {clause['title']}  ({clause['state']}, waits on {_waits_on(clause)})")
            for row in (r for r in report["evaluations"] if clause["key"] in r["clauses"]):
                state = row["latest"] or "not run"
                how = "" if row["latest"] == "passed" else ("ready to run" if not row["needs"] else "needs " + ", ".join(row["needs"])) if row["runnable"] else "evidence only, FairMind does not run it"
                reach = "proves" if row["relations"].get(clause["key"]) == "Satisfies" else "partial"
                lines.append(f"    {row['id']:<10} {state:<12} {reach:<8} {how}".rstrip())
        if args.run:
            lines += ["", "Runs"]
            for row in report["evaluations"]:
                step = steps.get(row["id"])
                if row["latest"] == "passed" or not step:
                    continue
                if step["missing"]:
                    run = {"evaluationId": row["id"], "status": "skipped", "reason": ", ".join(step["missing"]), "command": _hint(row["id"], args.system, step, args.local)}
                    lines.append(f"  {row['id']}: skipped, needs {run['reason']}\n    {run['command']}")
                else:
                    try:
                        run = _run_eval(packs, factory, row["id"], args.system, step["files"], step["params"],
                                        live=step["live"], local=args.local and step["live"], connection=step["connection"], timeout=args.timeout)
                        lines.append("  " + _render_eval_run(run).replace("\n", "\n  "))
                    except CliError as exc:
                        run = {"evaluationId": row["id"], "status": "error", "reason": str(exc)}
                        lines.append(f"  {row['id']}: error, {exc}")
                report["runs"].append(run)
            if not report["runs"]:
                lines.append("  Nothing to run: every mapped evaluation has passed or is evidence only.")
        if args.pack or args.share:
            name = _call(client, "GET", f"{GOV}/systems/{args.system}").get("name", args.system)
            title = args.title or f"{fw['name']} audit: {name} {time.strftime('%Y-%m-%d')}"
            pack = report["pack"] = _call(client, "POST", f"{GOV}/packs", json={"title": title, "frameworks": [fw["key"]], "system_ids": [args.system]})
            lines += ["", f"Pack {pack['id']}  {pack['title']}", f"  hash {pack['manifestHash']}"]
            if args.share:
                share = report["share"] = _call(client, "POST", f"{GOV}/packs/{pack['id']}/share")
                lines += [f"  auditor token (shown once): {share['token']}", f"  expires {share['expiresAt']}", f"  link: {_share_link(client, share)}"]
        after = report["after"] = _framework(client, args.system, key) if args.run else fw
    still = [c for c in after["clauses"] if c["state"] == "open"]
    lines += ["", ("After the runs, " if args.run else "") + _counts(after)]
    lines += [f"  still open: {c['control']} (waits on {_waits_on(c)})" for c in still]
    partial = [c for c in after["clauses"] if c["state"] == "partial"]
    lines += [f"  partial: {c['control']} (waits on {_waits_on(c)})" for c in partial]
    lines += [f"  excluded: {c['control']} ({c.get('justification') or 'not applicable'})" for c in after["clauses"] if c["state"] == "excluded"]
    out(json.dumps(report, indent=2, default=str) if args.json else "\n".join(lines))
    return EXIT_NO_GO if still or (args.strict and partial) else EXIT_GO


def cmd_soa(args: argparse.Namespace, factory: ClientFactory, out: Callable[[str], None]) -> int:
    key = args.framework.upper()
    with _client(args, factory) as client:
        body = _call(client, "GET", f"{GOV}/systems/{args.system}/soa/{key}", raw=True)
    target = Path(args.output or f"soa-{key}-{args.system}.csv")
    target.write_text(body, encoding="utf-8")
    out(f"Saved {target}")
    return EXIT_GO

# ---------------------------------------------------------------------------
# entry point
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="fairmind", description="FairMind release gate and fairness tests.")
    parser.add_argument("--version", action="version", version=f"fairmind-cli {__version__}")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--api", help="FairMind API base URL (default: FAIRMIND_API_URL or http://localhost:8010)")
    common.add_argument("--api-key", help="API key (default: FAIRMIND_API_KEY)")
    common.add_argument("--json", action="store_true", help="print the raw response")

    sub = parser.add_subparsers(dest="command", required=True)

    gate = sub.add_parser("gate", parents=[common], help="read the release gate; exit 0 go, 2 conditional, 1 no go")
    gate.add_argument("--system", required=True, help="AI system id")
    gate.set_defaults(func=cmd_gate)

    test = sub.add_parser("test", parents=[common], help="run a fairness test from a predictions CSV and store it as evidence")
    test.add_argument("--system", required=True, help="AI system id")
    test.add_argument("--file", required=True, help="CSV with one row per decision")
    test.add_argument("--outcome", required=True, help="column with what happened (0/1)")
    test.add_argument("--attributes", required=True, help="comma-separated protected attribute columns")
    test.add_argument("--prediction", help="column with the model's decision (0/1)")
    test.add_argument("--score", help="column with the model's score (0 to 1)")
    test.add_argument("--favorable-label", help="value that counts as the favourable outcome when columns are not 0/1")
    test.add_argument("--gate", action="store_true", help="exit by the release gate's verdict instead of the test's checks")
    test.set_defaults(func=cmd_test)
    for command in (gate, test):
        command.add_argument("--allow-conditional", action="store_true", help="allow a conditional go without approval unless --require-approval is set")
        command.add_argument("--require-approval", action="store_true", help="pass only an approved go or approved conditional go (use --gate with test)")
        command.add_argument("--github-output", metavar="PATH", help="append gate outputs to a GitHub Actions output file (use --gate with test)")

    monitor = sub.add_parser("monitor", parents=[common], help="record a monitoring snapshot from recent decisions; exit 1 on drift or disparity")
    monitor.add_argument("--system", required=True, help="AI system id")
    monitor.add_argument("--file", required=True, help="CSV of recent decisions")
    monitor.add_argument("--attributes", required=True, help="comma-separated protected attribute columns")
    monitor.add_argument("--prediction", help="column with the model's decision (0/1)")
    monitor.add_argument("--score", help="column with the model's score (0 to 1)")
    monitor.set_defaults(func=cmd_monitor)

    systems = sub.add_parser("systems", parents=[common], help="list the AI systems your key can see")
    systems.set_defaults(func=cmd_systems)

    connection = sub.add_parser("connection", parents=[common], help="confirm the destination and latest evidence without writing")
    connection.add_argument("--system", required=True, help="AI system id")
    connection.add_argument("--expect-org", help="fail if the server selects a different organisation id")
    connection.set_defaults(func=cmd_connection)

    def group(name: str, help: str, actions: Dict[str, str], func: Callable[..., int]) -> Dict[str, argparse.ArgumentParser]:
        parent = sub.add_parser(name, help=help)
        inner = parent.add_subparsers(dest="action", required=True)
        made = {}
        for action, text in actions.items():
            made[action] = inner.add_parser(action, parents=[common], help=text)
            made[action].set_defaults(func=func)
        return made

    cmap = sub.add_parser("clause-map", parents=[common], help="the release gate read per framework clause")
    cmap.add_argument("--system", required=True)
    cmap.add_argument("--frameworks", help="comma-separated catalogue keys, e.g. EUAIA,ISO42001")
    cmap.set_defaults(func=cmd_clause_map)

    sysg = group("system", "one AI system", {"get": "show a system", "create": "register a system"}, cmd_system)
    sysg["get"].add_argument("id", help="system id")
    sysg["create"].add_argument("--name", required=True)
    sysg["create"].add_argument("--risk-tier", default="medium", choices=["low", "medium", "high", "critical"])
    sysg["create"].add_argument("--stage", default="assess", choices=["onboard", "assess", "govern", "remediate", "operate"])
    sysg["create"].add_argument("--workspace", help="workspace id (default: the organisation's first, or a new Default)")
    sysg["create"].add_argument("--owner")

    pack = group("pack", "inspection packs", {"create": "build a pack", "list": "list packs", "show": "pack summary", "download": "save pack.json", "share": "mint an auditor link token", "revoke": "revoke the link"}, cmd_pack)
    pack["create"].add_argument("--title", required=True)
    pack["create"].add_argument("--frameworks", required=True, help="comma-separated catalogue keys, e.g. EUAIA,ISO42001")
    pack["create"].add_argument("--systems", required=True, help="comma-separated system ids")
    for a in ("show", "download", "share", "revoke"):
        pack[a].add_argument("id", help="pack id")
    pack["download"].add_argument("-o", "--output", help="file to write (default pack-<id>.json)")

    finding = group("finding", "risk findings", {"add": "record a finding", "list": "list findings"}, cmd_finding)
    finding["add"].add_argument("--system", required=True)
    finding["add"].add_argument("--type", required=True, help="risk type, e.g. bias or privacy")
    finding["add"].add_argument("--severity", required=True, choices=["low", "medium", "high", "critical"])
    finding["add"].add_argument("--description", required=True)
    finding["list"].add_argument("--system", help="limit to one system")

    rem = group("remediation", "remediation tasks", {"add": "open a task", "list": "list a system's tasks", "update": "change status or notes"}, cmd_remediation)
    rem["add"].add_argument("--system", required=True)
    rem["add"].add_argument("--title", required=True)
    rem["add"].add_argument("--description", required=True)
    rem["add"].add_argument("--finding", help="finding id this task fixes")
    rem["add"].add_argument("--priority", default="medium", choices=["low", "medium", "high", "critical"])
    rem["add"].add_argument("--owner")
    rem["list"].add_argument("--system", required=True)
    rem["update"].add_argument("task", help="task id")
    rem["update"].add_argument("--status", choices=["open", "in_progress", "blocked", "ready_for_retest", "resolved", "closed"])
    rem["update"].add_argument("--notes")

    appr = group("approval", "release decisions", {"request": "ask for a decision", "status": "read the latest decision", "decide": "approve or reject a request"}, cmd_approval)
    for a in ("request", "status"):
        appr[a].add_argument("--system", required=True)
    appr["decide"].add_argument("request", help="approval request id")
    appr["decide"].add_argument("--decision", required=True, choices=["approved", "rejected"])
    appr["decide"].add_argument("--notes")

    rep = group("report", "audit report snapshots", {"generate": "generate and store a snapshot", "list": "list stored snapshots"}, cmd_report)
    rep["generate"].add_argument("--system", required=True)
    rep["generate"].add_argument("--type", required=True, choices=["compliance", "bias", "governance"])
    rep["generate"].add_argument("--title")
    rep["generate"].add_argument("--frameworks", help="comma-separated")
    rep["list"].add_argument("--system", required=True)
    rep["list"].add_argument("--type", choices=["compliance", "bias", "governance"])

    ev = group("eval", "evaluation catalogue and runs", {"list": "search the catalogue", "show": "files and params an evaluation takes", "run": "run an evaluation and wait for the result", "result": "read a stored run"}, cmd_eval)
    ev["list"].add_argument("-q", "--query")
    ev["list"].add_argument("--pillar")
    ev["show"].add_argument("id", help="evaluation id")
    ev["result"].add_argument("id", help="run (evidence) id")
    ev["run"].add_argument("id", help="evaluation id")
    ev["run"].add_argument("--system", required=True)
    ev["run"].add_argument("--file", action="append", help="slot=path, repeatable")
    ev["run"].add_argument("--param", action="append", help="name=value, repeatable")
    ev["run"].add_argument("--live", action="store_true", help="behaviour test against the system's connected endpoint")
    ev["run"].add_argument("--local", action="store_true", help="behaviour test on a system only this machine's network reaches: "
                           "FairMind sends the prompts here, this machine calls the system and returns the answers (needs a runner connection)")
    ev["run"].add_argument("--use-connection", action="store_true", help="read the organisation's agent platform instead of files")
    ev["run"].add_argument("--timeout", type=float, default=900.0)

    audit = sub.add_parser("audit", parents=[common], help="get one system ready for a framework audit: clause map, evaluations, pack, auditor link; exit 0 when no clause is open, 1 when any is (excluded clauses count as closed)")
    audit.add_argument("framework", help="catalogue key, e.g. ISO42001, EUAIA, NISTRMF")
    audit.add_argument("--system", required=True)
    audit.add_argument("--run", action="store_true", help="run the mapped evaluations that have not passed for this system")
    audit.add_argument("--inputs", help='JSON file of evaluation id -> {"files": {slot: path}, "params": {...}, "connection": true}; paths are relative to this file')
    audit.add_argument("--local", action="store_true", help="run behaviour tests through this machine (the system's connection must be a runner)")
    audit.add_argument("--pack", action="store_true", help="build the inspection pack for this framework and system, after any runs")
    audit.add_argument("--share", action="store_true", help="also mint the auditor link (implies --pack)")
    audit.add_argument("--title", help="pack title (default '<framework> audit: <system> <date>')")
    audit.add_argument("--timeout", type=float, default=900.0, help="seconds to wait for each evaluation")
    audit.add_argument("--strict", action="store_true", help="also exit 1 when any clause is only partial; by default partial passes, since some ISO 42001 clauses can never be more than partial")
    audit.set_defaults(func=cmd_audit)

    soa = sub.add_parser("soa", parents=[common], help="save one framework's Statement of Applicability for a system as CSV")
    soa.add_argument("framework", help="catalogue key, e.g. ISO42001")
    soa.add_argument("--system", required=True)
    soa.add_argument("--output", help="file to write (default soa-<framework>-<system>.csv)")
    soa.set_defaults(func=cmd_soa)

    verify = sub.add_parser("verify", parents=[common], help="verify an inspection pack (a downloaded pack.json is checked with no network; a share link is fetched first); exit 0 intact, 1 not", description=CANONICAL_FORM)
    verify.add_argument("pack", help="pack JSON downloaded from FairMind, or an auditor share link (.../verify/<id>?t=<token>)")
    verify.add_argument("--checkpoints", help="JSON file of signed ledger checkpoints you kept outside the platform")
    verify.add_argument("--key", help="the checkpoint public key (JWK) you pinned when first given it; never one taken from the pack")
    verify.set_defaults(func=cmd_verify)
    return parser


def main(argv: Optional[Sequence[str]] = None, *, client_factory: ClientFactory = _default_client, out: Callable[[str], None] = print) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args, client_factory, out))
    except CliError as exc:
        print(f"fairmind: {exc}", file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
