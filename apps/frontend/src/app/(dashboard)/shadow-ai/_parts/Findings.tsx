'use client'

import { useState } from 'react'
import { useOrgId } from '@/lib/api/hooks/useOrgId'
import { Banner } from '@astryxdesign/core/Banner'
import { Button } from '@astryxdesign/core/Button'
import { HStack, VStack } from '@astryxdesign/core/Layout'
import { Heading, Text } from '@astryxdesign/core/Text'
import { TextArea } from '@astryxdesign/core/TextArea'
import { TextInput } from '@astryxdesign/core/TextInput'
import { SourceMark } from '@/astryx/DiscoveryParts'
import { ago } from '@/astryx/data/discovery'
import {
  markExpected,
  nudgePerson,
  reopenFinding,
  type Finding,
  type FindingType,
  type ShadowAI,
} from '@/astryx/data/review'
import { ReadingCard, PersonTools } from './ReadsTab'
import { TYPE_LABEL, TYPES, SEV_LABEL, CONF, STANCE_LABEL, nudgeText, size, timestamp } from './shared'

function Scale({ value }: { value: Finding['confidence'] }) {
  return (
    <div className="sh-scale" role="img" aria-label={`How sure: ${value}`}>
      {CONF.map((c) => (
        <span key={c} className={c === value ? 'on' : ''}>
          {c[0].toUpperCase() + c.slice(1)}
        </span>
      ))}
    </div>
  )
}

export function Tiles({ findings, type, onType }: { findings: Finding[]; type: FindingType | null; onType: (t: FindingType | null) => void }) {
  const shown = TYPES.filter((t) => findings.some((f) => f.type === t))
  if (!shown.length) return null
  return (
    <div className="sh-tiles">
      {shown.map((t) => {
        const n = findings.filter((f) => f.type === t).length
        return (
          <button key={t} type="button" className={`sh-tile${type === t ? ' on' : ''}`} aria-pressed={type === t} onClick={() => onType(type === t ? null : t)}>
            <span className="n">{n}</span>
            <span className="t">{TYPE_LABEL[t]}</span>
          </button>
        )
      })}
    </div>
  )
}

export function UsageMap({ map }: { map: ShadowAI['map'] }) {
  if (!map.tools.length || !map.teams.length) return null
  return (
    <section className="fm-card" aria-labelledby="map-title">
      <VStack gap={3}>
        <HStack hAlign="between" vAlign="center" wrap="wrap" gap={2}>
          <div>
            <Heading level={2} id="map-title">
              What you approved, and what people use
            </Heading>
            <Text size="sm" color="secondary">
              People per team, from Okta sign-ins and proxy logs. Teams come from your directory.
            </Text>
          </div>
          <Button size="sm" variant="ghost" label="Edit approved tools" href="/shadow-ai?view=tools" />
        </HStack>
        <div className="sh-mapwrap">
          <table className="sh-map">
            <thead>
              <tr>
                <th scope="col">Team</th>
                {map.tools.map((t) => (
                  <th key={t.key} scope="col">
                    {t.label}
                    <span className={`st ${t.status}`}>{t.status === 'limited' && t.teams.length ? `Approved for ${t.teams.join(', ')}` : STANCE_LABEL[t.status]}</span>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {map.teams.map((team) => (
                <tr key={team}>
                  <th scope="row">{team}</th>
                  {map.tools.map((t) => {
                    const c = map.cells[team]?.[t.key] ?? { company: 0, personal: 0, unapproved: 0 }
                    const empty = !c.company && !c.personal && !c.unapproved
                    return (
                      <td key={t.key}>
                        {empty ? (
                          <span className="sh-sq none" aria-label="None seen" />
                        ) : (
                          <>
                            {c.company > 0 && (
                              <span className="sh-c">
                                <span className="sh-sq co" aria-hidden="true" />
                                {c.company}
                              </span>
                            )}
                            {c.personal > 0 && (
                              <span className="sh-c">
                                <span className="sh-sq pe" aria-hidden="true" />
                                {c.personal}
                              </span>
                            )}
                            {c.unapproved > 0 && (
                              <span className="sh-c">
                                <span className="sh-sq un" aria-hidden="true" />
                                {c.unapproved}
                              </span>
                            )}
                          </>
                        )}
                      </td>
                    )
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div className="sh-legend">
          <span><span className="sh-sq co" />Company account</span>
          <span><span className="sh-sq pe" />Personal account</span>
          <span><span className="sh-sq un" />Tool not approved</span>
          <span><span className="sh-sq none" />None seen</span>
        </div>
      </VStack>
    </section>
  )
}

export function FindingList({ findings, selected, onPick }: { findings: Finding[]; selected: string | null; onPick: (key: string) => void }) {
  return (
    <section className="fm-card dv-wlist" aria-label="Findings">
      <div className="dv-wlist-hd">
        <Text size="sm" weight="semibold" color="secondary">
          {findings.length} {findings.length === 1 ? 'finding' : 'findings'}
        </Text>
        <Text size="sm" color="secondary">
          Most serious first
        </Text>
      </div>
      {findings.map((f) => (
        <button key={f.key} type="button" className={`dv-witem${selected === f.key ? ' on' : ''}`} aria-current={selected === f.key} onClick={() => onPick(f.key)}>
          <span style={{ minWidth: 0 }}>
            <span className="nm">{f.title}</span>
            <span className="k">
              {[f.team && f.team !== 'No team' ? f.team : null, f.subject, `since ${ago(f.firstSeen)}`].filter(Boolean).join(' · ')}
            </span>
          </span>
          <span className={`dv-chip sev-${f.severity}`}>{SEV_LABEL[f.severity]}</span>
          <span className={`sh-cf ${f.confidence}`}>
            <i aria-hidden="true" />
            {f.confidence[0].toUpperCase() + f.confidence.slice(1)}
          </span>
          {f.status === 'expected' ? <span className="dv-chip">Expected</span> : f.nudgedAt ? <span className="dv-chip">Nudged {ago(f.nudgedAt)}</span> : <span />}
        </button>
      ))}
    </section>
  )
}

export function FindingPanel({ f, onChanged }: { f: Finding; onChanged: () => Promise<void> }) {
  const orgId = useOrgId()
  const [message, setMessage] = useState(() => nudgeText(f))
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState(false)
  const [note, setNote] = useState<{ ok: boolean; text: string } | null>(null)
  async function act(fn: () => Promise<unknown>, done: string) {
    setBusy(true)
    setNote(null)
    try {
      await fn()
      await onChanged()
      setNote({ ok: true, text: done })
    } catch (e) {
      setNote({ ok: false, text: e instanceof Error ? e.message : 'That did not work' })
    } finally {
      setBusy(false)
    }
  }
  const canNudge = f.type === 'personal_account' && !!f.person
  return (
    <VStack gap={4}>
      <section className="fm-card">
        <HStack hAlign="between" vAlign="start" wrap="wrap" gap={3}>
          <VStack gap={2}>
            <HStack gap={2} vAlign="center" wrap="wrap">
              <Heading level={2}>{f.title}</Heading>
              <span className={`dv-chip sev-${f.severity}`}>{SEV_LABEL[f.severity]}</span>
            </HStack>
            <HStack gap={2} vAlign="center" wrap="wrap">
              <span className="dv-av" aria-hidden="true">
                {f.subject.slice(0, 2).toUpperCase()}
              </span>
              <Text weight="semibold">{f.person ?? f.subject}</Text>
              {f.team && f.team !== 'No team' && (
                <Text size="sm" color="secondary">
                  {f.team}
                </Text>
              )}
            </HStack>
            <Text size="sm" color="secondary">
              First seen {timestamp(f.firstSeen)} · Last seen {timestamp(f.lastSeen)}
              <br />
              {f.reviewedAt ? `Last reviewed ${timestamp(f.reviewedAt)}` : f.status === 'expected' ? 'Review date unknown' : 'No review recorded'}
              {f.nudgedAt ? ` · Nudged ${timestamp(f.nudgedAt)}` : ''}
            </Text>
          </VStack>
          <VStack gap={1}>
            <Text size="sm" weight="semibold" color="secondary">
              How sure
            </Text>
            <Scale value={f.confidence} />
          </VStack>
        </HStack>
      </section>

      <section className="fm-card" aria-labelledby="know-title">
        <VStack gap={3}>
          <div>
            <Heading level={3} id="know-title">
              How we know
            </Heading>
            <Text size="sm" color="secondary">
              {f.evidence.length > 1 ? `No single source says it. ${f.evidence.length} sources together do.` : 'From one source.'}
            </Text>
          </div>
          <ol className="sh-chain">
            {f.evidence.map((e, i) => (
              <li key={i}>
                <SourceMark kind={e.source} />
                <span>
                  <span className="t">{e.title}</span>
                  <span className="s">{e.detail}</span>
                </span>
              </li>
            ))}
          </ol>
          <div className="dv-miss">
            <span className="dot" aria-hidden="true" />
            <span>{f.verdict}</span>
          </div>
          {f.confirm && f.confidence !== 'confirmed' && (
            <div className="sh-maybe">
              <span className="dv-mark ghost" aria-hidden="true">
                +
              </span>
              <span>
                <span className="t">Would make it confirmed</span>
                <span className="s">{f.confirm}</span>
              </span>
            </div>
          )}
        </VStack>
      </section>

      <ReadingCard subjectKey={f.key} onUseNudge={canNudge ? setMessage : undefined} />

      {f.person && <PersonTools person={f.person} />}

      {note && <Banner status={note.ok ? 'success' : 'error'} title={note.ok ? 'Done' : 'That did not work'} description={note.text} isDismissable onDismiss={() => setNote(null)} />}

      <div className="dv-two">
        {canNudge ? (
          <section className="fm-card" aria-labelledby="nudge-title">
            <VStack gap={3}>
              <Heading level={3} id="nudge-title">
                Nudge {f.person} first
              </Heading>
              <TextArea label="Message" rows={8} value={message} onChange={(v) => setMessage(v)} description="Sent by email. Edit it before you send." />
              <HStack gap={2}>
                <Button variant="primary" label={busy ? 'Sending' : f.nudgedAt ? 'Send again' : 'Send nudge'} isDisabled={busy || !message.trim()} onClick={() => void act(() => nudgePerson(f.key, message, orgId), `Sent to ${f.person}`)} />
              </HStack>
            </VStack>
          </section>
        ) : (
          <section className="fm-card">
            <VStack gap={2}>
              <Heading level={3}>What to do</Heading>
              <Text size="sm">{f.verdict}</Text>
            </VStack>
          </section>
        )}
        <section className="fm-card" aria-labelledby="handle-title">
          <VStack gap={3}>
            <Heading level={3} id="handle-title">
              {f.status === 'expected' ? 'Marked as expected' : 'Not a problem?'}
            </Heading>
            {f.status === 'expected' ? (
              <>
                <Text size="sm">{f.reason}</Text>
                <HStack>
                  <Button variant="secondary" label="Reopen" isDisabled={busy} onClick={() => void act(() => reopenFinding(f.key, orgId), 'Reopened')} />
                </HStack>
              </>
            ) : (
              <>
                <TextInput label="Why it is expected" value={reason} onChange={setReason} description="Kept with the finding, so the next person sees why." />
                <HStack>
                  <Button variant="secondary" label="Mark as expected" isDisabled={busy || !reason.trim()} onClick={() => void act(() => markExpected(f.key, reason.trim(), orgId), 'Marked as expected')} />
                </HStack>
              </>
            )}
          </VStack>
        </section>
      </div>
    </VStack>
  )
}
