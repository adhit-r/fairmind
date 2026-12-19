import Link from "next/link";
import { useState } from "react";
import { useAssignmentMembers } from "@/astryx/data/settings";
import { useSystemContext } from "@/components/workflow/SystemContext";
import { useOrg } from "@/context/OrgContext";
import { apiClient } from "@/lib/api/api-client";
import type { ComplianceViolation, ViolationRemediation } from "@/lib/api/compliance-automation-service";
import { withOrg } from "@/lib/api/hooks/usePacks";
import { isOpenRisk, useRisks } from "@/lib/api/hooks/useRisks";
import { evaluationHref, findingHref } from "@/lib/assurance/evaluationLinks";

const field = "h-10 w-full min-w-0 rounded-lg border border-[var(--fm-line)] bg-white px-2 font-normal disabled:bg-[var(--fm-bg)]";
const primary = "rounded-full bg-[var(--fm-ink)] px-4 py-2 font-semibold text-white disabled:opacity-50";
const link = "font-semibold underline underline-offset-2";
const severityStyle = {
  critical: "bg-red-100 text-red-800",
  high: "bg-orange-100 text-orange-800",
  medium: "bg-yellow-100 text-yellow-800",
  low: "bg-green-100 text-green-800",
};
const words = (value: string) => value.replace(/_/g, " ").replace(/^./, (first) => first.toUpperCase());

type Assignment = { system_id: string; assignee_user_id: string; finding_id?: string };
type Verification = { task_id: string; note: string; retest_evidence_id?: string };

function AssignRemediation({ orgId, modelId, busy, onAssign, onCancel }: {
  orgId: string;
  modelId?: string | null;
  busy: boolean;
  onAssign: (body: Assignment) => void;
  onCancel: () => void;
}) {
  const register = useSystemContext();
  const members = useAssignmentMembers(orgId);
  const [choice, setChoice] = useState("");
  const [assignee, setAssignee] = useState("");
  const [finding, setFinding] = useState("");
  // Only an exact match in this organisation's register can preselect the system.
  const systems = register.systems.filter((s) => s.id && s.metadata?.source !== "fallback");
  const match = systems.find((s) => s.id === modelId);
  const available = systems.filter((s) => s.stage && s.stage !== "retired");
  const system = available.find((s) => s.id === (match?.id ?? choice));
  const risks = useRisks(system?.id ?? null);
  const open = risks.data.filter((risk) => isOpenRisk(risk) && risk.status !== "acceptance_pending");
  const active = members.data.filter((m) => m.user_id && m.status === "active");
  const loading = members.loading || register.loading;
  const ready = !busy && !loading && !register.error && !members.error && !risks.loading && system &&
    active.some((m) => m.user_id === assignee) && (!finding || open.some((r) => r.id === finding));

  return (
    <form className="grid gap-3" onSubmit={(event) => {
      event.preventDefault();
      if (ready && system) onAssign({ system_id: system.id, assignee_user_id: assignee, ...(finding && { finding_id: finding }) });
    }}>
      <fieldset className="grid min-w-0 gap-3 md:grid-cols-3" disabled={busy || loading}>
        <label className="grid min-w-0 gap-1 font-semibold">
          System
          <select className={field} required value={system?.id ?? ""} disabled={!!match || !!register.error}
            onChange={(event) => { setChoice(event.target.value); setFinding(""); }}>
            <option value="">Choose a system</option>
            {available.map((s) => <option key={s.id} value={s.id}>{s.name} · {s.id}</option>)}
          </select>
        </label>
        <label className="grid min-w-0 gap-1 font-semibold">
          Assignee
          <select className={field} required value={assignee} disabled={!!members.error} onChange={(event) => setAssignee(event.target.value)}>
            <option value="">Choose a member</option>
            {active.map((m) => <option key={m.user_id} value={m.user_id}>{m.name || m.email || m.user_id}{m.name && m.email && ` · ${m.email}`}</option>)}
          </select>
        </label>
        <label className="grid min-w-0 gap-1 font-semibold">
          Finding
          <select className={field} value={finding} disabled={!system || risks.loading} onChange={(event) => setFinding(event.target.value)}>
            <option value="">{!system ? "Choose a system first" : risks.loading ? "Loading findings…" : "Create a new finding"}</option>
            {open.map((risk) => <option key={risk.id} value={risk.id}>{risk.title} · {risk.id}</option>)}
          </select>
        </label>
      </fieldset>
      {loading && <p role="status">Loading systems and members…</p>}
      {register.error ? (
        <p role="alert">Systems unavailable. <button type="button" className={link} onClick={register.refreshSystems}>Try again</button></p>
      ) : !register.loading && match && !system ? (
        <p role="alert">The registered system for this violation is retired or missing its lifecycle stage.</p>
      ) : !register.loading && !available.length && (
        <p role="alert">Register an active system before assigning remediation.</p>
      )}
      {members.error ? (
        <p role="alert">Members unavailable. <button type="button" className={link} onClick={members.reload}>Try again</button></p>
      ) : !members.loading && !active.length && <p role="alert">No active members are available to assign.</p>}
      {risks.error && (
        <p role="alert">Existing findings unavailable. <button type="button" className={link} onClick={risks.reload}>Try again</button></p>
      )}
      <div className="flex flex-wrap items-center gap-3">
        <button type="submit" className={primary} disabled={!ready}>{busy ? "Creating…" : "Create task"}</button>
        <button type="button" className={link} disabled={busy} onClick={onCancel}>Cancel</button>
        <p className="text-[var(--fm-ink2)]">No email will be sent.</p>
      </div>
    </form>
  );
}

function VerifyRemediation({ work, busy, onVerify }: {
  work: ViolationRemediation;
  busy: boolean;
  onVerify: (body: Verification) => void;
}) {
  const [note, setNote] = useState("");
  const evidence = work.evaluation_id ? work.retest_evidence_id : null;
  const settled = work.finding_status === "resolved" || work.finding_status === "mitigated";
  const ready = work.task_status === "done" && settled && (!work.evaluation_id || !!evidence);
  const valid = ready && note.trim().length >= 10 && note.trim().length <= 2000;
  return (
    <form className="flex flex-wrap items-end gap-3" onSubmit={(event) => {
      event.preventDefault();
      if (valid && !busy) onVerify({ task_id: work.task_id, note: note.trim(), ...(evidence && { retest_evidence_id: evidence }) });
    }}>
      <div className="min-w-0 flex-[1_1_18rem]">
        {ready ? (
          <label className="grid gap-1 font-semibold">
            Verification note
            <textarea required minLength={10} maxLength={2000} rows={2} disabled={busy}
              className="w-full rounded-lg border border-[var(--fm-line)] bg-white p-2 font-normal"
              value={note} onChange={(event) => setNote(event.target.value)} />
          </label>
        ) : (
          <p>
            {work.task_status !== "done" && "Mark the task done. "}
            {!settled && "Resolve or mitigate the finding. "}
          </p>
        )}
        <p className="text-[var(--fm-ink2)]">
          {work.evaluation_id
            ? "Verification requires a passing retest after assignment. The latest result will be checked."
            : "For manual verification, reference the evidence you reviewed in your note."}
          {ready && " Use 10 to 2,000 characters."}
        </p>
      </div>
      <button type="submit" className={primary} disabled={busy || !valid}>{busy ? "Verifying…" : "Verify and resolve"}</button>
    </form>
  );
}

function LinkedRemediation({ work, resolved, canWrite, busy, onVerify }: {
  work: ViolationRemediation;
  resolved: boolean;
  canWrite: boolean;
  busy: boolean;
  onVerify: (body: Verification) => void;
}) {
  const { systems } = useSystemContext();
  const system = systems.find((s) => s.id === work.system_id);
  const open = isOpenRisk({ status: work.finding_status });
  const evaluation = work.evaluation_id;

  return (
    <div className="grid gap-3 border-t border-[var(--fm-line)] pt-3">
      <div className="flex flex-wrap items-baseline gap-x-5 gap-y-1">
        <p>
          <Link className={link} href={findingHref(work.system_id, work.finding_id)}>{work.finding_title || "View finding"}</Link>
          {" · "}{words(work.finding_status)} · {system?.name || work.system_id}
        </p>
        <p>
          <Link className={link} href={`/plan?task=${encodeURIComponent(work.task_id)}`}>Task #{work.task_number}</Link>
          {" · "}{words(work.task_status)} · {work.assignee_name || work.assignee_user_id
            ? `Assigned to ${work.assignee_name || work.assignee_user_id}`
            : "Unassigned"}
        </p>
      </div>
      {evaluation && (
        <div className="flex flex-wrap items-baseline gap-x-5 gap-y-1">
          {work.retest_evidence_id ? (
            <Link className={link} href={evaluationHref(evaluation, work.system_id, work.retest_evidence_id)}>
              View retest {work.retest_evidence_id}
            </Link>
          ) : <span>No retest recorded since assignment.</span>}
          {!resolved && canWrite && system?.stage !== "retired" && (
            <Link className={link} href={evaluationHref(evaluation, work.system_id, undefined, open ? work.finding_id : undefined)}>
              {open ? "Retest finding" : "Run evaluation"}
            </Link>
          )}
        </div>
      )}
      {resolved ? (
        <div>
          {work.verified_by && <p className="font-semibold" title={work.verified_by}>Verified by {work.verified_by_name || work.verified_by}</p>}
          {work.verification_note && <p className="whitespace-pre-wrap">{work.verification_note}</p>}
        </div>
      ) : system?.stage === "retired" ? (
        <p>This system is retired. Remediation is read-only.</p>
      ) : canWrite && <VerifyRemediation work={work} busy={busy} onVerify={onVerify} />}
    </div>
  );
}

export function ViolationCard({ initial, onSaved, offset = 0 }: { initial: ComplianceViolation; onSaved: () => void; offset?: number }) {
  const { selectedOrg } = useOrg();
  const [violation, setViolation] = useState(initial);
  const [assigning, setAssigning] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const canWrite = Boolean(selectedOrg && (["owner", "admin", "editor"].includes(selectedOrg.role) || selectedOrg.permissions?.includes("model:write")));
  const resolved = violation.resolved || violation.status === "resolved";

  async function save(body: Assignment | Verification) {
    if (!selectedOrg || !canWrite || busy || resolved) return;
    const action = "task_id" in body ? "verify" : "remediation";
    const path = `/api/v1/compliance/violations/${encodeURIComponent(violation.id)}/${action}`;
    setBusy(true);
    setError(null);
    try {
      const response = await apiClient.post<ComplianceViolation>(withOrg(path, selectedOrg.id), body, { enableRetry: false });
      if (!response.success) throw new Error(response.error || "The change could not be saved.");
      const updated = response.data;
      if (updated?.id !== violation.id || !updated.remediation ||
        ("task_id" in body
          ? !updated.resolved || updated.remediation.task_id !== body.task_id
          : updated.status !== "in_remediation" || updated.remediation.system_id !== body.system_id)) {
        throw new Error("The response did not confirm this change. Refresh to check the violation.");
      }
      setViolation(updated);
      setAssigning(false);
      onSaved();
    } catch (err) {
      setError(err instanceof Error ? err.message : "The change could not be saved.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <article aria-label={violation.violation_type} className="grid min-w-0 gap-3 rounded-lg border border-[var(--fm-line)] bg-white p-4 text-sm [overflow-wrap:anywhere]">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="grid min-w-0 flex-[1_1_20rem] gap-1">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="text-base font-semibold">{violation.violation_type}</h3>
            <span className={`rounded px-2 py-0.5 text-xs font-semibold ${severityStyle[violation.severity]}`}>{words(violation.severity)}</span>
            <span className="font-semibold">{words(violation.status)}</span>
          </div>
          {violation.description && <p>{violation.description}</p>}
          <p className="text-xs text-[var(--fm-ink2)]">
            {violation.framework} · <Link className={link} prefetch={false} href={`/compliance-automation?violation=${encodeURIComponent(violation.id)}${offset ? `&offset=${offset}` : ""}`}>Violation {violation.id}</Link>
            {violation.model_id && ` · Model ${violation.model_id}`}
          </p>
        </div>
        {!violation.remediation && !resolved && canWrite && !assigning && (
          <button type="button" className={primary} onClick={() => setAssigning(true)}>Assign remediation</button>
        )}
      </div>
      {violation.remediation ? (
        <LinkedRemediation work={violation.remediation} resolved={resolved} canWrite={canWrite} busy={busy} onVerify={save} />
      ) : assigning && canWrite && selectedOrg && (
        <AssignRemediation orgId={selectedOrg.id} modelId={violation.model_id} busy={busy} onAssign={save}
          onCancel={() => { setAssigning(false); setError(null); }} />
      )}
      {error && <p role="alert" className="text-red-800">{error}</p>}
    </article>
  );
}
