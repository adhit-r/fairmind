'use client'

import '@/astryx/pages/settings.css'
import '@/astryx/pages/tasks.css'
import { Suspense, useMemo, useState } from 'react'
import { useSearchParams } from 'next/navigation'
import { Banner } from '@astryxdesign/core/Banner'
import { Button } from '@astryxdesign/core/Button'
import { Dialog, DialogHeader } from '@astryxdesign/core/Dialog'
import { EmptyState } from '@astryxdesign/core/EmptyState'
import { HStack, VStack } from '@astryxdesign/core/Layout'
import { MetadataList, MetadataListItem } from '@astryxdesign/core/MetadataList'
import { Selector } from '@astryxdesign/core/Selector'
import { CodeBlock } from '@astryxdesign/core/CodeBlock'
import { Switch } from '@astryxdesign/core/Switch'
import { apiClient } from '@/lib/api/api-client'
import { useOrgResource } from '@/lib/api/hooks/usePacks'
import { Skeleton } from '@astryxdesign/core/Skeleton'
import { Table, pixel, proportional } from '@astryxdesign/core/Table'
import type { TableColumn } from '@astryxdesign/core/Table'
import { Heading, Text } from '@astryxdesign/core/Text'
import { TextInput } from '@astryxdesign/core/TextInput'
import { Token } from '@astryxdesign/core/Token'
import { List, ListItem } from '@astryxdesign/core/List'

import { useOrg } from '@/context/OrgContext'
import { useSystemContext } from '@/components/workflow/SystemContext'
import { useSession } from '@/context/SessionContext'
import { useIntegrations } from '@/lib/api/hooks/useIntegrations'
import { AIProviderSettings } from '@/components/packs/AIProviderSettings'
import { PlatformConnectionSettings } from '@/components/packs/PlatformConnectionSettings'
import { ReleaseEmailsSection } from '@/components/whatsnew/WhatsNew'
import {
  PAGE_SIZE,
  changeMemberRole,
  createApiKey,
  deleteApiKey,
  inviteMember,
  leaveOrganisation,
  addDomain,
  removeDomain,
  approveJoin,
  denyJoin,
  removeMember,
  revokeInvitation,
  setMemberStatus,
  transferOwnership,
  useApiKeys,
  useInvitations,
  useDomains,
  useJoinRequests,
  useMembers,
  useOrgAuditLog,
  usePlatformUsers,
  fetchAuditLog,
  usePendingAccessRequests,
  useRoles,
  type ApiKeyRow,
  type AuditEntry,
  type OrgMember,
  type PlatformUser,
} from '@/astryx/data/settings'

const SECTIONS = [
  { id: 'organisation', label: 'Organisation' },
  { id: 'ai-provider', label: 'AI provider' },
  { id: 'connections', label: 'Connections' },
  { id: 'team', label: 'Team and roles' },
  { id: 'developers', label: 'Developers' },
  { id: 'audit-log', label: 'Audit log' },
  // Shown to platform admins only: approving a request creates a new organisation.
  { id: 'access-requests', label: 'Platform access' },
  { id: 'platform-users', label: 'User accounts' },
  { id: 'release-emails', label: 'Release emails' },
] as const
type SectionId = (typeof SECTIONS)[number]['id']

const day = (ts: string | null) => {
  if (!ts) return ''
  const d = new Date(ts)
  return Number.isNaN(d.getTime()) ? ts : d.toLocaleString('en-GB', { day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' })
}

export default function SettingsPage() {
  return (
    <Suspense fallback={<div className="fm-page"><Skeleton height={200} /></div>}>
      <Settings />
    </Suspense>
  )
}

function Settings() {
  const requested = useSearchParams().get('section')
  const platformAdmin = useSession().user?.role === 'admin'
  const sections = SECTIONS.filter((s) => !['access-requests', 'platform-users', 'release-emails'].includes(s.id) || platformAdmin)
  const active = sections.find((s) => s.id === requested)?.id ?? 'organisation'
  const setActive = (id: SectionId) => window.history.pushState(null, '', `/settings?section=${id}`)
  const title = sections.find((s) => s.id === active)?.label

  return (
    <div className="fm-page">
      <VStack gap={5}>
        <Heading level={1}>Settings</Heading>
        <div className="fm-st">
          <nav className="fm-st-nav" aria-label="Settings sections">
            <List density="spacious">
              {sections.map((s) => (
                <ListItem key={s.id} label={s.label} isSelected={active === s.id} onClick={() => setActive(s.id)} />
              ))}
            </List>
          </nav>
          <div className="fm-st-body">
            <VStack gap={4}>
              <Heading level={2}>{title}</Heading>
              {active === 'organisation' && <OrganisationSection />}
              {active === 'ai-provider' && (
                <>
                  <Text color="secondary">FairMind uses your organisation&apos;s own model key for Ask FairMind, the plan and agent steps.</Text>
                  <div className="fm-st-embed"><AIProviderSettings /></div>
                </>
              )}
              {active === 'connections' && <ConnectionsSection />}
              {active === 'team' && <TeamSection />}
              {active === 'developers' && <DevelopersSection />}
              {active === 'audit-log' && <AuditSection />}
              {active === 'access-requests' && platformAdmin && <AccessRequestsSection />}
              {active === 'platform-users' && platformAdmin && <PlatformUsersSection />}
              {active === 'release-emails' && platformAdmin && <ReleaseEmailsSection />}
            </VStack>
          </div>
        </div>
      </VStack>
    </div>
  )
}

function AccessRequestsSection() {
  const pending = usePendingAccessRequests(true)
  if (pending.loading) return <Skeleton height={80} />
  if (pending.error) return <Problem message={pending.error} retry={pending.reload} />
  const n = pending.data.filter((r) => !r.join).length
  return (
    <VStack gap={3}>
      <Text color="secondary">
        {n === 0
          ? 'No new workspace requests are waiting. Check this queue even if email notifications are unavailable.'
          : `${n} new workspace ${n === 1 ? 'request is' : 'requests are'} waiting. Platform approval creates a new organisation.`}
      </Text>
      <HStack gap={2} wrap="wrap">
        <Button label="Review platform requests" variant={n ? 'primary' : 'secondary'} href="/admin/registrations" />
        <Button label="Team join requests" href="/settings?section=team#join-requests" />
      </HStack>
    </VStack>
  )
}

function PlatformUsersSection() {
  const users = usePlatformUsers(true)
  const columns: TableColumn<PlatformUser & Record<string, unknown>>[] = [
    { key: 'name', header: 'Name', width: proportional(2), renderCell: (u) => <Text maxLines={1}>{u.name || u.username}</Text> },
    { key: 'email', header: 'Email', width: proportional(2), renderCell: (u) => <Text color="secondary" maxLines={1}>{u.email}</Text> },
    {
      key: 'roles',
      header: 'Roles',
      width: proportional(2),
      renderCell: (u) => <HStack gap={1}>{u.roles.map((r) => <Token key={r} size="sm" label={r} />)}</HStack>,
    },
    {
      key: 'status',
      header: 'Status',
      width: pixel(110),
      renderCell: (u) => <Token size="sm" color={u.is_active ? 'green' : 'red'} label={u.is_active ? 'Active' : 'Inactive'} />,
    },
    { key: 'login', header: 'Last login', width: pixel(170), renderCell: (u) => <Text color="secondary" hasTabularNumbers>{u.last_login ? day(u.last_login) : 'Never'}</Text> },
  ]
  if (users.loading) return <Skeleton height={120} />
  if (users.error) return <Problem message={users.error} retry={users.reload} />
  if (users.data.length === 0) return <Text color="secondary">No users found.</Text>
  return (
    <VStack gap={3}>
      <Text color="secondary">Accounts in this organisation, newest 100, with sign-in status. Users are synced at sign-in; roles are changed in the identity provider.</Text>
      <Table<PlatformUser & Record<string, unknown>> data={users.data as (PlatformUser & Record<string, unknown>)[]} columns={columns} idKey="id" density="balanced" textOverflow="truncate" />
    </VStack>
  )
}

function Problem({ message, retry }: { message: string; retry?: () => void }) {
  return <EmptyState title="This could not load" description={message} actions={retry ? <Button label="Try again" onClick={retry} /> : undefined} isCompact />
}

function OrganisationSection() {
  const { selectedOrg, isLoading, error } = useOrg()
  if (isLoading) return <Skeleton height={120} />
  if (error || !selectedOrg) return <Problem message={error ?? 'No organisation is selected.'} />
  return (
    <VStack gap={4}>
      <MetadataList columns="multi" orientation="vertical" label={{ position: 'top' }}>
        <MetadataListItem label="Name">{selectedOrg.name}</MetadataListItem>
        <MetadataListItem label="Your role">{selectedOrg.role}</MetadataListItem>
        {selectedOrg.domain && <MetadataListItem label="Domain">{selectedOrg.domain}</MetadataListItem>}
        <MetadataListItem label="Created">{day(selectedOrg.created_at)}</MetadataListItem>
      </MetadataList>
      <DomainsSetting orgId={selectedOrg.id} canChange={['owner', 'admin'].includes(String(selectedOrg.role).toLowerCase())} />
      <ReleaseGateSetting canChange={['owner', 'admin'].includes(String(selectedOrg.role).toLowerCase())} orgId={selectedOrg.id} />
      <Banner status="info" title="The name is read-only for now" description="There is no way to rename an organisation from the app yet." />
    </VStack>
  )
}

/** Email domains this org owns: anyone who signs up from one asks to join here instead of making a new org. */
function DomainsSetting({ orgId, canChange }: { orgId: string; canChange: boolean }) {
  const domains = useDomains(orgId)
  const me = useSession().user
  const [value, setValue] = useState('')
  const [failure, setFailure] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const mine = me?.email?.split('@')[1] ?? ''
  async function run(call: () => Promise<{ success: boolean; error?: string }>) {
    setBusy(true)
    setFailure(null)
    const res = await call()
    setBusy(false)
    if (res.success) {
      setValue('')
      domains.reload()
    } else setFailure(res.error || 'That did not work')
  }
  return (
    <VStack gap={2}>
      <Heading level={3}>Email domains</Heading>
      <Text color="secondary">
        People who sign up with an address on these domains ask to join this organisation, and an owner or admin approves them under Team. Nobody can start a second organisation on them.
      </Text>
      {failure && <Banner status="error" title={failure} isDismissable onDismiss={() => setFailure(null)} />}
      {domains.loading ? (
        <Skeleton height={40} />
      ) : domains.data.length === 0 ? (
        <Text color="secondary">No domains yet.</Text>
      ) : (
        <List>
          {domains.data.map((d) => (
            <ListItem
              key={d.id}
              label={d.domain}
              description={d.verified_via === 'owner_email' ? 'Proved by an owner or admin address on it' : 'Added by the FairMind team'}
              endContent={canChange ? <Button label="Remove" size="sm" variant="ghost" isDisabled={busy} onClick={() => void run(() => removeDomain(orgId, d.id))} /> : undefined}
            />
          ))}
        </List>
      )}
      {canChange && (
        <HStack gap={2} vAlign="end" wrap="wrap">
          <TextInput label="Add a domain" description={mine ? `You can add ${mine}, the domain of your own address.` : undefined} value={value} onChange={setValue} />
          <Button label="Add" variant="secondary" isDisabled={!value.trim() || busy} onClick={() => void run(() => addDomain(orgId, value.trim()))} />
        </HStack>
      )}
    </VStack>
  )
}

/** Whether environmental impact counts in this organisation's release decisions. Off unless an owner or admin turns it on. */
function ReleaseGateSetting({ orgId, canChange }: { orgId: string; canChange: boolean }) {
  const setting = useOrgResource<{ environmentalGate: boolean }>('/api/v1/ai-governance/release-gate/settings')
  const [failure, setFailure] = useState<string | null>(null)
  async function change(on: boolean) {
    setFailure(null)
    const res = await apiClient.put(`/api/v1/ai-governance/release-gate/settings?org_id=${encodeURIComponent(orgId)}`, { environmentalGate: on })
    if (res.success) setting.reload()
    else setFailure(res.error || 'The setting could not be saved')
  }
  return (
    <VStack gap={2}>
      <Heading level={3}>Release gate</Heading>
      {setting.error ? (
        <Problem message={setting.error} retry={setting.reload} />
      ) : (
        <Switch
          label="Count environmental impact in release decisions"
          description={
            canChange
              ? 'When on, every system needs an environmental assessment before it can be approved, and energy use is one of the checks its release confidence is scored on.'
              : 'Only an owner or admin can change this.'
          }
          value={setting.data?.environmentalGate ?? false}
          isLoading={setting.loading}
          isDisabled={!canChange || setting.loading}
          changeAction={change}
        />
      )}
      {failure && <Banner status="error" title={failure} />}
    </VStack>
  )
}

function ConnectionsSection() {
  const { integrations, loading, error, refresh } = useIntegrations()
  return (
    <VStack gap={5}>
      <VStack gap={2}>
        <Heading level={3}>Where FairMind looks for AI systems</Heading>
        {loading ? (
          <Skeleton height={60} />
        ) : error ? (
          <Problem message={error} retry={() => void refresh()} />
        ) : integrations.length === 0 ? (
          <Text color="secondary">No source is connected yet.</Text>
        ) : (
          <VStack gap={1}>
            {integrations.map((i) => (
              <HStack key={i.id} gap={2} vAlign="center" wrap="wrap">
                <Text weight="semibold">{i.name}</Text>
                <Token size="sm" label={i.kind} />
                <Text color="secondary" size="sm">{i.lastSyncedAt ? `Last sync ${day(i.lastSyncedAt)}` : 'Not synced yet'}</Text>
              </HStack>
            ))}
          </VStack>
        )}
        <HStack><Button label="Manage in Discovery" variant="secondary" href="/discovery" /></HStack>
      </VStack>
      <VStack gap={2}>
        <Heading level={3}>Claude Managed Agents</Heading>
        <Text color="secondary">The connection that feeds agent audits.</Text>
        <div className="fm-st-embed"><PlatformConnectionSettings /></div>
      </VStack>
    </VStack>
  )
}

type MemberRow = OrgMember & Record<string, unknown>

/** Built-in roles, as the server enforces them (org_management.BUILT_IN_ROLES and may_mutate). */
const BUILT_IN_ROLES = [
  { value: 'owner', label: 'Owner', what: 'Everything an admin can do, and the only role that can grant, change or remove owners' },
  { value: 'admin', label: 'Admin', what: 'Invites people, changes roles below owner, and manages settings' },
  { value: 'editor', label: 'Editor', what: 'Adds and changes AI systems, evidence and policies' },
  { value: 'viewer', label: 'Viewer', what: 'Reads everything, changes nothing' },
]
const roleLabel = (role: string) => BUILT_IN_ROLES.find((r) => r.value === role)?.label ?? role

function TeamSection() {
  const { selectedOrg } = useOrg()
  const me = useSession().user
  const orgId = selectedOrg?.id
  const members = useMembers(orgId)
  const roles = useRoles(orgId)
  const myRole = selectedOrg?.role
  // Owners and admins manage people; only an owner touches the owner role.
  const canManage = myRole === 'owner' || myRole === 'admin'
  const isOwner = myRole === 'owner'
  const invitations = useInvitations(orgId, canManage)
  const joins = useJoinRequests(orgId, canManage)
  const [joinRole, setJoinRole] = useState<Record<string, string>>({})
  const [inviting, setInviting] = useState(false)
  const [email, setEmail] = useState('')
  const [role, setRole] = useState('editor')
  const [transferTo, setTransferTo] = useState('')
  const [busy, setBusy] = useState<string | null>(null)
  const [failure, setFailure] = useState<string | null>(null)
  const [confirming, setConfirming] = useState<string | null>(null)

  const custom = roles.data.filter((r) => !BUILT_IN_ROLES.some((b) => b.value === r.name)).map((r) => ({ value: r.name, label: r.name }))
  const roleOptions = [...BUILT_IN_ROLES.filter((r) => isOwner || r.value !== 'owner').map(({ value, label }) => ({ value, label })), ...custom]
  const mine = members.data.find((m) => m.user_id === me?.id)
  const others = members.data.filter((m) => m.user_id !== me?.id && m.status === 'active')

  async function run(key: string, call: () => Promise<{ success: boolean; error?: string; message?: string }>, after?: () => void) {
    setBusy(key)
    setFailure(null)
    const res = await call()
    setBusy(null)
    if (res.success) {
      after?.()
      members.reload()
      invitations.reload()
    } else setFailure(res.error || res.message || 'That did not work')
  }

  // An admin can't change or remove an owner; nobody manages their own row here (Leave does that).
  const editable = (m: OrgMember) => canManage && m.user_id !== me?.id && (isOwner || m.role !== 'owner')

  const columns: TableColumn<MemberRow>[] = [
    {
      key: 'person',
      header: 'Person',
      width: proportional(3),
      renderCell: (m) => (
        <VStack gap={0}>
          <Text maxLines={1}>
            {m.name || m.email || m.user_id}
            {m.user_id === me?.id ? ' (you)' : ''}
          </Text>
          {m.name && m.email && <Text color="secondary" size="sm" maxLines={1}>{m.email}</Text>}
        </VStack>
      ),
    },
    {
      key: 'role',
      header: 'Role',
      width: pixel(180),
      renderCell: (m) => !editable(m) ? <Text>{roleLabel(m.role)}</Text> : (
        <Selector
          label={`Role for ${m.name || m.email || 'member'}`}
          isLabelHidden
          size="sm"
          value={m.role}
          options={roleOptions.some((o) => o.value === m.role) ? roleOptions : [...roleOptions, { value: m.role, label: m.role }]}
          onChange={(v: string) => void run(`role-${m.id}`, () => changeMemberRole(orgId!, m.id, v))}
        />
      ),
    },
    { key: 'status', header: 'Status', width: pixel(110), renderCell: (m) => <Token size="sm" color={m.status === 'active' ? 'green' : 'gray'} label={m.status === 'active' ? 'Active' : 'Suspended'} /> },
    ...(!canManage ? [] : [{
      key: 'actions',
      header: '',
      width: pixel(230),
      renderCell: (m) => !editable(m) ? null : confirming === m.id ? (
        <HStack gap={1}>
          <Button label="Confirm remove" size="sm" variant="destructive" isLoading={busy === `rm-${m.id}`} onClick={() => void run(`rm-${m.id}`, () => removeMember(orgId!, m.id), () => setConfirming(null))} />
          <Button label="Keep" size="sm" variant="ghost" onClick={() => setConfirming(null)} />
        </HStack>
      ) : (
        <HStack gap={1}>
          <Button
            label={m.status === 'active' ? 'Suspend' : 'Reactivate'}
            size="sm"
            variant="ghost"
            isLoading={busy === `st-${m.id}`}
            onClick={() => void run(`st-${m.id}`, () => setMemberStatus(orgId!, m.id, m.status === 'active' ? 'suspended' : 'active'))}
          />
          <Button label="Remove" size="sm" variant="ghost" onClick={() => setConfirming(m.id)} />
        </HStack>
      ),
    } satisfies TableColumn<MemberRow>]),
  ]

  if (!orgId) return <Problem message="No organisation is selected." />
  return (
    <VStack gap={5}>
      {failure && <Banner status="error" title={failure} isDismissable onDismiss={() => setFailure(null)} />}
      <VStack gap={2}>
        <HStack hAlign="between" vAlign="center">
          <Heading level={3}>People</Heading>
          {canManage && <Button label="Invite a person" variant="secondary" onClick={() => setInviting(true)} />}
        </HStack>
        {!canManage && <Text color="secondary">Only owners and admins can invite people or change roles. Ask one of them.</Text>}
        {members.loading ? (
          <Skeleton height={120} />
        ) : members.error ? (
          <Problem message={members.error} retry={members.reload} />
        ) : members.data.length === 0 ? (
          <Text color="secondary">No members yet.</Text>
        ) : (
          <Table<MemberRow> data={members.data as MemberRow[]} columns={columns} idKey="id" density="balanced" />
        )}
      </VStack>

      {canManage && (
        <VStack gap={2}>
          <Heading level={3} id="join-requests">Team join requests</Heading>
          <Text color="secondary">Owners and admins review requests from people using a domain registered to {selectedOrg?.name}.</Text>
          {me?.role === 'admin' && <Button label="Review platform requests" variant="ghost" href="/admin/registrations" />}
          {joins.loading ? <Skeleton height={60} /> : joins.error ? <Problem message={joins.error} retry={joins.reload} /> : !joins.data.length ? (
            <Text color="secondary">No team join requests are waiting.</Text>
          ) : <List>
            {joins.data.map((j) => (
              <ListItem
                key={j.id}
                label={`${j.name} · ${j.email}`}
                description={j.message ?? undefined}
                endContent={
                  <HStack gap={1} vAlign="center">
                    <select className="tk-in" aria-label={`Role for ${j.name}`} value={joinRole[j.id] ?? 'editor'} onChange={(e) => setJoinRole((p) => ({ ...p, [j.id]: e.target.value }))} style={{ width: 120, height: 36 }}>
                      {roleOptions.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
                    </select>
                    <Button label="Approve" size="sm" variant="primary" isLoading={busy === `join-${j.id}`} onClick={() => void run(`join-${j.id}`, () => approveJoin(orgId, j.id, joinRole[j.id] ?? 'editor'), () => joins.reload())} />
                    <Button label="Deny" size="sm" variant="ghost" isDisabled={busy !== null} onClick={() => void run(`deny-${j.id}`, () => denyJoin(orgId, j.id), () => joins.reload())} />
                  </HStack>
                }
              />
            ))}
          </List>}
        </VStack>
      )}

      {canManage && invitations.data.length > 0 && (
        <VStack gap={2}>
          <Heading level={3}>Waiting to join</Heading>
          <List>
            {invitations.data.map((i) => (
              <ListItem
                key={i.id}
                label={i.email}
                description={`${roleLabel(i.role)}${i.expires_at ? ` · link works until ${new Date(i.expires_at).toLocaleDateString()}` : ''}`}
                endContent={(isOwner || i.role !== 'owner') ? (
                  <Button label="Revoke" size="sm" variant="ghost" isLoading={busy === `inv-${i.id}`} onClick={() => void run(`inv-${i.id}`, () => revokeInvitation(orgId, i.id))} />
                ) : undefined}
              />
            ))}
          </List>
        </VStack>
      )}

      <VStack gap={2}>
        <Heading level={3}>Roles</Heading>
        {canManage && (
          <p className="text-sm break-words">
            Assign existing roles here. Owners and admins can create custom roles through the API using{' '}
            <code>POST /api/v1/organizations/{orgId}/roles</code>.
          </p>
        )}
        <ul className="fm-st-roles">
          {BUILT_IN_ROLES.map((r) => (
            <li key={r.value}>
              <HStack gap={2} vAlign="center">
                <Text weight="semibold">{r.label}</Text>
                <Token size="sm" label="Built in" />
              </HStack>
              <Text color="secondary" size="sm">{r.what}</Text>
            </li>
          ))}
          {roles.data.filter((r) => custom.some((c) => c.value === r.name)).map((r) => (
            <li key={r.id}>
              <HStack gap={2} vAlign="center">
                <Text weight="semibold">{r.name}</Text>
                <Text color="secondary" size="sm">{r.permissions.length} permission{r.permissions.length === 1 ? '' : 's'}</Text>
              </HStack>
              {r.description && <Text color="secondary" size="sm">{r.description}</Text>}
            </li>
          ))}
        </ul>
      </VStack>

      {isOwner && others.length > 0 && (
        <VStack gap={2}>
          <Heading level={3}>Ownership</Heading>
          <Text color="secondary">Make another member the owner of record. You stay on as an admin.</Text>
          <HStack gap={2} vAlign="end" wrap="wrap">
            <Selector label="New owner" value={transferTo} onChange={setTransferTo} options={others.map((m) => ({ value: m.id, label: m.name || m.email || m.user_id }))} />
            <Button
              label="Transfer ownership"
              variant="secondary"
              isDisabled={!transferTo}
              isLoading={busy === 'transfer'}
              onClick={() => void run('transfer', () => transferOwnership(orgId, transferTo), () => window.location.reload())}
            />
          </HStack>
        </VStack>
      )}

      {mine && (
        <VStack gap={2}>
          <Heading level={3}>Leave {selectedOrg?.name}</Heading>
          <Text color="secondary">
            You lose access straight away. {isOwner ? 'If you are the only owner, transfer ownership first.' : 'An admin can invite you back.'}
          </Text>
          <HStack>
            {confirming === 'leave' ? (
              <HStack gap={1}>
                <Button label="Confirm leave" variant="destructive" isLoading={busy === 'leave'} onClick={() => void run('leave', () => leaveOrganisation(orgId), () => window.location.assign('/dashboard'))} />
                <Button label="Stay" variant="ghost" onClick={() => setConfirming(null)} />
              </HStack>
            ) : (
              <Button label="Leave the organisation" variant="secondary" onClick={() => setConfirming('leave')} />
            )}
          </HStack>
        </VStack>
      )}

      <Dialog isOpen={inviting} onOpenChange={setInviting} width={460}>
        <DialogHeader title="Invite a person" onOpenChange={setInviting} />
        <div className="fm-st-pad">
          <VStack gap={4}>
            <TextInput label="Email" type="email" value={email} onChange={setEmail} />
            <Selector label="Role" value={role} onChange={setRole} options={roleOptions} />
            <Text color="secondary" size="sm">{BUILT_IN_ROLES.find((r) => r.value === role)?.what ?? 'A custom role defined for this organisation'}</Text>
            <HStack gap={2} hAlign="end">
              <Button label="Cancel" variant="ghost" onClick={() => setInviting(false)} />
              <Button
                label="Send invitation"
                variant="primary"
                isDisabled={!email.includes('@') || !role}
                isLoading={busy === 'invite'}
                onClick={() => void run('invite', () => inviteMember(orgId, email.trim(), role), () => { setInviting(false); setEmail('') })}
              />
            </HStack>
          </VStack>
        </div>
      </Dialog>
    </VStack>
  )
}

type KeyRow = ApiKeyRow & Record<string, unknown>

function DevelopersSection() {
  const keys = useApiKeys()
  const [creating, setCreating] = useState(false)
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [busy, setBusy] = useState<string | null>(null)
  const [failure, setFailure] = useState<string | null>(null)
  const [created, setCreated] = useState<string | null>(null)
  const [copied, setCopied] = useState(false)
  const [confirming, setConfirming] = useState<string | null>(null)

  async function create() {
    setBusy('create')
    setFailure(null)
    const res = await createApiKey(name.trim(), description.trim())
    setBusy(null)
    if (res.success && res.data) {
      setCreating(false)
      setName('')
      setDescription('')
      setCopied(false)
      setCreated(res.data.api_key)
      keys.reload()
    } else setFailure(res.error || res.message || 'The key could not be made')
  }

  async function revoke(keyName: string) {
    setBusy(`del-${keyName}`)
    setFailure(null)
    const res = await deleteApiKey(keyName)
    setBusy(null)
    setConfirming(null)
    if (res.success) keys.reload()
    else setFailure(res.error || res.message || 'The key could not be deleted')
  }

  const columns: TableColumn<KeyRow>[] = [
    {
      key: 'name',
      header: 'Key',
      width: proportional(3),
      renderCell: (k) => (
        <VStack gap={0}>
          <Text maxLines={1}>{k.name}</Text>
          {k.description && <Text color="secondary" size="sm" maxLines={1}>{k.description}</Text>}
        </VStack>
      ),
    },
    { key: 'created', header: 'Created', width: pixel(170), renderCell: (k) => <Text color="secondary" hasTabularNumbers>{day(k.created_at)}</Text> },
    { key: 'expires', header: 'Expires', width: pixel(170), renderCell: (k) => <Text color="secondary" hasTabularNumbers>{day(k.expires_at)}</Text> },
    {
      key: 'delete',
      header: '',
      width: pixel(150),
      renderCell: (k) =>
        confirming === k.name ? (
          <Button label="Confirm delete" size="sm" variant="destructive" isLoading={busy === `del-${k.name}`} onClick={() => void revoke(k.name)} />
        ) : (
          <Button label="Delete" size="sm" variant="ghost" onClick={() => setConfirming(k.name)} />
        ),
    },
  ]

  return (
    <VStack gap={4}>
      <Text color="secondary">API keys are yours, not the organisation&apos;s. Use one in CI or the FairMind CLI.</Text>
      {failure && !creating && <Banner status="error" title={failure} isDismissable onDismiss={() => setFailure(null)} />}
      <HStack><Button label="Create a key" variant="secondary" onClick={() => setCreating(true)} /></HStack>
      {keys.loading ? (
        <Skeleton height={100} />
      ) : keys.error ? (
        <Problem message={keys.error} retry={keys.reload} />
      ) : keys.data.length === 0 ? (
        <Text color="secondary">You have no API keys.</Text>
      ) : (
        <Table<KeyRow> data={keys.data as KeyRow[]} columns={columns} idKey="name" density="balanced" />
      )}

      <CiGate />

      <Dialog isOpen={creating} onOpenChange={setCreating} width={460}>
        <DialogHeader title="Create an API key" onOpenChange={setCreating} />
        <div className="fm-st-pad">
          <VStack gap={4}>
            <TextInput label="Name" value={name} onChange={setName} />
            <TextInput label="Description" isOptional value={description} onChange={setDescription} />
            {failure && <Banner status="error" title={failure} />}
            <HStack gap={2} hAlign="end">
              <Button label="Cancel" variant="ghost" onClick={() => setCreating(false)} />
              <Button label="Create key" variant="primary" isDisabled={!name.trim()} isLoading={busy === 'create'} onClick={() => void create()} />
            </HStack>
          </VStack>
        </div>
      </Dialog>

      <Dialog isOpen={created !== null} onOpenChange={(o) => !o && setCreated(null)} width={520}>
        <DialogHeader title="Your new key" onOpenChange={() => setCreated(null)} />
        <div className="fm-st-pad">
          <VStack gap={3}>
            <Banner status="warning" title="Copy this key now" description="It is shown once and cannot be read again." />
            <span className="fm-st-key">{created}</span>
            <HStack gap={2} hAlign="end">
              <Button label="Close" variant="ghost" onClick={() => setCreated(null)} />
              <Button label={copied ? 'Copied' : 'Copy key'} variant="primary" onClick={() => void navigator.clipboard.writeText(created ?? '').then(() => setCopied(true))} />
            </HStack>
          </VStack>
        </div>
      </Dialog>
    </VStack>
  )
}

type AuditRow = AuditEntry & Record<string, unknown>

const RANGES = ['7', '30', '90']

const csvCell = (v: unknown) => `"${String(v ?? '').replace(/"/g, '""')}"`

function AuditSection() {
  const { selectedOrg } = useOrg()
  const { systems } = useSystemContext()
  const members = useMembers(selectedOrg?.id).data
  const [page, setPage] = useState(0)
  const [system, setSystem] = useState('')
  const [who, setWho] = useState('')
  const [days, setDays] = useState('')
  const [now] = useState(() => Date.now())
  const [exporting, setExporting] = useState(false)
  const [exportError, setExportError] = useState<string | null>(null)
  const filtered = Boolean(system || who || days)
  const filters = useMemo(
    () => ({ system, who, since: days ? new Date(now - Number(days) * 86_400_000).toISOString() : '' }),
    [system, who, days, now],
  )
  const log = useOrgAuditLog(selectedOrg?.id, page, filters)
  const change = (set: (v: string) => void) => (v: string) => { set(v); setPage(0) }

  const total = log.data.total
  const shown = log.data.logs
  const last = Math.max(0, Math.ceil(total / PAGE_SIZE) - 1)

  const exportCsv = async () => {
    if (!selectedOrg) return
    setExporting(true)
    setExportError(null)
    try {
      const rows = await fetchAuditLog(selectedOrg.id, filters)
      const header = ['Timestamp', 'User', 'Action', 'Resource type', 'Resource', 'Status']
      const lines = rows.map((e) => [e.created_at, e.user_id, e.action, e.resource_type, e.resource_id, e.status])
      const csv = [header, ...lines].map((r) => r.map(csvCell).join(',')).join('\n')
      const a = document.createElement('a')
      a.href = URL.createObjectURL(new Blob([csv], { type: 'text/csv' }))
      a.download = `audit-log-${new Date().toISOString().slice(0, 10)}.csv`
      a.click()
      URL.revokeObjectURL(a.href)
    } catch (e) {
      setExportError(e instanceof Error ? e.message : 'The audit log could not be exported')
    } finally {
      setExporting(false)
    }
  }

  const columns: TableColumn<AuditRow>[] = [
    { key: 'when', header: 'When', width: pixel(170), renderCell: (e) => <Text color="secondary" hasTabularNumbers>{day(e.created_at)}</Text> },
    { key: 'action', header: 'Action', width: pixel(140), renderCell: (e) => <Text>{e.action}</Text> },
    {
      key: 'resource',
      header: 'Resource',
      width: proportional(2),
      renderCell: (e) => <Text maxLines={1}>{e.resource_type}{e.resource_id ? ` ${e.resource_id.slice(0, 8)}` : ''}</Text>,
    },
    { key: 'who', header: 'By', width: proportional(2), renderCell: (e) => <Text color="secondary" maxLines={1}>{e.user_id}</Text> },
    {
      key: 'result',
      header: 'Result',
      width: pixel(110),
      renderCell: (e) => <Token size="sm" color={e.status === 'success' ? 'green' : 'red'} label={e.status === 'success' ? 'Done' : 'Failed'} />,
    },
  ]

  if (!selectedOrg) return <Problem message="No organisation is selected." />
  if (log.loading && log.data.logs.length === 0) return <Skeleton height={200} />
  if (log.error) return <Problem message={log.error} retry={log.reload} />
  return (
    <VStack gap={3}>
      <HStack gap={3} vAlign="end" hAlign="between">
        <HStack gap={3} vAlign="end">
          <Selector label="System" value={system} onChange={change(setSystem)} options={[{ value: '', label: 'All systems' }, ...systems.map((s) => ({ value: s.id, label: s.name }))]} />
          <Selector label="Who" value={who} onChange={change(setWho)} options={[{ value: '', label: 'Everyone' }, ...members.map((m) => ({ value: m.user_id, label: m.name || m.email || m.user_id }))]} />
          <Selector label="When" value={days} onChange={change(setDays)} options={[{ value: '', label: 'All time' }, ...RANGES.map((d) => ({ value: d, label: `Last ${d} days` }))]} />
        </HStack>
        <Button label={exporting ? 'Exporting' : 'Export CSV'} size="sm" variant="secondary" isDisabled={total === 0 || exporting} onClick={() => void exportCsv()} />
      </HStack>
      <details className="text-sm break-words">
        <summary>Additional audit report formats</summary>
        Owners and admins can request a date-based report as JSON, PDF or CSV through the API using{' '}
        <code>GET /api/v1/organizations/{selectedOrg.id}/compliance/audit-report</code>{' '}
        with <code>start_date</code> and <code>end_date</code> in YYYY-MM-DD format, plus <code>format</code> set to json, pdf or csv.
      </details>
      {exportError && <Banner status="error" title="Export failed" description={exportError} isDismissable onDismiss={() => setExportError(null)} />}
      {shown.length === 0 && <Text color="secondary">{filtered ? 'No entries match these filters.' : 'Nothing has been logged for this organisation yet.'}</Text>}
      {shown.length > 0 && <Table<AuditRow> data={shown as AuditRow[]} columns={columns} idKey="id" density="balanced" textOverflow="truncate" />}
      <HStack gap={3} vAlign="center" hAlign="between">
        <Text color="secondary" size="sm" role="status">Page {page + 1} of {last + 1}, {total} entries</Text>
        <HStack gap={2}>
          <Button label="Newer" size="sm" variant="secondary" isDisabled={page === 0} onClick={() => setPage(page - 1)} />
          <Button label="Older" size="sm" variant="secondary" isDisabled={page >= last} onClick={() => setPage(page + 1)} />
        </HStack>
      </HStack>
    </VStack>
  )
}

const CI_POLICIES = [
  {
    value: 'go', label: 'Go only (default)',
    requireApproval: false, allowConditional: false,
    summary: 'Only a go passes, even if approval is pending.',
  },
  {
    value: 'approval', label: 'Require human approval',
    requireApproval: true, allowConditional: false,
    summary: 'A go or conditional go passes only after a reviewer approves the release.',
  },
  {
    value: 'conditional', label: 'Allow conditional go',
    requireApproval: false, allowConditional: true,
    summary: 'A go or conditional go passes even if approval is pending.',
  },
] as const
type CiPolicy = (typeof CI_POLICIES)[number]

/** Generate a job for the repository. These choices do not change the organisation's gate. */
function CiGate() {
  const { systems, loading, error, refreshSystems } = useSystemContext()
  const [systemId, setSystemId] = useState('')
  const [policy, setPolicy] = useState<CiPolicy>(CI_POLICIES[0])
  const selected = systemId ? systems.find((s) => s.id === systemId) : systems[0]
  const chosen = loading || error ? undefined : selected
  function choosePolicy(value: string) {
    const next = CI_POLICIES.find((p) => p.value === value)
    if (next) setPolicy(next)
  }
  const apiBase = process.env.NEXT_PUBLIC_API_URL || '/api/proxy'
  const apiUrl = typeof window === 'undefined' ? apiBase : new URL(apiBase, window.location.origin).href.replace(/\/+$/, '')
  const yaml = `jobs:
  release-gate:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: adhit-r/fairmind/.github/actions/fairmind-gate@main
        with:
          system: \${{ vars.FAIRMIND_SYSTEM_ID }}
          api-url: \${{ vars.FAIRMIND_API_URL }}
          api-key: \${{ secrets.FAIRMIND_API_KEY }}
          require-approval: "${policy.requireApproval}"
          allow-conditional: "${policy.allowConditional}"
          # For fresh fairness evidence, supply your CSV and column names
          # predictions: artifacts/predictions.csv
          # outcome: repaid
          # prediction: approved
          # attributes: gender,region`
  return (
    <VStack gap={3}>
      <Heading level={3}>Gate releases in CI</Heading>
      {loading ? <Skeleton height={40} /> : error ? <Problem message={error} retry={refreshSystems} /> : systems.length > 0 ? (
        <>
          <Selector label="System" value={chosen?.id} placeholder="Choose a system" onChange={setSystemId} options={systems.map((s) => ({ value: s.id, label: s.stage === 'retired' ? `${s.name} (retired)` : s.name }))} />
          {!chosen && <Banner status="warning" title="The selected system is no longer available" description="Choose another system to set up the gate." />}
        </>
      ) : <Text color="secondary">Register a system first.</Text>}
      {chosen?.stage === 'retired' ? (
        <Banner status="warning" title="Retired systems always block CI" description="Past approvals remain in the decision history. Choose an active system to set up the gate." />
      ) : chosen && (
        <>
          <Selector label="CI policy" value={policy.value} onChange={choosePolicy} options={[...CI_POLICIES]} />
          <Text color="secondary" role="status">
            {policy.summary} A no go always blocks the job.
          </Text>
          <MetadataList label={{ width: 170 }}>
            <MetadataListItem label="FAIRMIND_SYSTEM_ID"><Text hasTabularNumbers>{chosen.id}</Text></MetadataListItem>
            <MetadataListItem label="FAIRMIND_API_URL"><Text>{apiUrl}</Text></MetadataListItem>
            <MetadataListItem label="FAIRMIND_API_KEY"><Text>Store the key value shown once at creation as a repository secret.</Text></MetadataListItem>
          </MetadataList>
          <Text color="secondary">
            Set the first two values as repository variables and the key as a secret. The GitHub Action is read-only by default. For fresh fairness evidence, uncomment the CSV inputs and set the path and column names. If the upload fails or the gate skips this result, the job fails even after an earlier go.
          </Text>
          <CodeBlock code={yaml} language="yaml" hasCopyButton size="sm" />
          <Text color="secondary">
            Your team controls deployment. Add <code>needs: release-gate</code> to your deployment job so it runs only after the gate passes.
          </Text>
        </>
      )}
    </VStack>
  )
}
