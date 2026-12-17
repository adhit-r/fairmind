'use client'

import Link from 'next/link'
import { useEffect, useState } from 'react'
import { IconAlertTriangle, IconRefresh } from '@tabler/icons-react'

import { useSystemContext } from '@/components/workflow/SystemContext'
import { SystemPicker } from '@/components/workflow/SystemPicker'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { useOrg } from '@/context/OrgContext'
import { useGovernanceAssurance, type ControlAssessment } from '@/lib/api/hooks/useGovernanceAssurance'

import { ControlAssessmentTable } from './ControlAssessmentTable'
import type { WorkbenchControl } from './ControlTracePanel'

function countLabel(value: number, singular: string, plural = `${singular}s`) {
  return `${value} ${value === 1 ? singular : plural}`
}

function OverviewLoading() {
  return (
    <div aria-label="Loading assurance overview" className="space-y-4">
      <Skeleton className="h-24 w-full" />
      <Skeleton className="h-36 w-full" />
      <Skeleton className="h-48 w-full" />
    </div>
  )
}

/**
 * Readiness, blockers and control assessments for one framework and the selected system.
 * The framework page key is the governance-assurance framework_key; a framework with no
 * assurance catalogue entry renders nothing.
 */
export function AssuranceBlocks({ frameworkKey }: { frameworkKey: string }) {
  const { selectedOrg } = useOrg()
  const { selectedSystem } = useSystemContext()
  const orgId = selectedOrg?.id
  const assuranceBase = useGovernanceAssurance(orgId, selectedSystem.id)
  const [selectedAssignmentId, setSelectedAssignmentId] = useState('')
  const [activateVersionId, setActivateVersionId] = useState('')
  const [activating, setActivating] = useState(false)
  const [actionError, setActionError] = useState<string | null>(null)

  const catalogEntry = assuranceBase.frameworks.find((item) => item.frameworkKey === frameworkKey)
  const scoped = assuranceBase.resolvedAssignments.filter(({ framework }) => framework.frameworkKey === frameworkKey)
  const versions = assuranceBase.versions.filter((version) => version.frameworkKey === frameworkKey)
  const unassigned = versions.filter(
    (version) => !assuranceBase.assignments.some((assignment) => assignment.frameworkVersionId === version.id),
  )

  useEffect(() => {
    if (!scoped.some(({ assignment }) => assignment.id === selectedAssignmentId)) {
      setSelectedAssignmentId(scoped[0]?.assignment.id || '')
    }
  }, [scoped, selectedAssignmentId])
  useEffect(() => {
    if (!unassigned.some((version) => version.id === activateVersionId)) {
      setActivateVersionId(unassigned[0]?.id || '')
    }
  }, [unassigned, activateVersionId])

  const activeScope = scoped.find(({ assignment }) => assignment.id === selectedAssignmentId)
  const activeAssignment = activeScope?.assignment
  const assurance = useGovernanceAssurance(orgId, selectedSystem.id, activeAssignment?.id)
  const assignedVersion = activeScope?.version
  const frameworkName = activeScope?.framework.name || catalogEntry?.name || assignedVersion?.name || 'Framework'
  const readiness = assurance.readiness
  // Only the first load replaces the blocks; a refresh after a save keeps the table (and its open trace) mounted.
  const loading = (assuranceBase.loading || assurance.loading || assurance.readinessLoading) && !(activeAssignment && readiness)
  const error = actionError || assuranceBase.error?.message || assurance.error?.message || null
  const canEdit = selectedOrg?.role === 'admin'
    || selectedOrg?.role === 'owner'
    || selectedOrg?.permissions?.includes('model:write') === true
  const activateVersion = unassigned.find((version) => version.id === activateVersionId)

  // No assurance catalogue entry for this framework (or the catalogue has not loaded): nothing extra.
  if (!catalogEntry) {
    return assuranceBase.loading ? <Skeleton aria-label="Loading assurance state" className="h-24 w-full" /> : null
  }

  const refresh = async () => {
    setActionError(null)
    await Promise.all([assuranceBase.refresh(), assurance.refresh()])
  }

  const activate = async () => {
    if (!activateVersionId) return
    if (!canEdit) {
      setActionError('Your organization role cannot activate framework versions')
      return
    }
    setActivating(true)
    setActionError(null)
    try {
      const assignment = await assuranceBase.assign(activateVersionId)
      setSelectedAssignmentId(assignment.id)
    } catch (reason) {
      setActionError(reason instanceof Error ? reason.message : 'Framework activation failed')
    } finally {
      setActivating(false)
    }
  }

  const updateControl = async (
    control: WorkbenchControl,
    update: Pick<ControlAssessment, 'applicability' | 'status' | 'owner' | 'justification'>,
  ) => {
    if (!canEdit) throw new Error('Your organization role cannot update control assessments')
    await assurance.updateAssessment(control.id, update)
  }

  return (
    <section
      aria-label="Assurance state"
      data-testid="framework-assurance"
      className="space-y-5 text-[var(--fm-ink)]"
    >
      <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <h2 className="text-xl font-semibold tracking-tight">Assurance state</h2>
          <p className="mt-1 max-w-[72ch] text-sm text-[var(--fm-ink2)]">
            Explicit blockers and evidence-backed control state for the selected system, before an assurance decision.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2.5">
          <SystemPicker />
          <Button
            type="button"
            variant="neutral"
            onClick={() => void refresh()}
            className="border border-[var(--fm-line)] bg-white font-semibold"
          >
            <IconRefresh aria-hidden="true" />
            Refresh assurance
          </Button>
        </div>
      </div>

      {scoped.length > 1 ? (
        <label className="flex flex-col gap-2 border border-[var(--fm-line)] bg-white p-3 text-xs font-semibold uppercase tracking-[0.1em] sm:flex-row sm:items-center">
          Framework scope
          <select
            aria-label="Framework scope"
            value={selectedAssignmentId}
            onChange={(event) => setSelectedAssignmentId(event.target.value)}
            className="min-h-11 flex-1 border border-[var(--fm-line)] bg-white px-3 text-sm font-semibold normal-case"
          >
            {scoped.map(({ assignment, framework, version }) => (
              <option key={assignment.id} value={assignment.id}>{framework.name} {version.versionLabel}</option>
            ))}
          </select>
        </label>
      ) : null}

      <section
        aria-label="Assurance scope"
        className="grid border border-[var(--fm-line)] bg-[var(--fm-bg)] sm:grid-cols-2 xl:grid-cols-4"
      >
        {[
          ['Company', selectedOrg?.name || 'Not selected'],
          ['AI system', selectedSystem.name],
          ['Framework version', assignedVersion ? `${frameworkName} ${assignedVersion.versionLabel}` : 'Not assigned'],
          ['Review period', 'Current recorded state'],
        ].map(([label, value]) => (
          <div key={label} className="border-b border-[var(--fm-line)] px-4 py-3 last:border-b-0 xl:border-b-0 xl:border-r xl:last:border-r-0">
            <p className="text-[11px] font-semibold uppercase tracking-[0.12em] text-[var(--fm-ink2)]">{label}</p>
            <p className="mt-1 text-sm font-semibold">{value}</p>
          </div>
        ))}
      </section>

      {activateVersion ? (
        <section aria-label="Activate a framework version" className="fm-card flex flex-col gap-3 p-4 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <p className="font-semibold">Activate a framework version for this AI system</p>
            <p className="text-sm text-[var(--fm-ink2)]">
              {canEdit
                ? 'Activation creates system-scoped control assessments.'
                : 'Ask an organization administrator to activate this version.'}
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2.5">
            <select
              aria-label="Version to activate"
              value={activateVersionId}
              onChange={(event) => setActivateVersionId(event.target.value)}
              className="min-h-11 border border-[var(--fm-line)] bg-white px-3 text-sm font-semibold"
            >
              {unassigned.map((version) => (
                <option key={version.id} value={version.id}>{version.name} {version.versionLabel}</option>
              ))}
            </select>
            <Button
              type="button"
              disabled={!canEdit || activating}
              onClick={() => void activate()}
              className="border border-[var(--fm-line)] bg-[var(--fm-ink)] font-semibold text-white"
            >
              {activating ? 'Activating version' : `Activate ${activateVersion.name} ${activateVersion.versionLabel}`}
            </Button>
          </div>
        </section>
      ) : null}

      {error ? (
        <Alert role="alert" className="border border-[#D83A2E] bg-[#FFF0ED] text-[var(--fm-ink)]">
          <IconAlertTriangle aria-hidden="true" />
          <AlertDescription className="flex flex-col gap-3 font-bold sm:flex-row sm:items-center sm:justify-between">
            <span>{error}</span>
            <Button type="button" variant="neutral" onClick={() => void refresh()} className="border border-[var(--fm-line)] bg-white">
              Retry assurance data
            </Button>
          </AlertDescription>
        </Alert>
      ) : loading ? (
        <OverviewLoading />
      ) : !activeAssignment || !assignedVersion ? (
        <section className="rounded-[14px] bg-[var(--fm-bg)] p-6 shadow-[var(--fm-shadow)]">
          <h3 className="text-lg font-semibold">Framework scope required</h3>
          <p className="mt-2 max-w-[65ch] text-sm text-[var(--fm-ink2)]">
            Activate a versioned framework for this AI system before readiness can be reviewed. No readiness counts are inferred while scope is missing.
          </p>
        </section>
      ) : !readiness ? (
        <section className="border border-[var(--fm-line)] bg-[#FFF0ED] p-5">
          <h3 className="font-semibold">Readiness unavailable</h3>
          <p className="mt-1 text-sm text-[var(--fm-ink2)]">The assigned framework has no recorded readiness summary.</p>
        </section>
      ) : (
        <>
          <section aria-label="Readiness blockers" className="fm-card">
            <div className="border-b border-[var(--fm-line)] bg-[var(--fm-ink)] px-5 py-4 text-white">
              <p className="text-xs font-semibold uppercase tracking-[0.18em]">Resolve before review</p>
              <h3 className="mt-1 text-xl font-semibold">Readiness Blockers</h3>
            </div>
            <div className="grid divide-y divide-[var(--fm-line)] md:grid-cols-3 md:divide-x md:divide-y-0">
              <div className="p-5">
                <p className="text-2xl font-semibold text-[#D83A2E]">{readiness.blockingFindings}</p>
                <p className="mt-1 text-sm font-bold">
                  {readiness.blockingFindings === 0
                    ? 'No rejected assessments reported'
                    : countLabel(readiness.blockingFindings, 'rejected assessment')}
                </p>
              </div>
              <div className="p-5">
                <p className="text-2xl font-semibold text-[#B85A16]">{readiness.missingEvidence}</p>
                <p className="mt-1 text-sm font-bold">
                  {readiness.missingEvidence === 0
                    ? 'No missing accepted evidence reported'
                    : `${countLabel(readiness.missingEvidence, 'control')} missing accepted evidence`}
                </p>
              </div>
              <div className="p-5">
                <p className="text-2xl font-semibold text-[#B85A16]">{readiness.staleEvidence}</p>
                <p className="mt-1 text-sm font-bold">
                  {readiness.staleEvidence === 0
                    ? 'No stale evidence reported'
                    : `${countLabel(readiness.staleEvidence, 'control')} with stale evidence`}
                </p>
              </div>
            </div>
          </section>

          <section aria-label={`${frameworkName} readiness`} className="fm-card">
            <div className="border-b border-[var(--fm-line)] px-5 py-4">
              <p className="text-xs font-semibold uppercase tracking-[0.14em] text-[var(--fm-ink2)]">Version {assignedVersion.versionLabel}</p>
              <h3 className="mt-1 text-xl font-semibold">{frameworkName} Readiness</h3>
              <p className="mt-1 text-sm font-bold">
                {readiness.accepted} accepted of {readiness.applicable} applicable controls. Counts reflect recorded assessments and reviewed evidence mappings.
              </p>
            </div>
            <dl className="grid grid-cols-2 divide-x divide-y divide-[var(--fm-line)] sm:grid-cols-4 xl:grid-cols-7 xl:divide-y-0">
              {[
                ['Applicable', readiness.applicable],
                ['Accepted', readiness.accepted],
                ['Ready for review', readiness.readyForReview],
                ['Partial', readiness.partial],
                ['Not started', readiness.notStarted],
                ['Not applicable', readiness.notApplicable],
                ['Stale evidence', readiness.staleEvidence],
              ].map(([label, value]) => (
                <div key={label} className="min-h-[84px] p-3">
                  <dt className="text-[11px] font-semibold uppercase tracking-[0.08em] text-[var(--fm-ink2)]">{label}</dt>
                  <dd className="mt-2 text-xl font-semibold">
                    {value}{' '}
                    <span className="text-xs font-bold text-[var(--fm-ink2)]">{String(label).toLowerCase()}</span>
                  </dd>
                </div>
              ))}
            </dl>
          </section>

          <ControlAssessmentTable
            controls={assurance.controls}
            loading={assurance.loading}
            canEdit={canEdit}
            frameworkName={frameworkName}
            versionLabel={assignedVersion.versionLabel}
            onUpdate={updateControl}
          />

          <p className="text-sm">
            <Link href="/reports/system" className="font-semibold underline">Open reports and assurance</Link>
          </p>
        </>
      )}
    </section>
  )
}
