/**
 * API Endpoints - Centralized endpoint definitions
 * All API endpoints should be defined here for consistency
 */

export const API_ENDPOINTS = {
  // Health
  health: '/health',
  healthReady: '/health/ready',
  healthLive: '/health/live',

  // Palette search across one organisation's records (send org_id and q)
  search: '/api/v1/search',

  // Authentication
  auth: {
    login: '/api/v1/auth/login',
    // The public read-only demo (off unless the backend sets DEMO_USER_EMAIL).
    demo: '/api/v1/auth/demo',
    register: '/api/v1/auth/register',
    // Without an invitation, an account starts as an access request a platform admin approves.
    requestAccess: '/api/v1/register',
    refresh: '/api/v1/auth/refresh',
    logout: '/api/v1/auth/logout',
    me: '/api/v1/auth/me',
    requestPasswordReset: '/api/v1/auth/password-reset/request',
    resetPassword: '/api/v1/auth/password-reset',
    apiKeys: '/api/v1/auth/api-keys',
    createApiKey: '/api/v1/auth/api-keys',
    deleteApiKey: (keyName: string) => `/api/v1/auth/api-keys/${keyName}`,
    users: '/api/v1/auth/users',
    health: '/api/v1/auth/health',
  },

  // Core
  core: {
    root: '/api/v1/core/',
    health: '/api/v1/core/health',
    models: '/api/v1/core/models',
    datasets: '/api/v1/core/datasets',
    recentActivity: '/api/v1/core/activity/recent',
    governanceMetrics: '/api/v1/core/governance/metrics',
    metricsSummary: '/api/v1/core/metrics/summary',
  },

  // Database
  database: {
    profiles: '/api/v1/database/profiles',
    biasAnalyses: '/api/v1/database/bias-analyses',
    auditLogs: '/api/v1/database/audit-logs',
    countryMetrics: '/api/v1/database/country-metrics',
    dashboardStats: '/api/v1/database/dashboard-stats',
    models: '/api/v1/database/models',
    health: '/api/v1/database/health',
  },

  // Bias Detection
  biasDetection: {
    testWeat: '/api/v1/bias-detection/test/weat',
    testFairness: '/api/v1/bias-detection/test/fairness',
    testImage: '/api/v1/bias-detection/test/image',
    testText: '/api/v1/bias-detection/test/text',
    templates: '/api/v1/bias-detection/templates',
    libraries: '/api/v1/bias-detection/libraries',
    installLibrary: (libraryName: string) => `/api/v1/bias-detection/libraries/${libraryName}/install`,
    history: '/api/v1/bias-detection/history',
    export: '/api/v1/bias-detection/export',
    health: '/api/v1/bias-detection/health',
  },

  // Advanced Bias Detection
  advancedBiasDetection: {
    root: '/api/v1/advanced-bias-detection/',
    causalAnalysis: '/api/v1/advanced-bias-detection/causal-analysis',
    counterfactualAnalysis: '/api/v1/advanced-bias-detection/counterfactual-analysis',
    intersectionalAnalysis: '/api/v1/advanced-bias-detection/intersectional-analysis',
    adversarialTesting: '/api/v1/advanced-bias-detection/adversarial-testing',
    temporalAnalysis: '/api/v1/advanced-bias-detection/temporal-analysis',
    contextualAnalysis: '/api/v1/advanced-bias-detection/contextual-analysis',
    biasTypes: '/api/v1/advanced-bias-detection/bias-types',
    analysisMethods: '/api/v1/advanced-bias-detection/analysis-methods',
    health: '/api/v1/advanced-bias-detection/health',
  },

  // AI Governance
  aiGovernance: {
    policies: (orgId: string) => `/api/v1/ai-governance/organizations/${orgId}/policies`,
    policyGate: (orgId: string, systemId: string) =>
      `${API_ENDPOINTS.aiGovernance.policies(orgId)}/gate/${encodeURIComponent(systemId)}/latest`,
    complianceFrameworks: '/api/v1/ai-governance/compliance/frameworks',
    lifecycleSummary: (systemId: string) => `/api/v1/ai-governance/lifecycle/${systemId}/summary`,
    evidenceCollectV2: '/api/v1/ai-governance/evidence/collect-v2',
    evidenceV2: (systemId: string) => `/api/v1/ai-governance/evidence-v2/${systemId}`,
    evidenceSummary: (systemId: string) => `/api/v1/ai-governance/evidence/${systemId}/summary`,
    evidenceItem: (evidenceId: string) => `/api/v1/ai-governance/evidence-item/${evidenceId}`,
    evidenceItemLinks: (evidenceId: string) => `/api/v1/ai-governance/evidence-item/${evidenceId}/links`,
    evidenceItemLink: (evidenceId: string, linkId: string) => `/api/v1/ai-governance/evidence-item/${evidenceId}/links/${linkId}`,
    environmentalImpact: (orgId: string, systemId: string) =>
      `/api/v1/ai-governance/organizations/${orgId}/systems/${systemId}/environmental-impact`,
    remediation: '/api/v1/ai-governance/remediation',
    updateRemediation: (taskId: string) => `/api/v1/ai-governance/remediation/${encodeURIComponent(taskId)}`,
    approvalRequests: '/api/v1/ai-governance/approval-requests',
    approvalRequest: (requestId: string) => `/api/v1/ai-governance/approval-requests/${requestId}`,
    approvalDecision: (requestId: string) => `/api/v1/ai-governance/approval-requests/${requestId}/decision`,
    systemApproval: (systemId: string) => `/api/v1/ai-governance/approval/system/${systemId}`,
    systemApprovalRequest: (systemId: string) => `/api/v1/ai-governance/approval/system/${systemId}/request`,
    workspaces: '/api/v1/ai-governance/workspaces',
    systems: '/api/v1/ai-governance/systems',
    system: (systemId: string) => `/api/v1/ai-governance/systems/${systemId}`,
    applicabilitySuggest: '/api/v1/ai-governance/applicability/suggest',
    systemApplicability: (systemId: string) => `/api/v1/ai-governance/systems/${systemId}/applicability`,
    systemApplicabilityAcceptOverride: (systemId: string) => `/api/v1/ai-governance/systems/${systemId}/applicability/accept-override`,
    prohibitedPractices: '/api/v1/ai-governance/applicability/prohibited-practices',
    systemProhibitedScreen: (systemId: string) => `/api/v1/ai-governance/systems/${systemId}/prohibited-screen`,
    systemProhibitedScreenClear: (systemId: string) => `/api/v1/ai-governance/systems/${systemId}/prohibited-screen/clear`,
    generateReport: '/api/v1/ai-governance/reports/generate',
    listReports: '/api/v1/ai-governance/reports',
    report: (id: string) => `/api/v1/ai-governance/reports/${encodeURIComponent(id)}`,
    systemAssuranceDefinitions: '/api/v1/ai-governance/reports/system-assurance/definitions',
    systemAssuranceDefinition: (id: string) => `/api/v1/ai-governance/reports/system-assurance/definitions/${encodeURIComponent(id)}`,
    systemAssuranceVersions: (definitionId: string) => `/api/v1/ai-governance/reports/system-assurance/definitions/${encodeURIComponent(definitionId)}/versions`,
    systemAssuranceDeliveries: (reportId: string) => `/api/v1/ai-governance/reports/system-assurance/versions/${encodeURIComponent(reportId)}/deliveries`,
    retrySystemAssuranceDelivery: (deliveryId: string) => `/api/v1/ai-governance/reports/system-assurance/deliveries/${encodeURIComponent(deliveryId)}/retry`,
    systemAssuranceAuditorPack: (reportId: string) => `/api/v1/ai-governance/reports/system-assurance/versions/${encodeURIComponent(reportId)}/auditor-pack`,
    systemAssuranceSchedules: '/api/v1/ai-governance/reports/system-assurance/schedules',
    previewSystemAssuranceSchedule: '/api/v1/ai-governance/reports/system-assurance/schedules/preview',
    systemAssuranceSchedule: (definitionId: string) => `/api/v1/ai-governance/reports/system-assurance/schedules/${encodeURIComponent(definitionId)}`,
    systemAssuranceScheduleRuns: (definitionId: string) => `/api/v1/ai-governance/reports/system-assurance/schedules/${encodeURIComponent(definitionId)}/runs`,
    retrySystemAssuranceRun: (runId: string) => `/api/v1/ai-governance/reports/system-assurance/scheduled-runs/${encodeURIComponent(runId)}/retry`,
    reviewSystemAssuranceRun: (runId: string) => `/api/v1/ai-governance/reports/system-assurance/scheduled-runs/${encodeURIComponent(runId)}/review`,
    systemAssuranceReviewers: '/api/v1/ai-governance/reports/system-assurance/reviewers',
    systemAssuranceReviewAssignments: '/api/v1/ai-governance/reports/system-assurance/review-assignments',
    systemAssuranceScheduleReviewer: (definitionId: string) => `/api/v1/ai-governance/reports/system-assurance/schedules/${encodeURIComponent(definitionId)}/reviewer`,
    systemAssuranceRunReviewer: (runId: string) => `/api/v1/ai-governance/reports/system-assurance/scheduled-runs/${encodeURIComponent(runId)}/reviewer`,
    returnSystemAssuranceRun: (runId: string) => `/api/v1/ai-governance/reports/system-assurance/scheduled-runs/${encodeURIComponent(runId)}/return`,
    previewSystemAssurance: '/api/v1/ai-governance/reports/system-assurance/preview',
    approveSystemAssurance: (id: string) => `/api/v1/ai-governance/reports/system-assurance/${encodeURIComponent(id)}/approve`,
    exportReport: (id: string, format: 'pdf' | 'docx' | 'csv' | 'json') => `/api/v1/reports/snapshots/${encodeURIComponent(id)}/${format}`,
    reportOverview: '/api/v1/ai-governance/reports/overview',
    reportBriefing: '/api/v1/ai-governance/reports/briefing',
    roleReports: '/api/v1/ai-governance/reports/snapshots',
    assessRisks: '/api/v1/ai-governance/risks/assess',
    treatRisk: (riskId: string) => `/api/v1/ai-governance/risks/${encodeURIComponent(riskId)}`,
    riskAcceptance: (riskId: string, action: 'approve' | 'withdraw') => `/api/v1/ai-governance/risks/${encodeURIComponent(riskId)}/acceptance/${action}`,
    riskDashboard: '/api/v1/ai-governance/dashboard/risk',
    status: '/api/v1/ai-governance/status',
    // Model Inventory
    aiSystems: '/api/v1/ai-governance/systems',
    aiSystem: (systemId: string) => `/api/v1/ai-governance/systems/${systemId}`,
    aiSystemRisks: (systemId: string) => `/api/v1/ai-governance/dashboard/risk?system_id=${systemId}`,
    aiSystemApprovals: (systemId: string) => `/api/v1/ai-governance/systems/${systemId}/approvals`,
    frameworkAssignments: (orgId: string, systemId: string) =>
      `/api/v1/ai-governance/organizations/${orgId}/systems/${systemId}/framework-assignments`,
    frameworks: (orgId: string) =>
      `/api/v1/ai-governance/organizations/${orgId}/frameworks`,
    importFramework: (orgId: string) =>
      `/api/v1/ai-governance/organizations/${orgId}/frameworks/import`,
    frameworkVersions: (orgId: string, frameworkKey: string) =>
      `/api/v1/ai-governance/organizations/${orgId}/frameworks/${frameworkKey}/versions`,
    frameworkVersionControls: (orgId: string, versionId: string) =>
      `/api/v1/ai-governance/organizations/${orgId}/framework-versions/${versionId}/controls`,
    assignmentControls: (orgId: string, assignmentId: string) =>
      `/api/v1/ai-governance/organizations/${orgId}/framework-assignments/${assignmentId}/controls`,
    assignmentReadiness: (orgId: string, assignmentId: string) =>
      `/api/v1/ai-governance/organizations/${orgId}/framework-assignments/${assignmentId}/readiness`,
    controlAssessment: (orgId: string, assessmentId: string) =>
      `/api/v1/ai-governance/organizations/${orgId}/control-assessments/${assessmentId}`,
    evidenceRuns: (orgId: string, systemId: string) =>
      `/api/v1/ai-governance/organizations/${orgId}/systems/${systemId}/evidence-runs`,
    evaluationPlans: (orgId: string, systemId: string) =>
      `/api/v1/ai-governance/organizations/${orgId}/systems/${systemId}/evaluation-plans`,
    evaluationPlanActivation: (orgId: string, systemId: string, planId: string) =>
      `/api/v1/ai-governance/organizations/${orgId}/systems/${systemId}/evaluation-plans/${planId}/activate`,
    evaluationPlanPreflight: (orgId: string, systemId: string, planId: string) =>
      `/api/v1/ai-governance/organizations/${orgId}/systems/${systemId}/evaluation-plans/${planId}/preflight`,
    evaluationPlanRuns: (orgId: string, systemId: string, planId: string) =>
      `/api/v1/ai-governance/organizations/${orgId}/systems/${systemId}/evaluation-plans/${planId}/runs`,
    evaluationRuns: (orgId: string, systemId: string) =>
      `/api/v1/ai-governance/organizations/${orgId}/systems/${systemId}/evaluation-runs`,
    evaluationRun: (orgId: string, systemId: string, runId: string) =>
      `/api/v1/ai-governance/organizations/${orgId}/systems/${systemId}/evaluation-runs/${runId}`,
    evaluationRunPassportLink: (orgId: string, systemId: string, runId: string) =>
      `/api/v1/ai-governance/organizations/${orgId}/systems/${systemId}/evaluation-runs/${runId}/evidence-passport-link`,
    // The current GET workbench routes derive workspace from the server-owned
    // system binding. The client still keys and validates every response by
    // organization, workspace, and system before rendering it.
    evaluationV2Plans: (orgId: string, systemId: string) =>
      `/api/v1/ai-governance/organizations/${orgId}/systems/${systemId}/evaluation-v2/plans`,
    evaluationV2Plan: (orgId: string, systemId: string, planId: string) =>
      `/api/v1/ai-governance/organizations/${orgId}/systems/${systemId}/evaluation-v2/plans/${planId}`,
    evaluationV2PlanPreflight: (orgId: string, systemId: string, planId: string) =>
      `/api/v1/ai-governance/organizations/${encodeURIComponent(orgId)}/systems/${encodeURIComponent(systemId)}/evaluation-v2/plans/${encodeURIComponent(planId)}/preflight`,
    evaluationV2PlanRuns: (orgId: string, systemId: string, planId: string) =>
      `/api/v1/ai-governance/organizations/${orgId}/systems/${systemId}/evaluation-v2/plans/${planId}/runs`,
    evaluationV2SuiteVersions: (orgId: string) =>
      `/api/v1/ai-governance/organizations/${orgId}/evaluation-v2/suite-versions`,
    evaluationV2Runs: (orgId: string, systemId: string) =>
      `/api/v1/ai-governance/organizations/${orgId}/systems/${systemId}/evaluation-v2/runs`,
    evaluationV2Run: (orgId: string, systemId: string, runId: string) =>
      `/api/v1/ai-governance/organizations/${orgId}/systems/${systemId}/evaluation-v2/runs/${runId}`,
    evaluationV2RunJobs: (orgId: string, systemId: string, runId: string) =>
      `/api/v1/ai-governance/organizations/${orgId}/systems/${systemId}/evaluation-v2/runs/${runId}/jobs`,
    evaluationV2Cancellations: (orgId: string, workspaceId: string, systemId: string, runId: string) =>
      `/api/v1/ai-governance/organizations/${orgId}/workspaces/${workspaceId}/systems/${systemId}/evaluation-v2/runs/${runId}/cancellations`,
    evaluationV2TargetVersions: (orgId: string, systemId: string) =>
      `/api/v1/ai-governance/organizations/${orgId}/systems/${systemId}/evaluation-v2/target-versions`,
    evaluationV2Artifacts: (orgId: string) =>
      `/api/v1/ai-governance/organizations/${orgId}/evaluation-v2/artifacts`,
    evaluatorCatalogRegistrations: (orgId: string, { limit, offset }: { limit: number; offset: number }) =>
      `/api/v1/ai-governance/organizations/${orgId}/evaluation-v2/evaluator-catalog/registrations?limit=${limit}&offset=${offset}`,
    evidenceMappings: (orgId: string, evidenceId: string) =>
      `/api/v1/ai-governance/organizations/${orgId}/evidence/${evidenceId}/control-mappings`,
    reviewEvidenceMapping: (orgId: string, mappingId: string) =>
      `/api/v1/ai-governance/organizations/${orgId}/evidence-mappings/${mappingId}/review`,
    estateGates: '/api/v1/ai-governance/estate/gates',
    estateFrameworks: '/api/v1/ai-governance/estate/frameworks',
    estateFailedRuns: '/api/v1/ai-governance/estate/failed-runs',
    frameworkSystems: (frameworkKey: string) => `/api/v1/ai-governance/frameworks/${encodeURIComponent(frameworkKey)}/systems`,
  },

  // Datasets
  datasets: {
    list: '/api/v1/core/datasets',
    upload: '/api/v1/core/datasets',
  },

  // Monitoring
  monitoring: {
    metrics: '/api/v1/monitoring/metrics',
    alerts: '/api/v1/monitoring/alerts',
    health: '/api/v1/monitoring/health',
  },

  // MLOps Integration
  mlops: {
    status: '/api/v1/mlops/status',
    runUrl: (provider: string, runId: string) => `/api/v1/mlops/run-url/${provider}/${runId}`,
  },
  // Agentic packs
  packs: {
    catalogue: '/api/v1/packs/catalogue',
    list: '/api/v1/packs',
    install: (packId: string) => `/api/v1/packs/${encodeURIComponent(packId)}/install`,
    detail: (packId: string) => `/api/v1/packs/library/${encodeURIComponent(packId)}`,
    bundles: '/api/v1/packs/bundles',
    installBundle: (bundleId: string) => `/api/v1/packs/bundles/${encodeURIComponent(bundleId)}/install`,
    journeys: '/api/v1/packs/journeys',
    controls: '/api/v1/packs/controls',
    journey: (frameworkKey: string) => `/api/v1/packs/journeys/${encodeURIComponent(frameworkKey)}`,
    installFramework: (frameworkKey: string) => `/api/v1/packs/journeys/${encodeURIComponent(frameworkKey)}/install`,
    evaluations: '/api/v1/packs/evaluations',
    evaluation: (evaluationId: string) => `/api/v1/packs/evaluations/${encodeURIComponent(evaluationId)}`,
    evaluationEngine: (evaluationId: string) => `/api/v1/packs/evaluations/${encodeURIComponent(evaluationId)}/engine`,
    evaluationRuns: (evaluationId: string) => `/api/v1/packs/evaluations/${encodeURIComponent(evaluationId)}/runs`,
    evaluationRun: (runId: string) => `/api/v1/packs/evaluation-runs/${encodeURIComponent(runId)}`,
    evaluationJob: (jobId: string) => `/api/v1/packs/evaluation-jobs/${jobId}`,
    systemTarget: (systemId: string) => `/api/v1/packs/ai-systems/${systemId}/target`,
    systemTargetTest: (systemId: string) => `/api/v1/packs/ai-systems/${systemId}/target/test`,
    workflow: (workflowId: string) => `/api/v1/packs/workflows/${workflowId}`,
    workflowVersions: (workflowId: string) => `/api/v1/packs/workflows/${encodeURIComponent(workflowId)}/versions`,
    startRun: (workflowId: string) => `/api/v1/packs/workflows/${workflowId}/runs`,
    draft: (workflowId: string) => `/api/v1/packs/workflows/${workflowId}/draft`,
    publishDraft: (workflowId: string) => `/api/v1/packs/workflows/${workflowId}/draft/publish`,
    runs: '/api/v1/packs/runs',
    run: (runId: string) => `/api/v1/packs/runs/${runId}`,
    stepOutput: (runId: string, stepId: string) => `/api/v1/packs/runs/${runId}/steps/${stepId}/output`,
    decision: (runId: string) => `/api/v1/packs/runs/${runId}/decision`,
    stepDraft: (runId: string, stepId: string) => `/api/v1/packs/runs/${runId}/steps/${stepId}/draft`,
    agentStep: (runId: string, stepId: string) => `/api/v1/packs/runs/${runId}/steps/${stepId}/agent`,
    ask: '/api/v1/packs/ask',
    boards: '/api/v1/packs/boards',
    board: (id: string) => `/api/v1/packs/boards/${encodeURIComponent(id)}`,
    sharedViews: '/api/v1/packs/shared-views',
    sharedView: (id: string) => `/api/v1/packs/shared-views/${encodeURIComponent(id)}`,
    aiProviders: '/api/v1/packs/ai-providers',
    aiProvider: '/api/v1/packs/ai-provider',
    aiProviderTest: '/api/v1/packs/ai-provider/test',
    platformConnections: '/api/v1/packs/platform-connections',
    platformConnection: (platform: string) => `/api/v1/packs/platform-connections/${encodeURIComponent(platform)}`,
    platformConnectionTest: (platform: string) => `/api/v1/packs/platform-connections/${encodeURIComponent(platform)}/test`,
  },

  // Organizations (Multi-org support)
  organizations: {
    list: '/api/v1/organizations',
    get: (orgId: string) => `/api/v1/organizations/${orgId}`,
    create: '/api/v1/organizations',
    update: (orgId: string) => `/api/v1/organizations/${orgId}`,
    members: (orgId: string) => `/api/v1/organizations/${orgId}/members`,
    inviteMembers: (orgId: string) => `/api/v1/organizations/${orgId}/members/invite`,
  },

  // Invitations
  invitations: {
    getDetails: (token: string) => `/api/v1/organizations/invitations/${encodeURIComponent(token)}`,
    accept: (token: string) => `/api/v1/organizations/invitations/${encodeURIComponent(token)}/accept`,
  },
} as const
