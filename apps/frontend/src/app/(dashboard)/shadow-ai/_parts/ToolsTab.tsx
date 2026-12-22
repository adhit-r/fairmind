'use client'

import { useEffect, useState } from 'react'
import { useOrgId } from '@/lib/api/hooks/useOrgId'
import { Banner } from '@astryxdesign/core/Banner'
import { Button } from '@astryxdesign/core/Button'
import { HStack, VStack } from '@astryxdesign/core/Layout'
import { Selector } from '@astryxdesign/core/Selector'
import { Skeleton } from '@astryxdesign/core/Skeleton'
import { Switch } from '@astryxdesign/core/Switch'
import { Heading, Text } from '@astryxdesign/core/Text'
import { TextInput } from '@astryxdesign/core/TextInput'
import {
  listTools,
  getTenantRules,
  setToolStance,
  type TenantRules,
  type Stance,
  type ToolStance,
} from '@/astryx/data/review'
import { STANCE_LABEL, size } from './shared'

export function ToolsTab({ onSaved }: { onSaved: () => void }) {
  const orgId = useOrgId()
  const [tools, setTools] = useState<ToolStance[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [teams, setTeams] = useState<Record<string, string>>({})
  const [q, setQ] = useState('')
  useEffect(() => {
    listTools(orgId)
      .then((t) => {
        setTools(t)
        setTeams(Object.fromEntries(t.map((x) => [x.key, (x.stance?.teams ?? []).join(', ')])))
      })
      .catch((e) => setError(e instanceof Error ? e.message : 'Could not load the tools'))
  }, [orgId])
  async function save(t: ToolStance, status: Stance, sso: boolean) {
    setBusy(t.key)
    setError(null)
    try {
      const teamList = (teams[t.key] ?? '').split(',').map((x) => x.trim()).filter(Boolean)
      await setToolStance(t.key, { status: status === 'not_reviewed' ? null : status, teams: status === 'limited' ? teamList : [], sso_required: sso, tenant_ids: t.stance?.tenantIds ?? [] }, orgId)
      setTools(await listTools(orgId))
      onSaved()
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Not saved')
    } finally {
      setBusy(null)
    }
  }
  if (!tools) return error ? <Banner status="error" title="Could not load" description={error} /> : <Skeleton height={320} />
  const shown = tools.filter((t) => !q || `${t.label} ${t.vendor}`.toLowerCase().includes(q.toLowerCase()))
  shown.sort((a, b) => Number(!a.stance) - Number(!b.stance))
  return (
    <section className="fm-card" aria-labelledby="tools-title">
      <VStack gap={3}>
        <div>
          <Heading level={2} id="tools-title">
            Approved tools
          </Heading>
          <Text size="sm" color="secondary">
            Shadow AI compares what people use with this list. Mark the tools whose company accounts sign in through Okta, so personal accounts stand out.
          </Text>
        </div>
        {error && <Banner status="error" title="Not saved" description={error} />}
        <TextInput label="Find a tool" isLabelHidden placeholder="Find a tool" value={q} onChange={setQ} />
        <div className="sh-tools">
          {shown.map((t) => {
            const status: Stance = t.stance?.status ?? 'not_reviewed'
            const sso = !!t.stance?.sso_required
            return (
              <div key={t.key} className="sh-tool">
                <span style={{ minWidth: 0 }}>
                  <span className="nm" id={`sh-tool-${t.key}`}>{t.label}</span>
                  <span className="k">{t.vendor}</span>
                </span>
                <Selector
                  label={`Stance on ${t.label}`}
                  isLabelHidden
                  size="sm"
                  value={status}
                  options={(Object.keys(STANCE_LABEL) as Stance[]).map((s) => ({ value: s, label: STANCE_LABEL[s] }))}
                  onChange={(v: string) => (v === 'limited' && !(teams[t.key] ?? '').trim() ? setTools((all) => all && all.map((x) => (x.key === t.key ? { ...x, stance: { status: 'limited', teams: [], sso_required: sso, note: null, updatedAt: '' } } : x))) : void save(t, v as Stance, sso))}
                />
                {status === 'limited' ? (
                  <HStack gap={2} vAlign="end">
                    <TextInput label="Teams" size="sm" value={teams[t.key] ?? ''} onChange={(v) => setTeams((p) => ({ ...p, [t.key]: v }))} placeholder="Engineering, Support" />
                    <Button size="sm" variant="secondary" label="Save" isDisabled={busy === t.key || !(teams[t.key] ?? '').trim()} onClick={() => void save(t, 'limited', sso)} />
                  </HStack>
                ) : (
                  <span />
                )}
                <Switch
                  label="Company accounts sign in through Okta"
                  aria-describedby={`sh-tool-${t.key}`}
                  value={sso}
                  isDisabled={busy === t.key || status === 'not_reviewed' || status === 'not_allowed'}
                  onChange={(on: boolean) => void save(t, status, on)}
                />
              </div>
            )
          })}
        </div>
        <ProxyRules tools={tools} onSaved={async () => setTools(await listTools(orgId))} />
      </VStack>
    </section>
  )
}

/** Proxy rules that limit ChatGPT and Claude sign-in to the company's own workspaces. */
function ProxyRules({ tools, onSaved }: { tools: ToolStance[]; onSaved: () => Promise<void> }) {
  const orgId = useOrgId()
  const [rules, setRules] = useState<TenantRules | null>(null)
  const [ids, setIds] = useState<Record<string, string>>({})
  const [error, setError] = useState<string | null>(null)
  const stamp = tools.map((t) => `${t.key}:${t.stance?.status ?? ''}:${(t.stance?.tenantIds ?? []).join(',')}`).join('|')
  useEffect(() => {
    getTenantRules(orgId)
      .then(setRules)
      .catch((e) => setError(e instanceof Error ? e.message : 'Could not load the proxy rules'))
  }, [orgId, stamp])
  const eligible = tools.filter((t) => (t.key === 'chatgpt' || t.key === 'claude') && (t.stance?.status === 'approved' || t.stance?.status === 'limited'))
  if (!eligible.length) return null
  async function save(t: ToolStance) {
    if (!t.stance) return
    setError(null)
    try {
      const list = (ids[t.key] ?? (t.stance.tenantIds ?? []).join(', ')).split(/[\s,]+/).map((x) => x.trim()).filter(Boolean)
      await setToolStance(t.key, { status: t.stance.status, teams: t.stance.teams, sso_required: t.stance.sso_required, tenant_ids: list }, orgId)
      await onSaved()
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Not saved')
    }
  }
  return (
    <section className="sh-proxy" aria-labelledby="proxy-title">
      <VStack gap={3}>
        <div>
          <Heading level={3} id="proxy-title">
            Allow only your company workspaces
          </Heading>
          <Text size="sm" color="secondary">
            ChatGPT and Claude each accept a header that limits sign-in to the workspaces you list. Add it at your web proxy and personal accounts cannot sign in. It works only on traffic the proxy inspects, so Shadow AI still watches laptops off the network.
          </Text>
        </div>
        {error && <Banner status="error" title="Not saved" description={error} />}
        {eligible.map((t) => (
          <HStack key={t.key} gap={2} vAlign="end" wrap="wrap">
            <TextInput
              label={`${t.label} workspace IDs`}
              description={rules?.missing.find((m) => m.service === t.key)?.where ?? 'Separate several with commas.'}
              value={ids[t.key] ?? (t.stance?.tenantIds ?? []).join(', ')}
              onChange={(v) => setIds((p) => ({ ...p, [t.key]: v }))}
            />
            <Button variant="secondary" label="Save" onClick={() => void save(t)} />
          </HStack>
        ))}
        {rules?.rules.map((r) => (
          <div key={r.service} className="sh-rule">
            <Text size="sm" weight="semibold">
              {r.label}: add on requests to {r.hosts.join(', ')}
            </Text>
            <code className="sh-code">
              {r.header}: {r.value}
            </code>
          </div>
        ))}
      </VStack>
    </section>
  )
}
