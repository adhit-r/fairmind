'use client'

import { useCallback, useEffect, useState } from 'react'
import { apiClient, type ApiResponse } from '@/lib/api/api-client'

export interface OrgMember {
  id: string
  user_id: string
  email: string | null
  name: string | null
  role: string
  status: string
  joined_at: string | null
}
export interface OrgRole {
  id: string
  name: string
  description: string | null
  permissions: string[]
  is_system_role: boolean
}
export interface ApiKeyRow {
  name: string
  description: string | null
  created_at: string | null
  expires_at: string | null
}
export interface AuditEntry {
  id: string
  user_id: string
  action: string
  resource_type: string
  resource_id: string | null
  status: 'success' | 'failure'
  error_message: string | null
  changes?: Record<string, unknown>
  created_at: string | null
}

/** Loads one GET and exposes reload. `path` null means nothing to load yet. */
function useGet<T>(path: string | null, pick: (raw: any) => T, empty: T) {
  const [data, setData] = useState<T>(empty)
  const [loading, setLoading] = useState(Boolean(path))
  const [error, setError] = useState<string | null>(null)

  const reload = useCallback(async () => {
    if (!path) return
    setLoading(true)
    const res: ApiResponse<unknown> = await apiClient.get(path)
    setError(res.success ? null : res.error || 'Could not load this')
    if (res.success && res.data) setData(pick(res.data))
    setLoading(false)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path])

  useEffect(() => {
    void reload()
  }, [reload])
  return { data, loading, error, reload }
}

const orgPath = (orgId: string | undefined, tail: string) => (orgId ? `/api/v1/organizations/${orgId}/${tail}` : null)
const EMPTY_MEMBERS = [] as OrgMember[]
const EMPTY_ROLES = [] as OrgRole[]
const EMPTY_KEYS = [] as ApiKeyRow[]

export const useMembers = (orgId?: string) => useGet<OrgMember[]>(orgPath(orgId, 'members'), (r) => r.members ?? [], EMPTY_MEMBERS)

/** The members endpoint defaults to 50 rows. Expand only when the picker needs more. */
export function useAssignmentMembers(orgId?: string) {
  const first = useGet(orgPath(orgId, 'members'), (r) => r as { members: OrgMember[]; total: number }, { members: EMPTY_MEMBERS, total: 0 })
  const { members, total } = first.data
  const more = Array.isArray(members) && Number.isInteger(total) && total > members.length
  const directory = useGet<OrgMember[] | null>(more ? orgPath(orgId, `members?limit=${total}`) : null, (r) => r.members ?? [], null)
  if (more) return { ...directory, data: directory.data ?? EMPTY_MEMBERS, loading: directory.loading || (!directory.error && directory.data === null) }
  return { ...first, data: Array.isArray(members) ? members : EMPTY_MEMBERS }
}
export const useRoles = (orgId?: string) => useGet<OrgRole[]>(orgPath(orgId, 'roles'), (r) => r.roles ?? [], EMPTY_ROLES)
export interface PendingInvitation {
  id: string
  email: string
  role: string
  expires_at: string | null
  created_at: string | null
}
const EMPTY_INVITES = [] as PendingInvitation[]
/** Pending invitations; owners and admins only, so pass `enabled` false for anyone else. */
export const useInvitations = (orgId: string | undefined, enabled: boolean) =>
  useGet<PendingInvitation[]>(enabled ? orgPath(orgId, 'invitations') : null, (r) => r.invitations ?? [], EMPTY_INVITES)
export interface OrgDomain { id: string; domain: string; verified_via: string; created_at: string | null }
export interface JoinRequest { id: string; email: string; name: string; message: string | null; created_at: string | null }
const EMPTY_DOMAINS = [] as OrgDomain[]
const EMPTY_JOINS = [] as JoinRequest[]
export const useDomains = (orgId?: string) => useGet<OrgDomain[]>(orgPath(orgId, 'domains'), (r) => r.domains ?? [], EMPTY_DOMAINS)
/** Sign-ups on this org's domains waiting for an owner or admin; pass `enabled` false for anyone else. */
export const useJoinRequests = (orgId: string | undefined, enabled: boolean) =>
  useGet<JoinRequest[]>(enabled ? orgPath(orgId, 'join-requests') : null, (r) => r.requests ?? [], EMPTY_JOINS)
export const useApiKeys = () => useGet<ApiKeyRow[]>('/api/v1/auth/api-keys', (r) => r.api_keys ?? [], EMPTY_KEYS)

/** Pending access requests; platform admins only (the endpoint answers 403 to anyone else). */
export interface PlatformUser {
  id: string
  email: string
  username: string
  name: string
  roles: string[]
  is_active: boolean
  last_login: string | null
}
const EMPTY_USERS = [] as PlatformUser[]
/** Users of the caller's organisation, from the platform-admin users endpoint (the backend caps it at 100). */
export const usePlatformUsers = (enabled: boolean) =>
  useGet<PlatformUser[]>(enabled ? '/api/v1/auth/users' : null, (r) => r.users ?? [], EMPTY_USERS)

export const usePendingAccessRequests = (enabled: boolean) =>
  useGet<{ id: string; join: boolean }[]>(enabled ? '/api/v1/registrations?status_filter=pending' : null, (r) => r.requests ?? [], [])

export const PAGE_SIZE = 25
/** Audit log filters; the endpoint applies them to the whole log. `since` is an ISO time. */
export interface AuditFilters {
  system?: string
  who?: string
  since?: string
}
const EXPORT_PAGE = 500
const auditPath = (orgId: string | undefined, f: AuditFilters, skip: number, limit: number) => {
  const q = new URLSearchParams({ skip: String(skip), limit: String(limit) })
  if (f.system) q.set('system_id', f.system)
  if (f.who) q.set('user_id', f.who)
  if (f.since) q.set('since', f.since)
  return orgPath(orgId, `audit-logs?${q}`)
}
export function useOrgAuditLog(orgId: string | undefined, page: number, filters: AuditFilters = {}) {
  return useGet<{ logs: AuditEntry[]; total: number }>(
    auditPath(orgId, filters, page * PAGE_SIZE, PAGE_SIZE),
    (r) => ({ logs: r.logs ?? [], total: r.total ?? 0 }),
    { logs: [], total: 0 },
  )
}
/** Every entry matching the filters, newest first, read a page at a time for export. */
export async function fetchAuditLog(orgId: string, filters: AuditFilters): Promise<AuditEntry[]> {
  const all: AuditEntry[] = []
  for (let skip = 0; ; skip += EXPORT_PAGE) {
    const res = await apiClient.get<{ logs?: AuditEntry[]; total?: number }>(auditPath(orgId, filters, skip, EXPORT_PAGE) as string)
    if (!res.success || !res.data) throw new Error(res.error || 'The audit log could not be exported')
    const logs = res.data.logs ?? []
    all.push(...logs)
    if (logs.length < EXPORT_PAGE || all.length >= (res.data.total ?? 0)) return all
  }
}

export const inviteMember = (orgId: string, email: string, role: string) =>
  apiClient.post(`/api/v1/organizations/${orgId}/members/invite`, { email, role })
export const changeMemberRole = (orgId: string, memberId: string, role: string) =>
  apiClient.put(`/api/v1/organizations/${orgId}/members/${memberId}`, { role })
export const removeMember = (orgId: string, memberId: string) =>
  apiClient.delete(`/api/v1/organizations/${orgId}/members/${memberId}`)
export const setMemberStatus = (orgId: string, memberId: string, status: 'active' | 'suspended') =>
  apiClient.put(`/api/v1/organizations/${orgId}/members/${memberId}`, { status })
export const transferOwnership = (orgId: string, memberId: string) =>
  apiClient.post(`/api/v1/organizations/${orgId}/transfer-ownership`, { member_id: memberId })
export const leaveOrganisation = (orgId: string) => apiClient.post(`/api/v1/organizations/${orgId}/leave`, {})
export const addDomain = (orgId: string, domain: string) => apiClient.post(`/api/v1/organizations/${orgId}/domains`, { domain }, { enableRetry: false })
export const removeDomain = (orgId: string, id: string) => apiClient.delete(`/api/v1/organizations/${orgId}/domains/${id}`)
export const approveJoin = (orgId: string, id: string, role: string) =>
  apiClient.post(`/api/v1/organizations/${orgId}/join-requests/${id}/approve`, { role }, { enableRetry: false })
export const denyJoin = (orgId: string, id: string) => apiClient.post(`/api/v1/organizations/${orgId}/join-requests/${id}/deny`, {}, { enableRetry: false })
export const revokeInvitation = (orgId: string, invitationId: string) =>
  apiClient.delete(`/api/v1/organizations/${orgId}/invitations/${invitationId}`)
export const createApiKey = (name: string, description: string) =>
  apiClient.post<{ api_key: string; name: string; expires_at: string | null }>('/api/v1/auth/api-keys', {
    name,
    ...(description ? { description } : {}),
  })
export const deleteApiKey = (name: string) => apiClient.delete(`/api/v1/auth/api-keys/${encodeURIComponent(name)}`)
