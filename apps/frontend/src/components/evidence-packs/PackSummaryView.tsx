'use client'

import { useEffect, useRef } from 'react'
import '@/app/(dashboard)/reports/system/system-assurance.css'
import { ReportReview } from '@/app/(dashboard)/reports/system/ReportReview'
import { gateCheckLabel, releaseSummary } from '@/lib/assurance/releaseReadiness'
import type { PackEvidence, PackManifest, PackOrganisation, PackRisk, PackSystemEntry, PackViolationRemediation } from '@/lib/api/hooks/useEvidencePacks'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'

const VERDICT_LABEL: Record<string, string> = { go: 'Go', conditional_go: 'Conditional go', no_go: 'No go' }
const VERDICT_TONE: Record<string, string> = { go: 'text-[#1f7a4d]', conditional_go: 'text-[#a14d00]', no_go: 'text-[#b4232c]' }
const STATE_TONE: Record<string, string> = { proven: 'text-[#1f7a4d]', attested: 'text-[#a14d00]', open: 'text-[#b4232c]' }
const LABEL = 'text-[10.5px] font-semibold uppercase tracking-[0.08em] text-[var(--fm-ink3)]'
const TH = 'pb-2 pr-4 font-semibold'
const TD = 'py-2 pr-4 align-top'

export function formatDate(iso?: string | null) {
  if (!iso) return ''
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' })
}

function sealStatus(system: PackSystemEntry): { text: string; tone: string } {
  if (system.seals.length === 0) return { text: 'No decision sealed yet', tone: 'text-[var(--fm-ink2)]' }
  const broken = system.seals.filter((s) => s.verification.status === 'broken').length
  if (broken > 0) return { text: `${broken} of ${system.seals.length} seals broken`, tone: 'text-[#b4232c]' }
  return { text: `${system.seals.length} ${system.seals.length === 1 ? 'seal' : 'seals'} intact`, tone: 'text-[#1f7a4d]' }
}

/** An evaluation run keeps its outcome (passed, failed, insufficient) in its content; other records only have a status. */
function resultOf(e: PackEvidence): string {
  try {
    const status = e.content ? JSON.parse(e.content).status : undefined
    if (typeof status === 'string') return status
  } catch {
    // content is free text for some record types
  }
  return e.status || ''
}

/** An acceptance names who proposed it and who approved it; a mitigation, and acceptances in older packs, name the one decider. */
function treatment(d: NonNullable<PackRisk['decision']>) {
  const who = d.proposedBy && d.approvedBy ? `proposed by ${d.proposedBy}, approved by ${d.approvedBy}` : `by ${d.decidedBy}`
  return `${d.decision} ${who} on ${formatDate(d.decidedAt)}${d.owner ? `, owner ${d.owner}` : ''}: ${d.rationale}`
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <details className="mt-4 border-t border-[var(--fm-line)] pt-3">
      <summary className={`cursor-pointer ${LABEL}`}>{title}</summary>
      <div className="mt-2 overflow-x-auto">{children}</div>
    </details>
  )
}

function Stat({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="min-w-0">
      <div className="text-[10.5px] font-semibold uppercase tracking-[0.08em] text-[var(--fm-ink3)]">{label}</div>
      <div className="mt-1 text-sm text-[var(--fm-ink)]">{children}</div>
    </div>
  )
}

type Column<T> = [label: string, cell: (row: T) => React.ReactNode]

/** A plain records table; the last column drops the right padding, as in the tables above. */
function DataTable<T>({ rows, rowKey, columns }: { rows: T[]; rowKey: (row: T) => string; columns: Column<T>[] }) {
  const last = columns.length - 1
  return (
    <table className="w-full text-left text-sm">
      <thead>
        <tr className={LABEL}>
          {columns.map(([label], i) => <th key={label} scope="col" className={i === last ? 'pb-2 font-semibold' : TH}>{label}</th>)}
        </tr>
      </thead>
      <tbody>
        {rows.map((row) => (
          <tr key={rowKey(row)} className="border-t border-[var(--fm-line)]">
            {columns.map(([label, cell], i) => <td key={label} className={`${i === last ? 'py-2 align-top' : TD} text-[var(--fm-ink2)]`}>{cell(row)}</td>)}
          </tr>
        ))}
      </tbody>
    </table>
  )
}

const RECORD_NAME = 'text-[var(--fm-ink)]'

function LinkedRecordId({ label, id }: { label: string; id: string }) {
  return <div className="mt-1 text-xs text-[var(--fm-ink2)] [overflow-wrap:anywhere]">{label} <code>{id}</code></div>
}

function OrganisationCard({ org, systems }: { org: PackOrganisation; systems: PackSystemEntry[] }) {
  const workflows = org.workflows ?? []
  const policies = org.policies ?? []
  const systemName = (id: string | null) => (id ? systems.find((s) => s.system.id === id)?.system.name || id.slice(0, 8) : 'Organisation')
  return (
    <Card className="p-5">
      <h2 className="text-base font-semibold tracking-tight text-[var(--fm-ink)]">Organisation</h2>
      <div className="mt-4 grid gap-4 sm:grid-cols-3">
        <Stat label="Plan attestations">{org.attestations.length}</Stat>
        <Stat label="Done workflow runs">{workflows.length}</Stat>
        <Stat label="AI policies">{policies.length}</Stat>
      </div>
      {org.attestations.length > 0 && (
        <Section title={`Plan attestations: ${org.attestations.length}`}>
          <DataTable rows={org.attestations} rowKey={(a) => `${a.task_key}-${a.created_at}`} columns={[
            ['Task', (a) => <span className="font-mono text-xs">{a.task_key}</span>],
            ['Statement', (a) => <span className={RECORD_NAME}>{a.statement}</span>],
            ['Reference', (a) => a.reference || ''],
            ['By', (a) => a.attested_by],
            ['Date', (a) => <span className="whitespace-nowrap">{formatDate(a.created_at)}</span>],
          ]} />
        </Section>
      )}
      {workflows.length > 0 && (
        <Section title={`Done workflow runs: ${workflows.length}`}>
          <DataTable rows={workflows} rowKey={(w) => w.id} columns={[
            ['Workflow', (w) => <span className={RECORD_NAME}>{w.name || w.workflow_id}</span>],
            ['Control', (w) => <span className="font-mono text-xs">{w.common_control || ''}</span>],
            ['Scope', (w) => systemName(w.ai_system_id)],
            ['Review', (w) => w.approval || 'none needed'],
            ['Finished', (w) => <span className="whitespace-nowrap">{formatDate(w.finished_at)}</span>],
          ]} />
        </Section>
      )}
      {policies.length > 0 && (
        <Section title={`AI policies: ${policies.length}`}>
          <DataTable rows={policies} rowKey={(p) => p.id} columns={[
            ['Policy', (p) => (
              <>
                <div className={RECORD_NAME}>{p.name}</div>
                {p.description && <div className="mt-1 whitespace-pre-line text-xs">{p.description}</div>}
              </>
            )],
            ['Framework', (p) => p.framework],
            ['Version', (p) => `v${p.version}, ${p.status}`],
            ['Approved', (p) => p.approver ? <>{p.approver}{p.approved_at ? `, ${formatDate(p.approved_at)}` : ''}</> : 'Not recorded'],
            ['Acknowledgements', (p) => p.acknowledged_count ?? 'Not recorded'],
            ['Enforcement', (p) => p.rule_results?.length ? p.rule_results.map((r) => (
              <div key={`${r.system_id}:${r.run_id}:${r.rule_id}`} className="mb-1 text-xs">
                <strong>{systemName(r.system_id)} · {r.outcome}</strong>
                <div>{r.rule_id} · {r.severity} · {r.enforcement} · {formatDate(r.evaluated_at)}</div>
              </div>
            )) : 'No results in scope'],
            ['History', (p) => p.versions.map((v) => (
              <div key={`${v.version}-${v.created_at}`} className="text-xs">v{v.version} {v.status}{v.changed_by ? ` by ${v.changed_by}` : ''}, {formatDate(v.created_at)}</div>
            ))],
          ]} />
        </Section>
      )}
    </Card>
  )
}

function ViolationTask({ task }: { task: PackViolationRemediation }) {
  const label = `Plan task #${task.task_number}`
  const status = (value: string) => value.replace(/_/g, ' ').replace(/^./, (c) => c.toUpperCase())
  return (
    <article aria-label={label} className="min-w-0 border-b border-[var(--fm-line)] py-4 text-sm [overflow-wrap:anywhere] last:border-0">
      <h3 className="font-semibold text-[var(--fm-ink)]">{label} · {task.title}</h3>
      <p className="mt-1 text-[var(--fm-ink2)]">
        {task.owner ? `Owner · ${task.owner}` : 'No owner recorded'} · {status(task.priority)} priority{task.due_date && ` · Due ${task.due_date}`}
      </p>
      <div className="mt-3 grid gap-3 sm:grid-cols-3">
        <div className="grid content-start gap-2">
          <Stat label="Task status">{status(task.status)}</Stat>
          <Stat label="Task ID">{task.task_id}</Stat>
        </div>
        <div className="grid content-start gap-2">
          <Stat label="Violation status">{status(task.violation_status)}</Stat>
          <Stat label="Violation ID">{task.violation_id}</Stat>
        </div>
        <div className="grid content-start gap-2">
          <Stat label="Finding status">{status(task.finding_status)}</Stat>
          <Stat label="Finding ID">{task.finding_id}</Stat>
        </div>
      </div>
      <div className="mt-3 grid gap-3 sm:grid-cols-2">
        {task.evaluation_id ? <Stat label="Evaluation ID">{task.evaluation_id}</Stat> : <Stat label="Review method">Manual review</Stat>}
        {task.retest_evidence_id
          ? <Stat label="Retest evidence ID">{task.retest_evidence_id}</Stat>
          : task.evaluation_id && <Stat label="Retest evidence">No retest verified yet</Stat>}
        {task.verified_by && <Stat label="Reviewer ID">{task.verified_by}</Stat>}
        {task.verified_at && (
          <Stat label="Verified at">
            <time dateTime={task.verified_at}>
              {new Date(task.verified_at).toLocaleString('en-GB', { dateStyle: 'medium', timeStyle: 'medium', timeZone: 'UTC' })} UTC
            </time>
          </Stat>
        )}
      </div>
      {task.verification_note && <div className="mt-3"><Stat label="Verification note"><p className="whitespace-pre-wrap">{task.verification_note}</p></Stat></div>}
      {task.violation_status === 'in_remediation' && <p className="mt-3 text-[var(--fm-ink2)]">Verification pending</p>}
    </article>
  )
}

function SystemCard({ entry }: { entry: PackSystemEntry }) {
  const seal = sealStatus(entry)
  const verdict = entry.gate.verdict
  const soa = entry.controlApplicability ?? []
  const risks = entry.risks ?? []
  const remediation = entry.remediation ?? []
  const tasks = remediation.filter((t) => t.source !== 'compliance_violation')
  const violations = remediation.filter((t) => t.source === 'compliance_violation')
  const findingIds = new Set(violations.map((task) => task.finding_id))
  const retestIds = new Set(violations.map((task) => task.retest_evidence_id).filter(Boolean))
  const links = entry.controlLinks ?? []
  return (
    <Card className="p-5">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-base font-semibold tracking-tight text-[var(--fm-ink)]">{entry.system.name}</h2>
        <span className="text-xs text-[var(--fm-ink3)]">{entry.system.riskTier} risk</span>
      </div>
      <div className="mt-4 grid gap-4 sm:grid-cols-4">
        <Stat label="Release gate">
          <span className={`font-semibold ${verdict ? VERDICT_TONE[verdict] : ''}`}>{verdict ? VERDICT_LABEL[verdict] : 'No verdict'}</span>
          {entry.gate.confidence != null && <span className="ml-2 text-[var(--fm-ink2)]">{entry.gate.confidence.toFixed(2)}</span>}
          <div className="mt-1">{releaseSummary(entry.gate)}</div>
          {entry.gate.reasons?.length > 0 && (
            <ul className="mt-1 list-disc pl-4 text-xs text-[var(--fm-ink2)]">
              {entry.gate.reasons.map((r) => <li key={r}>{r}</li>)}
            </ul>
          )}
        </Stat>
        <Stat label="Evidence records">{entry.evidence.length}</Stat>
        <Stat label="Decision seals"><span className={seal.tone}>{seal.text}</span></Stat>
        <Stat label="Chain head"><span className="break-all font-mono text-xs">{entry.chainHead.slice(0, 16)}</span></Stat>
      </div>
      {entry.gate.checks?.length > 0 && (
        <div className="mt-4">
          <h3 className={LABEL}>Release checks when the pack was built</h3>
          <ul className="mt-1 flex flex-wrap gap-x-5 gap-y-1 text-xs">
            {entry.gate.checks.map((check) => <li key={check.key}>{check.label} · {gateCheckLabel(check)}</li>)}
          </ul>
        </div>
      )}
      {entry.clauseMap.frameworks.length > 0 && (
        <div className="mt-5 overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead>
              <tr className={LABEL}>
                <th scope="col" className={TH}>Framework</th>
                <th scope="col" className={`${TH} text-right`}>Proven</th>
                <th scope="col" className={`${TH} text-right`} title="Proven only through a weaker link than satisfies">Partial</th>
                <th scope="col" className={`${TH} text-right`}>Attested</th>
                <th scope="col" className={`${TH} text-right`}>Open</th>
                <th scope="col" className={`${TH} text-right`}>Excluded</th>
                <th scope="col" className="pb-2 text-right font-semibold">Clauses</th>
              </tr>
            </thead>
            <tbody>
              {entry.clauseMap.frameworks.map((fw) => (
                <tr key={fw.key} className="border-t border-[var(--fm-line)]">
                  <td className="py-2 pr-4 text-[var(--fm-ink)]">{fw.name}</td>
                  <td className="py-2 pr-4 text-right tabular-nums text-[#1f7a4d]">{fw.counts.proven}</td>
                  <td className="py-2 pr-4 text-right tabular-nums text-[var(--fm-ink2)]">{fw.counts.partial ?? 0}</td>
                  <td className="py-2 pr-4 text-right tabular-nums text-[#a14d00]">{fw.counts.attested}</td>
                  <td className="py-2 pr-4 text-right tabular-nums text-[#b4232c]">{fw.counts.open}</td>
                  <td className="py-2 pr-4 text-right tabular-nums text-[var(--fm-ink2)]">{fw.counts.excluded ?? 0}</td>
                  <td className="py-2 text-right tabular-nums text-[var(--fm-ink2)]">{fw.counts.total}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {entry.clauseMap.frameworks.map((fw) => (
        <Section key={fw.key} title={`${fw.name}: ${fw.clauses.length} clauses`}>
          <table className="w-full text-left text-sm">
            <thead>
              <tr className={LABEL}>
                <th scope="col" className={TH}>Clause</th>
                <th scope="col" className={TH}>Title</th>
                <th scope="col" className={TH}>State</th>
                <th scope="col" className="pb-2 font-semibold">Backed by</th>
              </tr>
            </thead>
            <tbody>
              {fw.clauses.map((c) => (
                <tr key={c.key} className="border-t border-[var(--fm-line)]">
                  <td className={`${TD} whitespace-nowrap font-mono text-xs text-[var(--fm-ink)]`}>{c.control}</td>
                  <td className={`${TD} text-[var(--fm-ink)]`}>{c.title}</td>
                  <td className={`${TD} ${STATE_TONE[c.state] || ''}`}>{c.state}</td>
                  <td className="py-2 align-top text-[var(--fm-ink2)]">
                    {c.checks.map((k) => (
                      <div key={k.check}>{k.label}: <span className={STATE_TONE[k.state] || ''}>{k.state}</span></div>
                    ))}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </Section>
      ))}
      {entry.evidence.length > 0 && (
        <Section title={`Evidence records: ${entry.evidence.length}`}>
          <table className="w-full text-left text-sm">
            <thead>
              <tr className={LABEL}>
                <th scope="col" className={TH}>Type</th>
                <th scope="col" className={TH}>Title</th>
                <th scope="col" className={TH}>Result</th>
                <th scope="col" className="pb-2 font-semibold">Captured</th>
              </tr>
            </thead>
            <tbody>
              {entry.evidence.map((e) => (
                <tr key={e.id} className="border-t border-[var(--fm-line)]">
                  <td className={`${TD} whitespace-nowrap text-[var(--fm-ink2)]`}>{e.type.replace(/_/g, ' ')}</td>
                  <td className={`${TD} text-[var(--fm-ink)]`}>
                    {e.title || <span className="font-mono text-xs text-[var(--fm-ink3)]">{e.hash.slice(0, 16)}</span>}
                    {retestIds.has(e.id) && <LinkedRecordId label="Retest evidence ID" id={e.id} />}
                  </td>
                  <td className={`${TD} text-[var(--fm-ink2)]`}>{resultOf(e)}</td>
                  <td className="whitespace-nowrap py-2 align-top text-[var(--fm-ink2)]">{formatDate(e.createdAt)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Section>
      )}
      {entry.seals.length > 0 && (
        <Section title={`Release decisions: ${entry.seals.length}`}>
          <table className="w-full text-left text-sm">
            <thead>
              <tr className={LABEL}>
                <th scope="col" className={TH}>Decision</th>
                <th scope="col" className={TH}>By</th>
                <th scope="col" className={TH}>Date</th>
                <th scope="col" className={TH}>Gate it saw</th>
                <th scope="col" className={TH}>Notes</th>
                <th scope="col" className="pb-2 font-semibold">Seal</th>
              </tr>
            </thead>
            <tbody>
              {entry.seals.map((s) => (
                <tr key={s.id} className="border-t border-[var(--fm-line)]">
                  <td className={`${TD} text-[var(--fm-ink)]`}>{s.decision}</td>
                  <td className={`${TD} text-[var(--fm-ink2)]`}>{s.sealedBy || ''}</td>
                  <td className={`${TD} whitespace-nowrap text-[var(--fm-ink2)]`}>{formatDate(s.createdAt)}</td>
                  <td className={`${TD} text-[var(--fm-ink2)]`}>
                    {s.gate?.verdict ? VERDICT_LABEL[s.gate.verdict] || s.gate.verdict : ''}
                    {s.gate?.effectiveTier && <div className="text-xs">{s.gate.effectiveTier} risk</div>}
                    {s.gate?.reasons?.map((r) => <div key={r} className="text-xs">{r}</div>)}
                  </td>
                  <td className={`${TD} whitespace-pre-line text-[var(--fm-ink2)]`}>{s.notes || ''}</td>
                  <td className={`py-2 align-top ${s.verification.status === 'broken' ? 'text-[#b4232c]' : 'text-[#1f7a4d]'}`}>{s.verification.status}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Section>
      )}
      {soa.length > 0 && (
        <Section title={`Statement of Applicability: ${soa.length} controls, ${soa.filter((c) => c.applicability === 'not_applicable').length} excluded`}>
          <DataTable rows={soa} rowKey={(c) => `${c.framework}-${c.version}-${c.control}`} columns={[
            ['Control', (c) => <span className="whitespace-nowrap font-mono text-xs text-[var(--fm-ink)]">{c.framework} {c.control}</span>],
            ['Title', (c) => <span className={RECORD_NAME}>{c.title}</span>],
            ['Applicability', (c) => c.applicability.replace(/_/g, ' ')],
            ['Justification', (c) => <span className="whitespace-pre-line">{c.justification || ''}</span>],
            ['Owner', (c) => c.owner || ''],
            ['Status', (c) => c.status.replace(/_/g, ' ')],
            ['Accepted evidence', (c) => c.accepted_evidence.length],
          ]} />
        </Section>
      )}
      {risks.length > 0 && (
        <Section title={`Risk register: ${risks.length}`}>
          <DataTable rows={risks} rowKey={(r) => r.id} columns={[
            ['Risk', (r) => <>
              <span className={RECORD_NAME}>{r.title}</span>
              {findingIds.has(r.id) && <LinkedRecordId label="Finding ID" id={r.id} />}
            </>],
            ['Severity', (r) => `${r.severity}, ${r.likelihood}`],
            ['Status', (r) => r.status],
            ['Treatment', (r) => <span className="whitespace-pre-line">{r.decision ? treatment(r.decision) : r.mitigation}</span>],
            ['Raised', (r) => <span className="whitespace-nowrap">{formatDate(r.created_at)}</span>],
          ]} />
        </Section>
      )}
      {remediation.length > 0 && (
        <Section title={`Remediation: ${remediation.length}`}>
          {violations.map((task) => <ViolationTask key={task.task_id} task={task} />)}
          {tasks.length > 0 && <DataTable rows={tasks} rowKey={(t) => t.id} columns={[
            ['Task', (t) => <span className={RECORD_NAME}>{t.title}</span>],
            ['Owner', (t) => t.owner || ''],
            ['Priority', (t) => t.priority],
            ['Status', (t) => t.status],
            ['Due', (t) => <span className="whitespace-nowrap">{formatDate(t.due_date)}</span>],
          ]} />}
        </Section>
      )}
      {links.length > 0 && (
        <Section title={`Evidence links: ${links.length}`}>
          <DataTable rows={links} rowKey={(l) => l.id} columns={[
            ['Evidence', (l) => <span className="font-mono text-xs">{l.evidence_id.slice(0, 8)}</span>],
            ['Linked to', (l) => `${l.entity_type.replace(/_/g, ' ')} ${l.entity_id}`],
            ['Date', (l) => <span className="whitespace-nowrap">{formatDate(l.created_at)}</span>],
          ]} />
        </Section>
      )}
    </Card>
  )
}

/** The read-only summary shared by the signed-in pack page and the auditor page. */
export function PackSummaryView({ manifest, manifestHash }: { manifest: PackManifest; manifestHash: string }) {
  const root = useRef<HTMLDivElement>(null)
  // A printed pack shows every section, however the reader left them folded on screen.
  useEffect(() => {
    const openAll = () => root.current?.querySelectorAll('details').forEach((d) => { d.open = true })
    window.addEventListener('beforeprint', openAll)
    return () => window.removeEventListener('beforeprint', openAll)
  }, [])
  return (
    <div ref={root} className="fm-pack flex flex-col gap-4">
      <Card className="p-5">
        <div className="mb-4 flex justify-end print:hidden">
          <Button variant="outline" size="sm" onClick={() => window.print()}>Print / Save as PDF</Button>
        </div>
        <div className="grid gap-4 sm:grid-cols-3">
          <Stat label="Built">{formatDate(manifest.createdAt)}</Stat>
          <Stat label="Frameworks">{manifest.frameworks.join(', ')}</Stat>
          <Stat label="Systems">{manifest.approvedReport ? 1 : manifest.systems.length}</Stat>
        </div>
        <div className="mt-4 border-t border-[var(--fm-line)] pt-4">
          <div className="text-[10.5px] font-semibold uppercase tracking-[0.08em] text-[var(--fm-ink3)]">Manifest hash (SHA-256)</div>
          <div className="mt-1 break-all font-mono text-xs text-[var(--fm-ink)]">{manifestHash}</div>
        </div>
      </Card>
      {manifest.approvedReport && <div className="sar-page"><ReportReview report={manifest.approvedReport} showApproval={false} /></div>}
      {manifest.organisation && <OrganisationCard org={manifest.organisation} systems={manifest.systems} />}
      {manifest.systems.map((entry) => (
        <SystemCard key={entry.system.id} entry={entry} />
      ))}
    </div>
  )
}
