'use client'

import { useEffect, useState } from 'react'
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
import {
  agentSettings,
  createAgent,
  downloadScript,
  getAgent,
  getBrowserStatus,
  newBrowserSettings,
  setBrowserBanner,
  newAgentSecret,
  newNotifierSecret,
  setAgentRules,
  getScriptStatus,
  newScriptToken,
  setScriptDomains,
  useEvidence,
  useLaptops,
  type AgentAction,
  type AgentEvent,
  type AgentRule,
  type AgentStatus,
  type BrowserSettings,
  type BrowserStatus,
  type EdgeModel,
  type ScriptStatus,
} from '@/astryx/data/review'
import { EvidenceGrid } from './ReadsTab'
import { saveFile, size } from './shared'

/** The read-only laptop script: company domains, a one-time ingest token and the script per system. */
function LaptopScriptCard() {
  const orgId = useOrgId()
  const [st, setSt] = useState<ScriptStatus | null>(null)
  const [domains, setDomains] = useState('')
  const [token, setToken] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    getScriptStatus(orgId)
      .then((s) => {
        setSt(s)
        setDomains(s.domains.join(', '))
      })
      .catch((e) => setError(e instanceof Error ? e.message : 'Could not load the laptop script'))
  }, [orgId])
  async function act(fn: () => Promise<void>) {
    setBusy(true)
    setError(null)
    try {
      await fn()
    } catch (e) {
      setError(e instanceof Error ? e.message : 'That did not work')
    } finally {
      setBusy(false)
    }
  }
  async function download(os: 'macos' | 'windows') {
    const d = await downloadScript(os, orgId)
    saveFile(d.filename, d.script)
  }
  if (!st) return error ? <Banner status="error" title="Laptop script" description={error} /> : null
  return (
    <section className="fm-card" aria-labelledby="script-title">
      <VStack gap={3}>
        <HStack hAlign="between" vAlign="start" wrap="wrap" gap={2}>
          <div>
            <Heading level={3} id="script-title">
              Laptop script
            </Heading>
            <Text size="sm" color="secondary">
              Read-only, once a day, pushed by your device management. It reports AI apps, editor extensions, MCP server names and whether each app is signed in with a work or personal account. The address never leaves the laptop.
            </Text>
          </div>
          {st.connected && <span className="dv-chip">{st.laptops ? `${st.laptops} ${st.laptops === 1 ? 'laptop' : 'laptops'} reporting, last ${ago(st.lastReportAt)}` : 'No laptop has reported yet'}</span>}
        </HStack>
        {error && <Banner status="error" title="Not saved" description={error} />}
        <HStack gap={2} vAlign="end" wrap="wrap">
          <TextInput label="Company email domains" description="An account on these domains counts as a work account." value={domains} onChange={setDomains} placeholder="acme.com, acme.in" />
          <Button variant="secondary" label="Save domains" isDisabled={busy || !domains.trim()} onClick={() => void act(async () => setSt(await setScriptDomains(domains, orgId)))} />
        </HStack>
        {st.connected && (
          <>
            {token && (
              <Banner
                status="success"
                title="Ingest token, shown once"
                description={`${token}  Jamf: put it in script parameter 4. Intune scripts take no parameters, so put it in the script itself. Any earlier token has stopped working.`}
                endContent={<Button size="sm" variant="secondary" label="Copy" onClick={() => void navigator.clipboard.writeText(token)} />}
              />
            )}
            <HStack gap={2} wrap="wrap">
              <Button variant="secondary" label={st.hasToken ? 'Create a new token' : 'Create the token'} isDisabled={busy} onClick={() => void act(async () => setToken((await newScriptToken(orgId)).token))} />
              <Button variant="ghost" label="Download for macOS" isDisabled={busy} onClick={() => void act(() => download('macos'))} />
              <Button variant="ghost" label="Download for Windows" isDisabled={busy} onClick={() => void act(() => download('windows'))} />
            </HStack>
          </>
        )}
      </VStack>
    </section>
  )
}

const RUNTIME: Record<EdgeModel['runtime'], string> = { ollama: 'Ollama', lm_studio: 'LM Studio', huggingface: 'Hugging Face cache' }

function ModelsOnLaptop({ models }: { models: EdgeModel[] }) {
  if (!models.length) return null
  return (
    <section className="fm-card" aria-labelledby="models-title">
      <VStack gap={3}>
        <div>
          <Heading level={3} id="models-title">
            Edge AI models on this laptop
          </Heading>
          <Text size="sm" color="secondary">
            Models local runtimes downloaded, by name. They run without any vendor seeing the data, so review them like any other AI system.
          </Text>
        </div>
        <div className="sh-mapwrap">
          <table className="sh-map">
            <thead>
              <tr>
                <th scope="col">Model</th>
                <th scope="col">Runtime</th>
                <th scope="col">Size</th>
                <th scope="col">Seen by</th>
              </tr>
            </thead>
            <tbody>
              {models.map((m) => (
                <tr key={`${m.runtime}:${m.name}`}>
                  <th scope="row">{m.name}</th>
                  <td>{RUNTIME[m.runtime]}</td>
                  <td>{size(m.size)}</td>
                  <td>{m.source}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </VStack>
    </section>
  )
}

const RULE_LABEL: Record<AgentRule, string> = {
  personal_account: 'A personal account signs in to an approved tool',
  not_allowed_app: 'A tool you do not allow starts',
  unregistered_mcp: 'An MCP server not in your registry starts',
  model_added: 'A new local model is downloaded',
}

const ACTION_LABEL: Record<AgentAction, string> = { log: 'Log only', tell_you: 'Tell you', tell_person: 'Tell the person', tell_both: 'Tell you and the person' }

const ACTION_DONE: Record<AgentAction, string> = { log: 'Logged', tell_you: 'Told you', tell_person: 'For the person', tell_both: 'Told you, for the person' }

function eventText(e: AgentEvent): string {
  if (e.kind === 'account') return `Cursor signed in with a personal account on ${e.laptop}`
  if (e.kind === 'mcp_started') return `MCP server ${e.server} started on ${e.laptop}`
  if (e.kind === 'model_added') return `New local model ${e.name} on ${e.laptop}`
  return `${e.app ?? e.service} started on ${e.laptop}`
}

/** The FairMind agent: osquery reporting to FairMind. Setup, health and what it saw today. */
function AgentCard() {
  const orgId = useOrgId()
  const [st, setSt] = useState<AgentStatus | null>(null)
  const [secret, setSecret] = useState<string | null>(null)
  const [notifier, setNotifier] = useState<{ secret: string; config: string } | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    getAgent(orgId)
      .then(setSt)
      .catch((e) => setError(e instanceof Error ? e.message : 'Could not load the agent'))
  }, [orgId])
  async function act(fn: () => Promise<void>) {
    setBusy(true)
    setError(null)
    try {
      await fn()
    } catch (e) {
      setError(e instanceof Error ? e.message : 'That did not work')
    } finally {
      setBusy(false)
    }
  }
  async function flags(os: 'macos' | 'windows') {
    const d = await agentSettings(os, orgId)
    saveFile(d.filename, d.flags)
  }
  if (!st) return error ? <Banner status="error" title="FairMind agent" description={error} /> : null
  return (
    <section className="fm-card" aria-labelledby="agent-title">
      <VStack gap={3}>
        <HStack hAlign="between" vAlign="start" wrap="wrap" gap={2}>
          <div>
            <Heading level={3} id="agent-title">
              FairMind agent
            </Heading>
            <Text size="sm" color="secondary">
              osquery&apos;s official package, reporting to FairMind. It sees AI apps start as it happens on macOS and every minute on Windows, and lists edge AI models. It never blocks and never reads content.
            </Text>
          </div>
          {st.connected && <span className="dv-chip">{st.laptops ? `${st.laptops} ${st.laptops === 1 ? 'laptop' : 'laptops'} enrolled` : 'No laptop enrolled yet'}</span>}
        </HStack>
        {error && <Banner status="error" title="Not done" description={error} />}
        {!st.connected ? (
          <HStack>
            <Button variant="secondary" label="Set up the agent" isDisabled={busy} onClick={() => void act(async () => setSt(await createAgent(orgId)))} />
          </HStack>
        ) : (
          <>
            {secret && (
              <Banner
                status="success"
                title="Enrol secret, shown once"
                description={`${secret}  Save it as fairmind.secret next to the flags file. Laptops already enrolled keep working when you create a new one.`}
                endContent={<Button size="sm" variant="secondary" label="Copy" onClick={() => void navigator.clipboard.writeText(secret)} />}
              />
            )}
            <Text size="sm" color="secondary">
              Install osquery with your device management, put the flags file in osquery&apos;s folder and the secret beside it. On macOS, grant osqueryd Full Disk Access with a privacy profile, or it checks every minute instead of as it happens.
            </Text>
            <HStack gap={2} wrap="wrap">
              <Button variant="secondary" label={st.hasSecret ? 'Create a new enrol secret' : 'Create the enrol secret'} isDisabled={busy} onClick={() => void act(async () => setSecret((await newAgentSecret(orgId)).secret))} />
              <Button variant="ghost" label="osquery settings for macOS" isDisabled={busy} onClick={() => void act(() => flags('macos'))} />
              <Button variant="ghost" label="osquery settings for Windows" isDisabled={busy} onClick={() => void act(() => flags('windows'))} />
            </HStack>
            {(st.quiet.length > 0 || st.problems.length > 0) && (
              <VStack gap={1}>
                <Text size="sm" weight="semibold">
                  Needs attention
                </Text>
                {st.problems.map((p, i) => (
                  <Text key={`p${i}`} size="sm" color="secondary">
                    {p.name}: {p.problem}
                  </Text>
                ))}
                {st.quiet.map((q, i) => (
                  <Text key={`q${i}`} size="sm" color="secondary">
                    {q.name} has not checked in since {ago(q.lastSeen)}
                  </Text>
                ))}
              </VStack>
            )}
            <VStack gap={2}>
              <Text size="sm" weight="semibold">
                What the agent does
              </Text>
              {(Object.keys(RULE_LABEL) as AgentRule[]).map((r) => (
                <HStack key={r} hAlign="between" vAlign="center" wrap="wrap" gap={2}>
                  <Text size="sm">{RULE_LABEL[r]}</Text>
                  <Selector
                    label={`What the agent does when ${RULE_LABEL[r].toLowerCase()}`}
                    isLabelHidden
                    size="sm"
                    value={st.rules[r]}
                    options={(Object.keys(ACTION_LABEL) as AgentAction[]).map((a) => ({ value: a, label: ACTION_LABEL[a] }))}
                    onChange={(v: string) => void act(async () => setSt(await setAgentRules({ [r]: v as AgentAction }, orgId)))}
                  />
                </HStack>
              ))}
              <Text size="sm" color="secondary">
                {st.domains.length
                  ? `The account check compares with your company domains (${st.domains.join(', ')}), on the laptop.`
                  : 'Set your company domains in the laptop script card to turn on the account check.'}{' '}
                Messages to the person are shown by the FairMind notifier where it is installed. The agent never blocks.
              </Text>
            </VStack>
            <VStack gap={2}>
              <HStack hAlign="between" vAlign="center" wrap="wrap" gap={2}>
                <Text size="sm" weight="semibold">
                  FairMind notifier
                </Text>
                <span className="dv-chip">{st.notifiers ? `On ${st.notifiers} ${st.notifiers === 1 ? 'laptop' : 'laptops'}` : 'Not installed yet'}</span>
              </HStack>
              <Text size="sm" color="secondary">
                A small app in the person&apos;s session that shows these messages and, on request, what the agent checks and every message it showed. Install it with its settings file from your device management. Release builds will be signed; until then it is for testing.
              </Text>
              {notifier && (
                <Banner
                  status="success"
                  title="Notifier settings, shown once"
                  description="Download notifier.json now and install it with the notifier. Any earlier notifier secret has stopped working for new laptops."
                  endContent={<Button size="sm" variant="secondary" label="Download notifier.json" onClick={() => saveFile('notifier.json', notifier.config)} />}
                />
              )}
              <HStack>
                <Button variant="secondary" label={st.hasNotifierSecret ? 'Create new notifier settings' : 'Create notifier settings'} isDisabled={busy} onClick={() => void act(async () => setNotifier(await newNotifierSecret(orgId)))} />
              </HStack>
            </VStack>
            {st.events.length > 0 && (
              <VStack gap={1}>
                <Text size="sm" weight="semibold">
                  As it happens
                </Text>
                <ol className="sh-cites">
                  {st.events.slice(0, 10).map((e, i) => (
                    <li key={i}>
                      <span className="sh-ref" aria-hidden="true">
                        {(e.app ?? e.server ?? e.name ?? e.service ?? '?').replace(/^@/, '').slice(0, 2).toUpperCase()}
                      </span>
                      <span>
                        {eventText(e)}
                        {e.user ? ` (${e.user})` : ''}, {ago(e.at)}
                        {e.action && e.action !== 'log' ? ` · ${ACTION_DONE[e.action]}` : ''}
                        {e.shownAt ? ` · shown to the person ${ago(e.shownAt)}` : ''}
                      </span>
                    </li>
                  ))}
                </ol>
              </VStack>
            )}
          </>
        )}
      </VStack>
    </section>
  )
}

/** The browser extension: which account AI sites in Chrome and Edge are signed in with, compared in the browser. */
function BrowserCard() {
  const orgId = useOrgId()
  const [st, setSt] = useState<BrowserStatus | null>(null)
  const [made, setMade] = useState<BrowserSettings | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    getBrowserStatus(orgId)
      .then(setSt)
      .catch((e) => setError(e instanceof Error ? e.message : 'Could not load the browser extension'))
  }, [orgId])
  async function act(fn: () => Promise<void>) {
    setBusy(true)
    setError(null)
    try {
      await fn()
    } catch (e) {
      setError(e instanceof Error ? e.message : 'That did not work')
    } finally {
      setBusy(false)
    }
  }
  if (!st) return error ? <Banner status="error" title="Browser extension" description={error} /> : null
  return (
    <section className="fm-card" aria-labelledby="browser-title">
      <VStack gap={3}>
        <HStack hAlign="between" vAlign="start" wrap="wrap" gap={2}>
          <div>
            <Heading level={3} id="browser-title">
              Browser extension
            </Heading>
            <Text size="sm" color="secondary">
              For Chrome and Edge, force-installed by your device management. On AI sites it checks which account is signed in. The address is compared in the browser; only work or personal reaches FairMind.
            </Text>
          </div>
          {st.hasToken && <span className="dv-chip">{st.browsers ? `${st.browsers} ${st.browsers === 1 ? 'browser' : 'browsers'} reporting, last ${ago(st.lastReportAt)}` : 'No browser has reported yet'}</span>}
        </HStack>
        {error && <Banner status="error" title="Not done" description={error} />}
        {!st.ready ? (
          <Text size="sm" color="secondary">
            Set your company domains in the laptop script card first. The extension compares with the same ones.
          </Text>
        ) : (
          <>
            <Text size="sm">
              Company domains: {st.domains.join(', ')}. A company address on a ChatGPT or Claude workspace that is not yours counts as another account, once your workspace IDs are set on those tools in Approved tools.
            </Text>
            <Text size="sm" color="secondary">
              Who the person is: the address your device management fills in, else the browser&apos;s signed-in profile, else a company account seen on another AI site.
            </Text>
            <HStack hAlign="between" vAlign="center" wrap="wrap" gap={2}>
              <VStack gap={0}>
                <Text size="sm">Banner on AI sites signed in with another account</Text>
                <Text size="sm" color="secondary">
                  Goes out with the next settings you create.
                </Text>
              </VStack>
              <Selector
                label="Banner on AI sites"
                isLabelHidden
                size="sm"
                value={st.banner ? 'on' : 'off'}
                options={[
                  { value: 'off', label: 'Off' },
                  { value: 'on', label: 'On, once a day' },
                ]}
                onChange={(v: string) => void act(async () => setSt(await setBrowserBanner(v === 'on', orgId)))}
              />
            </HStack>
            {made && (
              <Banner
                status="success"
                title="Settings, shown once"
                description="They hold the browser token. Push them to Chrome and Edge with your device management. Any earlier browser token has stopped working."
                endContent={
                  <HStack gap={2} wrap="wrap">
                    <Button size="sm" variant="secondary" label="Policy for Chrome and Edge" onClick={() => saveFile('fairmind-browser-policy.json', JSON.stringify(made.policy, null, 2))} />
                    <Button size="sm" variant="ghost" label="Google Admin settings" onClick={() => saveFile('fairmind-browser-google-admin.json', JSON.stringify(made.googleAdmin, null, 2))} />
                  </HStack>
                }
              />
            )}
            <HStack>
              <Button
                variant="secondary"
                label={st.hasToken ? 'Create new settings' : 'Create settings'}
                isDisabled={busy}
                onClick={() =>
                  void act(async () => {
                    setMade(await newBrowserSettings(orgId))
                    setSt(await getBrowserStatus(orgId))
                  })
                }
              />
            </HStack>
          </>
        )}
      </VStack>
    </section>
  )
}

export function LaptopsTab({ picked, onPick }: { picked: string | null; onPick: (id: string) => void }) {
  const [q, setQ] = useState('')
  const { data, error } = useLaptops(q)
  const selected = data?.laptops.find((l) => l.id === picked) ?? data?.laptops[0] ?? null
  const ev = useEvidence(null, selected?.id ?? null)
  if (error) return <EmptyState title="Laptops could not load" description={error} />
  if (!data) return <Skeleton height={360} />
  if (!data.total && !q)
    return (
      <VStack gap={4}>
        <LaptopScriptCard />
        <AgentCard />
        <BrowserCard />
        <EmptyState
          title="No laptops yet"
          description="Run the laptop script, or connect Jamf, Intune, Defender for Endpoint, CrowdStrike, Fleet or Chrome Enterprise, to see which AI tools are on each laptop."
          actions={<Button label="Connect a source" href="/discovery/connect" />}
        />
      </VStack>
    )
  return (
    <VStack gap={4}>
      <LaptopScriptCard />
      <AgentCard />
      <BrowserCard />
      <div className="dv-split">
      <section className="fm-card dv-wlist" aria-label="Laptops">
        <div className="dv-wlist-hd">
          <div style={{ flex: 1 }}>
            <TextInput label="Find a laptop, serial or person" isLabelHidden placeholder="Find a laptop, serial or person" size="sm" value={q} onChange={setQ} />
          </div>
        </div>
        {data.laptops.map((l) => (
          <button key={l.id} type="button" className={`dv-witem${selected?.id === l.id ? ' on' : ''}`} aria-current={selected?.id === l.id} onClick={() => onPick(l.id)}>
            <span style={{ minWidth: 0 }}>
              <span className="nm">{l.name}</span>
              <span className="k">
                {[l.people[0], l.team !== 'No team' ? l.team : null, `${l.tools.length} AI ${l.tools.length === 1 ? 'tool' : 'tools'}`, l.models ? `${l.models} ${l.models === 1 ? 'model' : 'models'}` : null].filter(Boolean).join(' · ')}
              </span>
            </span>
            {l.flagged > 0 ? <span className="dv-chip sev-high">{l.flagged} not approved</span> : <span />}
            <span />
            <span />
          </button>
        ))}
        {data.total > data.laptops.length && (
          <div className="dv-wlist-hd">
            <Text size="sm" color="secondary">
              Showing {data.laptops.length} of {data.total}. Search to narrow.
            </Text>
          </div>
        )}
      </section>
      {selected && (
        <VStack gap={4}>
          <section className="fm-card">
            <VStack gap={2}>
              <Heading level={2}>{selected.name}</Heading>
              <Text size="sm" color="secondary">
                {[selected.serial ? `Serial ${selected.serial}` : null, selected.people.join(', ') || 'No person on record', `seen by ${selected.sources.join(', ')}`].filter(Boolean).join(' · ')}
              </Text>
            </VStack>
          </section>
          <section className="fm-card" aria-label="Every AI tool on this laptop">
            <VStack gap={3}>
              <Heading level={3}>Every AI tool on this laptop</Heading>
              {ev.error ? <Text color="secondary">{ev.error}</Text> : ev.data ? <EvidenceGrid ev={ev.data} /> : <Skeleton height={140} />}
            </VStack>
          </section>
          {ev.data?.models && <ModelsOnLaptop models={ev.data.models} />}
        </VStack>
      )}
      </div>
    </VStack>
  )
}
