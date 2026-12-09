# Route crosswalk

The first column lists the current URL. The last column gives the proposed navigation home or migration destination. The 75 page patterns comprise 65 dashboard pages, six identity pages, the root and three routes outside those layouts. A further 18 inbound paths redirect without a page file. Existing parameter names are preserved where records or selections depend on them. This inventory follows the checked-out Next.js page tree, application redirects and current navigation. It describes source behavior. [Page tree](../../../apps/frontend/src/app) · [Redirect configuration](../../../apps/frontend/next.config.js#L28) · [Navigation](../../../apps/frontend/src/astryx/nav.ts#L40)

## My work

| Current route | Current audience and behavior | Proposed home and handoff |
|---|---|---|
| `/dashboard` | Governance lead inspects estate-wide checks, requests and lifecycle counts. | My work becomes the signed-in landing. Keep the estate comparison and stage drilldown in AI systems. |
| `/needs-you` | Reviewer handles pending human decisions, sign-offs, alerts and acknowledgements. | My work → Decisions for me, open the originating request and record. |
| `/tasks` | Assignees complete work and managers review capacity. | My work → Assigned work, keep `?view=` and `?task=`. |

## AI systems

| Current route | Current audience and behavior | Proposed home and handoff |
|---|---|---|
| `/systems` | Portfolio owner explores source lanes, registered systems and retired files. | AI systems → Register, preserve `?stage=`. |
| `/model-inventory` | Inventory alias redirects to `/systems`. | Keep inbound alias. |
| `/discovery` | Analyst reviews coverage, merged candidates, sightings, flow and sources. | AI systems → Discovery, preserve `?view=`, `?show=`, `?c=` and the older waiting view. |
| `/integrations` | Connector list alias redirects to `/discovery`. | AI systems → Discovery, offer Sources as the setup entry. |
| `/discovery/connect` | Integration administrator configures a source and initiates its first read. | Discovery → Sources → Connect, preserve `?source=`. |
| `/shadow-ai` | Analyst investigates findings, approved tools, evidence coverage and laptops. | Discovery → Shadow AI, preserve `?view=` and selected finding or laptop `?f=`. |
| `/onboard` | Inventory steward registers a system or imports CSV rows. | Register → Add systems, retain `#import` and per-row results. |
| `/systems/[id]` | Owner or reviewer inspects gate, requirements, history and release actions. | System file, keep `?decide` and make tabs addressable. |
| `/systems/[id]/plan` | Owner compares system requirements against packs, then can install packs for the organization. | System file → Requirements → Plan, distinguish estate installations and local coverage. |
| `/systems/[id]/change` | Owner previews the checks a material change reopens. | System file → Actions → Record change, return to the same system. |
| `/systems/[id]/retire` | Owner confirms closing tasks, retention and replacement when applicable. | System file → Actions → Retire, retain successor and closure record. |
| `/monitoring` | Operator compares snapshots, cadence, drift and policy or watch findings. | AI systems → Monitoring, expose direct per-system snapshot actions. |
| `/alerts` | Operator reads open violations and follows the published policy. | Monitoring → Policy alerts, connect to acknowledgement and the affected system. |
| `/environment` | Owner or sustainability reviewer assesses impact and exports a system record. | AI systems → Environment, preserve `?system=` and assessment history. |
| `/autopilot` | System owner sets Off, Ask or Run per system and inspects activity. | System → Automation permissions. Authorised defaults live in Settings and attributed runs live in Run checks. |
| `/compliance-automation` | Active older screen requests schedules, triggers, violations and history. Some responses are unavailable. | AI systems → Monitoring for recurring checks, Findings for violations and Reports for report schedules and history. |

## Set requirements

| Current route | Current audience and behavior | Proposed home and handoff |
|---|---|---|
| `/plan` | Program owner coordinates organization-wide governance work. | Set requirements → Programme plan, keep assigned tasks connected to My work. |
| `/frameworks` | Governance lead chooses and reviews frameworks. | Set requirements → Frameworks. |
| `/frameworks/[key]` | Framework owner reviews requirements, scope and progress. | Framework detail, retain `?tab=` and existing `?view=` handoffs. |
| `/frameworks/[key]/[control]` | Control owner inspects the requirement and its evidence. | Requirement detail, preserve framework, control and optional `?system=`. |
| `/frameworks/[key]/scope` | Framework owner sorts systems into applicability scope. | Framework detail → Scope. |
| `/policies` | Policy owner finds or creates organization policies. | Set requirements → Policies. |
| `/policies/[id]` | Author and reviewer edit, publish, revise or acknowledge policy and rules. | Policy detail, retain version and review history. |
| `/compliance` | Active catalogue for framework journeys, workflow packs and installations. | Set requirements → Implementation library. Keep workflow definitions and pack installation discoverable. |
| `/compliance/journeys/[frameworkKey]` | Active framework journey detail shows requirements and available packs. | Framework detail → Coverage and packs, preserve framework key. |
| `/compliance/packs/[packId]` | Active workflow pack detail for reviewing contents and installing organisation-wide. | Implementation library → Workflow pack, retain the pack ID and show installation scope. |
| `/compliance-dashboard` | Assurance staff inspect system-scoped framework versions and assignments. | System → Requirements → Versioned assessment, reachable from the framework and carrying system and assignment IDs. |
| `/compliance/dashboard` | Redirects to `/compliance-dashboard`. | Keep alias through consolidation of framework administration. |
| `/compliance/workflows/[workflowId]` | Workflow owner inspects a definition, starts a run or opens editing. | Implementation library → Workflow definition. Run checks opens the associated execution, labelled by type. |
| `/compliance/workflows/[workflowId]/edit` | Workflow author edits and validates a draft. | Workflow definition → Edit revision, return to the same definition on save. |

## Run checks

| Current route | Current audience and behavior | Proposed home and handoff |
|---|---|---|
| `/evaluations` | Operator selects runnable evaluations for a chosen system. | Run checks → Evaluation catalogue, preserve `?system=`. |
| `/compliance/evaluations` | Catalogue list alias redirects to `/evaluations`. | Keep alias, continue serving detail URLs. |
| `/compliance/evaluations/[evaluationId]` | Active evaluation definition and execution setup. | Evaluation detail, preserve `?system=` and `?source=traces` when launched from a file. |
| `/runs` | Operator selects a workflow run, inspects progress or provides input. | Run checks → Workflow runs, preserve `?run=`. |
| `/compliance/runs` | List alias redirects to `/runs`. | Keep list alias. |
| `/compliance/runs/[runId]` | Active run workspace for inputs, agent steps, human decisions and ledger. | Workflow run detail, retain direct run ID and action history. |
| `/tests` | Assurance engineer selects versioned suites, activates a plan, performs preflight and prepares an evaluation run. | Run checks → Versioned plans, scoped to the system. Link prepared runs to typed history. |
| `/tests/[testId]` | Operator inspects a recorded evaluation run and its results. | Evaluation run detail, preserve test ID and evidence references. |
| `/assurance/evaluations/[runId]` | Read-only V2 trust panel, subject to two default-off UI flags and an exact organisation, workspace and system scope. | Matching V2 run → Evidence trust. Keep historical runs readable in their own record family. |
| `/agent-audits` | Agent-system owner connects supported Claude Managed Agents or uses an uploaded export for eligible checks. | Run checks → Evaluation catalogue → Agent checks. Connection administration stays in Settings. |

## Review & release

| Current route | Current audience and behavior | Proposed home and handoff |
|---|---|---|
| `/findings` | Risk owner reviews severity, remediation and retest guidance. | Review & release → Findings, preserve `?system=` and add finding-level links. |
| `/risks` | Risk list alias redirects to `/findings`. | Keep alias. |
| `/remediation` | Remediation alias redirects to `/findings`. The old form does not render. | Keep alias, map legacy risk identifiers to the matching finding where possible. |
| `/decisions` | Reviewer examines requests and signed decisions, then opens the system gate to decide. | Review & release → Decisions, preserve handoff to `/systems/[id]?decide`. |
| `/ai-governance` | Active assurance view joins system scope, control assessments, evidence and blockers. | System release review, preserve blocker and control detail in the system file. |

## Reports & evidence

| Current route | Current audience and behavior | Proposed home and handoff |
|---|---|---|
| `/reports` | Report reader chooses an audience lens or a system-specific view. | Reports & evidence → Reports, preserve `?role=` and `?system=`. |
| `/reports/system` | Assurance reviewer works on system report and evidence materials. | Reports → System report, retain `?mode=auditor` and selected system. |
| `/evidence` | Contributor records evidence and inspects existing material for a selected system or check. | Reports & evidence → Evidence, preserve system context, `?check=` and `?view=`. |
| `/auditor-packs` | Evidence custodian builds, verifies and shares packs. | Reports & evidence → Auditor packs, preserve `?framework=` preselection. |
| `/evidence/packs` | List alias redirects to `/auditor-packs`. | Keep list alias. |
| `/evidence/packs/[id]` | Active inspection pack detail. | Auditor packs → Pack detail, retain internal pack ID and its actions. |
| `/auditor-preview/[packId]` | Signed-in organization member previews the auditor portal outside the dashboard shell. | Auditor packs → Preview, preserve session boundary and pack ID. |
| `/verify/[packId]` | External recipient verifies or views the pack through the public portal. | External auditor portal, preserve `?t=` and explicit invalid-link handling. |
| `/internal-audit` | Audit manager creates a formal engagement. Participants select audits they can access. | Reports & evidence → Internal audits. |
| `/internal-audit/[id]` | Audit lead manages scope, area assignments and progress. | Internal audits → Engagement, retain audit ID. |
| `/internal-audit/[id]/areas/[areaId]` | Assigned auditor examines checks, records their grade and submits conclusions to the lead. | Engagement → Assigned area, keep both identifiers and link from My work. |
| `/internal-audit/[id]/records` | Authorised participant can inspect the working audit trace before issuance and the subsequent management review. | Engagement → Audit records. After issuance, also offer an issued-record handoff into Reports. |

## Utilities, settings and administration

| Current route | Current audience and behavior | Proposed home and handoff |
|---|---|---|
| `/ask` | Signed-in user asks estate questions with a configured provider. | Search and Ask, preview `?q=` before initiating a request. |
| `/settings` | Organization members and authorized administrators manage section-specific controls. | Organization settings, preserve `?section=` and platform-only section restrictions. |
| `/status` | Operator opens governance service status. The current data contract supplies no component probes. | Administration → Diagnostics, show returned status and timestamp. |
| `/live-notes` | Authenticated notes endpoint returns 501 pending organization scoping. | Withhold from navigation and explain availability on direct access. |
| `/admin/users` | Platform-admin-gated directory of up to 100 people from the caller’s organisation. | Platform administration → Organisation user directory. Preserve its scope and separate team membership. |
| `/admin/registrations` | Platform administrator reviews access requests. | Platform administration → Access requests, retain `?status=`, `?action=` and `?id=` handoffs. |
| `/admin/audit-log` | Organisation members can inspect and export organisation-scoped request events. The Settings audit log uses a different table and permission. | Settings → Request activity, with the current role boundary. Organisation changes remains separately restricted. |

## Entry, identity and external owner response

| Current route | Current audience and behavior | Proposed home and handoff |
|---|---|---|
| `/` | Redirects to `/dashboard`, where session checks apply. | Retain signed-in landing handoff to My work. |
| `/login` | Returning user authenticates and can resume a safe destination. | Identity → Sign in, preserve validated `?next=`. |
| `/callback` | Identity-provider return processes code, state and error parameters. | Preserve callback address and recovery route. |
| `/register` | Applicant requests access or follows invitation-aware registration. | Identity → Access request or invited registration, preserve `?invite=`. |
| `/invitations/[token]` | Invitee reviews and accepts an organization invitation. | External invitation flow, preserve the token across authentication. |
| `/forgot-password` | User requests password recovery. | Identity → Account recovery. |
| `/reset-password` | User sets a password from a reset or welcome link. | Identity → Set password, preserve `?token=` and `?welcome=`. |
| `/owner-check/[token]` | External owner answers a governance inquiry without a dashboard account. | External owner response, retain expiry and already-decided outcomes. |

## Redirect-only addresses

These configured source paths have no matching page file. The redirect targets describe current behavior. [Redirect definitions](../../../apps/frontend/next.config.js#L28)

| Source paths | Current target |
|---|---|
| `/audit-reports` | `/reports/system` |
| `/org-admin`, `/org-admin/members`, `/org-admin/roles`, `/admin/roles` | `/settings?section=team` |
| `/org-admin/audit-log` | `/settings?section=audit-log` |
| `/org-admin/settings` | `/settings` |
| `/remediation-wizard` | `/findings` |
| `/bias`, `/advanced-bias`, `/llm-judge`, `/llm-testing`, `/benchmarks`, `/fairness-documentation`, `/explainability-studio`, `/multimodal-bias` | `/evaluations` |
| `/ai-bom`, `/provenance` | `/systems` |

## Other product surfaces

| Surface | Ownership and handoff |
|---|---|
| Shell, session guard, organization and system selectors, search and shortcuts | Shared utilities. Preserve the selected organization and system across records, reports and action links. [Dashboard shell](../../../apps/frontend/src/astryx/AstryxShell.tsx) |
| Employee browser popup, in-page notice and desktop notifier | Employee transparency and notifications. Device setup belongs in Discovery or Shadow AI administration. The notifier documents unsigned development builds. [Browser extension](../../../apps/browser-extension/README.md) · [Desktop notifier](../../../apps/notifier/README.md) |
| SDK, CLI, MCP and evaluation runner | Developer and operator clients. Document authentication and organization scope, then link generated runs and evidence to the product. [SDK](../../../apps/sdk/README.md) · [CLI](../../../apps/cli/README.md) · [MCP](../../../apps/mcp/README.md) · [Evaluation runner](../../../apps/eval-runner/README.md) |
| Public website, documentation site and blog theme | Separate acquisition, documentation and publishing surfaces with their own navigation. [Website](../../../apps/website/README.md) · [Documentation](../../../apps/docs/README.md) · [Blog theme](../../../apps/blog-theme/README.md) |
| Backend APIs, frontend API handlers and ML workflows | Dependencies of product journeys. Validate scope, evidence availability and runtime state at their consumers. [Backend entrypoint](../../../apps/backend/api/main.py) · [Frontend API handlers](../../../apps/frontend/src/app/api) · [ML workflows](../../../apps/ml) |
