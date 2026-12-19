'use client'

import { Heading, Text } from '@astryxdesign/core/Text'
import { VStack } from '@astryxdesign/core/Layout'
import type { EnvAssessment } from '@/astryx/data/environment'

const words = (s: string | null | undefined) => (s ? s.replace(/_/g, ' ').replace(/^./, (c) => c.toUpperCase()) : null)
const num = (v: unknown) => (typeof v === 'number' && Number.isFinite(v) ? v.toLocaleString('en-GB', { maximumFractionDigits: 2 }) : null)

// Headline figures, then the ones shown in one line below them. Unrecorded figures are left out.
const HEADLINE: [string, string, string][] = [
  ['total_kwh', 'Energy', 'kWh'],
  ['total_kg_co2e_location', 'Carbon, location', 'kg CO2e'],
  ['total_kg_co2e_market', 'Carbon, market', 'kg CO2e'],
  ['kg_co2e_per_1000_requests', 'Per 1,000 requests', 'kg CO2e'],
  ['kg_co2e_per_1m_tokens', 'Per million tokens', 'kg CO2e'],
]
const OTHER: [string, string, string][] = [
  ['water_litres', 'water', 'L'],
  ['energy_renewable_pct', 'renewable share', '%'],
  ['pue', 'PUE', ''],
  ['embodied_kg_co2e', 'embodied carbon', 'kg CO2e'],
]

/** The latest environmental assessment in full: what was measured, how, what it asks for, and its evidence. */
export function EnvDetail({ latest, hasLiveCondition = false }: { latest: EnvAssessment; hasLiveCondition?: boolean }) {
  const m = latest.metrics ?? {}
  const headline = HEADLINE.filter(([k]) => num(m[k]) !== null)
  const other = OTHER.filter(([k]) => num(m[k]) !== null).map(([k, label, unit]) => `${label} ${num(m[k])}${unit === '%' ? '%' : unit ? ` ${unit}` : ''}`)
  if (num(latest.intensityVsBaseline) !== null) other.push(`${num(latest.intensityVsBaseline)} times the baseline intensity`)
  const how = [
    ['Source', words(latest.measurementSource)],
    ['Provenance', words(latest.provenanceClass)],
    ['Uncertainty', num(latest.uncertaintyPct) !== null ? `±${num(latest.uncertaintyPct)}%` : null],
    ['Lifecycle phase', words(latest.lifecyclePhase)],
    ['Functional unit', words(latest.functionalUnit)],
  ].filter((r): r is [string, string] => r[1] !== null)
  const missing = (latest.controls ?? []).filter((c) => !c.optional && c.status === 'missing')
  // Historical snapshots can contain obsolete wording for the live conditional check.
  const blockers = (latest.blockers ?? []).filter((item) => !hasLiveCondition || item.code !== 'environmental_mitigation_missing')
  const refs = latest.evidenceRefs ?? []

  return (
    <section className="fm-env-full" aria-label="Latest assessment">
      <VStack gap={4}>
        <VStack gap={2}>
          <Heading level={3}>Measured</Heading>
          {headline.length ? (
            <ul className="fm-env-counts">
              {headline.map(([k, label, unit]) => <li key={k}><span>{label}</span><b>{num(m[k])} {unit}</b></li>)}
            </ul>
          ) : <Text color="secondary">This assessment recorded no energy or carbon figures.</Text>}
          {other.length > 0 && <Text type="supporting">Also recorded: {other.join(' · ')}</Text>}
        </VStack>
        {how.length > 0 && (
          <VStack gap={2}>
            <Heading level={3}>How it was measured</Heading>
            <table><tbody>{how.map(([k, v]) => <tr key={k}><td>{k}</td><td>{v}</td></tr>)}</tbody></table>
          </VStack>
        )}
        <VStack gap={2}>
          <Heading level={3}>What it asks for</Heading>
          <Text>
            Recommendation <b>{words(latest.recommendation) ?? 'Not recorded'}</b>
            {num(latest.coverageRate) !== null && <>. Controls covered <b>{Math.round((latest.coverageRate ?? 0) * 100)}%</b></>}
          </Text>
          {blockers.length > 0 && <ul aria-label="What blocks approval">{blockers.map((b) => <li key={b.code}>{b.message}</li>)}</ul>}
          {missing.length > 0 && <Text type="supporting">Controls with no evidence: {missing.map((c) => `${c.code} ${c.name}`).join(', ')}</Text>}
        </VStack>
        {refs.length > 0 && (
          <VStack gap={2}>
            <Heading level={3}>Evidence</Heading>
            <ul aria-label="Evidence for this assessment">{refs.map((r) => <li key={r}><code>{r.replace(/^governance_evidence:/, 'Ledger record ')}</code></li>)}</ul>
          </VStack>
        )}
      </VStack>
    </section>
  )
}
