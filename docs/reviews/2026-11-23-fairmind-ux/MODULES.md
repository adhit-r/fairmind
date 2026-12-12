# Module-by-module audit

The headings follow the proposed navigation. Each entry names the current surface, the person and task, the problem or strength in the existing design, the proposed interaction and a testable outcome. Current experience is grounded in the linked source. The [blueprint](BLUEPRINT.md) identifies the steps also seen in the running product. The [crosswalk](ROUTES.md) maps every page and redirect.

**Friction ratings are design judgments.** Critical means a plausible task can misrepresent the system, evidence or assurance state. High means a material task loses context, repeats work or has an important dead end. Moderate means the task is available with avoidable discovery or interaction cost. Verification describes acceptance for the proposed redesign.

## My work

### Home and the estate board

**Current entry** `/dashboard` · **Friction** High · **Treatment** Split personal work from portfolio oversight

**Job and users.** A governance lead opens `/dashboard` to identify systems whose release decisions need attention.

**Current experience.** The board connects systems to checks and explains individual cells. Its evidence action opens the general evidence library even when the record ID is known. “Decide now” takes the reviewer to the general inbox. [Board actions](../../../apps/frontend/src/astryx/LiveBoard.tsx#L395)

**Redesign.** Put pending decisions first in My work. Keep the system-by-check matrix as an estate view, with labeled states, a selected cell inspector, and links to its evidence and release request.

**Verification.** Opening evidence from a populated cell identifies the same evidence record without a second search.

### Needs you and human reviews

**Current entry** `/needs-you` · **Friction** High · **Treatment** Merge the entry with My work

**Job and users.** Reviewers find approvals, acknowledgement requests, alerts, tier changes and other decisions that need a person.

**Current experience.** The queue draws from several feeds, mixing personally assigned work with work any eligible reviewer can take. A partial feed failure or an empty filter can still end in an all-clear sentence. [Review sources](../../../apps/frontend/src/astryx/data/needsYou.tsx#L68) · [Inbox states](../../../apps/frontend/src/app/(dashboard)/needs-you/page.tsx#L91)

**Redesign.** In My work, distinguish Assigned to me from Available to review. Lead each item with the decision, system, due date and reason it is waiting. Open the exact record and restore queue position on return.

**Verification.** When one feed fails, usable items remain available and the page names the missing source. A filtered empty view offers to change filters.

### Tasks and team workload

**Current entry** `/tasks` · **Friction** Moderate · **Treatment** Keep assigned work and team workload

**Job and users.** An assignee completes work and discusses it with the owner. A team lead redistributes overdue tasks.

**Current experience.** Mine, Team and Done views, a task panel, comments and due-date workload bars already support this job. The subject link can point to a general system file or an empty anchor when no system is attached. [Workload and subject](../../../apps/frontend/src/app/(dashboard)/tasks/page.tsx#L97) · [Task detail](../../../apps/frontend/src/app/(dashboard)/tasks/page.tsx#L205)

**Redesign.** Keep an addressable assigned-work view and team workload breakdown. Display the originating finding, requirement or policy and the owner before comments. Keep a task’s completion separate from the outcome of an approval.

**Verification.** Open a task for a finding from Team, reach the same finding, return with the filter intact, and see the task’s own completion state.

## AI systems

### AI systems register

**Current entry** `/systems` · `/model-inventory` · **Friction** High · **Treatment** Make the register the default inventory

**Job and users.** A portfolio owner finds a registered system, its owner and its release state in `/systems`. The `/model-inventory` alias resolves here.

**Current experience.** Source lanes mix unregistered sightings, registered systems and approved systems. Clicking a system opens a drawer before its file. A sighting can be promoted directly, independently of Discovery’s candidate review. [Register actions](../../../apps/frontend/src/app/(dashboard)/systems/page.tsx#L146) · [Inventory alias](../../../apps/frontend/next.config.js#L42)

**Redesign.** Show owner, risk, lifecycle, verdict and next action in a searchable register. Open the file from its name. Keep source lanes as an optional view and route sightings to their candidate review.

**Verification.** Opening the same candidate from inventory or Discovery leads to the same review decision.

### Discovery and candidate review

**Current entry** `/discovery` · **Friction** High · **Treatment** Promote candidate review

**Job and users.** An inventory analyst opens `/discovery` to decide whether sightings describe a system that belongs in the register.

**Current experience.** Overview presents coverage, flow and a waiting list. Found repeats the queue and opens an evidence panel. The header counts individual sightings and candidates awaiting a decision. One candidate may combine several sightings. [Discovery views](../../../apps/frontend/src/app/(dashboard)/discovery/page.tsx#L349) · [Candidate review](../../../apps/frontend/src/astryx/DiscoveryReview.tsx#L426)

**Redesign.** Open the waiting queue when decisions exist. Pair the selected candidate with its source sightings, suggested owner and decision. Retain merge, split, owner inquiry and decision history. Put connector flow behind Sources.

**Verification.** A reviewer can explain which sightings led to a registration and find the resulting system.

### Source connections

**Current entry** `/discovery/connect` · `/integrations` · **Friction** High · **Treatment** Keep setup and name first-read outcomes

**Job and users.** An authorized integration administrator uses `/discovery/connect` to connect, preview and schedule a source. The old `/integrations` address redirects to Discovery.

**Current experience.** The catalog supports provider and plan selection. After creating a connection, a failed first sync can still send the administrator to Sources without an immediate failure message. [Connection and first read](../../../apps/frontend/src/app/(dashboard)/discovery/connect/page.tsx#L328) · [Route alias](../../../apps/frontend/next.config.js#L41)

**Redesign.** Keep provider access details and preview in the setup flow. Show whether the connection was saved, when the first read finished, what it found and how to retry. Mark unsupported plans and centrally deployed sources explicitly.

**Verification.** A failed first read names the saved connection and offers a retry on that connection.

### Shadow AI and employee devices

**Current entry** `/shadow-ai` · browser extension · desktop notifier · **Friction** High · **Treatment** Separate investigation from device administration

**Job and users.** A governance or IT analyst investigates unapproved use in `/shadow-ai`. Employees use the browser popup or desktop notifier to understand observations concerning them.

**Current experience.** Open findings appear below coverage, a team-by-tool map and story cards. Six tabs mix investigation, policy and deployment. The notifier setup explicitly labels its release as testing. [Findings layout](../../../apps/frontend/src/app/(dashboard)/shadow-ai/page.tsx#L1407) · [Notifier deployment state](../../../apps/frontend/src/app/(dashboard)/shadow-ai/page.tsx#L1114)

**Redesign.** Lead with findings and a source-evidence inspector. Show covered, unknown and observed signals separately. Keep enrollment with source administration. Preserve employee-facing explanations of what was checked and sent.

**Verification.** An analyst can distinguish missing device coverage from evidence of personal-account use before contacting someone.

### External owner response

**Current entry** `/owner-check/[token]` · **Friction** Moderate · **Treatment** Preserve the scoped external task

**Job and users.** An identified business owner confirms whether an observed tool is theirs and explains what it does, usually without a dashboard account.

**Current experience.** Discovery can issue a time-limited owner link. The public form distinguishes open, expired, already decided and saved responses. A link recipient lacks the internal analyst’s context. [Owner request](../../../apps/frontend/src/astryx/DiscoveryReview.tsx#L311) · [Public response states](../../../apps/frontend/src/app/owner-check/[token]/page.tsx#L144)

**Redesign.** Keep the external task compact. Lead with who asked, the named candidate, what an answer affects and when it is due. Have the response update the analyst’s candidate timeline.

**Verification.** An expired request offers a safe route back to the requester. A submitted response is distinguishable from the analyst’s later registration decision.

### Register a system

**Current entry** `/onboard` · **Friction** Moderate · **Treatment** Keep single and bulk registration

**Job and users.** An inventory steward uses `/onboard` to register one system or import a batch from CSV.

**Current experience.** A single registration creates a workspace and system before confirming tier and rules. A failed confirmation can resume on the created system. CSV has a separate form farther down the page. A large-screen illustration depicts an accepted plan. [Registration recovery](../../../apps/frontend/src/app/(dashboard)/onboard/page.tsx#L45) · [Import and illustration](../../../apps/frontend/src/app/(dashboard)/onboard/page.tsx#L177)

**Redesign.** Start with Single system or CSV. Reserve the side panel for real validation, row outcomes and next actions. Return Cancel to the register.

**Verification.** Retrying a tier-confirmation failure preserves the original system ID and opens its file.

### System file, requirements and record

**Current entry** `/systems/[id]` · **Friction** High · **Treatment** Make the system record the decision workspace

**Job and users.** Owners and release reviewers use `/systems/[id]` to understand a verdict, complete the next check and inspect the release record.

**Current experience.** The file places many peer actions below the gate. Requirements and Record are locally selected tabs. The no-framework message directs people to a Journey tab absent from the file. [System actions](../../../apps/frontend/src/app/(dashboard)/systems/[id]/page.tsx#L550) · [Requirements guidance](../../../apps/frontend/src/app/(dashboard)/systems/[id]/RequirementsTab.tsx#L77)

**Redesign.** Lead with verdict, blocker, owner and next permitted action. Give each tab a shareable address. Keep the requirement evidence matrix and a chronological record of requests, decisions and seals.

**Verification.** A shared Requirements link restores the correct system tab and offers tier confirmation when needed.

### System assurance plan

**Current entry** `/systems/[id]/plan` · **Friction** High · **Treatment** Clarify projection, persistence and installation scope

**Job and users.** A governance owner uses `/systems/[id]/plan` to choose packs that may address a system’s confirmed requirements.

**Current experience.** Recommended packs and coverage respond to selection. Installation applies to the organization, as the action already states. Saving a plan for this system is marked Coming soon. [Install scope](../../../apps/frontend/src/app/(dashboard)/systems/[id]/plan/page.tsx#L144) · [Plan persistence](../../../apps/frontend/src/app/(dashboard)/systems/[id]/plan/page.tsx#L186)

**Redesign.** Place the plan under the system’s requirements. Pair selected packs with projected clause coverage and identify existing evidence separately. Preserve the organization-wide install wording and report which installations succeeded.

**Verification.** After installation, a reviewer can distinguish newly available workflows from requirements that still need evidence.

### Internal evidence attestation

**Current entry** System file → Attest · **Friction** Moderate · **Treatment** Keep manual evidence explicitly labelled

**Job and users.** A system owner supplies a statement and an optional reference when first-hand measurement is unavailable.

**Current experience.** The system-file attestation panel records the claimed statement in a manual evidence band. The separate external owner enquiry answers a different question. [Attestation panel](../../../apps/frontend/src/app/(dashboard)/systems/[id]/AttestPanel.tsx#L18)

**Redesign.** Offer Record attestation from the named system and check. Show who said what, when and with what reference. Use a labelled attestation marker in coverage views and keep any later measurement alongside it.

**Verification.** A reviewer can distinguish a statement from a measured result and can open the correct source from both the system and framework cell.

### System change review

**Current entry** `/systems/[id]/change` · **Friction** Moderate · **Treatment** Keep as a system action

**Job and users.** A system owner records a change and needs to know which checks require new evidence.

**Current experience.** The form already previews which checks reopen when the user selects affected parts. It is reached from a system file with many competing actions. [Impact preview](../../../apps/frontend/src/app/(dashboard)/systems/[id]/change/page.tsx#L79)

**Redesign.** Keep this focused flow under the system’s lifecycle actions. Put old and proposed version side by side. Show affected checks, existing evidence and required retests before confirmation. Link each new task to the change.

**Verification.** An owner previews the impact before recording a change and can later identify which retest belongs to that version.

### System retirement

**Current entry** `/systems/[id]/retire` · **Friction** Moderate · **Treatment** Keep as a system action

**Job and users.** A system owner closes the lifecycle, identifies any successor and preserves required assurance records.

**Current experience.** The retirement flow distinguishes FairMind tasks from human confirmations. It collects last use, evidence retention and replacement when applicable. Its controls deserve a dedicated destination inside the system. [Retirement requirements](../../../apps/frontend/src/app/(dashboard)/systems/[id]/retire/page.tsx#L63) · [Closing checklist](../../../apps/frontend/src/app/(dashboard)/systems/[id]/retire/page.tsx#L128)

**Redesign.** Keep the closing checklist and explicit sign-off. Show blockers by responsible party, then a dated retirement receipt. Keep the successor, retained evidence and last decision reachable from the retired register.

**Verification.** A replacement case cannot close without a successor. The read-only retired file exposes the closure and retention terms.

### Monitoring and drift

**Current entry** `/monitoring` · **Friction** High · **Treatment** Rebuild around baseline and coverage

**Job and users.** A system owner or operator needs to know which system has drifted and which systems lack a current baseline.

**Current experience.** A snapshot panel and watch findings expose baseline, drift and cadence. The population can exclude registered systems without a monitoring gate. The empty view can then report no registered systems. Upload leads to a general system file. [Monitoring rows and empty states](../../../apps/frontend/src/app/(dashboard)/monitoring/page.tsx#L92) · [Snapshot action](../../../apps/frontend/src/app/(dashboard)/monitoring/page.tsx#L168)

**Redesign.** Start with monitored, overdue, no baseline and unavailable groups covering the full register. In a selected system show sampled time, unit, version and baseline, then a comparable trend and direct snapshot action.

**Verification.** A registered system without a gate appears as unassessed. A user can distinguish absent data from a stable measurement and open its snapshot workflow.

### Policy alerts

**Current entry** `/alerts` · **Friction** High · **Treatment** Consolidate alert acknowledgement

**Job and users.** An operator wants to determine which published rule fired, which system it affects and who must acknowledge it.

**Current experience.** The alert list links to a policy. The acknowledgement is elsewhere in Needs you. An error can coexist with a claim of no open alerts. [Alert states](../../../apps/frontend/src/app/(dashboard)/alerts/page.tsx#L30) · [Acknowledgement entry](../../../apps/frontend/src/astryx/data/needsYou.tsx#L94)

**Redesign.** Keep alerts as a Monitoring view with rule, system, age, severity and acknowledgement in the same inspector. Link a confirmed issue to the finding, and mirror only actionable items into My work.

**Verification.** A reviewer can acknowledge one alert and reopen the affected rule. A failed read offers retry and time of last successful read when known.

### Environmental assessments

**Current entry** `/environment` · **Friction** High · **Treatment** Keep observable coverage and comparable units

**Job and users.** System owners and sustainability reviewers use `/environment` to assess energy and emissions, inspect history and export reporting evidence.

**Current experience.** Systems without a gate record disappear from the list. The page distinguishes impact confidence and optional release-gate inclusion. Assessment inputs support multiple phases and denominators. [System inclusion](../../../apps/frontend/src/app/(dashboard)/environment/page.tsx#L172) · [Assessment units](../../../apps/frontend/src/astryx/EnvAssessForm.tsx#L12)

**Redesign.** Offer assessment from the system file and an estate comparison under AI systems. Show method, phase, period, unit, confidence and gate inclusion alongside results. Compare like measures and retain unassessed inventory rows.

**Verification.** A registered system lacking a gate record is available for assessment and shows its gate status as unknown.

### Set and supervise automation permissions

**Current entry** `/autopilot` · **Friction** High · **Treatment** Move permissions into the system file

**Job and users.** A system owner chooses what an agent may do and identifies which person must handle its next approval.

**Current experience.** Autopilot offers per-system modes and next steps. Its “Agent runs” section selects workflow runs by status alone. The interface even describes human-started workflows in the empty state. This weakens attribution when investigating delegated work. [Mode controls](../../../apps/frontend/src/app/(dashboard)/autopilot/page.tsx#L28) · [Run selection](../../../apps/frontend/src/app/(dashboard)/autopilot/page.tsx#L72)

**Redesign.** Put per-system permissions in the system record and organisation defaults in Settings. Show initiator, action, current permission boundary and next human reviewer together in typed run history.

**Verification.** A reviewer can distinguish agent-initiated and human-initiated runs, and identify the effective permission mode for each system.

### Schedule compliance checks and investigate failures

**Current entry** `/compliance-automation` · **Friction** Critical · **Treatment** Distribute schedules, violations and reports by task

**Job and users.** Operations staff schedule recurring checks and need to know when a failed collection leaves coverage unknown.

**Current experience.** Compliance Automation can create schedules and trigger checks. An unsuccessful violations response can fall through to an empty list displayed as “Your systems are in compliance.” Remediation is marked Coming soon. [Scheduling and triggers](../../../apps/frontend/src/app/(dashboard)/compliance-automation/page.tsx#L250) · [Violations response and empty state](../../../apps/frontend/src/app/(dashboard)/compliance-automation/page.tsx#L365)

**Redesign.** Move schedules into Monitoring under AI systems. Show the last successful collection, covered systems and next run. Route observed violations to Findings and generated reports to Reports & evidence.

**Verification.** A failed response offers retry. A successful empty response identifies the checked scope and time window.

## Set requirements

### Select frameworks and confirm their scope

**Current entry** `/frameworks` · `/frameworks/[key]/scope` · **Friction** Moderate · **Treatment** Keep scope review

**Job and users.** A compliance lead decides which frameworks to follow. System owners resolve cases where applicability is uncertain.

**Current experience.** The catalogue groups followed, suggested and available frameworks. Scope review already presents a system, a proposed verdict, rationale and evidence, with options to confirm, change or ask an owner. Its empty state sends reviewers back to start sorting. [Framework catalogue](../../../apps/frontend/src/app/(dashboard)/frameworks/page.tsx#L108) · [Scope review](../../../apps/frontend/src/app/(dashboard)/frameworks/[key]/scope/page.tsx#L46)

**Redesign.** Keep Frameworks under Set requirements. After following a framework, offer “Review scope” directly. Prioritise unresolved systems and show recommendation, source and confirmed decision side by side.

**Verification.** A reviewer can select a framework, resolve one disputed system with a reason and identify the next unconfirmed system.

### Trace a requirement to its system and proof

**Current entry** `/frameworks/[key]` · `/frameworks/[key]/[control]` · **Friction** Critical · **Treatment** Replace overlapping lists with scoped drill-through

**Job and users.** A control owner investigates a failing or stale requirement and gives its owner enough evidence to act.

**Current experience.** Framework detail offers Requirements, All requirements, Systems, Audit and a separate matrix. The requirement trace defaults an absent or unmatched system identifier to the first system in scope. A portfolio drill can therefore open a different scope silently. [Framework views](../../../apps/frontend/src/app/(dashboard)/frameworks/[key]/page.tsx#L170) · [System selection in the trace](../../../apps/frontend/src/app/(dashboard)/frameworks/[key]/[control]/page.tsx#L54)

**Redesign.** Use a requirements-by-system matrix. Selecting a cell opens the requirement, decision, source and next action for that system. An unscoped link opens the estate summary.

**Verification.** After refresh, a selected cell retains both identifiers. An unknown system yields an explicit scope message.

### Assess a system against a framework version

**Current entry** `/compliance-dashboard` · `/compliance/dashboard` · `/ai-governance` · **Friction** High · **Treatment** Move versioned assessments into system requirements

**Job and users.** System owners maintain versioned assessments. Release reviewers decide whether blockers prevent a system from proceeding.

**Current experience.** Frameworks & Controls activates versions and edits assessments. AI Governance Assurance combines framework readiness, approval and environmental review. Both use an ambient selected system. Editing is restricted to an organisation owner, admin or holder of the model-write permission. [Version and assessment workbench](../../../apps/frontend/src/app/(dashboard)/compliance-dashboard/page.tsx#L236) · [Assurance permissions and scope](../../../apps/frontend/src/app/(dashboard)/ai-governance/page.tsx#L44)

**Redesign.** Put version assignment and assessments in AI systems → system → Requirements. Surface affected release decisions under Review & release, with the framework version visible.

**Verification.** A reviewer can trace a blocker to the exact system and version. A read-only reviewer sees the same evidence and permission state.

### Build the governance programme

**Current entry** `/plan` · **Friction** Moderate · **Treatment** Distinguish programme and system planning

**Job and users.** A governance lead selects the organisation’s controls, assigns work and tells leadership what has supporting evidence.

**Current experience.** Discovery questions generate a board. Its lanes distinguish attested and proven controls. Opening a card reveals the owner, dependencies, workflow and evidence reference. A second “Plan” inside a system instead selects implementation packs. [Programme board](../../../apps/frontend/src/app/(dashboard)/plan/page.tsx#L260) · [System coverage planner](../../../apps/frontend/src/app/(dashboard)/systems/[id]/plan/page.tsx#L157)

**Redesign.** Keep Programme plan under Set requirements. Give each card an owner, next action and dependency. Name the system view “Plan coverage” and show which requirements each proposed pack would cover.

**Verification.** A lead can assign a control, open its workflow and distinguish projected coverage from proof already collected.

### Publish policies and resolve exceptions

**Current entry** `/policies` · `/policies/[id]` · **Friction** Moderate · **Treatment** Reorder around version and next decision

**Job and users.** Policy authors publish rules, staff acknowledge versions and release reviewers resolve blocking rule failures.

**Current experience.** The policy landing prioritises agent drafting and global enforcement. Its detail combines lifecycle actions, the document, rules, per-system results, distribution and published versions. A rule failure identifies the system and outcome. [Policy landing](../../../apps/frontend/src/app/(dashboard)/policies/page.tsx#L135) · [Rule results](../../../apps/frontend/src/app/(dashboard)/policies/[id]/page.tsx#L277)

**Redesign.** Keep Policies under Set requirements. Show version, owner and next approval first. Put acknowledgements in My work and link each failing rule to its affected system and decision. Group technical rule editing separately from the reading copy.

**Verification.** A reader can acknowledge the current version and a reviewer can identify which published rule blocks a named system.

### Select an implementation pack for a gap

**Current entry** `/compliance` · `/compliance/journeys/[frameworkKey]` · `/compliance/packs/[packId]` · **Friction** High · **Treatment** Merge competing front doors and keep installation

**Job and users.** A programme lead selects reusable controls, workflows and checks for an uncovered requirement.

**Current experience.** The secondary compliance hub also calls itself Frameworks. It offers installation bundles and workflows, while a framework journey shows how each pack changes coverage. Pack details list patterns and evaluations. The term “pack” also appears in auditor-facing evidence exports. [Implementation catalogue](../../../apps/frontend/src/app/(dashboard)/compliance/page.tsx#L331) · [Incremental coverage](../../../apps/frontend/src/app/(dashboard)/compliance/journeys/[frameworkKey]/page.tsx#L200)

**Redesign.** Place an Implementation library under Set requirements. From a requirement, compare added coverage, overlap and enabled workflows. Call the installable object a workflow pack. Put waiting decisions in My work.

**Verification.** A lead can compare two packs, identify overlapping coverage and tell what installation changes before confirming.

### Inspect a workflow and publish a revision

**Current entry** `/compliance/workflows/[workflowId]` · `/compliance/workflows/[workflowId]/edit` · **Friction** High · **Treatment** Keep workflow authoring in the implementation library

**Job and users.** A workflow author defines steps and approval branches. An operator needs to know which revision will run on which system.

**Current experience.** Workflow detail overlays the latest run on its graph. Starting uses the ambient system. Editing creates a draft with publish validation. The editor accepts system names as comma-separated text and branch targets as selections. [Run and draft actions](../../../apps/frontend/src/app/(dashboard)/compliance/workflows/[workflowId]/page.tsx#L39) · [Step and branch editor](../../../apps/frontend/src/app/(dashboard)/compliance/workflows/[workflowId]/edit/page.tsx#L306)

**Redesign.** Keep authoring inside the Implementation library. Pair the branch diagram with an ordered keyboard-accessible step list, system picker and publish summary. Display destination system and published version at launch.

**Verification.** An author can correct an invalid branch and predict which revision a new run will use.

## Run checks

### Find the right evaluation for a system

**Current entry** `/evaluations` · `/compliance/evaluations` · **Friction** High · **Treatment** Keep catalogue and repair named-check links

**Job and users.** An evaluator selects an applicable check and learns what input and proof it requires.

**Current experience.** The catalogue defaults to runnable engines and offers filters and a detail drawer. System-specific rows open directly. Framework journeys link named checks to a legacy index fragment. The current catalogue reads the system query and initialises check selection separately, so that named check can be lost. [Journey link](../../../apps/frontend/src/app/(dashboard)/compliance/journeys/[frameworkKey]/page.tsx#L350) · [Catalogue selection](../../../apps/frontend/src/app/(dashboard)/evaluations/page.tsx#L168)

**Redesign.** Put the catalogue in Run checks. Preserve check and system in direct links. Prioritise missing or failed checks for the selected system.

**Verification.** Opening a named check from a framework, workflow or pack lands on that exact check and preserves the originating system.

### Execute a check and interpret the result

**Current entry** `/compliance/evaluations/[evaluationId]` · **Friction** High · **Treatment** Simplify setup and interpretation

**Job and users.** An evaluator chooses an execution method. A reviewer needs the measured value, threshold and source before trusting the outcome.

**Current experience.** The check workbench supports engine-dependent inputs and methods, setup checks and recorded results. Its side panel separates the pass threshold, mapped requirements and evidence classification. Multiple methods and metadata cards compete with the next required input. [Execution methods](../../../apps/frontend/src/app/(dashboard)/compliance/evaluations/[evaluationId]/page.tsx#L722) · [Threshold and evidence classification](../../../apps/frontend/src/app/(dashboard)/compliance/evaluations/[evaluationId]/page.tsx#L763)

**Redesign.** Present system and method first, followed by unmet prerequisites and one run action. Show measured values against the threshold with units, sample size when available, and a link to evidence.

**Verification.** A reviewer can explain a failed result and distinguish observed evidence from a model judgment.

### Prepare and inspect a versioned evaluation run

**Current entry** `/tests` · `/tests/[testId]` · **Friction** High · **Treatment** Name versioned plans and evidence runs

**Job and users.** An assurance engineer versions a test plan, checks execution readiness and inspects its evidence run.

**Current experience.** The separate Tests workspace requires versioned suite references, activation and preflight. It distinguishes preparation permission from execution availability. Run detail contains component and risk verdicts, evidence-passport linkage and execution failures. [Plan and preflight](../../../apps/frontend/src/app/(dashboard)/tests/page.tsx#L539) · [Run verdicts and passport](../../../apps/frontend/src/app/(dashboard)/tests/[testId]/page.tsx#L213)

**Redesign.** Place Versioned plans under Run checks, scoped to the system. Offer a suite picker, keep delivery and execution status explicit and show verdicts by component and risk dimension.

**Verification.** Users can identify a prepared but unexecuted run and reopen its exact plan and evidence from a shared link.

### Inspect a V2 evidence record

**Current entry** `/assurance/evaluations/[runId]` · **Friction** Moderate · **Treatment** Keep the gated provenance detail

**Job and users.** An assurance reviewer checks whether the V2 evidence for one run is available and matched to the intended organisation, workspace and system.

**Current experience.** The V2 trust panel requires two frontend flags, scope identifiers and a validated run response. Disabled screens expose environment-variable instructions. Access errors and missing evidence have dedicated states. [Scope and feature gates](../../../apps/frontend/src/app/(dashboard)/assurance/evaluations/[runId]/page.tsx#L34) · [Result rendering](../../../apps/frontend/src/app/(dashboard)/assurance/evaluations/[runId]/page.tsx#L193)

**Redesign.** Open the trust panel from its matching run in typed history. Show recorded provenance and scope together. Give operators a plain-language availability message and administrators a settings reference.

**Verification.** A disabled, denied or wrong-scope request cannot display historical results as V2 evidence.

### Resolve a waiting workflow run

**Current entry** `/runs` · `/compliance/runs` · `/compliance/runs/[runId]` · **Friction** High · **Treatment** Unify workflow-run review

**Job and users.** Operators supply a missing output. Designated reviewers make an approval decision from the same run record.

**Current experience.** The Runs inbox and full workflow-run page both accept decisions and outputs. The full detail also presents approver, gate conditions and separation of duties. Someone acting from the inbox can see less decision context. [Inbox decision](../../../apps/frontend/src/app/(dashboard)/runs/page.tsx#L124) · [Full gate conditions](../../../apps/frontend/src/app/(dashboard)/compliance/runs/[runId]/page.tsx#L268)

**Redesign.** Under Run checks, label history by run type and use one workflow-run detail. Place the held step, actor, required proof and authorised action together. Route waiting assignments into My work.

**Verification.** Inbox and history links open identical decision context and lead back to the same ledger event.

### Check an agent’s configuration

**Current entry** `/agent-audits` · **Friction** Moderate · **Treatment** Nest as agent checks

**Job and users.** An agent-system owner checks tools, memory, sessions and network reach using a connected platform or an uploaded export.

**Current experience.** Agent audits puts credential setup above its check list. The page identifies Claude Managed Agents as its supported platform. Checks ultimately open the shared evaluation workbench, while result rows show outcomes per system. [Connection controls](../../../apps/frontend/src/app/(dashboard)/agent-audits/page.tsx#L94) · [Checks and supported inputs](../../../apps/frontend/src/app/(dashboard)/agent-audits/page.tsx#L145)

**Redesign.** Group Agent checks within the evaluation catalogue. Show system, supported methods and connection state on the check. Keep credential management in Settings → Connections with a scoped return link.

**Verification.** A disconnected user can find the export path. A connected user reaches the same check for the selected system.

## Review & release

### Findings and remediation

**Current entry** `/findings` · `/risks` · `/remediation` · **Friction** High · **Treatment** Keep treatment and retest with the finding

**Job and users.** Risk owners triage findings, assign fixes and verify closure in `/findings`. Older `/risks`, `/remediation` and `/remediation-wizard` addresses resolve here.

**Current experience.** The detail panel shows severity, source, suggested fix and remediation tasks. Retest opens the general system file, leaving the user to find the originating check. [Finding and retest](../../../apps/frontend/src/app/(dashboard)/findings/page.tsx#L229) · [Route aliases](../../../apps/frontend/next.config.js#L43)

**Redesign.** Keep findings under Review & release. Show the triggering result, accountable owner, linked fix and next retest in sequence. Return from a retest to its finding with the new evidence.

**Verification.** Completing a remediation task and obtaining a passing retest remain distinguishable events on the finding.

### Release decisions

**Current entry** `/decisions` · **Friction** High · **Treatment** Unify request review, preserve system history

**Job and users.** Release reviewers use `/decisions` to find pending requests. Auditors inspect approvals, rejections and seals.

**Current experience.** A status-filtered list opens a request drawer. Pending decisions lead to the system gate. The drawer shows decisions on the selected request and a further list of seals for the entire system. [Review action](../../../apps/frontend/src/app/(dashboard)/decisions/page.tsx#L90) · [System seals](../../../apps/frontend/src/app/(dashboard)/decisions/page.tsx#L116)

**Redesign.** In Review & release, arrange the request, gate at decision time, reviewer, conditions and matching seal in sequence. Group other system decisions under history and retain integrity verification.

**Verification.** Given two requests for one system, a reviewer can identify which evidence and seal belong to each request.

## Reports & evidence

### Reports hub

**Current entry** `/reports` · **Friction** High · **Treatment** Replace audience-first entry with the reporting workspace

**Job and users.** Executives, compliance leads, engineers, auditors and risk owners need a dated account of the evidence relevant to a decision.

**Current experience.** Members can change audience and system scope. “Download report” opens an approval drawer. Sealing requires organization write permission and rebuilds the report from live data. Recent reports filter by audience across the organization.

**Redesign.** Call the action “Prepare report.” Show scope, evidence cutoff and approval authority before sealing. Give readers access to existing exports.

**Verification.** Change an underlying record after preview. Require a refreshed review before approval. Filter history to one system and confirm its scope in the downloaded document.

[Reports hub](<../../../apps/frontend/src/app/(dashboard)/reports/page.tsx#L92>) · [Approval and history](../../../apps/backend/src/api/routers/ai_governance.py#L3300)

### System assurance reports

**Current entry** `/reports/system` · **Friction** High · **Treatment** Unify discovery and history

**Job and users.** A system owner prepares a framework-specific assurance summary. A reviewer reads the evidence, decisions and limitations for that assignment.

**Current experience.** The page shows framework version, evidence period and open findings. The studio generates historical snapshots for PDF, DOCX or JSON. Its request passes the framework label without pinning the assignment ID or version. The report API records dates while retrieving evidence by system. These snapshots carry no role-report approval metadata.

**Redesign.** List this report in Reports & evidence and link back to the system assignment. Distinguish the period covered by available evidence from a user-selected reporting window.

**Verification.** Verify two assignments with the same label remain distinguishable after export. Historical generated snapshots keep their original status and new approved versions pin the exact assignment and evidence cutoff.

[System assurance view](<../../../apps/frontend/src/app/(dashboard)/reports/system/page.tsx#L82>) · [Snapshot query](../../../apps/backend/src/api/routers/ai_governance.py#L3061)

### Evidence library and mapping review

**Current entry** `/evidence` · **Friction** Critical · **Treatment** Deep-link the exact system and evidence item

**Job and users.** System owners collect material for review. Reviewers decide which evidence supports a control. Auditors trace those decisions.

**Current experience.** The library shows the selected system’s artifacts, age, links and release-chain state. Authorized contributors can add evidence. Evaluation mapping review and explained decisions live behind distinct view parameters. The default list emphasizes artifact metadata.

**Redesign.** Let users enter from a control, a check or an evidence item and keep its system context. Show who accepted a mapping, when, and which decision used it.

**Verification.** Trace one accepted mapping from control to source and back. A reader can follow that path. A reviewer can identify candidate, accepted and stale evidence.

[Evidence views and permissions](<../../../apps/frontend/src/app/(dashboard)/evidence/page.tsx#L64>) · [Mapping review](<../../../apps/frontend/src/app/(dashboard)/evidence/components/EvidenceMappingReview.tsx>)

### Auditor pack preparation

**Current entry** `/auditor-packs` · `/evidence/packs` · `/evidence/packs/[id]` · **Friction** Moderate · **Treatment** Keep private preparation and explicit sharing

**Job and users.** An assurance owner assembles a bounded evidence package for an external reviewer.

**Current experience.** The builder requires a title, frameworks and systems. It stores a manifest and hash. Pack detail offers JSON and CSV downloads. Creating or replacing an auditor link requires organization mutation permission. The list and detail live under different route families.

**Redesign.** Put preparation in Reports & evidence. Keep selected systems, frameworks, unresolved gaps and the current link status visible through review. Separate building a pack from granting external access.

**Verification.** Build a pack, change its source evidence and reopen it. Its manifest hash stays fixed. The reviewer can preview before the owner shares.

[Pack builder](<../../../apps/frontend/src/app/(dashboard)/auditor-packs/page.tsx#L36>) · [Manifest and sharing contracts](../../../apps/backend/src/api/routers/evidence_packs.py#L100)

### Private preview and public verification

**Current entry** `/auditor-preview/[packId]` · `/verify/[packId]` · **Friction** Moderate · **Treatment** Preserve recipient and session boundaries

**Job and users.** A pack owner checks the recipient view before release. An external auditor checks the integrity and contents of the received pack.

**Current experience.** Private preview requires a session. The public route requires a valid share token. The auditor view can check supported manifest hashes in the browser and offers offline verification. Expired links have a distinct response.

**Redesign.** Label the private preview prominently. Describe hash verification in terms of unchanged contents and show control coverage and evidence gaps separately. Provide a recovery instruction for expired links.

**Verification.** Preview a private pack, then share, replace and revoke its link. Confirm each recipient state and verify a downloaded manifest offline.

[Public access contract](../../../apps/backend/src/api/routers/evidence_packs.py#L177) · [Recipient integrity view](../../../apps/frontend/src/components/evidence-packs/AuditorReport.tsx#L45)

### Internal audit planning and fieldwork

**Current entry** `/internal-audit` · `/internal-audit/[id]` · `/internal-audit/[id]/areas/[areaId]` · **Friction** High · **Treatment** Keep the independent engagement

**Job and users.** An audit manager scopes a formal audit. Assigned auditors gather evidence, resolve questions and record conclusions independently.

**Current experience.** Planning starts with dates, a lead and a CSV or XLSX plan. Fieldwork supports evidence preparation, asking owners, grading checks and submitting areas to the lead. The starting form is visible before the manager-only create permission is checked by the API.

**Redesign.** Keep the audit under Reports & evidence. Send assigned checks and lead decisions to My work. Show missing assignments and conflicts alongside the affected area.

**Verification.** A reader can inspect the plan. An assigned auditor can conclude their check. The lead sees which areas still prevent issuance.

[Audit workbench](<../../../apps/frontend/src/app/(dashboard)/internal-audit/[id]/page.tsx#L94>) · [Audit creation and permissions](../../../apps/backend/src/api/routers/internal_audits.py#L272)

### Issued audit records and management review

**Current entry** `/internal-audit/[id]/records` · **Friction** Moderate · **Treatment** Connect issuance to durable reporting records

**Job and users.** An audit lead issues the completed audit. Management and subsequent auditors need its grades, decisions and trace.

**Current experience.** The lead accepts submitted areas. Issuance requires every area to be accepted and records the actor, time and trace head. A separate records page retrieves the audit trace and management review.

**Redesign.** Give the issued audit a stable detail page in Reports & evidence. Show its evidence period, responsible lead, grades, unresolved follow-up work and a link to its records.

**Verification.** Try issuing with one unaccepted area. After all areas are accepted, verify the resulting record identifies the lead and links to the same audit trace.

[Issuance rules](../../../apps/backend/src/api/routers/internal_audits.py#L665) · [Audit records](<../../../apps/frontend/src/app/(dashboard)/internal-audit/[id]/records/page.tsx#L14>)

## Access, administration and supporting surfaces

### Search, Ask entry and release notes

**Current entry** Global search and What’s new · **Friction** Moderate · **Treatment** Keep as utilities

**Job and users.** A user wants to open a known object, ask a contextual question, or see whether a release changes their workflow.

**Current experience.** The keyboard palette indexes shell destinations and system names. Its “Search or ask” label also suggests investigation. The persistent panel devotes space to an agents status line and What’s new, even when a decision is open. [Palette and index](../../../apps/frontend/src/astryx/AstryxShell.tsx#L194) · [Persistent panel](../../../apps/frontend/src/astryx/AstryxShell.tsx#L244)

**Redesign.** Keep a keyboard-accessible Find command with typed results and current system. Put Ask behind an explicit action with sources and provider state. Place release notes under Help with unread state and relevant task links.

**Verification.** Searching a finding ID opens the exact permitted object. Asking requires an intentional submit, and release notes remain discoverable from Help.

### Ask FairMind

**Current entry** `/ask` · **Friction** Moderate · **Treatment** Keep as contextual assistance

**Job and users.** A governance analyst uses `/ask` to ask a question about estate records and follow links to the systems named in the answer.

**Current experience.** An enabled provider is required. Each submitted question is independent even though previous answers stay on screen. A URL question submits automatically once the provider is enabled. [Question submission](../../../apps/frontend/src/app/(dashboard)/ask/page.tsx#L58) · [Answer references](../../../apps/frontend/src/app/(dashboard)/ask/page.tsx#L129)

**Redesign.** Make Ask a contextual search utility. Let the user review a prefilled question. Keep the provider identity, records-read counts and linked sources visible next to the answer.

**Verification.** Opening a shared question lets the recipient review its text and scope before initiating a provider request.

### Organization settings and team

**Current entry** `/settings` · organisation and team · **Friction** High · **Treatment** Make sections addressable and permission-aware

**Job and users.** Members need to see their organization and role. Owners and administrators manage domains, invitations, membership and release settings.

**Current experience.** Team and roles explains role boundaries and gives managers controls for invitations and domain-matched join requests. Organization naming is read-only. Settings changes sections using local component state. A direct link to a restricted section can leave its panel blank.

**Redesign.** Keep organization management in Settings. Write section choices to the URL. For restricted deep links, explain the permission needed and offer a reachable destination.

**Verification.** Reload or share a Team link. Test member, administrator and owner access, including an owner-role change and an outstanding join request.

[Settings navigation](<../../../apps/frontend/src/app/(dashboard)/settings/page.tsx#L88>) · [Team role boundaries](<../../../apps/frontend/src/app/(dashboard)/settings/page.tsx#L301>)

### AI provider, connections and developer keys

**Current entry** `/settings` · provider, connections and developers · **Friction** Moderate · **Treatment** Differentiate organisation and personal credentials

**Job and users.** Organization administrators configure shared services. Developers create personal credentials for CLI and CI work.

**Current experience.** Settings combines an organization model-provider form, integration status, a handoff to Discovery and personal API keys. The provider form supports separate test and save actions. A development-only local provider has different persistence semantics.

**Redesign.** Label each credential’s owner and scope before editing. Show which workflows depend on a connection, the last test result and where to fix a failed connection. Keep personal key management distinct.

**Verification.** Test an unsaved provider change and reopen the page. Verify the persisted configuration and personal key ownership after switching organizations.

[Provider configuration](../../../apps/frontend/src/components/packs/AIProviderSettings.tsx#L71) · [Developer keys](<../../../apps/frontend/src/app/(dashboard)/settings/page.tsx#L547>)

### Administrative directories and access requests

**Current entry** `/admin/users` · `/admin/registrations` · **Friction** High · **Treatment** Name decision authority and directory scope

**Job and users.** Platform administrators review requests to create organizations. Organization managers handle requests to join an existing workspace.

**Current experience.** The platform-admin user directory reads up to 100 members of the caller’s organization and points to Authentik for account management. The registrations queue supports approval and denial. Domain-matched join requests belong with the organization’s administrators.

**Redesign.** Label each queue by the decision and name the organization on directory screens. Route new workspace requests to platform administration and join requests to Settings → Team.

**Verification.** Submit each request type using test identities. Confirm the appropriate decision maker sees it and that directory results remain scoped to the caller’s organization.

[Directory scope](../../../apps/backend/src/api/routers/auth.py#L870) · [Registration decisions](../../../apps/backend/src/api/routers/registration.py#L170)

### Administrative audit logs

**Current entry** `/admin/audit-log` · `/settings?section=audit-log` · **Friction** High · **Treatment** Give each event stream a precise name

**Job and users.** Operators investigate requests. Organization administrators review changes to membership and other organization records.

**Current experience.** Two screens use the name “Audit log.” The administrative route reads organization-scoped request events and permits organization members. The Settings section reads a separate organization-management table and requires organization-admin authorization, although its tab is visible to members.

**Redesign.** Name the streams “Request activity” and “Organization changes.” State the organization, event coverage and access rules on each. Preserve event filters in the URL.

**Verification.** For representative member and administrator accounts, verify entry-point visibility, backend permissions and event scope. A failed fetch must be distinguishable from an empty result.

[Request activity](../../../apps/backend/api/main.py#L710) · [Organization changes](../../../apps/backend/src/api/routers/org_management.py#L1438)

### Service status

**Current entry** `/status` · **Friction** Moderate · **Treatment** Move to diagnostics

**Job and users.** An operator needs to decide whether a product service requires attention.

**Current experience.** The status page expects per-service rows. Its governance endpoint supplies overall status, timestamp and capabilities, allowing the screen to derive an unhelpful zero-service summary. [Status page](../../../apps/frontend/src/app/(dashboard)/status/page.tsx#L74) · [Endpoint](../../../apps/backend/src/api/routers/ai_governance.py#L1184)

**Redesign.** Move Diagnostics into Help or administration. Show the actual endpoint, returned status and last check. Only display service-by-service indicators when individual probes exist.

**Verification.** A healthy response with no component probes accurately describes the limited observation. A timeout is shown as unavailable.

### Live notes

**Current entry** `/live-notes` · **Friction** High · **Treatment** Withhold until supported

**Job and users.** A team member following an investigation would expect a shared activity or notes feed.

**Current experience.** The route can show configuration guidance or an empty list. Its authenticated API explicitly returns 501 pending organisation scoping. There is no usable notes workflow to place in the primary navigation. [Page](../../../apps/frontend/src/app/(dashboard)/live-notes/page.tsx#L21) · [API availability](../../../apps/frontend/src/app/api/live-notes/route.ts#L15)

**Redesign.** Retire the ordinary entry and give direct visitors an availability explanation. Send users needing existing discussion to the relevant task comments or activity record. Revisit standalone notes only with an evidenced job and a scoped read/write contract.

**Verification.** A direct visit never presents an empty feed as a successfully connected team workspace.

### Entry, sign-in and SSO

**Current entry** `/` · `/login` · `/callback` · **Friction** High · **Treatment** Preserve intended destination through identity

**Job and users.** Returning users need to sign in and resume the task that brought them to FairMind.

**Current experience.** The root routes to the dashboard. A protected page sends a signed-out user to login with a return path. Password login honors that path. Authentik SSO is configuration-dependent and its success handler returns to the root. The optional demo enters its own dashboard.

**Redesign.** Preserve the authorized destination through both sign-in methods, including an invitation. Show provider-neutral SSO wording and present the demo as a separate choice.

**Verification.** Start with a direct link while signed out. After password login and configured SSO, verify the same intended page opens with the correct session.

[Sign-in choices](<../../../apps/frontend/src/app/(auth)/login/page.tsx#L22>) · [SSO callback](../../../apps/frontend/src/lib/api/hooks/useAuthentik.ts#L159)

### Registration and invitations

**Current entry** `/register` · `/invitations/[token]` · **Friction** Moderate · **Treatment** Distinguish requesting access and joining

**Job and users.** A prospective customer requests workspace access. An invited colleague joins a named organization at the offered role.

**Current experience.** Public registration submits an access request. With an invitation, registration validates the token and accepts it after account creation. The invitation page shows the invited organization, role and email and handles a signed-in identity mismatch or expired invitation.

**Redesign.** Name the actual next action at entry. Carry the invitation through sign-in, identify the approving organization on a pending join request and explain who can replace an expired invitation.

**Verification.** Follow an invitation with the correct account, a different account and an expired token. Confirm successful acceptance lands in the intended organization.

[Registration branches](<../../../apps/frontend/src/app/(auth)/register/page.tsx#L45>) · [Invitation acceptance](<../../../apps/frontend/src/app/(auth)/invitations/[token]/page.tsx#L50>)

### Password recovery

**Current entry** `/forgot-password` · `/reset-password` · **Friction** Moderate · **Treatment** Keep recovery focused

**Job and users.** A password-account holder needs to regain access. An SSO user needs their identity provider’s recovery route.

**Current experience.** Recovery gives a generic response. Eligible password accounts receive a single-use reset link when mail is configured. Successful reset changes the password and invalidates existing sessions. The UI returns the user to sign-in.

**Redesign.** Explain delivery and expiry in plain language without revealing whether an address exists. Give SSO users an appropriate provider-recovery instruction and keep retry guidance visible.

**Verification.** In a configured test environment, complete a reset, try the used link again and confirm old sessions no longer work. Check the public response remains generic for unknown accounts.

[Reset service](../../../apps/backend/src/api/routers/auth.py#L467) · [Reset completion](<../../../apps/frontend/src/app/(auth)/reset-password/page.tsx#L43>)

### Public demo and privacy notice

**Current entry** Public demo and consent handoff · **Friction** Moderate · **Treatment** Explain the transition

**Job and users.** A prospective user wants to inspect the demo. A signed-in person needs to understand and manage privacy choices in context.

**Current experience.** In the public demo, Try the demo opened a separate FairMind privacy notice with an age declaration before the dashboard. The dashboard layout checks consent status and can redirect. This audit stopped at that declaration. [Demo entrance](../../../apps/frontend/src/app/(auth)/login/page.tsx#L164) · [Consent handoff](../../../apps/frontend/src/components/auth/ConsentCheck.tsx#L6)

**Redesign.** Set expectations at demo entry, identify the notice provider and explain how visitors return. Provide a public sample tour when a visitor only wants to evaluate the interface. Make the person’s own privacy choices findable in their account.

**Verification.** A visitor can tell which step follows Try the demo, and can choose a sample tour without asserting personal information.

### Website, product documentation and developer handoffs

**Current entry** Public site · Docs · developer references · **Friction** Moderate · **Treatment** Keep outside the product rail

**Job and users.** Prospects assess fit. Practitioners need help with a task, while integrators need the scoped API and client contract.

**Current experience.** The website provides Platform, Frameworks, Use cases, Research, Docs, Sign in and Request access. The guide mirrors the seven old groups and has recorded tours. It omits newer primary items from its Getting around table, including Tasks. [Website navigation](../../../apps/website/src/layouts/Layout.astro#L120) · [Getting around](../../../apps/docs/content/docs/app/index.mdx#L11)

**Redesign.** Keep acquisition and product navigation separate. Link task-specific Help from the system, check or report. Organise guides around registration, investigation, review and handoff. Preserve the API, SDK, CLI, MCP and runner references for implementers, with version and permission prerequisites.

**Verification.** A user starting from a failed evaluation can reach the relevant guide and resume the same record. Sign in and Request access describe distinct outcomes.
