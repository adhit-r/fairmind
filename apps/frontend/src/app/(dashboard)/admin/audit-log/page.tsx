/**
 * Audit Log Viewer Page
 *
 * Admin interface for viewing audit logs and user action history.
 * Provides compliance-ready audit trail for regulatory reporting.
 */

"use client";

import { Suspense, useState, useEffect } from "react";
import { usePathname, useSearchParams } from "next/navigation";
import { apiClient as api } from "@/lib/api/api-client";
import { useOrg } from "@/context/OrgContext";
import { useSystemContext } from "@/components/workflow/SystemContext";
import { useMembers } from "@/astryx/data/settings";
import { IconDownload } from "@tabler/icons-react";

interface AuditLog {
  id: string;
  user_id: string;
  action: string;
  resource_type: string;
  resource_id: string;
  status: string;
  timestamp: string;
  ip_address: string;
  user_agent: string;
  details: Record<string, any>;
  error_message?: string;
}

const RANGES = ["7", "30", "90"];
const selectClass = "rounded-[10px] border border-[var(--fm-line)] bg-white px-3 py-2 text-sm";

export default function AdminAuditLogPage() {
  return (
    <Suspense fallback={null}>
      <AuditLogView />
    </Suspense>
  );
}

function AuditLogView() {
  const [logs, setLogs] = useState<AuditLog[]>([]);
  const [total, setTotal] = useState<number | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [limit] = useState(25);

  // Every filter lives in the query string, so a link, a reload and Back all show the same slice.
  const pathname = usePathname();
  const query = useSearchParams();
  const system = query.get("system") ?? "";
  const who = query.get("who") ?? "";
  const days = RANGES.includes(query.get("days") ?? "") ? (query.get("days") as string) : "";
  const page = Math.max(1, Number(query.get("page")) || 1);
  const setParam = (changes: Record<string, string>) => {
    // Read the address itself: two quick changes must not overwrite each other from a stale render.
    const next = new URLSearchParams(window.location.search);
    for (const [key, value] of Object.entries(changes)) {
      if (value) next.set(key, value);
      else next.delete(key);
    }
    // Next's useSearchParams follows history.pushState, and the address changes at once.
    window.history.pushState(null, "", `${pathname}${next.size ? `?${next}` : ""}`);
  };
  const setFilter = (key: string, value: string) => setParam({ [key]: value, page: "" });
  const setPage = (n: number) => setParam({ page: n > 1 ? String(n) : "" });

  const { selectedOrg } = useOrg();
  const { systems } = useSystemContext();
  const members = useMembers(selectedOrg?.id).data;

  // Fetch audit logs on mount and filter change
  useEffect(() => {
    const fetchLogs = async () => {
      try {
        setIsLoading(true);
        const params = new URLSearchParams({
          limit: limit.toString(),
          offset: ((page - 1) * limit).toString(),
          ...(system && { system_id: system }),
          ...(who && { actor: who }),
          ...(days && { since: new Date(Date.now() - Number(days) * 86_400_000).toISOString() }),
        });

        const response = await api.get<{ logs: AuditLog[]; total?: number }>(
          `/api/v1/audit-logs?${params}`
        );
        if (!response.success) {
          // An audit log that silently shows nothing would read as "nothing happened".
          setLogs([]);
          setError(response.error || "The audit log could not be loaded.");
          return;
        }
        setLogs(response.data?.logs || []);
        setTotal(response.data?.total ?? null);
        setError(null);
      } catch (err) {
        setLogs([]);
        setError(err instanceof Error ? err.message : "The audit log could not be loaded.");
      } finally {
        setIsLoading(false);
      }
    };

    fetchLogs();
  }, [system, who, days, page, limit]);

  const getStatusColor = (status: string) => {
    return status === "success"
      ? "text-green-600 font-semibold"
      : "text-red-600 font-semibold";
  };

  const formatDate = (date: string) => {
    return new Date(date).toLocaleString();
  };

  const handleExportCSV = () => {
    // Convert logs to CSV
    const headers = [
      "Timestamp",
      "User",
      "Action",
      "Resource Type",
      "Status",
      "IP Address",
    ];
    const rows = logs.map((log) => [
      formatDate(log.timestamp),
      log.user_id,
      log.action,
      log.resource_type,
      log.status,
      log.ip_address,
    ]);

    const csvContent =
      [headers, ...rows].map((row) => row.map((cell) => `"${cell}"`).join(",")).join("\n");

    const blob = new Blob([csvContent], { type: "text/csv" });
    const url = window.URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `audit-log-${new Date().toISOString().split("T")[0]}.csv`;
    a.click();
  };

  return (
    <div className="min-w-0">
      <div className="mx-auto max-w-7xl">
        {/* Header */}
        <div className="mb-8 border-b border-[var(--fm-line)] pb-6">
          <h1 className="text-[30px] font-semibold tracking-[-.03em] text-black">Audit Log</h1>
          <p className="mt-2 text-gray-600">
            View audit trail of user actions for compliance and security
          </p>
        </div>

        {/* Actions */}
        <div className="mb-6 flex flex-wrap gap-4">
          <button
            onClick={handleExportCSV}
            className="flex items-center gap-2 rounded-full bg-[var(--fm-ink)] px-4 py-2 font-semibold text-white"
          >
            <IconDownload size={20} />
            Export as CSV
          </button>
        </div>

        {/* Filters */}
        <div className="mb-6 flex flex-wrap items-end gap-4">
          <label className="grid gap-1 text-sm text-[var(--fm-ink2)]">
            System
            <select className={selectClass} value={system} onChange={(e) => setFilter("system", e.target.value)}>
              <option value="">All systems</option>
              {systems.map((s) => (
                <option key={s.id} value={s.id}>{s.name}</option>
              ))}
            </select>
          </label>
          <label className="grid gap-1 text-sm text-[var(--fm-ink2)]">
            Who
            <select className={selectClass} value={who} onChange={(e) => setFilter("who", e.target.value)}>
              <option value="">Everyone</option>
              {members.map((m) => (
                <option key={m.user_id} value={m.user_id}>{m.name || m.email || m.user_id}</option>
              ))}
            </select>
          </label>
          <label className="grid gap-1 text-sm text-[var(--fm-ink2)]">
            When
            <select className={selectClass} value={days} onChange={(e) => setFilter("days", e.target.value)}>
              <option value="">All time</option>
              {RANGES.map((d) => (
                <option key={d} value={d}>Last {d} days</option>
              ))}
            </select>
          </label>
          <p role="status" className="pb-2 text-sm text-[var(--fm-ink2)]">
            {total === null ? "" : `${total} ${total === 1 ? "entry" : "entries"}`}
          </p>
        </div>

        {/* Content */}
        {isLoading ? (
          <div className="flex justify-center">
            <div className="h-12 w-12 animate-spin rounded-full border-2 border-[var(--fm-line)] border-t-[var(--fm-ink)]" />
          </div>
        ) : error ? (
          <div role="alert" className="p-8 fm-card text-center">
            <h3 className="text-xl font-semibold text-[var(--fm-ink)]">The audit log could not be loaded</h3>
            <p className="mt-2 text-[var(--fm-ink2)]">{error}</p>
          </div>
        ) : logs.length === 0 ? (
          <div className="p-8 fm-card">
            <div className="text-center">
              <h3 className="text-xl font-bold text-black">No Audit Logs</h3>
              <p className="mt-2 text-gray-600">
                Audit logs will appear here as users interact with FairMind.
                The audit logging system tracks all significant actions for
                compliance and security purposes.
              </p>
            </div>
          </div>
        ) : (
          <div className="overflow-x-auto fm-card">
            <table className="w-full">
              <thead className="border-b border-[var(--fm-line)] bg-gray-100">
                <tr>
                  <th scope="col" className="px-6 py-4 text-left font-bold text-black">
                    Timestamp
                  </th>
                  <th scope="col" className="px-6 py-4 text-left font-bold text-black">
                    User
                  </th>
                  <th scope="col" className="px-6 py-4 text-left font-bold text-black">
                    Action
                  </th>
                  <th scope="col" className="px-6 py-4 text-left font-bold text-black">
                    Resource
                  </th>
                  <th scope="col" className="px-6 py-4 text-left font-bold text-black">
                    Status
                  </th>
                  <th scope="col" className="px-6 py-4 text-left font-bold text-black">
                    IP Address
                  </th>
                </tr>
              </thead>
              <tbody>
                {logs.map((log) => (
                  <tr
                    key={log.id}
                    className="border-b border-gray-200 hover:bg-gray-50"
                  >
                    <td className="px-6 py-4 font-mono text-sm text-gray-600">
                      {formatDate(log.timestamp)}
                    </td>
                    <td className="px-6 py-4 text-gray-800">{log.user_id}</td>
                    <td className="px-6 py-4 font-semibold text-black">
                      {log.action}
                    </td>
                    <td className="px-6 py-4 text-gray-600">
                      {log.resource_type}
                      {log.resource_id && ` (${log.resource_id.substring(0, 8)})`}
                    </td>
                    <td className={`px-6 py-4 ${getStatusColor(log.status)}`}>
                      {log.status}
                    </td>
                    <td className="px-6 py-4 font-mono text-sm text-gray-600">
                      {log.ip_address}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {/* Pagination */}
        {logs.length > 0 && (
          <div className="mt-6 flex items-center justify-between">
            <p className="text-gray-600">
              Page {page} • Showing {logs.length}
              {total !== null && ` of ${total}`} entries
            </p>
            <div className="flex gap-2">
              <button
                onClick={() => setPage(Math.max(1, page - 1))}
                disabled={page === 1}
                className="rounded-lg border border-[var(--fm-line)] px-4 py-2 font-bold disabled:opacity-50"
              >
                Previous
              </button>
              <button
                onClick={() => setPage(page + 1)}
                disabled={logs.length < limit}
                className="rounded-lg border border-[var(--fm-line)] px-4 py-2 font-bold disabled:opacity-50"
              >
                Next
              </button>
            </div>
          </div>
        )}

        {/* Info Box */}
        <div className="mt-8 rounded-lg border border-[var(--fm-line)] bg-white p-6">
          <h3 className="mb-2 font-bold text-black">Audit Trail Information</h3>
          <p className="text-gray-600">
            All user actions are logged for compliance and security purposes.
            Audit logs include user identity, timestamp, action performed,
            affected resource, and result status. This information is essential
            for regulatory compliance and security investigations.
          </p>
        </div>
      </div>
    </div>
  );
}
