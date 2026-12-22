import type { ScheduleCreateRequest } from "@/lib/api/compliance-automation-service";

// Keep only the request fingerprint and a random key in this tab, never the
// recipient addresses. In browsers blocking storage, keep retries in memory.
const pendingSchedules = new Map<string, string>();
export async function scheduleAttempt(userId: string, orgId: string, input: ScheduleCreateRequest) {
  const bytes = new TextEncoder().encode(JSON.stringify([userId, orgId, input]));
  const hash = await crypto.subtle.digest("SHA-256", bytes);
  const name = "fairmind.schedule." + Array.from(new Uint8Array(hash), (b) => b.toString(16).padStart(2, "0")).join("");
  let key = pendingSchedules.get(name);
  try {
    key ??= sessionStorage.getItem(name) ?? crypto.randomUUID();
    sessionStorage.setItem(name, key);
  } catch {
    key ??= crypto.randomUUID();
    pendingSchedules.set(name, key);
  }
  return {
    key,
    clear() {
      pendingSchedules.delete(name);
      try { sessionStorage.removeItem(name); } catch { /* Storage is unavailable. */ }
    },
  };
}
