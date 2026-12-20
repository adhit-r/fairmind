'use client'

import { useCallback, useEffect, useState } from 'react'
import { useOrgId } from '@/lib/api/hooks/useOrgId'
import { Banner } from '@astryxdesign/core/Banner'
import { Button } from '@astryxdesign/core/Button'
import { EmptyState } from '@astryxdesign/core/EmptyState'
import { HStack, VStack } from '@astryxdesign/core/Layout'
import { Selector } from '@astryxdesign/core/Selector'
import { Skeleton } from '@astryxdesign/core/Skeleton'
import { Heading, Text } from '@astryxdesign/core/Text'
import { TextInput } from '@astryxdesign/core/TextInput'
import { ago } from '@/astryx/data/discovery'
import { listUnknownApps, decideUnknownApp, type Stance, type UnknownApp } from '@/astryx/data/review'
import { STANCE_LABEL, size } from './shared'

const KIND_LABEL: Record<string, string> = {
  chat: 'Chat assistant',
  dev: 'Developer tool',
  meeting: 'Meeting notes',
  writing: 'Writing',
  media: 'Images, audio or video',
  local: 'Runs models on the laptop',
  api: 'AI API',
  platform: 'AI platform',
}

function reasonLabel(u: UnknownApp): string {
  if (u.reason === 'like') return `Looks like ${u.like?.label ?? 'a known tool'}`
  if (u.reason === 'category') return 'Microsoft lists it as AI'
  if (u.reason === 'vendor') return u.like ? `Publisher of ${u.like.label}` : 'Vendor on a .ai domain'
  if (u.reason === 'api') return 'Called an AI API'
  if (u.reason === 'host') return 'Web: AI-looking host'
  return 'Name says AI'
}

function reasonText(u: UnknownApp): string {
  const req = u.sources.reduce((n, s) => n + s.requests, 0)
  if (u.reason === 'like') return `The name holds ${u.like?.label ?? 'a known tool'}'s name but is not one of its known app names.`
  if (u.reason === 'category') return 'Defender for Cloud Apps files it under an AI category (generative AI, AI model provider, MCP server or AI client app). Cloud Discovery gives people, not laptops.'
  if (u.reason === 'vendor') return u.like ? `The bundle ID is under ${u.like.vendor}'s namespace, which the catalogue knows from ${u.like.label}.` : 'The bundle ID starts with ai., so the vendor publishes from a .ai domain. This test is the noisiest.'
  if (u.reason === 'api') return `A program with this name sent ${req.toLocaleString()} requests to ${u.hosts.join(', ') || 'a known AI API'}. Its name alone would not have brought it here.`
  if (u.reason === 'host') return 'Traffic to a host the catalogue does not know, on a .ai domain or naming GPT or LLM. Proxy logs give people, not laptops.'
  return 'The name contains an AI word: AI, GPT, LLM, Llama, Copilot, OpenAI, Whisper, Diffusion, Chatbot or GenAI.'
}

function sawText(s: UnknownApp['sources'][number]): string {
  const n = (x: number) => `${x} ${x === 1 ? 'laptop' : 'laptops'}`
  const parts = s.kinds.map((k) => (k === 'installed' ? `installed on ${n(s.laptops)}` : k === 'used' ? `ran on ${n(s.laptops)}` : k === 'extension' ? `extension on ${n(s.laptops)}` : null)).filter(Boolean)
  if (s.requests) parts.push(`${s.requests.toLocaleString()} requests`)
  return parts.join('; ')
}

/** Apps the catalogue does not know that look like AI: count each as a known tool, add it, or mark it not AI. */
export function UnknownAppsTab({ picked, onPick, onChanged }: { picked: string | null; onPick: (key: string) => void; onChanged: () => void }) {
  const orgId = useOrgId()
  const [data, setData] = useState<{ open: UnknownApp[]; notAi: UnknownApp[] } | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [showHidden, setShowHidden] = useState(false)
  const load = useCallback(() =>
    listUnknownApps(orgId)
      .then((d) => {
        setData(d)
        setError(null)
      })
      .catch((e) => setError(e instanceof Error ? e.message : 'Could not load unknown apps')), [orgId])
  useEffect(() => {
    void load()
  }, [load])
  const sel = data?.open.find((u) => u.key === picked) ?? data?.open[0] ?? null
  async function decide(key: string, decision: Parameters<typeof decideUnknownApp>[1]) {
    setBusy(true)
    setError(null)
    try {
      await decideUnknownApp(key, decision, orgId)
      await load()
      onChanged()
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Not saved')
    } finally {
      setBusy(false)
    }
  }
  if (!data) return error ? <Banner status="error" title="Could not load" description={error} /> : <Skeleton height={320} />
  return (
    <VStack gap={4}>
      <HStack hAlign="between" vAlign="end" wrap="wrap" gap={3}>
        <div style={{ flex: '1 1 520px' }}>
          <Heading level={2}>Apps FairMind does not know</Heading>
          <Text size="sm" color="secondary">
            Your sources saw these, and their name, publisher or traffic looks like AI. Decide once: add it as an AI tool and Shadow AI checks it like any other, or mark it not AI and it stops appearing. Other installed apps are never listed.
          </Text>
        </div>
        {data.notAi.length > 0 && <Button size="sm" variant="ghost" label={`${showHidden ? 'Hide' : 'Show'} marked not AI (${data.notAi.length})`} onClick={() => setShowHidden((v) => !v)} />}
      </HStack>
      {error && <Banner status="error" title="Not saved" description={error} />}
      {showHidden && (
        <section className="fm-card" aria-label="Marked not AI">
          <VStack gap={2}>
            <Heading level={3}>Marked not AI</Heading>
            {data.notAi.map((u) => (
              <div key={u.key} className="dv-row" style={{ gridTemplateColumns: 'minmax(0, 1fr) auto' }}>
                <span style={{ minWidth: 0 }}>
                  <span className="nm" style={{ overflowWrap: 'anywhere' }}>{u.name}</span>
                  <span className="sub" style={{ display: 'block' }}>Marked {ago(u.decidedAt)} · last seen {ago(u.lastSeen)}</span>
                </span>
                <Button size="sm" variant="secondary" label="Undo" isDisabled={busy} onClick={() => void decide(u.key, { action: 'reopen' })} />
              </div>
            ))}
          </VStack>
        </section>
      )}
      {data.open.length === 0 ? (
        <EmptyState title="Nothing to review" description="Apps your sources see that look like AI but are not in the catalogue appear here after the next read." />
      ) : (
        <div className="sh-unk">
          <section className="fm-card dv-wlist" aria-label="Unknown apps">
            <div className="dv-wlist-hd">
              <Text size="sm" weight="semibold" color="secondary">
                {data.open.length} {data.open.length === 1 ? 'app' : 'apps'}
              </Text>
              <Text size="sm" color="secondary">
                Laptops · people · last seen
              </Text>
            </div>
            {data.open.map((u) => (
              <button key={u.key} type="button" className={`dv-witem${sel?.key === u.key ? ' on' : ''}`} aria-current={sel?.key === u.key} onClick={() => onPick(u.key)}>
                <span style={{ minWidth: 0 }}>
                  <span className="nm">{u.name}</span>
                  <span className="dv-chips">
                    <span className="dv-chip">{reasonLabel(u)}</span>
                    <span className="k">{u.sources.map((s) => s.source).join(', ')}</span>
                  </span>
                </span>
                <Text size="sm" color="secondary">
                  {u.kind === 'host' ? '–' : u.laptops} · {u.people} · {ago(u.lastSeen)}
                </Text>
              </button>
            ))}
          </section>
          {sel && <UnknownPanel key={sel.key} u={sel} busy={busy} decide={decide} />}
        </div>
      )}
    </VStack>
  )
}

function UnknownPanel({ u, busy, decide }: { u: UnknownApp; busy: boolean; decide: (key: string, d: Parameters<typeof decideUnknownApp>[1]) => Promise<void> }) {
  const [form, setForm] = useState({ label: u.name.replace(/\.(app|exe)$/i, ''), vendor: u.publishers[0] ?? u.like?.vendor ?? '', category: 'chat', stance: 'not_reviewed' as Stance, teams: '' })
  function add() {
    const teams = form.teams.split(',').map((t) => t.trim()).filter(Boolean)
    const stance = form.stance === 'not_reviewed' ? undefined : { status: form.stance as Exclude<Stance, 'not_reviewed'>, teams: form.stance === 'limited' ? teams : [], sso_required: false }
    void decide(u.key, { action: 'add', label: form.label.trim(), vendor: form.vendor.trim(), category: form.category, stance })
  }
  return (
    <section className="fm-card" aria-label={u.name}>
      <VStack gap={4}>
        <div>
          <Heading level={2}>{u.name}</Heading>
          <Text size="sm" color="secondary">
            {[u.publishers.length ? `Publisher ${u.publishers.join(', ')}` : null, u.bundles.length ? `Bundle ID ${u.bundles.join(', ')}` : null, u.kind === 'host' ? `Host ${u.hosts.join(', ')}` : null, u.versions.length ? `Version ${u.versions.join(', ')}` : null].filter(Boolean).join(' · ') || 'No publisher or bundle ID reported'}
          </Text>
        </div>
        <div className="sh-unk-stats">
          <div>
            <Text size="sm" color="secondary">Laptops</Text>
            <span className="n">{u.kind === 'host' ? '–' : u.laptops}</span>
          </div>
          <div>
            <Text size="sm" color="secondary">People</Text>
            <span className="n">{u.people}</span>
          </div>
          <div>
            <Text size="sm" color="secondary">First seen</Text>
            <Text weight="semibold">{ago(u.firstSeen)}</Text>
          </div>
          <div>
            <Text size="sm" color="secondary">Last seen</Text>
            <Text weight="semibold">{ago(u.lastSeen)}</Text>
          </div>
        </div>
        <div>
          <Text size="sm" color="secondary">Why it is here</Text>
          <Text>{reasonText(u)}</Text>
        </div>
        <div>
          <Text size="sm" color="secondary">Sources that saw it</Text>
          {u.sources.map((s) => (
            <div key={s.source} className="sh-unk-src">
              <Text size="sm" weight="semibold">{s.source}</Text>
              <Text size="sm" color="secondary">{sawText(s)}</Text>
            </div>
          ))}
        </div>
        {u.like && (
          <div className="sh-unk-like">
            <span style={{ flex: '1 1 240px' }}>
              <Text size="sm">
                Probably {u.like.label}, under a name the catalogue does not list. Counting it as {u.like.label} applies your stance on {u.like.label}.
              </Text>
            </span>
            <Button label={`Count it as ${u.like.label}`} isDisabled={busy} onClick={() => void decide(u.key, { action: 'count' })} />
          </div>
        )}
        <form
          onSubmit={(e) => {
            e.preventDefault()
            add()
          }}
          style={{ borderTop: '1px solid var(--color-border)', paddingTop: 14 }}
        >
          <VStack gap={3}>
            <Heading level={3}>Add to your catalogue as an AI tool</Heading>
            <div className="sh-unk-form">
              <TextInput label="Name" value={form.label} onChange={(v) => setForm((f) => ({ ...f, label: v }))} />
              <TextInput label="Vendor" value={form.vendor} onChange={(v) => setForm((f) => ({ ...f, vendor: v }))} placeholder="Who makes it" />
              <Selector label="Kind" value={form.category} options={Object.entries(KIND_LABEL).map(([value, label]) => ({ value, label }))} onChange={(v: string) => setForm((f) => ({ ...f, category: v }))} />
              <Selector
                label="Stance"
                value={form.stance}
                options={(['not_reviewed', 'approved', 'limited', 'not_allowed'] as Stance[]).map((s) => ({ value: s, label: STANCE_LABEL[s] }))}
                onChange={(v: string) => setForm((f) => ({ ...f, stance: v as Stance }))}
              />
              {form.stance === 'limited' && <TextInput label="Teams" value={form.teams} onChange={(v) => setForm((f) => ({ ...f, teams: v }))} placeholder="Engineering, Support" />}
            </div>
            <Text size="sm" color="secondary">
              Matched from now on by {u.kind === 'host' ? `the host ${u.hosts.join(', ')}` : `the app name${u.bundles.length ? ' and bundle ID' : ''}`}. It joins Approved tools, and every Shadow AI check covers it from the next read.
            </Text>
            <HStack gap={2} wrap="wrap">
              <Button type="submit" label="Add as an AI tool" isDisabled={busy || !form.label.trim() || (form.stance === 'limited' && !form.teams.trim())} />
              <Button variant="secondary" label="Not AI" isDisabled={busy} onClick={() => void decide(u.key, { action: 'not_ai' })} />
            </HStack>
          </VStack>
        </form>
        <Text size="sm" color="secondary">
          Each decision is saved with your name and the time. Not AI can be undone from the hidden list.
        </Text>
      </VStack>
    </section>
  )
}
