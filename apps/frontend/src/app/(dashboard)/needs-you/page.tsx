'use client'

import '@/astryx/pages/needs-you.css'
import '@/astryx/pages/tasks.css'
import { Suspense, useState } from 'react'
import { Banner } from '@astryxdesign/core/Banner'
import { Button } from '@astryxdesign/core/Button'
import { Drawer } from '@astryxdesign/core/Drawer'
import { EmptyState } from '@astryxdesign/core/EmptyState'
import { HStack, VStack } from '@astryxdesign/core/Layout'
import { ReviewFilters } from '@/astryx/ReviewFilters'
import { Skeleton } from '@astryxdesign/core/Skeleton'
import { Heading, Text } from '@astryxdesign/core/Text'
import { TextArea } from '@astryxdesign/core/TextArea'
import { Token } from '@astryxdesign/core/Token'
import { useOrg } from '@/context/OrgContext'
import { useSession } from '@/context/SessionContext'
import { ReportReviewQueue } from './ReportReviewQueue'
import { usePackActions } from '@/lib/api/hooks/usePacks'
import { usePolicyActions } from '@/lib/api/hooks/usePolicies'
import { acceptOverride } from '@/lib/api/hooks/useApplicability'
import { useReviewFilter } from '@/astryx/data/approvals'
import { KIND, useNeedsYou, type Item, type Kind } from '@/astryx/data/needsYou'
import { TaskPanel, useNames } from '@/components/tasks/TaskViews'

const kinds = Object.keys(KIND) as Kind[]

export default function NeedsYouPage() {
  return <Suspense fallback={<Skeleton height={64} />}><ReviewQueue /></Suspense>
}

function ReviewQueue() {
  const { selectedOrg, isLoading: orgLoading } = useOrg()
  const orgId = selectedOrg?.id ?? null
  const { user } = useSession()
  const { items, reportAssignments, loading, errors, reload: reloadAll, records } = useNeedsYou()
  const packActions = usePackActions()
  const policyActions = usePolicyActions(orgId)

  const [filter, setFilter] = useReviewFilter('type', kinds, 'all')
  const names = useNames()
  const [openId, setOpenId] = useState<string | null>(null)
  const [notes, setNotes] = useState('')
  const [busy, setBusy] = useState<string | null>(null)
  const [message, setMessage] = useState<{ status: 'error' | 'success'; text: string } | null>(null)

  const visible = filter === 'all' ? items : items.filter((i) => i.kind === filter)
  const countsComplete = !loading && errors.length === 0
  const showInbox = filter !== 'all' || !countsComplete || items.length > 0 || !reportAssignments.data?.length
  const counts = (k: Kind) => items.filter((i) => i.kind === k).length
  const open = items.find((i) => i.id === openId) ?? null

  const run = async (id: string, work: () => Promise<string | null>, done: string) => {
    setBusy(id)
    setMessage(null)
    const err = await work()
    setBusy(null)
    if (err) setMessage({ status: 'error', text: err })
    else {
      setMessage({ status: 'success', text: done })
      setOpenId(null)
      setNotes('')
      reloadAll()
    }
  }
  const attempt = (fn: () => Promise<unknown>) => async () => {
    try {
      await fn()
      return null
    } catch (e) {
      return e instanceof Error ? e.message : 'Request failed'
    }
  }

  const quick = (item: Item) => {
    const [, key] = item.id.split(/:(.+)/)
    if (item.kind === 'tier') {
      const rec = records?.find((s) => s.id === key)
      const evidenceId = rec?.applicability?.evidenceId
      if (!evidenceId) return
      // A 403 means the person who lowered the tier cannot sign it off; the server's message is shown as is.
      return run(item.id, attempt(() => acceptOverride(key, evidenceId, orgId)), 'Lower tier accepted.')
    }
    if (item.kind === 'ack') return run(item.id, attempt(() => policyActions.acknowledge(key)), 'Policy acknowledged.')
    if (item.kind === 'alert') return run(item.id, attempt(() => policyActions.acknowledgeAlert(key)), 'Alert acknowledged.')
  }

  const decide = (item: Item, choice: string) => {
    const [, key] = item.id.split(/:(.+)/)
    if (item.kind === 'run') {
      return run(item.id, async () => (await packActions.decideRun(key, choice as 'approve' | 'request_changes' | 'reject', notes.trim() || undefined)).error, 'Decision recorded.')
    }
    if (item.kind === 'policy') {
      return run(item.id, attempt(() => policyActions.act(key, choice as 'approve' | 'reject')), choice === 'approve' ? 'Policy approved.' : 'Policy sent back.')
    }
  }

  return (
    <div className="fm-page">
      <VStack gap={5}>
        <VStack gap={1}>
          <Heading level={1}>Review queue</Heading>
          <Text color="secondary">Review release requests, sign-offs and tasks. The menu count also includes reports assigned to you.</Text>
        </VStack>

        {orgId && user && <ReportReviewQueue />}

        {message && <Banner status={message.status} title={message.text} isDismissable onDismiss={() => setMessage(null)} />}
        {errors.length > 0 && <Banner status="error" title="Some lists could not load" description={errors.join(' · ')} endContent={<Button label="Try again" size="sm" onClick={reloadAll} />} />}

        {(items.length > 0 || filter !== 'all') && (
          <ReviewFilters label="Filter by type" value={filter} onChange={setFilter} options={[
            { value: 'all', label: 'All', count: countsComplete ? items.length : undefined },
            ...kinds.map(k => ({ value: k, label: KIND[k].label, count: countsComplete ? counts(k) : undefined })),
          ]} />
        )}

        {showInbox && <section className="fm-card" aria-label="Inbox">
          {!selectedOrg && !orgLoading ? (
            <EmptyState title="Choose an organisation to view its review queue" />
          ) : loading && visible.length === 0 ? (
            <VStack gap={2}>{[0, 1, 2, 3].map((i) => <Skeleton key={i} height={40} />)}</VStack>
          ) : visible.length === 0 && (errors.length > 0 || filter !== 'all') ? (
            <EmptyState
              title={errors.length ? 'Review queue incomplete' : 'No items match this filter'}
              description={errors.length ? 'Some sources are unavailable. Other items may still need review.' : 'Choose another type to see other review items.'}
              actions={filter !== 'all' ? <Button label="Show all types" onClick={() => setFilter('all')} /> : undefined}
            />
          ) : visible.length === 0 ? (
            <EmptyState title="No other review items" description="New decisions, sign-offs and policy requests appear here." />
          ) : (
            <div className="fm-inbox">
              {visible.map((item) => (
                <div key={item.id} className="fm-inbox-row">
                  <span><Token size="sm" color={KIND[item.kind].color} label={KIND[item.kind].label} /></span>
                  <div className="fm-inbox-what"><b>{item.title}</b><span>{item.detail}</span></div>
                  <span className="fm-inbox-who">{item.who}</span>
                  <div className="fm-inbox-act">
                    {item.kind === 'approval' && item.href ? (
                      <Button label="Review" size="sm" variant="primary" href={filter === 'approval' ? `${item.href}&type=approval` : item.href} />
                    ) : item.kind === 'audit' && item.href ? (
                      <Button label={item.cta ?? 'Open area'} size="sm" variant="primary" href={item.href} />
                    ) : (
                      <Button label={item.cta ?? 'Open'} size="sm" variant="primary" onClick={() => { setOpenId(item.id); setNotes(''); setMessage(null) }} />
                    )}
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>}
      </VStack>

      <Drawer isOpen={open !== null} onOpenChange={(o) => !o && setOpenId(null)} label={open?.title ?? 'Decision'} width={440} padding={5}>
        {open?.kind === 'task' && (
          <VStack gap={4}>
            <TaskPanel key={open.id} id={open.id.slice(5)} onChanged={reloadAll} names={names} />
            <div><Button label="Open in Plan" variant="secondary" href={open.href} /></div>
          </VStack>
        )}
        {open && open.kind !== 'task' && (
          <VStack gap={4}>
            <VStack gap={2} align="start">
              <Token size="sm" color={KIND[open.kind].color} label={KIND[open.kind].label} />
              <Heading level={2}>{open.title}</Heading>
              <Text color="secondary">{open.detail}</Text>
              <Text type="supporting">{open.who}</Text>
            </VStack>
            {open.panel && open.kind !== 'policy' && <TextArea label="Notes" description="Kept with the decision on the record." value={notes} onChange={setNotes} />}
            {message?.status === 'error' && <Banner status="error" title={message.text} />}
            {/* What can be done here is done here; anything else opens the object it belongs to. */}
            <HStack gap={2} wrap="wrap">
              {open.panel ? (
                <>
                  <Button label="Approve" variant="primary" isLoading={busy === open.id} onClick={() => decide(open, 'approve')} />
                  {open.kind === 'run' && <Button label="Request changes" variant="secondary" isDisabled={busy === open.id} onClick={() => decide(open, 'request_changes')} />}
                  <Button label={open.kind === 'policy' ? 'Send back' : 'Reject'} variant="secondary" isDisabled={busy === open.id} onClick={() => decide(open, 'reject')} />
                </>
              ) : open.kind === 'tier' || open.kind === 'ack' || open.kind === 'alert' ? (
                <Button label={open.cta ?? 'Done'} variant="primary" isLoading={busy === open.id} onClick={() => quick(open)} />
              ) : (
                open.href && <Button label={open.cta ?? 'Open'} variant="primary" href={open.href} />
              )}
              {open.href && (open.panel || open.kind === 'alert') && <Button label={open.kind === 'alert' ? 'Open system' : 'Open run'} variant="ghost" href={open.href} />}
            </HStack>
          </VStack>
        )}
      </Drawer>
    </div>
  )
}
