'use client'

import '@astryxdesign/core/reset.css'
import './shell.css'
import Link from 'next/link'
import { usePathname, useRouter } from 'next/navigation'
import { useEffect, useMemo, useRef, useState } from 'react'
import { Search } from 'lucide-react'
import { Theme } from '@astryxdesign/core/theme'
import { LinkProvider } from '@astryxdesign/core/Link'
import { Button } from '@astryxdesign/core/Button'
import { CommandPalette } from '@astryxdesign/core/CommandPalette'
import { Heading, Text } from '@astryxdesign/core/Text'
import { Item } from '@astryxdesign/core/Item'
import { Avatar } from '@astryxdesign/core/Avatar'
import { EmptyState } from '@astryxdesign/core/EmptyState'
import { Layout, LayoutContent, LayoutPanel } from '@astryxdesign/core/Layout'
import { useMediaQuery } from '@astryxdesign/core/hooks'
import { useOrg } from '@/context/OrgContext'
import { useSession } from '@/context/SessionContext'
import { DEMO_FLAG } from '@/lib/api/api-client'
import { useSystemContext } from '@/components/workflow/SystemContext'
import { useAIProvider, useRuns } from '@/lib/api/hooks/usePacks'
import { useNeedsYou } from './data/needsYou'
import { UNAVAILABLE_ID, createPaletteSource, renderPaletteItem } from './data/paletteSearch'
import { CandidateQueueContext, ShadowContext, useCandidateQueue, useShadowResults } from './data/review'
import { fairmindTheme } from './theme'
import { ALL, NAV, SETTINGS, groupOf, isOn, type Place } from './nav'
import { PageHelp } from './PageHelp'
import { WhatsNewButton } from '@/components/whatsnew/WhatsNew'

/** Live counts for the menu, read from the API. A count the API cannot give is left out, never guessed. */
function useNavCounts(waitingCandidates: number | undefined, shadow: ReturnType<typeof useShadowResults>): Partial<Record<NonNullable<Place['count']>, number>> {
  const { systems, loading, error } = useSystemContext()
  const needsYou = useNeedsYou()
  const runs = useRuns().data ?? []
  // The register refreshes after decisions and covers more than the 50-row findings list.
  const rows = needsYou.records
  const openFindings = !loading && !error && rows?.every(r => Number.isInteger(r.lifecycleSummary?.openRisks))
    ? rows.reduce((total, r) => total + r.lifecycleSummary.openRisks, 0)
    : undefined
  return {
    // The same list the Review queue shows, so the badge and the page agree.
    ...(needsYou.total === undefined ? {} : { needs: needsYou.total }),
    systems: systems.length,
    runs: runs.filter((r) => r.status === 'running' || r.status === 'queued').length,
    waitingCandidates,
    ...(openFindings !== undefined ? { findings: openFindings } : {}),
    ...(!shadow.error && shadow.data?.findings ? { shadow: shadow.data.findings.filter((f) => f.status === 'open').length } : {}),
  }
}

const HOT: Array<NonNullable<Place['count']>> = ['needs', 'waitingCandidates', 'findings', 'shadow']

function OrgName() {
  const { organizations, selectedOrg, selectOrg } = useOrg()
  if (!selectedOrg) return null
  return (
    <div className="fm-org">
      {organizations.length > 1 ? (
        <select aria-label="Organisation" value={selectedOrg.id} onChange={(e) => selectOrg(e.target.value)}>
          {organizations.map((o) => (
            <option key={o.id} value={o.id}>
              {o.name}
            </option>
          ))}
        </select>
      ) : (
        <Text weight="semibold">{selectedOrg.name}</Text>
      )}
      <Text type="supporting" color="secondary">
        {selectedOrg.role}
      </Text>
    </div>
  )
}

/**
 * Everything in the menu belongs to an organisation. When the person has none, or the list could not load,
 * one page says so and what to do, instead of every page failing with its own error.
 */
function NoOrganisation() {
  const { error, refreshOrgs } = useOrg()
  const { user } = useSession()
  if (error) {
    return (
      <div className="fm-page">
        <EmptyState
          title="Your organisations could not load"
          description={`FairMind could not read which organisations you belong to (${error}). Check your connection and try again.`}
          actions={<Button label="Try again" onClick={() => void refreshOrgs()} />}
        />
      </div>
    )
  }
  return (
    <div className="fm-page">
      <EmptyState
        title="You are not in an organisation yet"
        description="AI systems, rules and records all belong to an organisation. Ask an owner of your organisation to invite you; the invitation link brings you straight in."
        actions={user?.role === 'admin' ? <Button label="Review access requests" href="/admin/registrations" /> : undefined}
      />
    </div>
  )
}

/** Platform admin pages work without an organisation. */
const WITHOUT_ORG = /^\/admin(\/|$)/

/** What the organisation's agents are doing now, from the run list. */
function AgentLine() {
  const runs = useRuns().data ?? []
  const config = useAIProvider().data?.config
  const active = runs.filter((r) => r.status === 'running' || r.status === 'queued')
  return (
    <Link href="/autopilot" className="fm-feed">
      <span className="who">
        <i className={active.length ? 'on' : undefined} aria-hidden />
        {active.length ? `${active.length} agent run${active.length === 1 ? '' : 's'} active` : 'Agents idle'}
      </span>
      <span className="doing">{config?.enabled ? `Using ${config.providerName}` : 'No AI provider set, rules only'}</span>
    </Link>
  )
}

function SignOut() {
  const { user, logout } = useSession()
  const router = useRouter()
  if (!user) return null
  return <Button label="Sign out" variant="ghost" size="sm" onClick={() => logout().finally(() => router.push('/login'))} />
}

function Me() {
  const { user, logout } = useSession()
  const router = useRouter()
  if (!user) return null
  const name = user.username || user.email
  return (
    <div className="fm-me">
      <Avatar name={name} size="sm" />
      <span>
        <Text weight="semibold" maxLines={1}>
          {name}
        </Text>
        {/* The account's platform role is not the org role shown above it, so show who is signed in, not a second role. */}
        {user.username && (
          <Text type="supporting" color="secondary" maxLines={1}>
            {user.email}
          </Text>
        )}
      </span>
      <Button label="Sign out" variant="ghost" size="sm" onClick={() => logout().finally(() => router.push('/login'))} />
    </div>
  )
}

/** Fictional review kept in memory only. It never reads a pending request or calls review actions. */
function PracticeReview() {
  const [decision, setDecision] = useState<'Approved' | 'Rejected' | null>(null)
  return (
    <section className="fm-demo-practice" aria-label="Simulated release review">
      <Heading level={2}>Simulated release review</Heading>
      <Text>This fictional example stays in this page. Your choice won’t change a system or save a decision.</Text>
      <Text weight="semibold">Support ticket router · Version 2</Text>
      <Text>In a test of 200 tickets, the router sent 194 to the correct team. A person reviews uncertain cases. The team plans to check routing errors every week.</Text>
      <div role="status">
        {decision && (
          <>
            <Heading level={3}>Example decision record</Heading>
            <Text weight="semibold">{decision} · Support ticket router · Version 2</Text>
            <Text>{decision === 'Approved'
              ? 'The team can proceed with the reviewed version and the weekly checks.'
              : 'Release is on hold. The team must address the routing errors and request another review.'}</Text>
            <Text color="secondary">Example only. No live approval, audit entry or deployment was created.</Text>
          </>
        )}
      </div>
      <div className="fm-demo-actions">
        {decision ? (
          <>
            <Button label="Try another decision" variant="secondary" size="sm" onClick={() => setDecision(null)} />
            <a href="https://fairmind.xyz/request-access/">Request a pilot</a>
          </>
        ) : (
          <>
            <Button label="Approve example" size="sm" onClick={() => setDecision('Approved')} />
            <Button label="Reject example" variant="secondary" size="sm" onClick={() => setDecision('Rejected')} />
          </>
        )}
      </div>
    </section>
  )
}

/** Shown while signed in to the public demo: the server refuses every change made there. */
function DemoNotice() {
  const [demo, setDemo] = useState(false)
  const [practising, setPractising] = useState(false)
  useEffect(() => {
    try { setDemo(localStorage.getItem(DEMO_FLAG) === '1') } catch { /* storage blocked */ }
  }, [])
  if (!demo) return null
  return (
    <div className="fm-demo-notice">
      <div role="note"><Text>You are in the FairMind demo. Changes are switched off.</Text></div>
      <div className="fm-demo-actions">
        <Button
          label={practising ? 'Close practice review' : 'Practice a review'}
          aria-expanded={practising}
          variant="secondary"
          size="sm"
          onClick={() => setPractising(!practising)}
        />
        <Link href="/register">Request access</Link>
      </div>
      {practising && <PracticeReview />}
    </div>
  )
}

export function AstryxShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname() ?? '/dashboard'
  const router = useRouter()
  const queue = useCandidateQueue()
  const shadow = useShadowResults(pathname === '/shadow-ai')
  const counts = useNavCounts(queue.loading || queue.error ? undefined : queue.candidates.length, shadow)
  const previousPath = useRef(pathname)
  const refreshQueue = queue.refresh
  useEffect(() => {
    if (pathname === '/discovery' && previousPath.current !== pathname) refreshQueue()
    previousPath.current = pathname
  }, [pathname, refreshQueue])
  const { systems } = useSystemContext()
  const { selectedOrg, isLoading: orgLoading } = useOrg()
  const [isPaletteOpen, setPaletteOpen] = useState(false)
  const isPhone = useMediaQuery('(max-width: 767px)')
  const group = groupOf(pathname) ?? (pathname.startsWith('/systems') || pathname === '/onboard' ? NAV[1] : null)

  // Each page's title names it, so tabs, history and screen readers can tell pages apart.
  const systemId = pathname.match(/^\/systems\/([^/]+)$/)?.[1]
  const pageName = systemId
    ? systems.find((s) => s.id === decodeURIComponent(systemId))?.name ?? 'AI system'
    : ALL.find((p) => isOn(pathname, p))?.label ?? null
  useEffect(() => {
    document.title = pageName ? `${pageName} | FairMind` : 'FairMind'
  }, [pageName])

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        setPaletteOpen(true)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  // Search covers every system and, after a pause in typing, the organisation's checks, findings, evidence and approved reports; pages come last.
  const source = useMemo(() => createPaletteSource(selectedOrg?.id, ALL, systems), [selectedOrg?.id, systems])

  const SettingsIcon = SETTINGS.icon
  const strip = (
    <nav className="fm-strip" aria-label="Sections">
      <Link className="fm-brand" href="/dashboard" aria-label="FairMind home">
        <img src="/logo.png" alt="" />
      </Link>
      {NAV.map((g) => {
        const Icon = g.icon
        const hot = g.places.some((p) => p.count && HOT.includes(p.count) && (counts[p.count] ?? 0) > 0)
        return (
          <Link key={g.key} href={g.places[0].href} className="fm-sb" aria-current={group === g ? 'true' : undefined}>
            <span className="ic">
              <Icon size={20} aria-hidden />
            </span>
            {g.short}
            {hot && <span className="hot" aria-label="Needs a person" />}
          </Link>
        )
      })}
      <span className="fm-grow" />
      <Link href={SETTINGS.href} className="fm-sb" aria-current={isOn(pathname, SETTINGS) ? 'true' : undefined}>
        <span className="ic">
          <SettingsIcon size={20} aria-hidden />
        </span>
        Settings
      </Link>
    </nav>
  )

  const places = group?.places.map((p) => ({ ...p, n: p.count ? counts[p.count] : undefined }))

  // The panel is always there, so the organisation, search, the agents' line and sign out are reachable from every page;
  // a page outside the menu groups simply has no list of places.
  const panel = (
    <nav className="fm-panel" aria-label={group?.title ?? 'FairMind'}>
      <OrgName />
      <div className="fm-search-row">
        <Button label="Search or ask" icon={<Search size={16} />} width="100%" onClick={() => setPaletteOpen(true)} />
        <PageHelp />
      </div>
      {group && <div className="fm-list">
        <div className="fm-group-title">
          <Heading level={2}>{group.title}</Heading>
        </div>
        {group.places.map((p) => {
          const Icon = p.icon
          const n = p.count ? counts[p.count] : undefined
          const hot = !!p.count && HOT.includes(p.count) && (n ?? 0) > 0
          return (
            <Item
              key={p.href}
              label={p.label}
              startContent={<Icon size={18} aria-hidden />}
              endContent={
                n != null ? (
                  <Text size="sm" weight="semibold" hasTabularNumbers color="secondary" className={hot ? 'fm-hot-count' : undefined}>
                    {n}{p.count === 'waitingCandidates' && <span className="sr-only"> candidates awaiting review</span>}
                  </Text>
                ) : undefined
              }
              href={p.href}
              isSelected={isOn(pathname, p)}
            />
          )
        })}
      </div>}
      <AgentLine />
      <WhatsNewButton />
      <Me />
    </nav>
  )

  return (
    <Theme theme={fairmindTheme} mode="light">
      {/* Every Astryx link and button with an href navigates with Next's router. */}
      <LinkProvider component={Link}>
      <div className="fm-app">
        <a className="fm-skip" href="#fm-main">Skip to content</a>
        <Layout
          height="fill"
          header={
            isPhone ? (
              <header className="fm-phone">
                <div className="fm-phone-top">
                  <Link className="fm-brand" href="/dashboard" aria-label="FairMind home">
                    <img src="/logo.png" alt="" />
                  </Link>
                  <OrgName />
                  <span className="fm-grow" />
                  <Button label="Search" icon={<Search size={16} />} isIconOnly variant="ghost" onClick={() => setPaletteOpen(true)} />
                  <PageHelp />
                  <Link className="fm-chip" href={SETTINGS.href} aria-current={isOn(pathname, SETTINGS) ? 'page' : undefined}>
                    Settings
                  </Link>
                  <SignOut />
                </div>
                <nav className="fm-chips" aria-label="Sections">
                  {NAV.map((g) => (
                    <Link key={g.key} className="fm-chip" href={g.places[0].href} aria-current={group === g ? 'true' : undefined}>
                      {g.short}
                    </Link>
                  ))}
                </nav>
                {places && places.length > 1 && (
                  <nav className="fm-chips sub" aria-label={group?.title}>
                    {places.map((p) => (
                      <Link key={p.href} className="fm-chip" href={p.href} aria-current={isOn(pathname, p) ? 'page' : undefined}>
                        {p.label}
                        {p.n != null && <b>{p.n}{p.count === 'waitingCandidates' && <span className="sr-only"> candidates awaiting review</span>}</b>}
                      </Link>
                    ))}
                  </nav>
                )}
              </header>
            ) : undefined
          }
          start={
            isPhone ? undefined : (
              <>
                <LayoutPanel width={78} padding={0}>
                  {strip}
                </LayoutPanel>
                <LayoutPanel width={228} padding={0}>
                  {panel}
                </LayoutPanel>
              </>
            )
          }
          content={
            <LayoutContent padding={0}>
              <main id="fm-main" tabIndex={-1} className="fm-main">
                <DemoNotice key={pathname} />
                {!orgLoading && !selectedOrg && !WITHOUT_ORG.test(pathname) ? <NoOrganisation /> : (
                  <CandidateQueueContext.Provider value={queue}>
                    <ShadowContext.Provider value={shadow}>{children}</ShadowContext.Provider>
                  </CandidateQueueContext.Provider>
                )}
              </main>
            </LayoutContent>
          }
        />
      </div>
      <CommandPalette
        isOpen={isPaletteOpen}
        onOpenChange={setPaletteOpen}
        searchSource={source}
        renderItem={renderPaletteItem}
        label="Search FairMind"
        onValueChange={(v: unknown) => {
          const id = typeof v === 'string' ? v : (v as { id?: string } | null)?.id
          if (id && id !== UNAVAILABLE_ID) router.push(id)
          setPaletteOpen(false)
        }}
      />
      </LinkProvider>
    </Theme>
  )
}
