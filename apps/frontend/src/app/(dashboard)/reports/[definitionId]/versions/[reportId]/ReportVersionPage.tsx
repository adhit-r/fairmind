'use client'

import './version.css'
import Link from 'next/link'
import { useRef, useState, type FormEvent } from 'react'
import { Banner } from '@astryxdesign/core/Banner'
import { Button } from '@astryxdesign/core/Button'
import { Card } from '@astryxdesign/core/Card'
import { HStack, VStack } from '@astryxdesign/core/Layout'
import { Heading, Text } from '@astryxdesign/core/Text'
import { TextInput } from '@astryxdesign/core/TextInput'
import { Token } from '@astryxdesign/core/Token'
import { useOrg } from '@/context/OrgContext'
import { apiClient } from '@/lib/api/api-client'
import { API_ENDPOINTS } from '@/lib/api/endpoints'
import { useOrgResource, withOrg } from '@/lib/api/hooks/usePacks'
import { reportHref, reportVersionPath } from '@/lib/assurance/reportDefinitions'
import { downloadApprovedReport } from '../../../system/report-export'
import { calendarDate, recordedAt, type ReportVersion } from '../../../system/report-version'

const api = API_ENDPOINTS.aiGovernance
const COUNT_LABELS = { controls: 'controls', evidence: 'evidence runs', findings: 'findings' } as const

type Counts = Record<keyof typeof COUNT_LABELS, number>
type VersionRow = {
  id: string; number: number; title: string; dateFrom?: string; dateTo?: string; evidenceAsOf?: string
  approvedBy?: string; approvedAt: string; current: boolean; counts: Counts
}
type Delivery = {
  id: string; recipient: string; channel: 'email' | 'auditor_pack'; status: 'waiting' | 'delivered' | 'failed' | 'shared' | 'expired' | 'revoked'
  reason?: string | null; packId?: string | null; attemptedAt?: string | null; deliveredAt?: string | null
}
type PackLink = { packId: string; token: string; expiresAt: string }

/** What differs from the previous version, from the counts stored with each; null when nothing differs. */
function changeLine(version: VersionRow, previous?: VersionRow) {
  if (!previous) return null
  const parts = (Object.keys(COUNT_LABELS) as (keyof Counts)[])
    .filter((key) => version.counts[key] !== previous.counts[key])
    .map((key) => `${COUNT_LABELS[key]} ${previous.counts[key]} to ${version.counts[key]}`)
  return parts.length ? `Since v${previous.number}: ${parts.join(', ')}.` : null
}

function deliveryStatus(delivery: Delivery) {
  if (delivery.status === 'delivered') return { color: 'green' as const, label: `Delivered ${recordedAt(delivery.deliveredAt)}` }
  if (delivery.status === 'failed') return { color: 'red' as const, label: `Failed: ${delivery.reason || 'No reason recorded'}` }
  if (delivery.status === 'expired') return { color: 'gray' as const, label: 'Link expired' }
  if (delivery.status === 'revoked') return { color: 'gray' as const, label: 'Link revoked' }
  if (delivery.status === 'shared') return { color: 'green' as const, label: 'Shared' }
  return { color: 'gray' as const, label: 'Waiting' }
}

export function ReportVersionPage({ definitionId, reportId }: { definitionId: string; reportId: string }) {
  const { selectedOrg } = useOrg()
  const orgId = selectedOrg?.id
  const canWrite = Boolean(selectedOrg && (['owner', 'admin', 'editor'].includes(selectedOrg.role) || selectedOrg.permissions?.includes('model:write')))
  const report = useOrgResource<ReportVersion>(api.report(reportId))
  const versions = useOrgResource<VersionRow[]>(api.systemAssuranceVersions(definitionId))
  const deliveries = useOrgResource<Delivery[]>(api.systemAssuranceDeliveries(reportId))
  const [email, setEmail] = useState('')
  const [busy, setBusy] = useState<string | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const [pack, setPack] = useState<PackLink | null>(null)
  const [copied, setCopied] = useState(false)
  const active = useRef(true)

  const rows = Array.isArray(versions.data) ? versions.data : []
  const index = rows.findIndex((row) => row.id === reportId)
  const version = index >= 0 ? rows[index] : undefined
  const data = report.data
  const matches = Boolean(data && data.id === reportId && data.status === 'approved' && data.config.definitionId === definitionId)
  const address = typeof window === 'undefined' ? reportVersionPath(definitionId, reportId) : `${window.location.origin}${reportVersionPath(definitionId, reportId)}`
  const sent = Array.isArray(deliveries.data) ? deliveries.data : []

  const shared = sent.find((item) => item.channel === 'auditor_pack' && item.status === 'shared')

  async function act<T>(key: string, call: () => Promise<{ success: boolean; error?: string; data?: T }>, after?: (data?: T) => void) {
    if (!orgId || busy) return
    setBusy(key)
    setProblem(null)
    const response = await call()
    setBusy(null)
    if (!response.success) {
      if (key === 'pack') deliveries.reload()
      return setProblem(response.error || 'That did not work.')
    }
    after?.(response.data)
    deliveries.reload()
  }

  function addRecipient(event: FormEvent) {
    event.preventDefault()
    if (!orgId || !email.trim()) return
    void act('add', () => apiClient.post(withOrg(api.systemAssuranceDeliveries(reportId), orgId), { email: email.trim() }), () => setEmail(''))
  }

  async function copyAddress() {
    await navigator.clipboard.writeText(address)
    setCopied(true)
    window.setTimeout(() => setCopied(false), 2000)
  }

  if (report.loading || versions.loading) return <div className="rv-page"><Text role="status" color="secondary">Loading version…</Text></div>
  if (!matches || !data || !version) {
    return (
      <div className="rv-page"><VStack gap={3}>
        <Heading level={1}>Version unavailable</Heading>
        <Text role="alert" color="secondary">{report.error || versions.error || 'This approved version could not be found for this report.'}</Text>
        <Link className="rv-link" href="/reports">Open Reports library</Link>
      </VStack></div>
    )
  }

  return (
    <div className="rv-page">
      <VStack gap={5}>
        <VStack gap={2}>
          <Link className="rv-link" href={reportHref(data.systemId, undefined, definitionId)}>Back to {data.title}</Link>
          <HStack gap={3} vAlign="center" wrap="wrap">
            <Heading level={1}>{data.title}</Heading>
            <Token size="sm" color="green" label={`Approved v${version.number}`} />
          </HStack>
          <Text color="secondary">
            {data.data.system.name} · Period {calendarDate(data.config.dateFrom)} to {calendarDate(data.config.dateTo)} UTC · Evidence as of {recordedAt(data.data.generatedAt)}
          </Text>
          <HStack gap={2} vAlign="center" wrap="wrap">
            <code className="rv-address" aria-label="Version address">{address}</code>
            <Button label={copied ? 'Copied' : 'Copy address'} size="sm" variant="secondary" onClick={() => void copyAddress()} />
          </HStack>
          <HStack gap={2} wrap="wrap">
            <Button label="Download PDF" variant="primary" isLoading={busy === 'pdf'} onClick={() => orgId && void act('pdf',
              () => downloadApprovedReport(orgId, reportId, 'pdf', () => active.current).then(() => ({ success: true }), (e: Error) => ({ success: false, error: e.message })))} />
            <Button label="Open full report" variant="secondary" href={reportHref(data.systemId, reportId, definitionId)} />
            {canWrite && shared?.packId && <Button label="Manage auditor link" variant="secondary" href={`/evidence/packs/${shared.packId}`} />}
            {canWrite && !shared && !deliveries.loading && !deliveries.error && <Button label="Send as auditor pack" variant="secondary" isLoading={busy === 'pack'} onClick={() => orgId && void act('pack',
              () => apiClient.post<PackLink>(withOrg(api.systemAssuranceAuditorPack(reportId), orgId)),
              (result) => result && setPack(result))} />}
          </HStack>
          {canWrite && <Text size="sm" color="secondary">Anyone with the link can download this approved report and its evidence window for 30 days. Use Audits to build a pack with current policies and the organisation ledger.</Text>}
        </VStack>

        {problem && <Banner status="error" title={problem} isDismissable onDismiss={() => setProblem(null)} />}
        {pack && <Banner status="success" title="Auditor pack link" description={`${window.location.origin}/verify/${pack.packId}?t=${encodeURIComponent(pack.token)} (shown once, expires ${calendarDate(pack.expiresAt.slice(0, 10))})`} isDismissable onDismiss={() => setPack(null)} />}

        <Card padding={4}>
          <VStack gap={3}>
            <Heading level={2}>Versions</Heading>
            <ol className="rv-list">
              {rows.map((row, position) => (
                <li key={row.id}>
                  <div>
                    <Link className="rv-link" href={reportVersionPath(definitionId, row.id)} aria-current={row.id === reportId ? 'page' : undefined}>v{row.number}</Link>
                    <Text color="secondary" size="sm">Approved {recordedAt(row.approvedAt)}{row.approvedBy ? ` by ${row.approvedBy}` : ''}</Text>
                    {changeLine(row, rows[position + 1]) && <Text color="secondary" size="sm">{changeLine(row, rows[position + 1])}</Text>}
                  </div>
                  <Token size="sm" color={row.current ? 'green' : 'gray'} label={row.current ? 'Current' : 'Superseded'} />
                </li>
              ))}
            </ol>
          </VStack>
        </Card>

        <Card padding={4}>
          <VStack gap={3}>
            <Heading level={2}>Delivery of v{version.number}</Heading>
            {deliveries.loading ? <Text role="status" color="secondary">Loading deliveries…</Text>
              : deliveries.error ? <Text role="alert" color="secondary">{deliveries.error}</Text>
              : !sent.length ? <Text color="secondary">This version has not been sent to anyone yet.</Text>
              : <ul className="rv-list">
                {sent.map((delivery) => {
                  const status = deliveryStatus(delivery)
                  return (
                    <li key={delivery.id}>
                      <div>
                        <strong>{delivery.recipient}</strong>
                        <Text color="secondary" size="sm">{delivery.channel === 'email' ? 'Email' : 'Auditor pack'}</Text>
                      </div>
                      <HStack gap={2} vAlign="center">
                        <Token size="sm" color={status.color} label={status.label} />
                        {delivery.channel === 'auditor_pack' && delivery.packId && <Button label="Open pack" size="sm" variant="ghost" href={`/evidence/packs/${delivery.packId}`} />}
                        {canWrite && delivery.status === 'failed' && delivery.channel === 'email' && <Button label="Retry" size="sm" variant="secondary"
                          isLoading={busy === delivery.id} onClick={() => orgId && void act(delivery.id, () => apiClient.post(withOrg(api.retrySystemAssuranceDelivery(delivery.id), orgId)))} />}
                      </HStack>
                    </li>
                  )
                })}
              </ul>}
            {canWrite && <form onSubmit={addRecipient}>
              <HStack gap={2} vAlign="end" wrap="wrap">
                <TextInput label="Add a recipient" type="email" value={email} onChange={(value: string) => setEmail(value)} />
                <Button label="Send PDF" type="submit" variant="secondary" isLoading={busy === 'add'} isDisabled={!email.trim()} />
              </HStack>
            </form>}
          </VStack>
        </Card>
      </VStack>
    </div>
  )
}
