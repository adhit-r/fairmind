import { expect, test, type Page, type Route } from '@playwright/test'
import { installReviewFeeds } from './grid-fixtures'

const reviewedExternalLinkingEnabled =
  process.env.NEXT_PUBLIC_ASSURANCE_UNTRUSTED_EXTERNAL_EVIDENCE_LINKING_ENABLED === 'true'

const organization = {
  id: 'org-1',
  name: 'Acme Assurance',
  slug: 'acme-assurance',
  owner_id: 'user-1',
  created_at: '2026-07-17T00:00:00Z',
  role: 'admin',
}

const system = {
  id: 'system-1',
  workspaceId: 'workspace-1',
  name: 'Claims Review Agent',
  owner: 'model-owner@acme.test',
  riskTier: 'high',
  lifecycleStage: 'govern',
  readiness: 48,
  metadata: { system_type: 'agent', system_version: '2.4.1' },
}

const secondSystem = {
  id: 'system-2',
  workspaceId: 'workspace-1',
  name: 'Underwriting Copilot',
  owner: 'underwriting-owner@acme.test',
  riskTier: 'medium',
  lifecycleStage: 'govern',
  readiness: 39,
  metadata: { system_type: 'copilot', system_version: '1.2.0' },
}

const framework = { framework_key: 'aiuc-1', name: 'AIUC-1' }
const version = {
  id: 'version-aiuc-apr-2026',
  framework_key: 'aiuc-1',
  name: 'AIUC-1',
  version_label: 'April, 2026',
  source_hash: 'sha256:catalog-april-2026',
  status: 'active',
}
const previousVersion = {
  id: 'version-aiuc-jan-2026',
  framework_key: 'aiuc-1',
  name: 'AIUC-1',
  version_label: 'January, 2026',
  source_hash: 'sha256:catalog-january-2026',
  status: 'superseded',
}
const nistFramework = { framework_key: 'nist-ai-rmf', name: 'NIST AI RMF' }
const nistVersion = {
  id: 'version-nist-1',
  framework_key: 'nist-ai-rmf',
  name: 'NIST AI RMF',
  version_label: '1.0',
  source_hash: 'sha256:nist-ai-rmf-1',
  status: 'active',
}

const initialControls = [
  {
    id: 'assessment-a006-1',
    external_id: 'A006.1',
    title: 'Document model limitations',
    statement: 'Maintain current limitations and intended-use evidence.',
    obligation: 'mandatory',
    application: 'core',
    applicability: 'applicable',
    status: 'not_started',
    owner: null,
    accepted_evidence_count: 0,
    latest_evaluation: 'Bias suite run 418',
    latest_evaluation_at: '2026-07-15T10:30:00Z',
    freshness: 'current',
    open_findings: 1,
    parent_requirement_id: 'A006',
    parent_requirement_title: 'Documentation and transparency',
    mapping_rationale: 'Evaluation limitations and model documentation support this control.',
    evidence_trace: [
      {
        id: 'trace-1',
        label: 'Bias suite run 418',
        kind: 'FairMind evaluation',
        source: 'bias-suite',
        state: 'candidate',
        captured_at: '2026-07-15T10:30:00Z',
      },
    ],
  },
  {
    id: 'assessment-a006-2',
    external_id: 'A006.2',
    title: 'Publish user-facing disclosures',
    statement: 'Provide notices appropriate to the deployment context.',
    obligation: 'optional',
    application: 'supplemental',
    applicability: 'pending',
    status: 'partial',
    owner: 'product-counsel@acme.test',
    accepted_evidence_count: 0,
    latest_evaluation: null,
    latest_evaluation_at: null,
    freshness: 'missing',
    open_findings: 0,
  },
  {
    id: 'assessment-a007-1',
    external_id: 'A007.1',
    title: 'Review evaluation outcomes',
    statement: 'Review evaluation outcomes before material release decisions.',
    obligation: 'mandatory',
    application: 'core',
    applicability: 'applicable',
    status: 'ready_for_review',
    owner: 'governance@acme.test',
    accepted_evidence_count: 2,
    latest_evaluation: 'Safety suite run 902',
    latest_evaluation_at: '2026-07-16T09:00:00Z',
    freshness: 'current',
    open_findings: 0,
  },
]

const secondSystemControls = [{
  id: 'assessment-a010-1',
  external_id: 'A010.1',
  title: 'Maintain human escalation',
  statement: 'Document the escalation path for consequential decisions.',
  obligation: null,
  application: null,
  applicability: 'applicable',
  status: 'not_started',
  owner: null,
  accepted_evidence_count: null,
  latest_evaluation: null,
  latest_evaluation_source: null,
  latest_evaluation_at: null,
  freshness: null,
  open_findings: null,
  parent_requirement_id: null,
  parent_requirement_title: null,
  mapping_rationale: null,
  evidence_trace: null,
}]

const additionalAssignmentControls = [{
  id: 'assessment-a020-1',
  external_id: 'A020.1',
  title: 'Review agent tool boundaries',
  statement: 'Evaluate and document tool-use boundaries for deployed agents.',
  obligation: 'mandatory',
  application: 'agent',
  applicability: 'applicable',
  status: 'not_started',
  owner: null,
  accepted_evidence_count: 0,
  latest_evaluation: null,
  latest_evaluation_at: null,
  freshness: 'missing',
  open_findings: 0,
}]

type MockOptions = {
  catalogDelayMs?: number
  catalogError?: boolean
  emptyCatalog?: boolean
  frameworkName?: string
  initiallyAssigned?: boolean
  permissions?: string[]
  readinessDelayMs?: number
  role?: string
  secondSystemDelayMs?: number
  evidenceRuns?: Array<Record<string, unknown>>
  artifactEvidence?: Array<Record<string, unknown>>
  secondArtifactEvidence?: Array<Record<string, unknown>>
  secondEvidenceDelayMs?: number
  multipleAssignments?: boolean
  mappingConflictOnce?: boolean
  multipleFrameworks?: boolean
  environmentalImpact?: Record<string, unknown>
  savedReports?: Array<Record<string, unknown>>
  secondSavedReports?: Array<Record<string, unknown>>
  initialApprovalRequest?: Record<string, unknown>
  approvalVerdict?: 'conditional_go' | 'go' | 'no_go'
  pastApprovalRequests?: Record<string, unknown>[]
  firstApprovalDelayMs?: number
  refreshApprovalDelayMs?: number
  secondApprovalDelayMs?: number
  firstReportHistoryDelayMs?: number
  secondReportHistoryDelayMs?: number
}

function evidenceRun(controlAssessmentId = 'assessment-a006-1', mappingId = 'mapping-418-a006-1') {
  return {
    id: 'evidence-run-418',
    run_id: 'bias-418',
    evidence_id: 'artifact-run-418',
    content_hash: '0f33e89a6d6e6eefecf4afc92c837bd259f036e599acc653f401b87eab30bf55',
    result: 'passed_with_limitations',
    source_type: 'fairmind_evaluation',
    source_identifier: 'FairMind Bias Suite',
    captured_at: '2026-07-15T10:30:00Z',
    suite_name: 'Bias and subgroup parity',
    suite_version: '2026.07',
    subject_version: '2.4.1',
    runner_version: 'fairmind-runner 1.8.0',
    assurance_source: 'fairmind_internal',
    limitations: ['Sparse intersectional cohorts were excluded below n=30.'],
    candidate_mappings: [{
      id: mappingId,
      evidence_id: 'artifact-run-418',
      control_assessment_id: controlAssessmentId,
      state: 'candidate',
      rationale: 'Evaluation limitations and version metadata support documentation review.',
      review_version: 0,
      review_history: [] as Array<Record<string, unknown>>,
    }],
  }
}

function evidenceArtifact(id: string, systemId: string, title: string) {
  return {
    id,
    systemId,
    type: 'policy',
    title,
    source: 'manual',
    status: 'draft',
    uploadedBy: 'reviewer@acme.test',
    capturedAt: '2026-07-14T08:00:00Z',
    content: {},
    confidence: 0.9,
    metadata: {},
    tags: ['limitations'],
    folder: 'AIUC-1',
    artifactKind: 'narrative',
    fileUrl: '',
    fileName: '',
    fileSize: 0,
    timestamp: '2026-07-14T08:00:00Z',
    stale: false,
    linkedEntityCount: 0,
    linkedEntities: [],
    metadataSummary: {},
    workflowState: 'collected',
  }
}

async function fulfillJson(route: Route, body: unknown, status = 200) {
  await route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })
}

async function mockWorkbench(page: Page, options: MockOptions = {}) {
  let assigned = options.initiallyAssigned ?? false
  let secondAssigned = true
  let controls = structuredClone(initialControls)
  let otherControls = structuredClone(secondSystemControls)
  const patchedAssessmentIds: string[] = []
  let evidenceRuns = structuredClone(options.evidenceRuns ?? [])
  const artifactEvidence = structuredClone(options.artifactEvidence ?? [])
  const secondArtifactEvidence = structuredClone(options.secondArtifactEvidence ?? [])
  let mappingConflictPending = options.mappingConflictOnce ?? false
  let approvalRequest: Record<string, unknown> | null = structuredClone(options.initialApprovalRequest ?? null)
  let approvalDecisions: Array<Record<string, unknown>> = []
  let firstSystemApprovalLoads = 0
  let savedReports = structuredClone(options.savedReports ?? [])
  let secondSavedReports = structuredClone(options.secondSavedReports ?? [])
  const environmentalImpactRequests: string[] = []

  await page.addInitScript(() => {
    window.localStorage.setItem('access_token', 'playwright-token')
    window.localStorage.setItem('selected_org_id', 'org-1')
    window.localStorage.setItem('fairmind:selected-ai-system', 'system-1')
  })

  const frameworkTitle = (key: string) => key === nistFramework.framework_key ? nistFramework.name : options.frameworkName ?? framework.name

  await page.route('**/api/proxy/**', async (route) => {
    const request = route.request()
    const url = new URL(request.url())
    const path = url.pathname.replace('/api/proxy', '')

    if (path === '/api/v1/auth/me') {
      return fulfillJson(route, { id: 'user-1', username: 'reviewer', email: 'reviewer@acme.test' })
    }
    if (path === '/api/v1/organizations') {
      return fulfillJson(route, {
        organizations: [{
          ...organization,
          role: options.role ?? organization.role,
          permissions: options.permissions ?? [],
        }],
      })
    }
    if (path === '/api/v1/ai-governance/systems') {
      return fulfillJson(route, [system, secondSystem])
    }
    if (path === '/api/v1/shadow-ai') {
      return fulfillJson(route, { findings: [] })
    }
    if (path === '/api/v1/whats-new') {
      return fulfillJson(route, { releases: [], seen: null, emails: false })
    }
    if (path === '/api/v1/ai-governance/organizations/org-1/frameworks') {
      if (options.catalogDelayMs) {
        await new Promise((resolve) => setTimeout(resolve, options.catalogDelayMs))
      }
      if (options.catalogError) {
        return fulfillJson(route, { detail: 'Framework catalog unavailable' }, 404)
      }
      return fulfillJson(route, options.emptyCatalog ? [] : [{
        ...framework,
        name: options.frameworkName ?? framework.name,
      }, ...(options.multipleFrameworks ? [nistFramework] : [])])
    }
    if (path === '/api/v1/ai-governance/organizations/org-1/frameworks/aiuc-1/versions') {
      return fulfillJson(route, [version, previousVersion])
    }
    if (path === '/api/v1/ai-governance/organizations/org-1/frameworks/nist-ai-rmf/versions') {
      return fulfillJson(route, [nistVersion])
    }
    if (path === '/api/v1/ai-governance/organizations/org-1/systems/system-1/framework-assignments') {
      if (request.method() === 'POST') {
        assigned = true
        return fulfillJson(route, {
          id: 'assignment-1',
          org_id: 'org-1',
          system_id: 'system-1',
          framework_version_id: version.id,
        }, 201)
      }
      return fulfillJson(route, assigned ? [...(options.multipleFrameworks ? [{
        id: 'assignment-nist',
        org_id: 'org-1',
        system_id: 'system-1',
        framework_version_id: nistVersion.id,
      }] : []), {
        id: 'assignment-1',
        org_id: 'org-1',
        system_id: 'system-1',
        framework_version_id: version.id,
      }, ...(options.multipleAssignments ? [{
        id: 'assignment-3',
        org_id: 'org-1',
        system_id: 'system-1',
        framework_version_id: previousVersion.id,
      }] : [])] : [])
    }
    if (path === '/api/v1/ai-governance/organizations/org-1/systems/system-2/framework-assignments') {
      if (options.secondSystemDelayMs) {
        await new Promise((resolve) => setTimeout(resolve, options.secondSystemDelayMs))
      }
      if (request.method() === 'POST') {
        secondAssigned = true
        return fulfillJson(route, {
          id: 'assignment-2',
          org_id: 'org-1',
          system_id: 'system-2',
          framework_version_id: version.id,
        }, 201)
      }
      return fulfillJson(route, secondAssigned ? [{
        id: 'assignment-2',
        org_id: 'org-1',
        system_id: 'system-2',
        framework_version_id: version.id,
      }] : [])
    }
    if (path === '/api/v1/ai-governance/organizations/org-1/framework-assignments/assignment-1/controls') {
      return fulfillJson(route, controls)
    }
    if (path === '/api/v1/ai-governance/organizations/org-1/framework-assignments/assignment-nist/controls') {
      return fulfillJson(route, [{
        ...additionalAssignmentControls[0],
        id: 'assessment-nist-map-1',
        external_id: 'GOVERN-1.1',
        title: 'Establish AI governance accountability',
      }])
    }
    if (path === '/api/v1/ai-governance/organizations/org-1/framework-assignments/assignment-3/controls') {
      return fulfillJson(route, additionalAssignmentControls)
    }
    if (path === '/api/v1/ai-governance/organizations/org-1/framework-assignments/assignment-1/readiness') {
      if (options.readinessDelayMs) {
        await new Promise((resolve) => setTimeout(resolve, options.readinessDelayMs))
      }
      const missingEvidence = controls.filter((control) => control.accepted_evidence_count === 0).length
      return fulfillJson(route, {
        applicable: 2,
        accepted: 0,
        ready_for_review: 1,
        partial: 1,
        not_started: 1,
        not_applicable: 0,
        blocking_findings: 1,
        missing_evidence: missingEvidence,
        stale_evidence: 0,
      })
    }
    if (path === '/api/v1/ai-governance/organizations/org-1/framework-assignments/assignment-nist/readiness') {
      return fulfillJson(route, {
        applicable: 1,
        accepted: 1,
        ready_for_review: 0,
        partial: 0,
        not_started: 0,
        not_applicable: 0,
        blocking_findings: 0,
        missing_evidence: 0,
        stale_evidence: 0,
      })
    }
    if (path === '/api/v1/ai-governance/organizations/org-1/framework-assignments/assignment-2/controls') {
      return fulfillJson(route, otherControls)
    }
    if (path === '/api/v1/ai-governance/organizations/org-1/framework-assignments/assignment-2/readiness') {
      return fulfillJson(route, {
        applicable: 1,
        accepted: 0,
        ready_for_review: 0,
        partial: 0,
        not_started: 1,
        not_applicable: 0,
        blocking_findings: 0,
        missing_evidence: 0,
        stale_evidence: 0,
      })
    }
    if (path.startsWith('/api/v1/ai-governance/organizations/org-1/control-assessments/')) {
      const id = path.split('/').at(-1)
      patchedAssessmentIds.push(id || '')
      const update = request.postDataJSON()
      controls = controls.map((control) => control.id === id ? { ...control, ...update } : control)
      otherControls = otherControls.map((control) => control.id === id ? { ...control, ...update } : control)
      const updated = controls.find((control) => control.id === id)
        || otherControls.find((control) => control.id === id)
      return fulfillJson(route, {
        ...updated,
        org_id: 'org-1',
        system_id: id === 'assessment-a010-1' ? 'system-2' : 'system-1',
        framework_assignment_id: id === 'assessment-a010-1' ? 'assignment-2' : 'assignment-1',
        control_definition_id: `definition-${id}`,
        created_at: '2026-07-17T00:00:00Z',
        updated_at: '2026-07-17T12:00:00Z',
      })
    }
    if (path === '/api/v1/ai-governance/organizations/org-1/systems/system-1/evidence-runs') {
      return fulfillJson(route, evidenceRuns)
    }
    if (path === '/api/v1/ai-governance/organizations/org-1/systems/system-2/evidence-runs') {
      return fulfillJson(route, [])
    }
    if (path.startsWith('/api/v1/ai-governance/organizations/org-1/evidence-mappings/') && path.endsWith('/review')) {
      if (mappingConflictPending) {
        mappingConflictPending = false
        return fulfillJson(route, { detail: 'Mapping review changed by another reviewer' }, 409)
      }
      const mappingId = path.split('/').at(-2)
      const review = request.postDataJSON()
      let reviewed: Record<string, unknown> | undefined
      evidenceRuns = evidenceRuns.map((run) => ({
        ...run,
        candidate_mappings: (run.candidate_mappings as Array<Record<string, unknown>> | undefined)?.map((mapping) => {
          if (mapping.id !== mappingId) return mapping
          reviewed = {
            ...mapping,
            state: review.state,
            rationale: review.rationale,
            review_version: Number(mapping.review_version) + 1,
            review_history: [{
              state: review.state,
              rationale: review.rationale,
              reviewed_by: 'user-1',
              reviewed_at: '2026-07-17T12:15:00Z',
            }],
          }
          return reviewed
        }),
      }))
      return fulfillJson(route, reviewed)
    }
    if (path === '/api/v1/ai-governance/evidence-v2/system-1') {
      return fulfillJson(route, artifactEvidence)
    }
    if (path === '/api/v1/ai-governance/evidence-v2/system-2') {
      if (options.secondEvidenceDelayMs) {
        await new Promise((resolve) => setTimeout(resolve, options.secondEvidenceDelayMs))
      }
      return fulfillJson(route, secondArtifactEvidence)
    }
    if (path === '/api/v1/ai-governance/evidence/system-1/summary') {
      return fulfillJson(route, {
        systemId: 'system-1',
        totalEvidence: artifactEvidence.length,
        linkedEvidence: 0,
        averageConfidence: 0.9,
        highConfidenceEvidence: artifactEvidence.length,
        evidenceTypes: [],
        metadataSources: [],
        workflowState: artifactEvidence.length ? 'collected' : 'empty',
        decisionReadiness: 'needs_evidence',
        missingSignals: ['Independent reviewer sign-off'],
        recommendedNextStep: 'Review evaluation mappings before assurance reporting.',
      })
    }
    if (path === '/api/v1/ai-governance/evidence/system-2/summary') {
      if (options.secondEvidenceDelayMs) {
        await new Promise((resolve) => setTimeout(resolve, options.secondEvidenceDelayMs))
      }
      return fulfillJson(route, {
        systemId: 'system-2',
        totalEvidence: secondArtifactEvidence.length,
        linkedEvidence: 0,
        averageConfidence: 0.8,
        highConfidenceEvidence: secondArtifactEvidence.length,
        evidenceTypes: [],
        metadataSources: [],
        workflowState: secondArtifactEvidence.length ? 'collected' : 'empty',
        decisionReadiness: 'needs_evidence',
        missingSignals: [],
        recommendedNextStep: '',
      })
    }
    if (path === '/api/v1/ai-governance/evidence-item/artifact-1/links' && request.method() === 'POST') {
      const link = request.postDataJSON()
      return fulfillJson(route, {
        id: 'link-1',
        entityType: link.entity_type,
        entityId: link.entity_id,
        createdAt: '2026-07-17T12:30:00Z',
      }, 201)
    }
    if (path === '/api/v1/ai-governance/evidence-item/artifact-1/links/link-legacy' && request.method() === 'DELETE') {
      return fulfillJson(route, { deleted: true, id: 'link-legacy' })
    }
    if (path === '/api/v1/ai-governance/compliance/frameworks') {
      return fulfillJson(route, [])
    }
    if (path === '/api/v1/ai-governance/approval/system/system-1') {
      firstSystemApprovalLoads += 1
      const delay = firstSystemApprovalLoads > 1
        ? options.refreshApprovalDelayMs
        : options.firstApprovalDelayMs
      if (delay) {
        await new Promise((resolve) => setTimeout(resolve, delay))
      }
      return fulfillJson(route, { systemId: system.id, request: approvalRequest, decisions: approvalDecisions })
    }
    if (path === '/api/v1/ai-governance/approval-requests') {
      const requests = [...(approvalRequest ? [approvalRequest] : []), ...(options.pastApprovalRequests ?? [])]
      return fulfillJson(route, requests.map((r) => ({ ...r, entity_type: 'ai_system', entity_id: system.id, updatedAt: r.createdAt })))
    }
    if (path === '/api/v1/ai-governance/approval/system/system-2') {
      if (options.secondApprovalDelayMs) {
        await new Promise((resolve) => setTimeout(resolve, options.secondApprovalDelayMs))
      }
      return fulfillJson(route, { systemId: secondSystem.id, request: null, decisions: [] })
    }
    if (path === '/api/v1/ai-governance/approval/system/system-1/request' && request.method() === 'POST') {
      approvalRequest = {
        id: 'approval-1',
        status: 'pending',
        requested_by: 'model-owner@acme.test',
        createdAt: '2026-07-17T13:00:00Z',
      }
      return fulfillJson(route, { systemId: system.id, request: approvalRequest, decisions: approvalDecisions })
    }
    if (path === '/api/v1/ai-governance/approval-requests/approval-1/decision' && request.method() === 'POST') {
      const decision = request.postDataJSON()
      approvalDecisions = [...approvalDecisions, {
        id: 'decision-1',
        decision: decision.decision,
        notes: decision.notes,
        decidedBy: decision.decided_by,
        decidedAt: '2026-07-17T13:15:00Z',
      }]
      approvalRequest = approvalRequest ? { ...approvalRequest, status: decision.decision } : null
      return fulfillJson(route, approvalDecisions.at(-1))
    }
    if (path.endsWith('/environmental-impact')) {
      environmentalImpactRequests.push(path)
      const scopedPath = path.match(
        /^\/api\/v1\/ai-governance\/organizations\/([^/]+)\/systems\/([^/]+)\/environmental-impact$/,
      )
      return fulfillJson(route, options.environmentalImpact ?? {
        orgId: scopedPath?.[1] ?? organization.id,
        systemId: scopedPath?.[2] ?? system.id,
        latest: null,
        versionTrail: [],
        empty: true,
      })
    }
    if (path === '/api/v1/ai-governance/reports' && request.method() === 'GET') {
      const systemId = url.searchParams.get('system_id')
      if (systemId === secondSystem.id) {
        if (options.secondReportHistoryDelayMs) {
          await new Promise((resolve) => setTimeout(resolve, options.secondReportHistoryDelayMs))
        }
        return fulfillJson(route, secondSavedReports)
      }
      if (options.firstReportHistoryDelayMs) {
        await new Promise((resolve) => setTimeout(resolve, options.firstReportHistoryDelayMs))
      }
      return fulfillJson(route, savedReports)
    }
    if (path === '/api/v1/ai-governance/reports/generate' && request.method() === 'POST') {
      const generated = {
        id: `report-${savedReports.length + 1}`,
        systemId: system.id,
        reportType: 'governance',
        title: 'Governance Assurance Summary',
        generatedBy: 'reviewer@acme.test',
        config: request.postDataJSON(),
        data: {
          system: { name: system.name, owner: system.owner, riskTier: system.riskTier, lifecycleStage: system.lifecycleStage, readiness: system.readiness },
          risks: [], evidence: [], remediation: [], approvals: [], generatedAt: '2026-07-17T14:00:00Z',
        },
        createdAt: '2026-07-17T14:00:00Z',
      }
      savedReports = [generated, ...savedReports]
      return fulfillJson(route, generated, 201)
    }

    // The system file: the record itself; every other part of the file is absent, as for a system with nothing recorded.
    if ((options.initialApprovalRequest || options.approvalVerdict) && path === '/api/v1/ai-governance/systems/system-1/gate') {
      const priorRejection = approvalRequest?.status === 'pending' && options.pastApprovalRequests?.[0]?.status === 'rejected'
      const verdict = options.approvalVerdict ?? 'conditional_go'
      return fulfillJson(route, {
        systemId: system.id, verdict: priorRejection ? 'no_go' : verdict, reviewVerdict: priorRejection ? verdict : undefined,
        confidence: 0.76, band: 'measured',
        approvalStatus: approvalRequest?.status ?? 'not_requested', reasons: ['Review monitoring cadence'], checks: [],
        proven: 3, attested: 1, open: 0, failing: 0,
      })
    }
    if (path === `/api/v1/ai-governance/systems/${system.id}`) return fulfillJson(route, system)
    if (path.startsWith(`/api/v1/ai-governance/systems/${system.id}/`)) return fulfillJson(route, { detail: 'Not found' }, 404)
    if (path === `/api/v1/packs/ai-systems/${system.id}/traces/summary`) return fulfillJson(route, null)
    if ([system, secondSystem].some((s) => path === `/api/v1/ai-governance/organizations/${organization.id}/policies/gate/${s.id}/latest`)) {
      return fulfillJson(route, null)
    }
    if (
      path.startsWith(`/api/v1/ai-governance/evidence/${system.id}/`)
      || path === '/api/v1/ai-governance/remediation'
      || path === '/api/v1/ai-governance/dashboard/risk'
      || path.includes('/policies/gate/')
    ) return fulfillJson(route, { detail: 'Not found' }, 404)
    // The framework index reads the plan after redirecting a legacy compliance bookmark.
    if (path === '/api/v1/plan') return fulfillJson(route, { exists: false, discovery: { suggested: [] } })
    // The framework page reads the journey, the systems in scope and the scope list beside its assurance blocks.
    const journeyKey = path.match(/^\/api\/v1\/packs\/journeys\/([^/]+)$/)?.[1]
    if (journeyKey) {
      return fulfillJson(route, {
        key: journeyKey, name: frameworkTitle(journeyKey), pillar: 'governance', version: null, type: null,
        binding: null, status: null, active: 0, coveredAll: 0, coveredInstalled: 0, groups: [], steps: [],
      })
    }
    const scopedFramework = path.match(/^\/api\/v1\/ai-governance\/frameworks\/([^/]+)\/(systems|scope)$/)
    if (scopedFramework) {
      const [, key, kind] = scopedFramework
      const fw = { key, name: frameworkTitle(key) }
      return fulfillJson(route, kind === 'systems'
        ? {
          framework: fw,
          systems: [system, secondSystem].map((item) => ({ id: item.id, name: item.name, riskTier: item.riskTier })),
          unconfirmed: 0, notInScope: 0, requirements: [],
        }
        : { framework: fw, items: [], summary: { total: 0, sure: 0, check: 0, waitingOwner: 0, confirmedIn: 0, confirmedOut: 0 } })
    }

    return fulfillJson(route, [])
  })

  return { patchedAssessmentIds, environmentalImpactRequests }
}

test('activates a framework and completes the control review journey by keyboard', async ({ page }) => {
  await mockWorkbench(page)
  await page.goto('/frameworks/aiuc-1')

  const workbench = page.getByTestId('framework-assurance')
  await expect(workbench.getByRole('heading', { name: 'Assurance state' })).toBeVisible()
  await expect(workbench).toContainText('Activate a framework version for this AI system')

  const versionPicker = workbench.getByLabel('Version to activate')
  await versionPicker.selectOption({ label: 'AIUC-1 January, 2026' })
  await expect(versionPicker).toHaveValue(previousVersion.id)
  await versionPicker.selectOption({ label: 'AIUC-1 April, 2026' })
  await expect(versionPicker).toHaveValue(version.id)

  const activate = workbench.getByRole('button', { name: /Activate AIUC-1 April, 2026/i })
  await activate.focus()
  await page.keyboard.press('Enter')

  await expect(workbench.getByRole('heading', { name: 'AIUC-1 Readiness' })).toBeVisible()
  await expect(workbench.getByText('A006.1', { exact: true })).toBeVisible()

  await workbench.getByRole('checkbox', { name: 'Mandatory controls' }).check()
  await workbench.getByRole('checkbox', { name: 'Missing accepted evidence' }).check()
  await expect(workbench.getByText('A006.1', { exact: true })).toBeVisible()
  await expect(workbench.getByText('A006.2', { exact: true })).toHaveCount(0)
  await expect(workbench.getByText('A007.1', { exact: true })).toHaveCount(0)

  const expand = workbench.getByRole('button', { name: /Expand control A006\.1/i })
  await expand.focus()
  await page.keyboard.press('Enter')
  const trace = workbench.getByRole('region', { name: 'Trace for A006.1' })
  await expect(trace).toBeVisible()
  await expect(trace).toContainText('Bias suite run 418')
  await expect(trace).toContainText('candidate')

  await trace.getByLabel('Control owner').fill('assurance-lead@acme.test')
  await trace.getByRole('combobox', { name: 'Applicability' }).selectOption('not_applicable')
  await trace.getByLabel('Justification').fill('The system makes no decisions about people.')
  await trace.getByLabel('Assessment state').selectOption('ready_for_review')
  await trace.getByRole('button', { name: 'Save control changes' }).focus()
  await page.keyboard.press('Enter')

  await expect(trace.getByText('Changes saved')).toBeVisible()
  await expect(trace.getByLabel('Control owner')).toHaveValue('assurance-lead@acme.test')
  await expect(trace.getByRole('combobox', { name: 'Applicability' })).toHaveValue('not_applicable')
  await expect(trace.getByLabel('Assessment state')).toHaveValue('ready_for_review')
  await expect(workbench).not.toContainText(/certif|compliant|compliance/i)
})

test('shows a loading state, then nothing extra when the framework has no assurance version', async ({ page }) => {
  await mockWorkbench(page, { catalogDelayMs: 500, emptyCatalog: true })
  await page.goto('/frameworks/aiuc-1')
  const workbench = page.getByTestId('framework-assurance')

  await expect(page.getByLabel('Loading assurance state')).toBeVisible()
  await expect(page.getByRole('heading', { name: 'AIUC-1', level: 1 })).toBeVisible()
  await expect(page.getByLabel('Loading assurance state')).toHaveCount(0)
  await expect(workbench).toHaveCount(0)

  // A catalogue that cannot be read is not shown as an error on the framework page.
  await page.unroute('**/api/proxy/**')
  await mockWorkbench(page, { catalogError: true })
  await page.reload()
  await expect(page.getByRole('heading', { name: 'AIUC-1', level: 1 })).toBeVisible()
  await expect(workbench).toHaveCount(0)
})

test('recovers from an assurance error with a retry', async ({ page }) => {
  await mockWorkbench(page, { initiallyAssigned: true })
  await page.route('**/framework-assignments/assignment-1/controls', (route) => fulfillJson(route, { detail: 'Controls unavailable' }, 404))
  await page.goto('/frameworks/aiuc-1')
  const workbench = page.getByTestId('framework-assurance')
  await expect(workbench.getByRole('alert')).toContainText('Controls unavailable')
  await expect(workbench.getByRole('button', { name: 'Retry assurance data' })).toBeVisible()
})

test('uses framework names dynamically and enforces read-only governance access', async ({ page }) => {
  await mockWorkbench(page, {
    frameworkName: 'Review Standard',
    initiallyAssigned: true,
    role: 'viewer',
    permissions: ['model:read'],
  })
  await page.goto('/frameworks/aiuc-1')
  const workbench = page.getByTestId('framework-assurance')

  await expect(workbench.getByRole('heading', { name: 'Review Standard Readiness' })).toBeVisible()
  await workbench.getByRole('button', { name: /Expand control A006\.1/i }).click()
  const trace = workbench.getByRole('region', { name: 'Trace for A006.1' })
  await expect(trace.getByText('Read-only access')).toBeVisible()
  await expect(trace.getByLabel('Control owner')).toHaveCount(0)

  await workbench.getByLabel('Version to activate').selectOption({ label: 'AIUC-1 January, 2026' })
  await expect(workbench.getByRole('button', { name: /Activate AIUC-1 January, 2026/i })).toBeDisabled()
})

test('does not present unresolved readiness counts as zero', async ({ page }) => {
  await mockWorkbench(page, { initiallyAssigned: true, readinessDelayMs: 650 })
  await page.goto('/frameworks/aiuc-1')
  const workbench = page.getByTestId('framework-assurance')
  const readiness = workbench.getByRole('region', { name: 'AIUC-1 readiness' })

  await expect(workbench.getByLabel('Loading assurance overview')).toBeVisible()
  await expect(readiness).toHaveCount(0)
  await expect(workbench.locator('dd', { hasText: /^0 / })).toHaveCount(0)
  await expect(workbench.getByLabel('Loading assurance overview')).toHaveCount(0)
  await expect(readiness.locator('dd').first()).toContainText('2')
})

test('permits model writers to activate and edit controls', async ({ page }) => {
  await mockWorkbench(page, { role: 'member', permissions: ['model:write'] })
  await page.goto('/frameworks/aiuc-1')
  const workbench = page.getByTestId('framework-assurance')

  await workbench.getByRole('button', { name: /Activate AIUC-1 April, 2026/i }).click()
  await workbench.getByRole('button', { name: /Expand control A006\.1/i }).click()
  await expect(workbench.getByLabel('Control owner')).toBeEditable()
})

test('keeps the expanded trace inline in the mobile stacked record', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await mockWorkbench(page)
  await page.goto('/frameworks/aiuc-1')

  const workbench = page.getByTestId('framework-assurance')
  await workbench.getByLabel('Version to activate').selectOption({ label: 'AIUC-1 April, 2026' })
  await workbench.getByRole('button', { name: /Activate AIUC-1 April, 2026/i }).click()
  await workbench.getByRole('button', { name: /Expand control A006\.1/i }).click()

  const record = workbench.getByTestId('control-record-A006.1')
  await expect(record.getByText('Owner', { exact: true })).toBeVisible()
  await expect(record.getByText('Accepted evidence', { exact: true })).toBeVisible()
  await expect(record.getByRole('region', { name: 'Trace for A006.1' })).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
})

test('reviews a provenance-rich evaluation mapping while artifact linking stays default-off', async ({ page }) => {
  await mockWorkbench(page, {
    initiallyAssigned: true,
    evidenceRuns: [{
      id: 'evidence-run-418',
      run_id: 'bias-418',
      evidence_id: 'artifact-run-418',
      content_hash: '0f33e89a6d6e6eefecf4afc92c837bd259f036e599acc653f401b87eab30bf55',
      result: 'passed_with_limitations',
      source_type: 'fairmind_evaluation',
      source_identifier: 'FairMind Bias Suite',
      captured_at: '2026-07-15T10:30:00Z',
      suite_name: 'Bias and subgroup parity',
      suite_version: '2026.07',
      subject_version: '2.4.1',
      runner_version: 'fairmind-runner 1.8.0',
      assurance_source: 'fairmind_internal',
      limitations: ['Sparse intersectional cohorts were excluded below n=30.'],
      candidate_mappings: [{
        id: 'mapping-418-a006-1',
        evidence_id: 'artifact-run-418',
        control_assessment_id: 'assessment-a006-1',
        state: 'candidate',
        rationale: 'Evaluation limitations and version metadata support documentation review.',
        review_version: 0,
        review_history: [],
      }],
    }],
    artifactEvidence: [{
      id: 'artifact-1',
      systemId: 'system-1',
      type: 'policy',
      title: 'Model limitation register',
      source: 'manual',
      status: 'draft',
      uploadedBy: 'reviewer@acme.test',
      capturedAt: '2026-07-14T08:00:00Z',
      content: {},
      confidence: 0.9,
      metadata: {},
      tags: ['limitations'],
      folder: 'AIUC-1',
      artifactKind: 'narrative',
      fileUrl: '',
      fileName: '',
      fileSize: 0,
      timestamp: '2026-07-14T08:00:00Z',
      stale: false,
      linkedEntityCount: 0,
      linkedEntities: [],
      metadataSummary: {},
      workflowState: 'collected',
    }],
  })

  await page.goto('/evidence?view=evaluations')
  await expect(page.getByRole('heading', { name: 'Evaluation runs', level: 1 })).toBeVisible()
  await expect(page).toHaveURL(/view=evaluations/)

  const run = page.getByRole('article', { name: 'Evaluation run Bias and subgroup parity' })
  await expect(run).toContainText('FairMind Bias Suite')
  await expect(run).toContainText('System version 2.4.1')
  await expect(run).toContainText('Runner version fairmind-runner 1.8.0')
  await expect(run).toContainText('Captured Jul 15, 2026')
  await expect(run).toContainText('passed with limitations')
  await expect(run).toContainText('Sparse intersectional cohorts were excluded below n=30.')
  await expect(run).toContainText('0f33e89a6d6e6eefecf4afc92c837bd259f036e599acc653f401b87eab30bf55')

  const mapping = run.getByRole('region', { name: 'Mapping review for A006.1' })
  await expect(mapping).toContainText('Evaluation limitations and version metadata support documentation review.')
  await mapping.getByLabel('Review rationale for A006.1').fill('Accepted after checking the versioned limitation register.')
  await mapping.getByRole('button', { name: 'Accept mapping to A006.1' }).click()
  await expect(mapping).toContainText('Accepted')
  await expect(mapping).toContainText('Accepted after checking the versioned limitation register.')

  await page.goto('/evidence?view=artifacts')
  await page.getByRole('button', { name: /Model limitation register/i }).click()
  await expect(page.getByText('Trust: unclassified evidence')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Link entity' })).toHaveCount(0)
})

test('keeps historical external evidence visible while default-off linking controls stay unavailable', async ({ page }) => {
  await mockWorkbench(page, {
    initiallyAssigned: true,
    artifactEvidence: [{
      ...evidenceArtifact('artifact-1', 'system-1', 'Historical external report'),
      artifactKind: 'url',
      fileUrl: 'https://legacy.example.test/report',
      linkedEntityCount: 1,
      linkedEntities: [{
        id: 'link-legacy',
        entityType: 'policy',
        entityId: 'policy-legacy',
        createdAt: '2026-07-14T08:05:00Z',
      }],
      workflowState: 'linked',
    }],
  })

  await page.goto('/evidence?view=artifacts')
  await page.getByRole('button', { name: /Historical external report/i }).click()

  await expect(page.getByText('https://legacy.example.test/report')).toBeVisible()
  await expect(page.getByText('policy-legacy')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Remove link to policy' })).toBeVisible()
  await expect(page.getByText('Trust: unclassified evidence')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Link entity' })).toHaveCount(0)

  await page.getByRole('button', { name: 'Remove link to policy' }).click()
  await expect(page.getByText('policy-legacy')).toHaveCount(0)
  await expect(page.getByText('Linked entities (0)')).toBeVisible()

  await page.getByRole('dialog').getByRole('button', { name: 'Close' }).click()
  await page.getByRole('button', { name: 'Add evidence' }).click()
  await expect(page.getByRole('button', { name: 'Narrative' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'External URL' })).toHaveCount(0)
})


test('offers the reviewed external URL and entity-link controls only when enabled', async ({ page }) => {
  test.skip(!reviewedExternalLinkingEnabled, 'Reviewed external linking is not enabled for this run.')
  await mockWorkbench(page, {
    initiallyAssigned: true,
    multipleAssignments: true,
    artifactEvidence: [evidenceArtifact('artifact-1', 'system-1', 'Reviewed external evidence')],
  })

  await page.goto('/evidence?view=artifacts')
  await page.getByRole('button', { name: /Reviewed external evidence/i }).click()
  await page.getByRole('button', { name: 'Link entity' }).click()
  await page.getByLabel('Search framework controls').fill('A020.1')
  await page.getByRole('button', { name: /Select A020.1 Review agent tool boundaries/i }).click()
  await page.getByRole('button', { name: 'Add link' }).click()
  await expect(page.getByText('A020.1 — Review agent tool boundaries')).toBeVisible()

  await page.getByRole('dialog').getByRole('button', { name: 'Close' }).click()
  await page.getByRole('button', { name: 'Add evidence' }).click()
  await expect(page.getByRole('button', { name: 'External URL' })).toBeVisible()
})


test('aggregates controls from every framework assignment for evaluation mappings', async ({ page }) => {
  await mockWorkbench(page, {
    initiallyAssigned: true,
    multipleAssignments: true,
    evidenceRuns: [evidenceRun('assessment-a020-1', 'mapping-418-a020-1')],
    artifactEvidence: [evidenceArtifact('artifact-1', 'system-1', 'Agent tool boundary register')],
  })

  await page.goto('/evidence?view=evaluations')
  const mapping = page.getByRole('region', { name: 'Mapping review for A020.1' })
  await expect(mapping).toContainText('Review agent tool boundaries')

  await page.goto('/evidence?view=artifacts')
  await page.getByRole('button', { name: /Agent tool boundary register/i }).click()
  await expect(page.getByText('Trust: unclassified evidence')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Link entity' })).toHaveCount(0)
})

test('clears evidence artifacts and stale drawer state when system scope changes', async ({ page }) => {
  await mockWorkbench(page, {
    initiallyAssigned: true,
    artifactEvidence: [evidenceArtifact('artifact-1', 'system-1', 'Claims limitation register')],
    secondArtifactEvidence: [evidenceArtifact('artifact-2', 'system-2', 'Underwriting escalation log')],
    secondEvidenceDelayMs: 500,
  })

  await page.goto('/evidence?view=artifacts')
  await page.getByRole('button', { name: /Claims limitation register/i }).click()
  await expect(page.getByRole('heading', { name: 'Claims limitation register' })).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(page.getByRole('heading', { name: 'Claims limitation register' })).toHaveCount(0)

  await page.getByRole('combobox', { name: 'AI system' }).click()
  await page.getByRole('option', { name: secondSystem.name }).click()

  await expect(page.getByRole('button', { name: /Claims limitation register/i })).toHaveCount(0)
  await expect(page.getByRole('button', { name: /Underwriting escalation log/i })).toBeVisible()
})

test('keeps evaluation mapping review controls read-only for viewers', async ({ page }) => {
  await mockWorkbench(page, {
    initiallyAssigned: true,
    role: 'viewer',
    permissions: ['model:read'],
    evidenceRuns: [evidenceRun()],
  })

  await page.goto('/evidence?view=evaluations')
  const mapping = page.getByRole('region', { name: 'Mapping review for A006.1' })
  await expect(mapping).toContainText('Read-only access')
  await expect(mapping.getByRole('button', { name: /Accept mapping/i })).toHaveCount(0)
  await expect(mapping.getByLabel(/Review rationale/i)).toHaveCount(0)
})

test('offers a mapping reload action after an optimistic review conflict', async ({ page }) => {
  await mockWorkbench(page, {
    initiallyAssigned: true,
    mappingConflictOnce: true,
    evidenceRuns: [evidenceRun()],
  })

  await page.goto('/evidence?view=evaluations')
  const mapping = page.getByRole('region', { name: 'Mapping review for A006.1' })
  await mapping.getByRole('button', { name: 'Accept mapping to A006.1' }).click()
  await expect(mapping.getByRole('alert')).toContainText('another reviewer')
  await mapping.getByRole('button', { name: 'Reload mapping' }).click()
  await expect(mapping.getByRole('alert')).toHaveCount(0)
})

test('shows framework scope and backend blockers before the overview readiness aggregate', async ({ page }) => {
  await mockWorkbench(page, {
    initiallyAssigned: true,
    evidenceRuns: [evidenceRun()],
  })

  await page.goto('/frameworks/aiuc-1')
  const overview = page.getByTestId('framework-assurance')

  await expect(overview.getByRole('heading', { name: 'Assurance state' })).toBeVisible()
  const scope = overview.getByRole('region', { name: 'Assurance scope' })
  await expect(scope).toContainText('Acme Assurance')
  await expect(scope).toContainText('Claims Review Agent')
  await expect(scope).toContainText('AIUC-1')
  await expect(scope).toContainText('April, 2026')

  const blockers = overview.getByRole('region', { name: 'Readiness blockers' })
  await expect(blockers).toContainText('1 rejected assessment')
  await expect(blockers).toContainText('2 controls missing accepted evidence')
  await expect(blockers).toContainText('No stale evidence reported')

  const readiness = overview.getByRole('region', { name: 'AIUC-1 readiness' })
  await expect(readiness).toContainText('2 applicable')
  await expect(readiness).toContainText('0 accepted')
  await expect(readiness).toContainText('1 partial')
  await expect(readiness).toContainText('1 not started')

  const text = await overview.innerText()
  const blockersAt = text.indexOf('Readiness Blockers')
  expect(blockersAt).toBeGreaterThan(-1)
  expect(blockersAt).toBeLessThan(text.indexOf('AIUC-1 Readiness'))
  await expect(overview).not.toContainText(/compliance rate|evidence completeness|go$|certif/i)
})

test('presents a version-pinned assurance summary with evidence hashes and review decisions', async ({ page }) => {
  const acceptedRun = evidenceRun()
  acceptedRun.candidate_mappings[0] = {
    ...acceptedRun.candidate_mappings[0],
    state: 'accepted',
    review_version: 1,
    review_history: [{
      state: 'accepted',
      rationale: 'Accepted after checking the versioned limitation register.',
      reviewed_by: 'user-1',
      reviewed_at: '2026-07-17T12:15:00Z',
    }],
  }
  await mockWorkbench(page, { initiallyAssigned: true, evidenceRuns: [acceptedRun] })

  await page.goto('/reports/system?view=assurance')
  const report = page.getByTestId('assurance-report')

  await expect(report.getByRole('heading', { name: 'Reports & Assurance' })).toBeVisible()
  await expect(report.getByText('Builder mode', { exact: true })).toBeVisible()
  await expect(report.getByRole('region', { name: 'Assurance scope' })).toContainText('AIUC-1 April, 2026')
  await expect(report.getByRole('region', { name: 'Evidence index' })).toContainText(
    '0f33e89a6d6e6eefecf4afc92c837bd259f036e599acc653f401b87eab30bf55',
  )
  await expect(report.getByRole('region', { name: 'Evidence index' })).toContainText('FairMind Bias Suite')
  await expect(report.getByRole('region', { name: 'Unresolved findings' })).toContainText('1 rejected assessment')
  await expect(report.getByRole('region', { name: 'Decision register' })).toContainText('Accepted')
  await expect(report.getByRole('region', { name: 'Decision register' })).toContainText(
    'Accepted after checking the versioned limitation register.',
  )
  await expect(report.getByRole('region', { name: 'Limitations' })).toContainText(
    'Sparse intersectional cohorts were excluded below n=30.',
  )
  await expect(report.getByRole('link', { name: 'Review control assessments' })).toBeVisible()
  await expect(report).not.toContainText(/certified|compliant/i)
})

test('uses the reports route as a read-only auditor lens and redirects legacy bookmarks', async ({ page }) => {
  await mockWorkbench(page, {
    initiallyAssigned: true,
    evidenceRuns: [evidenceRun()],
    role: 'viewer',
    permissions: ['model:read'],
  })

  await page.goto('/reports/system?view=assurance')
  const report = page.getByTestId('assurance-report')
  await expect(report.getByText('Auditor mode', { exact: true })).toBeVisible()
  await expect(report).toContainText('Read-only auditor view')
  await expect(report.getByRole('link', { name: 'Review control assessments' })).toHaveCount(0)
  await expect(report.getByRole('link', { name: 'Review evidence mappings' })).toHaveCount(0)

  await page.goto('/audit-reports')
  await expect(page).toHaveURL(/\/reports\/system\?view=assurance$/)
  await page.goto('/compliance/dashboard')
  await expect(page).toHaveURL(/\/frameworks$/)
  await expect(page.getByRole('heading', { name: /All frameworks/ })).toBeVisible()
  await page.goto('/remediation-wizard')
  await expect(page).toHaveURL(/\/findings$/)
})

const pending = { id: 'approval-1', status: 'pending', requested_by: 'model-owner@acme.test', createdAt: '2026-07-17T13:00:00Z' }
const rejected = { ...pending, id: 'approval-0', status: 'rejected', createdAt: '2026-07-16T13:00:00Z' }
const decisionUrl = '/systems/system-1?decide=approval-1'

async function mockReviewQueue(page: Page) {
  await mockWorkbench(page, { initialApprovalRequest: pending })
  await installReviewFeeds(page)
}

test('returns to the filtered review queue and removes just the completed request without a reload', async ({ page }) => {
  await mockReviewQueue(page)
  await page.goto('/needs-you')
  const releaseFilter = page.getByRole('radio', { name: 'Release approval 1' })
  await releaseFilter.click()
  await expect(page).toHaveURL(/\/needs-you\?type=approval$/)
  await expect(page.getByText('Check rollout')).toHaveCount(0)
  const link = page.getByRole('link', { name: 'Review', exact: true })
  await expect(link).toHaveAttribute('href', decisionUrl + '&from=queue&type=approval')
  const documents: string[] = []
  page.on('request', r => { if (r.resourceType() === 'document') documents.push(r.url()) })
  await link.click()
  const panel = page.getByRole('dialog', { name: 'Release decision' })
  await expect(panel).toContainText(pending.id)
  await panel.getByRole('button', { name: 'Reject' }).click()
  await expect(page).toHaveURL(/\/needs-you\?type=approval$/)
  await expect(page.getByText('Release rejected for Claims Review Agent.', { exact: true })).toBeVisible()
  await expect(page.getByRole('radio', { name: 'Release approval 0' })).toBeChecked()
  await expect(page.getByRole('heading', { name: 'No items match this filter' })).toBeVisible()
  await page.getByRole('button', { name: 'Show all types' }).click()
  await expect(page).toHaveURL(/\/needs-you$/)
  await expect(page.getByText('Check rollout')).toBeVisible()
  await expect(link).toHaveCount(0)
  expect(documents).toEqual([])
})

test('preserves the unfiltered queue and never submits a dismissed review', async ({ page }) => {
  await mockReviewQueue(page)
  await page.goto('/needs-you')
  const link = page.getByRole('link', { name: 'Review', exact: true })
  await expect(link).toHaveAttribute('href', decisionUrl + '&from=queue')
  await link.click()
  await page.getByRole('dialog', { name: 'Release decision' }).getByRole('button', { name: 'Cancel' }).click()
  await expect(page.getByRole('dialog', { name: 'Release decision' })).toBeHidden()
  await page.getByRole('link', { name: 'Back to review queue' }).click()
  await expect(page).toHaveURL(/\/needs-you$/)
  await expect(page.getByRole('radio', { name: 'All 2' })).toBeChecked()
  await expect(link).toBeVisible()
})

for (const query of ['decide', 'decide=approval-1&decide=approval-2']) {
  test(`keeps an ambiguous review link read-only (${query})`, async ({ page }) => {
    await mockWorkbench(page, { initialApprovalRequest: pending })
    await page.goto('/systems/system-1?' + query)
    await expect(page.getByText('Invalid release request link.')).toBeVisible()
    await expect(page.getByRole('dialog', { name: 'Release decision' })).toHaveCount(0)
    await expect(page.getByRole('button', { name: 'Decide', exact: true })).toHaveCount(0)
  })
}

test('opens a Home request then returns to Home after a successful decision', async ({ page }) => {
  await mockWorkbench(page, { initialApprovalRequest: pending })
  await page.goto(decisionUrl + '&from=home')
  const drawer = page.getByRole('dialog', { name: 'Release decision' })
  await drawer.getByRole('button', { name: 'Reject' }).click()
  await expect(page).toHaveURL(/\/dashboard$/)
})

test('keeps a retired request in history and out of the review queue', async ({ page }) => {
  await mockReviewQueue(page)
  await page.route('**/ai-governance/systems?**', route => fulfillJson(route, [{ ...system, lifecycleStage: 'retired' }]))
  await page.goto('/needs-you?type=approval')
  await expect(page.getByRole('radio', { name: 'Release approval 0' })).toBeChecked()
  await expect(page.getByText('Release decision for Claims Review Agent')).toHaveCount(0)
  await page.goto('/decisions')
  await expect(page.getByRole('radio', { name: 'Pending 0' })).toBeChecked()
  await page.getByRole('radio', { name: 'Inactive 1' }).click()
  await page.reload()
  await expect(page.getByRole('radio', { name: 'Inactive 1' })).toBeChecked()
  await page.getByRole('button', { name: /Claims Review Agent/ }).click()
  const drawer = page.getByRole('dialog', { name: /Decision for/ })
  await expect(drawer).toContainText('read-only')
  await expect(drawer.getByRole('link', { name: 'Review and decide' })).toHaveCount(0)
})

test('keeps the review type and the right request accessible on a narrow screen', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await mockReviewQueue(page)
  await page.goto('/needs-you?type=approval')
  await expect(page.getByRole('radio', { name: 'Release approval 1' })).toBeChecked()
  const filters = page.getByRole('radiogroup', { name: 'Filter by type' })
  const clipped = await filters.locator('*').evaluateAll(elements => elements
    .filter(el => el.clientWidth && el.scrollWidth > el.clientWidth + 1)
    .map(el => el.textContent))
  expect(clipped).toEqual([])
  await expect(page.getByRole('link', { name: 'Review', exact: true })).toBeInViewport()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390)
})

for (const trigger of ['focus', 'interval']) {
  test(`rechecks decisions from another browser on ${trigger} without resetting an unchanged review`, async ({ page }) => {
    await page.addInitScript(() => { Object.defineProperty(window, 'BroadcastChannel', { value: undefined }) })
    await page.clock.install()
    await mockReviewQueue(page)
    let settled = false
    const request = () => ({
      ...pending, entity_id: system.id, updatedAt: pending.createdAt, status: settled ? 'rejected' : 'pending',
    })
    await page.route('**/approval-requests?**', route => fulfillJson(route, [
      request(), { ...request(), id: 'approval-2', entity_id: secondSystem.id },
    ]))
    await page.route('**/approval/system/system-1**', route => fulfillJson(route, {
      systemId: system.id, request: request(), decisions: [],
    }))
    await page.goto(decisionUrl + '&from=ask')
    const form = page.getByRole('dialog', { name: 'Release decision' })
    await expect(form).toBeVisible()
    const notes = form.getByRole('textbox')
    await notes.fill('Keep my notes')
    const check = async () => {
      const read = page.waitForResponse('**/approval-requests?**')
      if (trigger === 'focus') await page.evaluate(() => window.dispatchEvent(new Event('focus')))
      else await page.clock.fastForward(61_000)
      await read
    }
    await check()
    await expect(notes).toHaveValue('Keep my notes')
    let systemReads = 0
    page.on('request', r => { if (new URL(r.url()).pathname.endsWith('/ai-governance/systems')) systemReads++ })
    settled = true
    await check()
    await expect(page.getByText('This request is no longer pending.')).toBeVisible()
    await expect(form).toHaveCount(0)
    expect(systemReads).toBe(1)
    await expect(page.getByRole('link', { name: 'Back to Ask' })).toHaveAttribute('href', '/ask')
  })
}

test('a release decision refreshes the queue, Decisions and an open system file in other tabs', async ({ page, context }) => {
  test.setTimeout(60_000)
  const [queue, register, file] = await Promise.all([context.newPage(), context.newPage(), context.newPage()])
  let settled = false
  const request = () => ({
    ...pending, status: settled ? 'rejected' : 'pending', updatedAt: pending.createdAt,
    entity_id: system.id, entity_type: 'ai_system',
  })
  for (const tab of [queue, register, file]) {
    await mockReviewQueue(tab)
    await tab.route('**/approval-requests?**', route => fulfillJson(route, [request()]))
  }
  await file.route('**/approval/system/system-1**', route => fulfillJson(route, {
    systemId: system.id, request: request(), decisions: [],
  }))
  await file.route('**/systems/system-1/gate**', route => fulfillJson(route, {
    systemId: system.id, verdict: 'no_go', reasons: ['Missing evidence'], checks: [], approvalStatus: request().status,
  }))
  await file.route('**/evidence/system-1/summary**', route => settled ? fulfillJson(route, {
    systemId: system.id, totalEvidence: 3, linkedEvidence: 2, averageConfidence: 0.9, highConfidenceEvidence: 2,
    evidenceTypes: [], workflowState: 'linked', decisionReadiness: 'linked', missingSignals: [], recommendedNextStep: '',
  }) : route.fallback())
  await mockWorkbench(page, { initialApprovalRequest: pending })
  await page.route('**/approval-requests/approval-1/decision', route => {
    settled = true
    return route.fallback()
  })
  await Promise.all([queue.goto('/needs-you?type=approval'), register.goto('/decisions'), file.goto(decisionUrl), page.goto(decisionUrl)])
  const dialog = (tab: Page) => tab.getByRole('dialog', { name: 'Release decision' })
  await expect(queue.getByRole('radio', { name: 'Release approval 1' })).toBeChecked()
  await expect(register.getByRole('radio', { name: 'Pending 1' })).toBeChecked()
  await expect(dialog(file)).toBeVisible()
  const navigations: string[] = []
  for (const tab of [queue, register, file]) {
    tab.on('request', r => { if (r.resourceType() === 'document') navigations.push(r.url()) })
  }
  await dialog(page).getByRole('button', { name: 'Reject' }).click()
  await expect(queue.getByRole('radio', { name: 'Release approval 0' })).toBeChecked()
  await expect(register.getByRole('radio', { name: 'Pending 0' })).toBeChecked()
  await expect(register.getByRole('radio', { name: 'Rejected 1' })).toBeVisible()
  await expect(dialog(file)).toHaveCount(0)
  await expect(file.getByText('This request is no longer pending.')).toBeVisible()
  await file.getByRole('button', { name: 'Details' }).click()
  await expect(file.getByRole('dialog', { name: 'System details' })).toContainText('2 of 3 to controls')
  expect(navigations).toEqual([])
})

for (const reopen of [false, true]) {
  test(`a delayed decision cannot redirect a reviewer who ${reopen ? 'reopened the same request' : 'left the file'}`, async ({ page }) => {
    await mockReviewQueue(page)
    let release!: () => void
    const wait = new Promise<void>(resolve => { release = resolve })
    await page.route('**/approval-requests/approval-1/decision', async route => {
      await wait
      await route.fallback()
    })
    await page.goto('/needs-you?type=approval')
    await page.getByRole('link', { name: 'Review', exact: true }).click()
    const form = page.getByRole('dialog', { name: 'Release decision' })
    const sent = page.waitForRequest(r => r.url().endsWith('/approval-1/decision'))
    await form.getByRole('button', { name: 'Reject' }).click()
    await sent
    try {
      await page.goBack()
      await page.getByRole('radio', { name: 'All 2' }).click()
      if (reopen) {
        await page.getByRole('link', { name: 'Review', exact: true }).click()
        await expect(page).toHaveURL(decisionUrl + '&from=queue')
        await expect(form).toBeVisible()
      }
    } finally {
      release()
    }
    if (reopen) {
      await expect(page.getByText('This request is no longer pending.')).toBeVisible()
      await expect(page).toHaveURL(decisionUrl + '&from=queue')
      await expect(form).toHaveCount(0)
    } else {
      await expect(page.getByRole('radio', { name: 'All 1' })).toBeChecked()
      await expect(page).toHaveURL(/\/needs-you$/)
    }
  })
}

test('a superseded pending record cannot hide or replace the current review', async ({ page }) => {
  await mockWorkbench(page, { initialApprovalRequest: pending, pastApprovalRequests: [{ ...rejected, status: 'pending' }] })
  await installReviewFeeds(page)
  await page.goto('/needs-you?type=approval')
  await expect(page.getByRole('radio', { name: 'Release approval 1' })).toBeChecked()
  await expect(page.getByRole('link', { name: 'Review', exact: true })).toHaveAttribute('href', decisionUrl + '&from=queue&type=approval')
  await page.goto('/decisions')
  await expect(page.getByRole('radio', { name: 'Pending 1' })).toBeChecked()
  await page.getByRole('radio', { name: 'Inactive 1' }).click()
  await page.getByRole('button', { name: /Claims Review Agent/ }).click()
  await expect(page.getByRole('dialog', { name: /Decision for/ })).toContainText('read-only')
  await expect(page.getByRole('link', { name: 'Review and decide' })).toHaveCount(0)
})

test('keeps a rejected request read-only even when another request is pending for that system', async ({ page }) => {
  await mockWorkbench(page, { initialApprovalRequest: pending, pastApprovalRequests: [rejected] })
  await page.route('**/approval-requests/approval-0/decisions**', (route) => fulfillJson(route, [
    { id: 'd-1', request_id: rejected.id, decision: 'rejected', notes: 'Earlier review', createdAt: rejected.createdAt },
  ]))
  await page.goto('/decisions')
  await page.getByRole('radio', { name: /Rejected 1/ }).click()
  await page.getByRole('button', { name: /Claims Review Agent/ }).click()
  const drawer = page.getByRole('dialog', { name: /Decision for/ })
  await expect(drawer).toContainText('Earlier review')
  await expect(drawer.getByRole('region', { name: 'Approval decision' })).toHaveCount(0)
  await expect(drawer.getByRole('link', { name: 'Review and decide' })).toHaveCount(0)
  await expect(drawer.getByRole('button', { name: /Approve request|Reject request|Request a new decision/ })).toHaveCount(0)
})

test('keeps the selected request pinned while inspecting the file and returns to Decisions after rejection', async ({ page }) => {
  await mockWorkbench(page, { initialApprovalRequest: pending })
  await page.goto('/decisions')
  await page.getByRole('button', { name: /Claims Review Agent/ }).click()
  const link = page.getByRole('link', { name: 'Open the system file' })
  const fileUrl = decisionUrl + '&from=decisions&view=file'
  await expect(link).toHaveAttribute('href', fileUrl)
  await link.click()
  const decide = page.getByRole('button', { name: 'Decide', exact: true })
  const form = page.getByRole('dialog', { name: 'Release decision' })
  await expect(page).toHaveURL(fileUrl)
  await expect(decide).toBeVisible()
  await expect(form).toBeHidden()
  await decide.click()
  await expect(form).toContainText(pending.id)
  await form.getByRole('button', { name: 'Cancel' }).click()
  await expect(form).toBeHidden()
  await expect(page).toHaveURL(fileUrl)
  await decide.click()
  await expect(form).toContainText(pending.id)
  await form.getByRole('button', { name: 'Reject' }).click()
  await expect(page).toHaveURL('/decisions')
  await expect(page.getByRole('radio', { name: 'Pending 0' })).toBeChecked()
  await expect(page.getByRole('radio', { name: 'Rejected 1' })).toBeVisible()
})

test('reviews the selected pending request on the system file and records the reviewer’s conditions', async ({ page }) => {
  await mockWorkbench(page, { initialApprovalRequest: pending })
  await page.goto('/decisions')
  await page.getByRole('button', { name: /Claims Review Agent/ }).click()
  const link = page.getByRole('link', { name: 'Review and decide' })
  await expect(link).toHaveAttribute('href', decisionUrl + '&from=decisions')
  await link.click()
  const form = page.getByRole('dialog', { name: 'Release decision' })
  const approve = form.getByRole('button', { name: 'Approve release' })
  await expect(approve).toBeDisabled()
  await form.getByRole('textbox', { name: /Conditions/ }).fill('   ')
  await expect(approve).toBeDisabled()
  await form.getByRole('textbox', { name: /Conditions/ }).fill('Monitor outcomes weekly.')
  const sent = page.waitForRequest((r) => r.method() === 'POST' && r.url().includes('/approval-requests/'))
  await approve.click()
  const request = await sent
  expect(new URL(request.url()).pathname).toMatch(/approval-requests\/approval-1\/decision$/)
  expect(request.postDataJSON()).toEqual({ decision: 'approved', notes: 'Monitor outcomes weekly.' })
  await expect(form).toBeHidden()
  await expect(page).toHaveURL(/\/decisions$/)
  await expect(page.getByRole('radio', { name: 'Pending 0' })).toBeVisible()
  await expect(page.getByRole('radio', { name: 'Approved 1' })).toBeVisible()
})

test('requires conditions for a resubmission while the previous rejection holds the release at no go', async ({ page }) => {
  await mockWorkbench(page, { initialApprovalRequest: pending, pastApprovalRequests: [rejected], approvalVerdict: 'conditional_go' })
  await page.goto('/systems/system-1')
  const overview = page.getByRole('region', { name: 'Release overview' })
  await expect(overview).toContainText('No go')
  await page.getByRole('button', { name: 'Decide', exact: true }).click()
  const form = page.getByRole('dialog', { name: 'Release decision' })
  await expect(form).toContainText('Request approval-1 · Conditional go')
  await expect(form).toContainText('Release blocked · Awaiting reviewer')
  await expect(form).toContainText('The previous rejection keeps the release at no go')
  const approve = form.getByRole('button', { name: 'Approve release' })
  const conditions = form.getByRole('textbox', { name: /Conditions/ })
  await conditions.fill('   ')
  await expect(approve).toBeDisabled()
  await conditions.fill('Repeat the audit monthly.')
  const sent = page.waitForRequest((r) => r.method() === 'POST' && r.url().includes('/approval-requests/approval-1/decision'))
  await approve.click()
  expect((await sent).postDataJSON()).toEqual({ decision: 'approved', notes: 'Repeat the audit monthly.' })
  await expect(form).toBeHidden()
  await expect(overview).toContainText('Conditional go')
})

test('lets a built-in editor review a pending request without explicit permissions', async ({ page }) => {
  await mockWorkbench(page, { role: 'editor', permissions: [], initialApprovalRequest: pending, approvalVerdict: 'go' })
  await page.goto('/decisions')
  await page.getByRole('button', { name: /Claims Review Agent/ }).click()
  await page.getByRole('link', { name: 'Review and decide' }).click()
  const form = page.getByRole('dialog', { name: 'Release decision' })
  await expect(form.getByRole('button', { name: 'Approve release' })).toBeEnabled()
})

for (const suffix of ['', '&from=decisions&view=file']) {
  test(`does not open the newer pending request from an obsolete ${suffix ? 'system file' : 'review'} link`, async ({ page }) => {
    await mockWorkbench(page, { initialApprovalRequest: pending })
    await page.goto('/systems/system-1?decide=approval-0' + suffix)
    await expect(page.getByText('This request is no longer pending.')).toBeVisible()
    await expect(page.getByRole('dialog', { name: 'Release decision' })).toHaveCount(0)
    await expect(page.getByRole('button', { name: 'Decide', exact: true })).toHaveCount(0)
  })
}

test('blocks a replaced request before sending a decision and keeps the new request separate', async ({ page }) => {
  await mockWorkbench(page, { initialApprovalRequest: pending })
  const decisions: string[] = []
  page.on('request', (r) => {
    if (r.method() === 'POST' && r.url().includes('/approval-requests/')) decisions.push(r.url())
  })
  await page.goto(decisionUrl)
  const form = page.getByRole('dialog', { name: 'Release decision' })
  await expect(form).toBeVisible()
  await page.route('**/approval/system/system-1**', (route) => fulfillJson(route, {
    systemId: system.id, request: { ...pending, id: 'approval-2' }, decisions: [],
  }))
  await form.getByRole('button', { name: 'Reject' }).click()
  await expect(page.getByText('This request is no longer pending.')).toBeVisible()
  expect(decisions).toEqual([])
  await expect(page.getByRole('button', { name: 'Approve release' })).toHaveCount(0)
})

test('keeps the register and direct decision links read-only for viewers', async ({ page }) => {
  await mockWorkbench(page, { role: 'viewer', permissions: ['model:read'], initialApprovalRequest: pending })
  await page.goto('/decisions')
  await page.getByRole('button', { name: /Claims Review Agent/ }).click()
  const drawer = page.getByRole('dialog', { name: /Decision for/ })
  await expect(drawer).toContainText('Pending')
  await expect(drawer.getByRole('link', { name: 'Review and decide' })).toHaveCount(0)
  await page.goto(decisionUrl)
  await expect(page.getByRole('heading', { level: 1, name: system.name })).toBeVisible()
  await expect(page.getByRole('dialog', { name: 'Release decision' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Decide', exact: true })).toHaveCount(0)
})

test('keeps a no-go approval blocked but allows a rejection with the reviewer’s notes', async ({ page }) => {
  await mockWorkbench(page, { initialApprovalRequest: pending, approvalVerdict: 'no_go' })
  await page.goto(decisionUrl)
  const form = page.getByRole('dialog', { name: 'Release decision' })
  await expect(form.getByRole('button', { name: 'Approve release' })).toBeDisabled()
  await form.getByRole('textbox', { name: /Notes/ }).fill('  Resolve missing evidence.  ')
  const sent = page.waitForRequest((r) => r.method() === 'POST' && r.url().includes('/approval-requests/'))
  await form.getByRole('button', { name: 'Reject' }).click()
  expect((await sent).postDataJSON()).toEqual({ decision: 'rejected', notes: 'Resolve missing evidence.' })
  await expect(form).toBeHidden()
  await expect(page).toHaveURL(/\/systems\/system-1$/)
  await expect(page.getByRole('button', { name: 'Request a new decision' })).toBeVisible()
})

test('allows a fresh release request on the system after a material change', async ({ page }) => {
  await mockWorkbench(page, { approvalVerdict: 'go', pastApprovalRequests: [{ ...rejected, status: 'approved' }] })
  await page.goto('/systems/system-1')
  await page.getByRole('button', { name: 'Request release decision' }).click()
  await page.getByRole('button', { name: 'Decide', exact: true }).click()
  await expect(page.getByRole('dialog', { name: 'Release decision' })).toContainText('approval-1')
})

test('retains conditions after a failed preflight without posting a decision', async ({ page }) => {
  await mockWorkbench(page, { initialApprovalRequest: pending })
  await page.goto(decisionUrl)
  const form = page.getByRole('dialog', { name: 'Release decision' })
  const notes = form.getByRole('textbox', { name: /Conditions/ })
  await notes.fill('Run daily checks.')
  const posts: string[] = []
  page.on('request', (r) => {
    if (r.method() === 'POST' && r.url().includes('/approval-requests/')) posts.push(r.url())
  })
  await page.route('**/approval/system/system-1**', (route) => fulfillJson(route, { detail: 'Unavailable' }, 400))
  await form.getByRole('button', { name: 'Approve release' }).click()
  await expect(form).toContainText('Could not verify the current request')
  await expect(notes).toHaveValue('Run daily checks.')
  expect(posts).toEqual([])
})

test('refreshes the selected request when the server reports a concurrent decision', async ({ page }) => {
  await mockWorkbench(page, { initialApprovalRequest: pending })
  await page.route('**/approval-requests/approval-1/decision**', async (route) => {
    await page.route('**/approval/system/system-1**', (route) => fulfillJson(route, {
      systemId: system.id, request: { ...pending, status: 'rejected' }, decisions: [],
    }))
    await fulfillJson(route, { detail: 'Already decided' }, 409)
  })
  await page.goto(decisionUrl)
  const form = page.getByRole('dialog', { name: 'Release decision' })
  await form.getByRole('button', { name: 'Reject' }).click()
  await expect(page.getByText('This request is no longer pending.')).toBeVisible()
  await expect(form).toBeHidden()
})

test('withholds review when the gate and the current request disagree', async ({ page }) => {
  await mockWorkbench(page, { initialApprovalRequest: pending })
  await page.route('**/systems/system-1/gate**', (route) => fulfillJson(route, {
    systemId: system.id, verdict: 'go', approvalStatus: 'rejected', confidence: 0.72, reasons: [], checks: [],
  }))
  await page.goto(decisionUrl)
  await expect(page.getByRole('region', { name: 'Release overview' })).toContainText('Approval status unavailable')
  await expect(page.getByText('Could not verify this request')).toBeVisible()
  await expect(page.getByRole('dialog', { name: 'Release decision' })).toHaveCount(0)
  await page.getByRole('button', { name: 'How the verdict was reached' }).click()
  const explanation = page.getByRole('dialog', { name: 'How the verdict was reached' })
  await expect(explanation).toContainText('Approval status unavailable')
  await expect(explanation).not.toContainText('Request rejected')
})

for (const source of ['approval-requests', 'systems']) {
  test(`Decisions withholds counts and actions until ${source} recovers`, async ({ page }) => {
    await mockWorkbench(page, { initialApprovalRequest: pending })
    const path = new RegExp(`/ai-governance/${source}([?].*)?$`)
    await page.route(path, (route) => fulfillJson(route, { detail: 'Read failed' }, 400))
    await page.goto('/decisions')
    await expect(page.getByText('Decisions could not load')).toBeVisible()
    await expect(page.getByRole('radio', { name: /Not requested/ })).toHaveCount(0)
    await expect(page.getByRole('button', { name: /Request release decision/ })).toHaveCount(0)
    await page.unroute(path)
    await page.getByRole('button', { name: 'Try again' }).click()
    await expect(page.getByRole('radio', { name: 'Not requested 1' })).toBeVisible()
    await expect(page.getByRole('radio', { name: 'Pending 1' })).toBeVisible()
  })
}

test('does not show another request’s history or seals while its own history loads', async ({ page }) => {
  await mockWorkbench(page, { initialApprovalRequest: pending, pastApprovalRequests: [rejected] })
  await page.route('**/approval-requests/approval-0/decisions**', (route) => fulfillJson(route, [
    { id: 'd-1', request_id: rejected.id, decision: 'rejected', notes: 'Earlier review', createdAt: rejected.createdAt },
  ]))
  await page.route('**/systems/system-1/seals**', (route) => fulfillJson(route, [
    { id: 'seal', requestId: rejected.id, decision: 'rejected', chainHead: 'abc123', createdAt: rejected.createdAt, verification: { status: 'intact' }, evidenceCount: 3 },
  ]))
  let release!: () => void
  const wait = new Promise<void>((resolve) => { release = resolve })
  await page.route('**/approval-requests/approval-1/decisions**', async (route) => {
    await wait
    return fulfillJson(route, [])
  })
  await page.goto('/decisions')
  await page.getByRole('radio', { name: /Rejected 1/ }).click()
  // Both requests have the same system name. Wait for the selected filter's row.
  const row = page.getByRole('button', { name: /Claims Review Agent/ })
  await row.filter({ hasText: 'Rejected' }).click()
  const drawer = page.getByRole('dialog', { name: /Decision for/ })
  await expect(drawer).toContainText('Earlier review')
  await expect(drawer).toContainText('abc123')
  await page.keyboard.press('Escape')
  await expect(drawer).toBeHidden()
  await page.getByRole('radio', { name: /Pending 1/ }).click()
  await row.filter({ hasText: 'Pending' }).click()
  try {
    await expect(drawer).toContainText('Pending')
    await expect(drawer).not.toContainText('Earlier review')
    await expect(drawer).not.toContainText('abc123')
  } finally {
    release()
  }
  await expect(drawer).toContainText('No decision has been recorded')
})

test('shares system and approval reads between the register and the dashboard queue', async ({ page }) => {
  await mockWorkbench(page, { initialApprovalRequest: pending })
  const reads: string[] = []
  page.on('request', (r) => {
    const pathname = new URL(r.url()).pathname
    if (pathname.endsWith('/ai-governance/systems') || pathname.endsWith('/ai-governance/approval-requests')) {
      reads.push(pathname.split('/').at(-1)!)
    }
  })
  await page.goto('/decisions')
  await expect(page.getByRole('button', { name: /Claims Review Agent/ })).toBeVisible()
  expect(reads.sort()).toEqual(['approval-requests', 'systems'])
})

test('updates the system file when a release request from Decisions finishes after navigation', async ({ page }) => {
  await mockWorkbench(page, { approvalVerdict: 'go' })
  let release!: () => void
  const wait = new Promise<void>(resolve => { release = resolve })
  const create = '**/approval/system/system-1/request'
  await page.route(create, async route => {
    await wait
    await route.fallback()
  })
  await page.goto('/decisions?status=none')
  const requestButton = page.getByRole('button', { name: 'Request release decision', exact: true })
  try {
    const sent = page.waitForRequest(create)
    await page.getByRole('button', { name: 'Request release decision for Claims Review Agent' }).click()
    await sent
    await page.getByRole('link', { name: 'Open file for Claims Review Agent' }).click()
    await expect(requestButton).toBeVisible()
  } finally {
    release()
  }
  const decide = page.getByRole('button', { name: 'Decide', exact: true })
  await expect(decide).toBeVisible()
  await expect(requestButton).toBeHidden()
  await expect(page).toHaveURL('/systems/system-1')
  await decide.click()
  await expect(page.getByRole('dialog', { name: 'Release decision' })).toContainText(pending.id)
})

test('lists systems with no release decision and requests one from Decisions', async ({ page }) => {
  await mockWorkbench(page, { initiallyAssigned: true })
  await page.goto('/decisions')
  await page.getByRole('radio', { name: /Not requested 2/ }).click()
  const list = page.getByRole('region', { name: 'Systems with no release decision requested' })
  await expect(list).toContainText('Underwriting Copilot')
  await list.getByRole('button', { name: 'Request release decision for Claims Review Agent' }).click()
  await expect(list).not.toContainText('Claims Review Agent')
  await expect(page.getByRole('radio', { name: /Pending 1/ })).toBeVisible()
  await expect(list.getByRole('link', { name: 'Open file for Underwriting Copilot' })).toHaveAttribute('href', '/systems/system-2')
})

test('shows the environmental assessment on the system file from the scoped record', async ({ page }) => {
  const mocks = await mockWorkbench(page, {
    initiallyAssigned: true,
    environmentalImpact: {
      orgId: organization.id,
      systemId: system.id,
      generatedAt: '2026-07-16T08:00:00Z',
      version: 'env-3',
      totals: { energyKwh: 92.4, carbonKgCo2e: 31.8, computeHours: 14.2 },
      recommendation: { status: 'conditional', summary: 'Reduce inference intensity before the next review.' },
      provenance: { source: 'Cloud Carbon Footprint', methodology: 'location-based', boundary: 'training and inference' },
      evidenceLinks: [{ id: 'env-evidence-1', title: 'Cloud energy export', source: 'company_integration' }],
    },
  })

  await page.goto(`/systems/${system.id}`)
  await page.getByRole('button', { name: 'Details' }).click()
  await expect(page.getByRole('dialog', { name: 'System details' }).getByText('Assessed, conditional')).toBeVisible()
  await expect(page.getByRole('dialog', { name: 'System details' }).getByText('92.4 kWh, 31.8 kg CO2e')).toBeVisible()
  await expect(page.getByRole('dialog', { name: 'System details' }).getByRole('link', { name: 'See the assessment' }))
    .toHaveAttribute('href', `/evaluations?category=environment&system=${system.id}`)
  expect(mocks.environmentalImpactRequests).toContain(
    '/api/v1/ai-governance/organizations/org-1/systems/system-1/environmental-impact',
  )
  expect(mocks.environmentalImpactRequests.some((path) => path.startsWith('/api/v1/systems/'))).toBe(false)
})

test('shows the latest environmental assessment in full on the Environment tab', async ({ page }) => {
  const latest = {
    assessmentId: 'env-a3', orgId: organization.id, systemId: system.id, version: 3, createdAt: '2026-07-16T08:00:00Z',
    impactTier: 'medium', confidenceBand: 'moderate', recommendation: 'conditional_go',
    measurementSource: 'cloud_billing_export', provenanceClass: 'measured', uncertaintyPct: 15,
    lifecyclePhase: 'inference', functionalUnit: 'per_1000_requests', intensityVsBaseline: 1.18, coverageRate: 0.5,
    metrics: { total_kwh: 1240, total_kg_co2e_location: 412, kg_co2e_per_1000_requests: 0.18, water_litres: null },
    controls: [{ code: 'ENV-4', name: 'Mitigation plan', status: 'missing', optional: false }, { code: 'ENV-1', name: 'Boundary', status: 'covered' }],
    blockers: [{ code: 'environmental_mitigation_missing', message: 'conditional_go requires documented mitigation or a valid exception.' }],
    evidenceRefs: ['governance_evidence:ev-1'],
    result: { requires_mitigation: true, approval_blocking: false },
  }
  await mockWorkbench(page, { initiallyAssigned: true, environmentalImpact: { orgId: organization.id, systemId: system.id, latest, versionTrail: [latest] } })

  await page.goto(`/evaluations?category=environment&system=${system.id}`)
  const panel = page.getByRole('region', { name: 'Latest assessment' })
  await expect(panel).toContainText('Energy')
  await expect(panel).toContainText('1,240 kWh')
  await expect(panel).toContainText('412 kg CO2e')
  await expect(panel).not.toContainText('Carbon, market')
  await expect(panel).not.toContainText('water')
  await expect(panel).toContainText('1.18 times the baseline intensity')
  await expect(panel).toContainText('±15%')
  await expect(panel).toContainText('Conditional go')
  await expect(panel).toContainText('Controls covered 50%')
  await expect(panel.getByRole('list', { name: 'What blocks approval' })).toContainText('documented mitigation')
  await expect(panel).toContainText('ENV-4 Mitigation plan')
  await expect(panel).toContainText('Ledger record ev-1')
})

test('rejects environmental governance returned for another organization', async ({ page }) => {
  await mockWorkbench(page, {
    initiallyAssigned: true,
    environmentalImpact: {
      orgId: 'org-other',
      systemId: system.id,
      latest: null,
      versionTrail: [],
      empty: true,
    },
  })

  await page.goto(`/systems/${system.id}`)
  await page.getByRole('button', { name: 'Details' }).click()
  await expect(page.getByRole('dialog', { name: 'System details' }).getByText('No assessment yet')).toBeVisible()
  await expect(page.getByRole('dialog', { name: 'System details' }).getByText(/^Assessed/)).toHaveCount(0)
})

test('rejects a nested environmental record returned for another system', async ({ page }) => {
  await mockWorkbench(page, {
    initiallyAssigned: true,
    environmentalImpact: {
      orgId: organization.id,
      systemId: system.id,
      latest: {
        orgId: organization.id,
        systemId: secondSystem.id,
        metrics: { total_kwh: 999, total_kg_co2e_location: 999 },
      },
      versionTrail: [],
    },
  })

  await page.goto(`/systems/${system.id}`)
  await page.getByRole('button', { name: 'Details' }).click()
  await expect(page.getByRole('dialog', { name: 'System details' }).getByText('No assessment yet')).toBeVisible()
  await expect(page.getByRole('dialog', { name: 'System details' }).getByText(/^Assessed/)).toHaveCount(0)
})

test('matches each selected assignment to its own framework version across multiple catalogs', async ({ page }) => {
  await mockWorkbench(page, { initiallyAssigned: true, multipleFrameworks: true })

  await page.goto('/frameworks/nist-ai-rmf')
  const nist = page.getByTestId('framework-assurance')
  await expect(nist.getByRole('region', { name: 'Assurance scope' })).toContainText('NIST AI RMF 1.0')
  await expect(nist.getByRole('region', { name: 'Assurance scope' })).not.toContainText('AIUC-1')

  await page.goto('/frameworks/aiuc-1')
  const overview = page.getByTestId('framework-assurance')
  await expect(overview.getByRole('region', { name: 'Assurance scope' })).toContainText('AIUC-1 April, 2026')
  await expect(overview.getByRole('region', { name: 'Assurance scope' })).not.toContainText('NIST AI RMF')

  await page.goto('/reports/system?view=assurance')
  const report = page.getByTestId('assurance-report')
  await expect(report.getByRole('region', { name: 'Assurance scope' })).toContainText('NIST AI RMF 1.0')
  await report.getByRole('combobox', { name: 'Framework scope' }).selectOption('assignment-1')
  await expect(report.getByRole('region', { name: 'Assurance scope' })).toContainText('AIUC-1 April, 2026')
})

test('keeps report generation, preview, saved history, and exports reachable on reports', async ({ page }) => {
  await mockWorkbench(page, {
    initiallyAssigned: true,
    savedReports: [{
      id: 'saved-report-1',
      systemId: system.id,
      reportType: 'governance',
      title: 'July assurance snapshot',
      generatedBy: 'reviewer@acme.test',
      config: { frameworks: ['AIUC-1 April, 2026'], sections: [] },
      data: { system: { name: system.name, owner: system.owner, riskTier: system.riskTier, lifecycleStage: system.lifecycleStage, readiness: 48 }, generatedAt: '2026-07-16T12:00:00Z' },
      createdAt: '2026-07-16T12:00:00Z',
    }],
  })

  await page.goto('/reports/system?view=assurance')
  const studio = page.getByRole('region', { name: 'Report builder and history' })
  await expect(studio.getByRole('heading', { name: 'Assurance Report Studio' })).toBeVisible()
  await expect(studio).toContainText('July assurance snapshot')
  await expect(studio.getByRole('button', { name: 'JSON' })).toBeVisible()
  await expect(studio.getByRole('button', { name: 'PDF' })).toBeVisible()
  const downloadPromise = page.waitForEvent('download')
  await studio.getByRole('button', { name: 'JSON' }).click()
  expect((await downloadPromise).suggestedFilename()).toBe('July_assurance_snapshot.json')
  await studio.getByRole('button', { name: 'Generate report' }).click()
  await expect(studio.getByRole('heading', { name: 'Claims Review Agent' })).toBeVisible()
  await expect(studio).toContainText('Governance Assurance Summary')
})

test('keeps legacy report history and preview pinned to the system in the address', async ({ page }) => {
  await mockWorkbench(page, {
    initiallyAssigned: true,
    firstReportHistoryDelayMs: 650,
    savedReports: [{
      id: 'claims-report',
      systemId: system.id,
      reportType: 'governance',
      title: 'Claims assurance snapshot',
      generatedBy: 'reviewer@acme.test',
      config: { frameworks: ['AIUC-1 April, 2026'], sections: [] },
      data: { system: { name: system.name }, generatedAt: '2026-07-17T10:00:00Z' },
      createdAt: '2026-07-17T10:00:00Z',
    }],
    secondSavedReports: [{
      id: 'underwriting-report',
      systemId: secondSystem.id,
      reportType: 'governance',
      title: 'Underwriting assurance snapshot',
      generatedBy: 'reviewer@acme.test',
      config: { frameworks: ['AIUC-1 April, 2026'], sections: [] },
      data: { system: { name: secondSystem.name }, generatedAt: '2026-07-17T11:00:00Z' },
      createdAt: '2026-07-17T11:00:00Z',
    }],
  })

  await page.goto('/reports/system?view=assurance')
  const studio = page.getByRole('region', { name: 'Report builder and history' })
  await expect(studio.getByRole('heading', { name: 'Assurance Report Studio' })).toBeVisible()
  await page.goto(`/reports/system?view=assurance&system=${secondSystem.id}`)

  await expect(studio).toContainText('Underwriting assurance snapshot')
  await expect(studio).not.toContainText('Claims assurance snapshot')

  await studio.getByRole('button', { name: 'Preview' }).click()
  await expect(studio).toContainText('Selected preview · Underwriting assurance snapshot')
  await page.goto(`/reports/system?view=assurance&system=${system.id}`)
  await expect(studio).not.toContainText('Selected preview · Underwriting assurance snapshot')
  await expect(studio).not.toContainText('Underwriting assurance snapshot')
})

test('the framework page names its system in a For system picker', async ({ page }) => {
  await mockWorkbench(page)
  await page.goto('/frameworks/aiuc-1?system=system-2')
  const picker = page.getByRole('combobox', { name: 'For system' })
  await expect(picker).toContainText('Underwriting Copilot')

  await picker.click()
  await page.getByRole('option', { name: 'Claims Review Agent' }).click()
  await expect(page).toHaveURL(/[?&]system=system-1/)
  await expect(picker).toContainText('Claims Review Agent')
})
