/**
 * Compliance Automation Dashboard
 *
 * Main interface for managing automated compliance checks, viewing violations,
 * and downloading compliance reports.
 */

"use client";

import Link from "next/link";
import { pollWhileVisible } from '@/lib/poll'
import { Suspense, useState, useEffect, useRef } from "react";
import { useSearchParams } from "next/navigation";
import { useOrgResource, withOrg } from "@/lib/api/hooks/usePacks";
import { FramedIcon } from "@/components/ui/FramedIcon";
import { scheduleAttempt } from "./scheduleAttempt";
import { Button } from "@/components/ui/button";
import { useSession } from "@/context/SessionContext";
import { useOrg } from "@/context/OrgContext";
import { recordParam } from "@/lib/assurance/evaluationLinks";
import type { ScheduleCreateRequest, AutomationStatus, ComplianceSchedule, ComplianceViolation, ComplianceReport } from "@/lib/api/compliance-automation-service";
import { ViolationCard } from "./ViolationCard";
import { apiClient } from "@/lib/api/api-client";
import { useToast } from "@/hooks/use-toast";
import { IconPlus, IconRefresh, IconCircleCheck, IconCircleX, IconDownload } from "@tabler/icons-react";

function ReadError({ message, retry }: { message: string; retry: () => void }) {
  return (
    <div role="alert" className="my-4 rounded-lg border border-[var(--fm-line)] p-4">
      <p>{message}</p>
      <Button variant="outline" size="sm" className="mt-2" onClick={retry}>Try again</Button>
    </div>
  );
}

function useComplianceList<T>(field: string, query: string, enabled = true) {
  const resource = useOrgResource<{ [key: string]: unknown }>(enabled ? `/api/v1/compliance/${field}${query}` : null);
  const rows = resource.data?.[field];
  const total = resource.data?.total;
  const completePage = Array.isArray(rows) && typeof total === "number" && Number.isInteger(total) && total >= rows.length && (rows.length > 0 || total === 0);
  return {
    data: resource.data,
    rows: completePage ? rows as T[] : [],
    total: completePage ? total : null,
    loading: resource.loading,
    error: resource.error || (!resource.loading && !completePage ? `The ${field} response was incomplete.` : null),
    reload: resource.reload,
  };
}

type PagedList = "schedules" | "reports";
const pageHref = (field: PagedList, offset = 0) =>
  `/compliance-automation?tab=${field}${offset ? `&offset=${offset}` : ""}`;

function usePagedList<T>(field: PagedList, enabled: boolean, reportId?: string | null) {
  const limit = field === "schedules" ? 25 : 20;
  const start = Number(useSearchParams().get("offset"));
  const offset = !reportId && Number.isSafeInteger(start) && start > 0 && start % limit === 0 ? start : 0;
  const query = reportId ? `?report_id=${encodeURIComponent(reportId)}` : `?limit=${limit}&offset=${offset}`;
  const list = useComplianceList<T>(field, query, enabled);
  // Switching organisations preserves the URL. The new register may have fewer pages.
  const total = list.data?.total;
  const rows = list.data?.[field];
  const pastEnd = enabled && !list.loading && offset > 0 && Array.isArray(rows) && rows.length === 0 &&
    typeof total === "number" && Number.isInteger(total) && total >= 0 && total <= offset;
  useEffect(() => {
    if (pastEnd) window.history.replaceState(null, "", pageHref(field));
  }, [field, pastEnd]);
  return {
    ...list, loading: list.loading || pastEnd, error: pastEnd ? null : list.error,
    pagination: { field, limit, offset, total: list.total, count: list.rows.length },
  };
}

function ListPages({ field, limit, offset, total, count }: ReturnType<typeof usePagedList>["pagination"]) {
  if (total === null || total <= limit) return null;
  return (
    <nav aria-label={field === "reports" ? "Report pages" : "Schedule pages"} className="mb-4 flex flex-wrap items-center gap-3 text-sm">
      <span>Showing {offset + 1}–{offset + count} of {total} {field}</span>
      {offset > 0 && <Button asChild variant="outline" size="sm"><Link href={pageHref(field, offset - limit)}>Previous</Link></Button>}
      {offset + count < total && <Button asChild variant="outline" size="sm"><Link href={pageHref(field, offset + limit)}>Next</Link></Button>}
    </nav>
  );
}

export default function ComplianceAutomationPage() {
  return <Suspense fallback={null}><AutomationContent /></Suspense>;
}

function AutomationContent() {
  const { selectedOrg } = useOrg();
  return <AutomationDashboard key={selectedOrg?.id} />;
}

function AutomationDashboard() {
  const params = useSearchParams();
  const reportId = params.get("report");
  const violationId = recordParam(params, "violation");
  const tab = params.get("tab");
  const activeTab = violationId !== undefined || tab === "violations" ? "violations" : reportId || tab === "reports" ? "reports" : "schedules";
  function setActiveTab(tab: "schedules" | "violations" | "reports") {
    if (tab === activeTab) return;
    window.history.replaceState(null, "", `/compliance-automation?tab=${tab}`);
  }
  const summary = useOrgResource<AutomationStatus>("/api/v1/compliance/status");
  const scheduleList = usePagedList<ComplianceSchedule>("schedules", activeTab === "schedules");
  const status = summary.data;
  const valid = status && typeof status.scheduler_running === "boolean" &&
    [status.active_schedules, status.pending_jobs, status.total_violations, status.critical_violations, status.reports_generated_today].every((count) => Number.isInteger(count) && count >= 0);
  const error = summary.error || (!summary.loading && !valid ? "The automation summary was incomplete." : null);
  const [refresh, setRefresh] = useState(0);
  useEffect(() => pollWhileVisible(summary.reload, 30000), [summary.reload]);

  return (
    <div className="min-w-0">
      <div className="mx-auto max-w-7xl">
        {/* Header */}
        <div className="mb-8 border-b border-[var(--fm-line)] pb-6">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h1 className="text-[30px] font-semibold tracking-[-.03em] text-[var(--fm-ink)]">Compliance Automation</h1>
              <p className="mt-2 text-[var(--fm-ink2)]">
                Schedule compliance checks, review violations and download reports.
              </p>
            </div>
            <FramedIcon
              icon={IconRefresh}
              label="Refresh"
              text={summary.loading ? "Refreshing..." : "Refresh"}
              className="w-auto disabled:opacity-60"
              onClick={() => {
                summary.reload();
                if (activeTab === "schedules") scheduleList.reload();
                else setRefresh((n) => n + 1);
              }}
              disabled={summary.loading}
            />
          </div>
        </div>

        {/* Status Cards */}
        <div className="mb-8 grid gap-4 md:grid-cols-4">
          {summary.loading && <p role="status">Loading automation summary...</p>}
          {!summary.loading && !error && valid && (
            <>
              <div className="p-6 fm-card">
                <div className="text-[24px] font-semibold tracking-tight text-[var(--fm-ink)]">{status.active_schedules}</div>
                <div className="mt-2 text-sm font-semibold text-[var(--fm-ink2)]">Active Schedules</div>
                <div className="mt-1 text-xs text-[var(--fm-ink3)]">
                  {status.scheduler_running ? (
                    <span className="inline-flex items-center gap-1 text-green-600"><IconCircleCheck className="h-3.5 w-3.5" aria-hidden /> Scheduler Running</span>
                  ) : (
                    <span className="inline-flex items-center gap-1 text-red-600"><IconCircleX className="h-3.5 w-3.5" aria-hidden /> Scheduler Stopped</span>
                  )}
                </div>
              </div>

              <div className="p-6 fm-card">
                <div className="text-[24px] font-semibold tracking-tight text-[var(--fm-ink)]">{status.total_violations}</div>
                <div className="mt-2 text-sm font-semibold text-[var(--fm-ink2)]">Unresolved Violations</div>
                <div className="mt-1 text-xs text-[var(--fm-ink3)]">
                  {status.critical_violations > 0 && (
                    <span className="text-red-600">{status.critical_violations} critical</span>
                  )}
                </div>
              </div>

              <div className="p-6 fm-card">
                <div className="text-[24px] font-semibold tracking-tight text-[var(--fm-ink)]">{status.pending_jobs}</div>
                <div className="mt-2 text-sm font-semibold text-[var(--fm-ink2)]">Scheduler Jobs</div>
                <div className="mt-1 text-xs text-[var(--fm-ink3)]">Across the scheduler</div>
              </div>

              <div className="p-6 fm-card">
                <div className="text-[24px] font-semibold tracking-tight text-[var(--fm-ink)]">{status.reports_generated_today}</div>
                <div className="mt-2 text-sm font-semibold text-[var(--fm-ink2)]">Reports Generated Today</div>
                <div className="mt-1 text-xs text-[var(--fm-ink3)]">Since 00:00 UTC</div>
              </div>
            </>
          )}
        </div>

        {/* Error Message */}
        {error && (
          <div className="mb-6 rounded-lg border border-red-600 bg-red-50 p-4">
            <p className="text-red-800 font-semibold">{error}</p>
          </div>
        )}

        {/* Tabs */}
        <div className="mb-6 flex flex-wrap gap-2">
          <button
            onClick={() => setActiveTab("schedules")}
            className={`rounded-full px-4 py-2 text-sm font-semibold transition-colors ${
              activeTab === "schedules"
                ? "bg-[var(--fm-ink)] text-white"
                : "text-[var(--fm-ink2)] hover:bg-[var(--fm-bg)] hover:text-[var(--fm-ink)]"
            }`}
          >
            Schedules
          </button>
          <button
            onClick={() => setActiveTab("violations")}
            className={`flex items-center gap-2 rounded-full px-4 py-2 text-sm font-semibold transition-colors ${
              activeTab === "violations"
                ? "bg-[var(--fm-ink)] text-white"
                : "text-[var(--fm-ink2)] hover:bg-[var(--fm-bg)] hover:text-[var(--fm-ink)]"
            }`}
          >
            Violations
            {!summary.loading && !error && valid && status.critical_violations > 0 && (
              <span className="inline-flex h-6 w-6 items-center justify-center rounded-full bg-red-600 text-xs font-bold text-white">
                {status.critical_violations}
              </span>
            )}
          </button>
          <button
            onClick={() => setActiveTab("reports")}
            className={`rounded-full px-4 py-2 text-sm font-semibold transition-colors ${
              activeTab === "reports"
                ? "bg-[var(--fm-ink)] text-white"
                : "text-[var(--fm-ink2)] hover:bg-[var(--fm-bg)] hover:text-[var(--fm-ink)]"
            }`}
          >
            Reports
          </button>
        </div>

        {/* Tab Content */}
        <div className="p-4 sm:p-8 fm-card">
          {activeTab === "schedules" && <SchedulesSection list={scheduleList} onChanged={summary.reload} />}
          {activeTab === "violations" && (
            <ViolationsSection key={refresh} target={violationId} onSaved={summary.reload} />
          )}
          {activeTab === "reports" && <ReportsSection key={`${reportId}:${refresh}`} reportId={reportId} />}
        </div>

        {/* Info Box */}
        <div className="mt-8 rounded-lg border border-[var(--fm-line)] bg-white p-6">
          <h3 className="mb-2 font-semibold text-[var(--fm-ink)]">About Compliance Automation</h3>
          <p className="text-[var(--fm-ink2)]">
            Scheduled reports review the evidence for each registered AI system. Coverage counts
            applicable clauses supported by passing measurements. Frameworks without a clause map
            appear as “Not assessed”. Assign remediation to link a violation to a finding and a task.
            The violation stays open until someone verifies the fix.
          </p>
        </div>
      </div>
    </div>
  );
}

// Display labels only. The scheduler supplies the mapped choices for this organisation.
const FRAMEWORKS: Array<[string, string]> = [
  ["DPDP_ACT_2023", "DPDP Act 2023"],
  ["NITI_AAYOG_PRINCIPLES", "NITI Aayog Principles"],
  ["MEITY_GUIDELINES", "MeitY Guidelines"],
  ["EU_AI_ACT", "EU AI Act"],
  ["GDPR", "GDPR"],
  ["ISO_IEC_42001", "ISO/IEC 42001"],
  ["NIST_AI_RMF", "NIST AI RMF"],
  ["IEEE_7000", "IEEE 7000 series (selected clauses)"],
];

const frameworkName = (key: string) => FRAMEWORKS.find(([value]) => value === key)?.[1] ?? key;

// Schedule timestamps are stored as UTC without a zone. Show the same boundary in every locale.
function utcTime(value: string) {
  const date = new Date(/(Z|[+-]\d\d:\d\d)$/i.test(value) ? value : value + "Z");
  if (!Number.isFinite(date.getTime())) return "Time unavailable";
  return date.toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short", timeZone: "UTC" }) + " UTC";
}

const fieldClass = "h-10 w-full min-w-0 rounded-[10px] border border-[var(--fm-line)] bg-white px-3 font-normal focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--fm-ink)] focus-visible:ring-offset-2";

function SchedulesSection({ list, onChanged }: {
  list: ReturnType<typeof usePagedList<ComplianceSchedule>>;
  onChanged: () => void;
}) {
  const { selectedOrg } = useOrg();
  const { rows: schedules, loading: isLoading, error, reload } = list;
  const keys = list.data?.mapped_frameworks;
  const mapped = Array.isArray(keys) && keys.every((k) => typeof k === "string") ? new Set<string>(keys) : null;
  const supported = FRAMEWORKS.filter(([value]) => mapped?.has(value));
  const { user } = useSession();
  const [createError, setCreateError] = useState<string | null>(null);
  const [showForm, setShowForm] = useState(false);
  const [running, setRunning] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [framework, setFramework] = useState("EU_AI_ACT");
  const [frequency, setFrequency] = useState<ScheduleCreateRequest["frequency"]>("weekly");
  const [recipients, setRecipients] = useState("");
  const { toast } = useToast();

  const selected = mapped?.has(framework) ? framework : supported[0]?.[0];
  const createSchedule = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!user || !selectedOrg || !selected || creating) return;
    const input = {
      framework: selected,
      frequency,
      recipients: recipients.split(",").map((r) => r.trim()).filter(Boolean),
    };
    setCreating(true);
    setCreateError(null);
    try {
      const attempt = await scheduleAttempt(user.id, selectedOrg.id, input);
      const response = await apiClient.post<ComplianceSchedule>(
        withOrg("/api/v1/compliance/schedules", selectedOrg.id), input,
        { headers: { "Idempotency-Key": attempt.key }, enableRetry: false },
      );
      const status = response.apiError?.status;
      if (status === 401 || status === 403) {
        setCreateError(response.error || "You need permission to schedule reports for this organisation.");
        return;
      }
      if (status === 409 || status === 422) {
        attempt.clear();
        setCreateError(response.error || "Check the schedule details and start a new request.");
        return;
      }
      if (!response.success || !response.data?.id) throw new Error(response.error || "No schedule confirmation received.");
      attempt.clear();
      toast({ title: "Schedule saved" });
      setRecipients("");
      setShowForm(false);
      if (list.pagination.offset) window.history.replaceState(null, "", pageHref("schedules"));
      else reload();
      onChanged();
    } catch {
      setCreateError("We couldn’t confirm whether the schedule was saved. Retry with the same details in this tab to avoid a duplicate.");
    } finally {
      setCreating(false);
    }
  };

  const runNow = async (id: string) => {
    if (!selectedOrg) return;
    setRunning(id);
    try {
      const response = await apiClient.post(withOrg(`/api/v1/compliance/schedules/${encodeURIComponent(id)}/run`, selectedOrg.id));
      if (!response.success) throw new Error(response.error || "Failed to start the run");
      toast({ title: "Run queued", description: "The scheduler will pick it up on the next check." });
      reload();
      onChanged();
    } catch (err) {
      toast({ title: "Could not start the run", description: err instanceof Error ? err.message : "Request failed", variant: "destructive" });
    } finally {
      setRunning(null);
    }
  };

  if (error) return <ReadError message={`Schedules unavailable. ${error}`} retry={reload} />;
  if (isLoading) {
    return <div className="text-center text-[var(--fm-ink2)]">Loading schedules...</div>;
  }

  return (
    <div>
      <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-2xl font-semibold text-[var(--fm-ink)]">Compliance report schedules</h2>
        <Button
          type="button"
          disabled={!user || creating || !supported.length}
          onClick={() => { setCreateError(null); setShowForm(!showForm); }}
        >
          {!showForm && <IconPlus size={20} aria-hidden />}
          {showForm ? "Close form" : "New Schedule"}
        </Button>
      </div>
      <p className="mb-5 text-sm text-[var(--fm-ink2)]">
        Each run reviews existing evidence and saves a PDF for each matching system in {selectedOrg?.name}.
        For recurring drafts that need approval, use <Link className="inline-flex min-h-9 items-center font-semibold underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--fm-ink)] focus-visible:ring-offset-2" href="/reports/schedules">system assurance schedules</Link>.
      </p>
      {mapped?.size === 0 ? (
        <p className="my-4 text-sm">No mapped frameworks are available for new schedules.</p>
      ) : !supported.length && (
        <ReadError message="Framework availability could not be confirmed." retry={reload} />
      )}

      {showForm && selected && (
        <form onSubmit={createSchedule} onChange={() => setCreateError(null)} className="mb-6 grid gap-4 rounded-[14px] border border-[var(--fm-line)] bg-white p-6 md:grid-cols-2">
          <div className="md:col-span-2">
            <h3 className="text-xl font-semibold">Create a compliance report schedule</h3>
            <p className="mt-1 text-sm text-[var(--fm-ink2)]">
              Only frameworks with mapped clauses can measure coverage. Reports run at 00:00 UTC, on Mondays for weekly schedules and on the first day for monthly schedules.
            </p>
          </div>
          <label className="grid min-w-0 gap-1 text-sm font-semibold">
            Framework
            <select disabled={creating} value={selected} onChange={(e) => setFramework(e.target.value)} className={fieldClass}>
              {FRAMEWORKS.map(([value, label]) => (
                <option key={value} value={value} disabled={!mapped?.has(value)}>
                  {label}{!mapped?.has(value) && " (no clause map)"}
                </option>
              ))}
            </select>
          </label>
          <label className="grid min-w-0 gap-1 text-sm font-semibold">
            Frequency
            <select disabled={creating} value={frequency} onChange={(e) => setFrequency(e.target.value as ScheduleCreateRequest["frequency"])} className={fieldClass}>
              <option value="daily">Daily</option>
              <option value="weekly">Weekly</option>
              <option value="monthly">Monthly</option>
            </select>
          </label>
          <label className="grid min-w-0 gap-1 text-sm font-semibold md:col-span-2">
            Recipients (comma-separated emails)
            <input disabled={creating} value={recipients} onChange={(e) => setRecipients(e.target.value)} type="email" multiple className={fieldClass} />
            <span className="text-sm font-normal text-[var(--fm-ink2)]">Leave blank to save PDFs under Reports without sending email.</span>
          </label>
          {createError && (
            <p role="alert" className="text-sm md:col-span-2">
              {createError}
            </p>
          )}
          <div className="md:col-span-2">
            <Button type="submit" disabled={creating}>
              {creating ? "Creating..." : "Create schedule"}
            </Button>
          </div>
        </form>
      )}

      <ListPages {...list.pagination} />
      {schedules.length === 0 ? (
        <div className="rounded-lg border border-[var(--fm-line)] bg-[var(--fm-bg)] p-8 text-center">
          <p className="text-[var(--fm-ink2)]">No schedules configured.{supported.length > 0 && " Create one to get started."}</p>
        </div>
      ) : (
        <div className="space-y-4">
          {schedules.map((schedule) => (
            <div key={schedule.id} className="rounded-lg border border-[var(--fm-line)] p-4">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="min-w-0 flex-1">
                  <h4 className="font-semibold text-[var(--fm-ink)]">{frameworkName(schedule.framework)}</h4>
                  <p className="text-sm text-[var(--fm-ink2)]">
                    {schedule.frequency.charAt(0).toUpperCase() + schedule.frequency.slice(1)}
                    {!schedule.is_active ? " · Paused" : schedule.next_run && ` · Next run ${utcTime(schedule.next_run)}`}
                  </p>
                  {mapped && !mapped.has(schedule.framework) && (
                    <p className="mt-1 text-sm">Not assessed · This framework has no clause map. Its reports cannot measure coverage.</p>
                  )}
                </div>
                <div className="flex gap-2">
                  <Button
                    size="sm"
                    onClick={() => runNow(schedule.id)}
                    disabled={!schedule.is_active || running !== null}
                  >
                    {running === schedule.id ? "Starting..." : "Run Now"}
                  </Button>
                </div>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

const PAGE_SIZE = 50;
const registerHref = (offset: number) => `/compliance-automation?tab=violations${offset ? `&offset=${offset}` : ""}`;

function ViolationsSection({ target, onSaved }: { target?: string | null; onSaved: () => void }) {
  const start = Number(useSearchParams().get("offset"));
  const offset = Number.isSafeInteger(start) && start > 0 && start % PAGE_SIZE === 0 ? start : 0;
  const detail = useOrgResource<ComplianceViolation>(target ? `/api/v1/compliance/violations/${encodeURIComponent(target)}` : null);
  if (target === undefined) return <RecentViolations offset={offset} onSaved={onSaved} />;

  return (
    <div>
      <Link className="mb-4 inline-block font-semibold underline" href={registerHref(offset)}>View recent violations</Link>
      {!target ? <p role="alert">This link needs one violation ID.</p>
        : detail.loading ? <p role="status">Loading violation...</p>
        : detail.error || detail.data?.id !== target
          ? <ReadError message={`Violation unavailable. ${detail.error || "The requested record was not returned."}`} retry={detail.reload} />
          : <ViolationCard initial={detail.data} offset={offset} onSaved={onSaved} />}
    </div>
  );
}

function RecentViolations({ offset, onSaved }: { offset: number; onSaved: () => void }) {
  const { selectedOrg } = useOrg();
  const { rows: violations, total, loading: isLoading, error, reload } = useComplianceList<ComplianceViolation>("violations", `?limit=${PAGE_SIZE}&offset=${offset}`);

  if (isLoading) {
    return <div className="text-center text-[var(--fm-ink2)]">Loading violations...</div>;
  }

  if (error) return <>
    <ReadError message={`Violations unavailable. ${error}`} retry={reload} />
    {offset > 0 && <Link className="font-semibold underline" href={registerHref(0)}>View recent violations</Link>}
  </>;

  if (violations.length === 0) {
    return (
      <div className="rounded-lg border border-[var(--fm-line)] p-8 text-center">
        <h2 className="text-lg font-bold">No recorded violations</h2>
        <p className="mt-2">The violation register for {selectedOrg?.name} contains no records across all dates. Assessment coverage is unknown.</p>
      </div>
    );
  }

  return (
    <div>
      <h2 className="text-2xl font-semibold text-[var(--fm-ink)]">Compliance Violations</h2>
      <div className="mb-6 flex flex-wrap justify-between gap-2">
        <p>Showing {offset + 1}–{offset + violations.length} of {total} recorded violations for {selectedOrg?.name} across all dates.</p>
        <nav className="flex gap-4 font-semibold underline" aria-label="Violation pages">
          {offset > 0 && <Link href={registerHref(offset - PAGE_SIZE)}>Previous</Link>}
          {total !== null && offset + violations.length < total && <Link href={registerHref(offset + PAGE_SIZE)}>Next</Link>}
        </nav>
      </div>
      <div className="space-y-4">
        {violations.map((violation) => (
          <ViolationCard key={violation.id} initial={violation} offset={offset} onSaved={onSaved} />
        ))}
      </div>
    </div>
  );
}

function ReportsSection({ reportId }: { reportId: string | null }) {
  const { selectedOrg } = useOrg();
  const [downloading, setDownloading] = useState<string | null>(null);
  const [downloadError, setDownloadError] = useState<string | null>(null);
  const orgId = selectedOrg?.id;
  const activeOrg = useRef(orgId);
  useEffect(() => {
    activeOrg.current = orgId;
    return () => { activeOrg.current = undefined; };
  }, [orgId]);
  const { rows: reports, pagination, loading: isLoading, error, reload } = usePagedList<ComplianceReport>("reports", true, reportId);

  async function download(id: string) {
    if (!orgId || downloading) return;
    setDownloading(id);
    setDownloadError(null);
    try {
      const path = withOrg(`/api/v1/compliance/reports/${encodeURIComponent(id)}/download`, orgId);
      const result = await apiClient.get<Blob>(path, { responseType: "blob" });
      if (activeOrg.current !== orgId) return;
      if (!result.success || result.data?.type !== "application/pdf") {
        throw new Error(result.error || "Report unavailable");
      }
      const link = document.createElement("a");
      link.href = URL.createObjectURL(result.data);
      link.download = `compliance-${id}.pdf`;
      link.click();
      URL.revokeObjectURL(link.href);
    } catch (err) {
      if (activeOrg.current === orgId) setDownloadError(err instanceof Error ? err.message : "Download failed");
    } finally {
      setDownloading(null);
    }
  }

  if (error) return <ReadError message={`Report history unavailable. ${error}`} retry={reload} />;
  if (isLoading) {
    return <div className="text-center text-[var(--fm-ink2)]">Loading reports...</div>;
  }

  return (
    <div>
      <h2 className="mb-6 text-2xl font-semibold text-[var(--fm-ink)]">Generated Reports</h2>
      {reportId ? (
        <Button asChild className="mb-4" variant="outline"><Link href={pageHref("reports")}>View recent reports</Link></Button>
      ) : <ListPages {...pagination} />}
      {downloadError && <p role="alert" className="mb-4">{downloadError}</p>}
      {reports.length === 0 ? (
        <div className="rounded-lg border border-[var(--fm-line)] bg-[var(--fm-bg)] p-8 text-center">
          <p className="text-[var(--fm-ink2)]">{reportId ? "This report is unavailable in the selected organisation." : "No reports recorded."}</p>
        </div>
      ) : (
        <table className="block w-full text-left text-sm text-[var(--fm-ink)] xl:table">
          <thead className="sr-only bg-[var(--fm-bg)] xl:not-sr-only xl:table-header-group">
            <tr>
              {["System", "Framework", "Status", "Measured coverage", "Generated", "Action"].map((heading) => (
                <th key={heading} scope="col" className="px-3 py-3 font-semibold">{heading}</th>
              ))}
            </tr>
          </thead>
          <tbody className="block xl:table-row-group">
            {reports.map((report) => {
              const name = report.system_name?.trim();
              const system = name || report.system_id || "System not recorded";
              const framework = frameworkName(report.framework);
              const generated = utcTime(report.generated_at);
              const identity = name && report.system_id ? `${name} (${report.system_id})` : system;
              return (
                <tr key={report.id} className="grid gap-2 border-t border-[var(--fm-line)] py-4 xl:table-row xl:[&>*]:px-3 xl:[&>*]:py-4">
                  <th scope="row" className="min-w-0 font-semibold [overflow-wrap:anywhere] xl:w-1/4">
                    {system}
                    {name && report.system_id && (
                      <span className="mt-1 block font-mono text-xs font-normal text-[var(--fm-ink2)]">{report.system_id}</span>
                    )}
                  </th>
                  <td>{framework}</td>
                  <td>{report.status}</td>
                  <td>
                    <span className="xl:hidden">Measured coverage · </span>
                    {report.status === "Not assessed" ? "Unavailable" : `${report.overall_score}%`}
                  </td>
                  <td className="text-[var(--fm-ink2)]"><span className="xl:hidden">Generated </span>{generated}</td>
                  <td>
                    <Button
                      size="sm" variant="outline"
                      aria-label={`Download ${framework} report for ${identity}, ${generated}`}
                      onClick={() => download(report.id)} disabled={!!downloading || !orgId}
                    >
                      <IconDownload aria-hidden />
                      {downloading === report.id ? "Downloading…" : "Download"}
                    </Button>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
    </div>
  );
}
