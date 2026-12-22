'use client'

import Link from 'next/link'
import { useParams } from 'next/navigation'
import { useState } from 'react'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { useOrg } from '@/context/OrgContext'
import { useEvidencePack } from '@/lib/api/hooks/useEvidencePacks'
import { PackSummaryView, formatDate } from '@/components/evidence-packs/PackSummaryView'

function auditorUrl(packId: string, token: string) {
  return `${window.location.origin}/verify/${packId}?t=${encodeURIComponent(token)}`
}

export default function InspectionPackPage() {
  const { id } = useParams<{ id: string }>()
  const { selectedOrg } = useOrg()
  return <InspectionPack key={`${selectedOrg?.id}/${id}`} id={id} />
}

function InspectionPack({ id }: { id: string }) {
  const { pack, loading, error, canShare, share, revoke, download } = useEvidencePack(id)
  // The link is shown once, straight from the share response, and never stored.
  const [link, setLink] = useState<string | null>(null)
  const [copied, setCopied] = useState(false)
  const [busy, setBusy] = useState(false)
  const [actionError, setActionError] = useState<string | null>(null)

  async function run(action: () => Promise<{ success: boolean; error?: string; message?: string }>) {
    setBusy(true)
    setActionError(null)
    const res = await action()
    setBusy(false)
    if (!res.success) setActionError(res.error || res.message || 'That did not work')
    return res
  }

  async function createLink() {
    const res = await run(share)
    const data = (res as { data?: { token: string } }).data
    if (res.success && data) {
      setLink(auditorUrl(id, data.token))
      setCopied(false)
    }
  }

  async function revokeLink() {
    const res = await run(revoke)
    if (res.success) setLink(null)
  }

  async function copy() {
    if (!link) return
    try {
      await navigator.clipboard.writeText(link)
      setCopied(true)
    } catch {
      setActionError('Copy failed. Select the link and copy it by hand.')
    }
  }

  if (loading && !pack) return <p className="text-sm text-[var(--fm-ink2)]">Loading pack</p>
  if (!pack) return <p role="alert" className="text-sm text-[#b4232c]">{error || 'Pack not found'}</p>

  const report = pack.manifest.approvedReport
  const { systems, organisation, ledger } = pack.manifest
  const records = systems.reduce((count, item) => count + item.evidence.length, 0)
  const decisions = systems.reduce((count, item) => count + item.seals.length, 0)
  const includesViolations = systems.some((entry) => entry.remediation?.some((task) => task.source === 'compliance_violation'))

  return (
    <div className="fm-print flex flex-col gap-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <Link href="/audits" className="text-xs font-medium text-[var(--fm-ink2)] hover:text-[var(--fm-ink)]">Auditor packs</Link>
          <h1 className="mt-1 text-2xl font-semibold tracking-tight text-[var(--fm-ink)]">{pack.title}</h1>
          <p className="mt-1 text-sm text-[var(--fm-ink2)]">Built {formatDate(pack.createdAt)}{pack.createdBy ? ` by ${pack.createdBy}` : ''}</p>
        </div>
        <div className="flex flex-wrap gap-2 print:hidden">
          <Button variant="outline" onClick={() => void run(async () => ({ success: await download() }))} disabled={busy}>Download JSON</Button>
          <Button variant="outline" onClick={() => void run(async () => ({ success: await download('csv') }))} disabled={busy}>Download CSV</Button>
        </div>
      </div>

      {actionError && <p role="alert" className="text-sm text-[#b4232c] print:hidden">{actionError}</p>}

      <Card className="p-5 print:hidden">
        <div className="text-[10.5px] font-semibold uppercase tracking-[0.08em] text-[var(--fm-ink3)]">Auditor link</div>
        <p className="mt-2 text-sm">
          {report
            ? `Approved report only · ${report.config.dateFrom} to ${report.config.dateTo} UTC · ${report.data.evidence.length} evidence records. This excludes current policies and the organisation ledger.`
            : `All dates · ${systems.length} systems · ${records} evidence records · ${decisions} release decisions. Organisation-wide records include ${organisation?.policies?.length ?? 0} policies, ${organisation?.attestations?.length ?? 0} attestations, ${organisation?.workflows?.length ?? 0} completed workflows and ${ledger?.length ?? 0} ledger entries.`}
        </p>
        {!report && includesViolations && (
          <p className="mt-2 text-sm">Review the linked violations, Plan tasks and findings before sharing. The pack includes any recorded reviewer IDs, verification notes and retest evidence IDs.</p>
        )}
        <p className="my-2 text-sm">Anyone with the link can read and download the full pack for 30 days or until you revoke it. Replacing a link disables the old address immediately.</p>
        <div className="flex flex-wrap items-center gap-3">
          <Link className="underline" href={`/auditor-preview/${id}`}>Preview as auditor</Link>
          {canShare && <Button onClick={createLink} disabled={busy || loading}>{pack.share.shared ? 'Replace auditor link' : 'Create auditor link'}</Button>}
          {canShare && pack.share.shared && <Button variant="outline" onClick={revokeLink} disabled={busy || loading}>Revoke link</Button>}
        </div>
        {link ? (
          <div className="mt-2 flex flex-col gap-2">
            <p className="text-sm text-[var(--fm-ink2)]">Copy it now. It is shown once and FairMind keeps only a hash of it.</p>
            <div className="flex flex-col gap-2 sm:flex-row">
              <input readOnly value={link} onFocus={(e) => e.currentTarget.select()} aria-label="Auditor link" className="h-10 min-w-0 flex-1 rounded-[10px] border border-[var(--fm-line)] bg-white px-3 font-mono text-xs text-[var(--fm-ink)]" />
              <Button variant="outline" onClick={copy}>{copied ? 'Copied' : 'Copy'}</Button>
            </div>
          </div>
        ) : (
          <p className="mt-2 text-sm text-[var(--fm-ink2)]">
            {pack.share.shared
              ? `A link is active until ${formatDate(pack.share.expiresAt)}. Replace it to get a new address.`
              : pack.share.expired
                ? 'The last link expired. Create a new one to share this pack.'
                : 'No link yet. An auditor link is read-only and expires after 30 days.'}
          </p>
        )}
      </Card>

      <PackSummaryView manifest={pack.manifest} manifestHash={pack.manifestHash} />
    </div>
  )
}
