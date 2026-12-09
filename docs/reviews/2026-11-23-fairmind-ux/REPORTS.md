# Reports workspace design

**Let readers find an approved report and let authors prepare one for review.** An executive looking for last month’s approved summary and an engineer assembling a new one should arrive at different records. The proposed workspace gives both a stable address and makes the evidence behind each claim inspectable. [Open the fictional, interactive walkthrough](reports-walkthrough.html)

## What the current product can support

| Surface | Existing product behaviour | Dependency for the proposed experience |
|---|---|---|
| Audience hub | Executive, Compliance, Engineering, Auditor and Risk each have a live view and one template. Members can switch between the organisation and a registered system. The drawer edits the narrative. The server requires write authority to seal. | Treat audience as a reading lens. Authorisation is a separate property. Introduce reusable named definitions, drafts and version-specific review. [Template catalogue](../../../apps/frontend/src/astryx/reports/api.ts#L63) · [Hub](../../../apps/frontend/src/app/(dashboard)/reports/page.tsx#L92) |
| Generated and approved outputs | Role reports store the model and approved narrative together with a hash. Every lens supports PDF and DOCX. Four also support CSV. A separate system assurance studio offers PDF, DOCX and JSON. Its generated snapshots lack the role report’s approval metadata and hash. | Unify discovery while retaining record type and ID. Label older studio entries “Generated snapshot” and exclude them from approved-only results. Show formats per template. [Sealing](../../../apps/backend/src/api/routers/ai_governance.py#L3300) · [System studio](../../../apps/frontend/src/app/(dashboard)/reports/components/AssuranceReportStudio.tsx#L114) |
| Scope and period | The hub’s history is fetched across the organisation and filtered by audience. The system studio sends the framework label without its assignment ID or version. Its API can store dates while selecting all evidence for the system. The auditor lens can take its applicability statement from the first in-scope system and list organisation-wide inspection packs. | Pin the versioned assignment ID. Apply scope in every section query. Show the population and cutoff on screen and in the export. Require an explicit attribution for organisation-wide context in a system report. [Recent list](../../../apps/frontend/src/astryx/reports/Library.tsx#L77) · [Evidence query](../../../apps/backend/src/api/routers/ai_governance.py#L3099) · [Auditor model](../../../apps/backend/src/application/services/report_model_service.py#L496) |
| Approval | The drawer sends audience, optional system/framework and narrative. The server rebuilds the model at seal time. A change between opening and approving the preview can therefore change the material being approved. | Create a revision-bound preview. Seal exactly that revision and retain its inputs. On change, offer a readable difference and fresh review. [Client request](../../../apps/frontend/src/astryx/reports/Library.tsx#L136) · [Server rebuild](../../../apps/backend/src/api/routers/ai_governance.py#L3301) |
| Recurrence | Separate compliance automation stores schedules and loads active jobs at startup. Its certificate generation uses a model-name lookup. Historical report listing returns 501. A manual trigger can acknowledge a request after a dispatch error, and a last-run timestamp can advance after a caught notification failure. | Wire new and edited schedules to the active scheduler. Use stable system and definition IDs. Record each run, approved artifact and recipient outcome. Provider delivery was not exercised in this audit. [Scheduler](../../../apps/backend/src/domain/compliance/services/compliance_automation_service.py#L68) · [Notification outcome](../../../apps/backend/src/domain/compliance/services/compliance_automation_service.py#L209) · [Trigger](../../../apps/backend/src/api/routers/compliance_automation.py#L388) · [History](../../../apps/backend/src/api/routers/compliance_automation.py#L612) |
| External evidence | Auditor packs freeze a manifest, support private preview, and can be handed off by an expiring, revocable link with independent integrity verification. | Offer a separately permissioned pack handoff from the reviewed report scope. A file download should never grant public access as a side effect. [Pack sharing](../../../apps/backend/src/api/routers/evidence_packs.py#L177) · [Verification](../../../apps/frontend/src/components/evidence-packs/AuditorReport.tsx#L45) |

## Library, History and Schedules

| Destination | Primary layout | Interactions and empty state |
|---|---|---|
| **Library** · `/reports` | Search by title, system or intended decision. Put saved reports and drafts first for returning authors. Show a short template list grouped by what the reader needs to decide. | Search and filter by audience, system, owner and status. Each result gives scope, owner and last approved date. Open an approved version, resume a draft or select **Prepare report**. On first use, show templates and the evidence each requires. |
| **History** · `/reports/history` | A version register with Approved as the default filter. For approved entries show name, version, scope, framework version, evidence period, approver, date and formats. Historical generated snapshots have their own filter and display only recorded metadata. | Filter by report, system, dates and approver. Compare two versions of the same definition. Open a version before downloading. A filtered empty result offers to clear filters. A failed fetch offers retry. |
| **Schedules** · `/reports/schedules` | Each row names a saved definition, owner, time zone, next preparation time, review rule and last run outcome. Put failed or waiting runs first. | Create, pause, resume or edit a recurrence. Open its last run and delivery details. On first use, choose an existing saved report. Surface unsupported dispatch or delivery channels at configuration time. |

**Contextual entry.** “Prepare system assurance report” on a system file preselects its immutable system ID and confirmed framework assignment. An internal audit can initiate an issued-audit summary. A saved report opens its definition, a history link opens its frozen version, and “Prepare auditor pack” carries the permitted scope into pack preparation. Give each object one permanent URL and a descriptive browser title.

## Template choices and visual defaults

| When the person needs to… | Starting template | First page and principal visual | Drill-through |
|---|---|---|---|
| Decide where leadership attention is needed | Executive summary | Dated decisions and high-consequence exceptions, then a short breakdown by system. A forecast is separately labelled with its assumptions. | Decision, affected system and owner. Show changes only when a comparable approved period exists. |
| Decide which framework gaps to address | Framework readiness | System-by-requirement matrix, in-scope denominator, gaps prioritised by owner, age and consequence. | Requirement version, individual mapping, reviewer and evidence. |
| Verify whether a system is ready | System assurance | Named system/version, framework assignment and release status. Put blockers and limitations above check results. | Check, measured result and threshold, evidence class, timestamp and disposition. |
| Diagnose a failed check | Technical evaluation report | Metric and threshold with units, run configuration and comparison to a compatible prior run. | Run, inputs, finding and retest. Show a labelled observation when there is only one data point. |
| Decide which risk to treat or accept | Risk register | Ranked unresolved risks with owner and treatment. Offer the likelihood-by-impact grid when both values are present. | Finding, treatment, residual-risk decision and decision date. |
| Review independent assurance | Auditor report or issued-audit summary | Coverage, exclusions, evidence age, human conclusions and sample method. A verified pack can be attached as a separately identified record. | Working-paper or evidence index, review trail and pack integrity. External access remains scoped to the granted pack. |

The current five audience templates provide a starting catalogue. System assurance already exists separately. An issued-audit summary, new template versioning and additional definition types are proposals. Give templates a short description, required inputs, supported formats, last update and sample outline. Keep decorative preview thumbnails out of the selection task.

## Preparing and approving a report

| Step | What the author sees and does | What must persist or be checked |
|---|---|---|
| **1. Choose a purpose** | Pick a template or reuse a saved report. Preview the section outline, eligible scope and supported formats. | Template ID and version. Starting from an approved version creates a new draft with a reference to its predecessor. |
| **2. Define scope** | Confirm organisation, named system or authorised set, system version, framework assignment, reporting period and time zone. Show the number of eligible systems and records before proceeding. | Store system and assignment IDs, framework version and resolved period boundaries. Select multiple systems only where aggregation is implemented. State separately when a source is a current snapshot without history. |
| **3. Customise** | Keep essential scope, sources and limitations fixed. Include or hide eligible sections, reorder with buttons, edit narrative and choose an appropriate chart or table for supported fields. Save and resume a draft. | Store section settings and narrative separately from measured values. An optional generated summary needs human review and links to its inputs. Automatic prose cannot improve a source’s evidence class. |
| **4. Preview and inspect** | Show the report as the recipient will see it, with a short contents list. Selecting a figure reveals its denominator, source records, collection date and exclusions. Show unavailable and stale items alongside results. | Generate a revision-bound preview with the reporting cutoff, section-level populations, source references, warnings and template revision. Reopening the draft restores its choices. |
| **5. Review and approve** | Show what changed since the previous version or preview. An authorised reviewer approves the exact content or returns it with a reason. Readers see the approved version and permissible downloads. | Record reviewer, time, narrative and frozen report payload with its hash. Apply any applicable separation of duties. A scope or evidence change invalidates the outstanding review and shows the differences. |
| **6. Export or hand off** | Choose formats supported by this version. Show a preview and scope confirmation before external handoff. A failed export offers a retry for the same approved version. | PDF and DOCX use the approved text and numbers. CSV carries the correct population, as-of time, source fields and units. JSON is available for supported system evidence exports. Record the artifact and version independently from delivery. |

**Desktop layout.** In the builder, keep the report title, scope and reporting period in a persistent header. Use a narrow column for sections and a wide reading pane for the report. “View sources” opens a contextual inspector on the selected figure. Review mode replaces editing controls with changes, missing evidence, reviewer and approval action. On a phone, give scope, preview and review their own steps, with a back action that preserves input and a visible exit from review.

**Example of a useful preview.** For the fictional Claims triage system in the walkthrough, changing from October to November changes the source records. A missing monitoring sample appears as **Unavailable** with its expected date. The reviewer can approve a report that discloses a gap under the applicable policy. That action approves the accuracy of the report’s contents. Clearing a release gate requires its own decision. [Try the preview and version history](reports-walkthrough.html)

## Scheduling, delivery and recovery

1. **Select a saved definition.** Show its owner, eligible systems, current template version and required reviewer. For the first release, prepare a draft on schedule and route it for human approval.
2. **Set the recurrence.** Offer weekly or monthly presets, local time, explicit time zone and a reporting window such as “previous complete month.” Preview the next two preparation dates and the first resolved evidence window. Time-zone changes and paused schedules retain history.
3. **Choose recipients and access.** Show recipient, channel, classification, required access and link expiry where applicable. Preview recipient-visible content. Revoked access, removed systems and expired credentials surface before distribution.
4. **Track three independent states.** Generation can be queued, running, ready or failed. Review can be pending, returned or approved. Delivery can be awaiting approval, sent, delivery confirmed where supported, partially failed or failed. An email submission alone supplies only the status the provider acknowledges.
5. **Handle late or failed work.** Give every scheduled occurrence one run ID. On retry, reuse the artifact for that approved version and retry only failed recipients. Show timestamps, last error and next action. A missed run, disabled source or unavailable approval remains visible to the owner. Editing a schedule affects future runs.

## First implementation slice and acceptance

Start with **one named system, one assigned framework version, one real reporting period and one system assurance template**. Implement trustworthy scope, an inspectable preview, approval against the same revision, History and re-export from the saved version. Then add reusable definitions, additional templates and recurring preparation. Add external delivery only when dispatch and recipient outcomes can be demonstrated.

| Test case | Expected user-visible result |
|---|---|
| Two systems have similar names, and two assignments share a display label. The user picks one system, one assignment and a limited reporting period. | Preview, source inspector, history detail and export contain only the selected system and period. An intentionally included organisation-wide section is explicitly marked. |
| A source is stale, a section has no measurements, or a collection fails. | Distinct states and coverage notes appear in preview and export. A numeric zero appears only for a successful count over a known population. |
| Evidence or narrative changes after preview. Two approvers submit the same review. | The changed revision is presented for renewed review. An accepted revision produces one visible approved version with the correct actor and timestamp. |
| A reader opens the report or follows a copied restricted link. | They can inspect and download only the versions their role permits. Restricted creation, approval or sharing explains who can act. |
| Download a stored version after new evidence arrives. | The content, scope, source set and approved narrative still correspond to that version. A fresh report requires a new version. |
| A scheduled run is missed, generation fails, or only one recipient receives the report. | Run history shows exactly which phase failed, who can recover it and which recipients still require a retry. The approved version stays available. |

### Implemented on 24 November 2026

The Reports hub and System File open the System Assurance Report. The workspace pairs scope with the preview and puts the approved report and PDF action first on phones. Evidence is filtered by capture time over inclusive UTC dates, with the previous full UTC month prefilled. A versioned framework assignment determines which mapped evidence enters the report. Current control status and active system findings opened during the window retain their context and source limits.

Approval uses the reviewed revision. A changed source asks the reviewer to prepare a new preview. Approved versions keep the exact report data and can be reopened from history and exported as PDF, DOCX or JSON. The sample PDF was rendered by the application against disposable PostgreSQL. The desktop and phone previews show a separate browser fixture. [Sample approved PDF](system-assurance-sample.pdf) · [Desktop approved view](screens/report-assurance-fixture-desktop-approved.jpg) · [Phone approved view](screens/report-assurance-fixture-mobile-approved.jpg)

The live COMPAS System File opens the report workspace with the exact system selected. It needs a versioned framework assignment before a report can be prepared. [Live COMPAS scope](screens/report-assurance-live-scope.jpg)

### Saved report setups

During report preparation, **Save report setup** names the chosen system and framework assignment. **Saved reports** sits above audience views in the Reports library and supports search by report or system name. Opening a setup starts with the previous complete UTC month. Authors can change the dates for a particular version and enter a fresh reviewer note. Readers can open the setup's approved history. Each approved version retains the setup ID, its chosen evidence dates and the pinned assignment.

[Desktop library](screens/report-definitions-fixture-desktop-library.jpg) · [Mobile saved setup](screens/report-definitions-fixture-mobile-setup.jpg)

Apply migration `038_system_assurance_report_definitions.sql` through the standard database setup before opening the saved reports library against an existing database. Scheduled preparation builds on these saved setups.

### Scheduled preparation

Open **Report schedules** from Reports or from a saved setup. Choose weekly on Monday or monthly on the first day, then set a local time and IANA time zone. The form previews the next two local preparation times and their inclusive UTC evidence windows. Weekly reports use the previous complete UTC week. Monthly reports use the previous complete UTC month. The scheduler uses the first instance of a repeated local time and advances a skipped time by the duration of the clock change.

**Needs attention** shows each schedule's oldest failure, or its oldest draft awaiting review when there are no failures. Run history preserves the occurrence ID, evidence period and status across retries, schedule edits and pause. A scheduled run opens its exact draft for an authorised reviewer. Source changes require a refreshed revision and a new review. An approval freezes that version and enables export.

Apply migration `039_system_assurance_schedules.sql` through the standard database setup. The API checks for due preparations every 60 seconds by default. Set `SYSTEM_ASSURANCE_SCHEDULE_INTERVAL_SECONDS` to override that interval or to `0` to disable preparation on an instance. A pause takes effect for future occurrences. Any already-due work remains in the schedule's history and can finish.

[Desktop schedules](screens/scheduled-reports-desktop.jpg) · [Mobile scheduled report preview](screens/scheduled-report-review-mobile.jpg)

### Assigned report reviews

Schedule editors can set a default reviewer for future occurrences or reassign an outstanding occurrence. **Reports awaiting your review** in **Needs you** links assigned reviewers straight to the draft for the exact system, saved report and UTC evidence window. The menu and Home summary include assigned drafts in their review counts.

The assigned reviewer can approve the current revision or return it with a reason. Run history records who returned it and when. Preparing a new revision preserves the occurrence and its evidence window, keeps the latest return reason in history, and places the new draft back in the reviewer’s queue.

Apply migration `040_system_assurance_review_assignments.sql` before using reviewer assignment routes against an existing database.

[Desktop review queue](screens/report-review-queue-desktop.jpg) · [Mobile return decision](screens/report-returned-mobile.jpg)
