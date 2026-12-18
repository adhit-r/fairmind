'use client'

import { useState } from 'react'
import { Banner } from '@astryxdesign/core/Banner'
import { Button } from '@astryxdesign/core/Button'
import { Selector } from '@astryxdesign/core/Selector'
import { TextInput } from '@astryxdesign/core/TextInput'
import { VStack } from '@astryxdesign/core/Layout'
import { runEnvAssessment, type EnvAssessment } from '@/astryx/data/environment'

const PHASES = [
  { value: 'inference', label: 'Running the system (inference)' },
  { value: 'llm_inference', label: 'Running a language model (per 1M tokens)' },
  { value: 'training', label: 'Training' },
  { value: 'fine_tune', label: 'Fine-tuning' },
]
const PROVENANCE = [
  { value: 'measured', label: 'Measured' },
  { value: 'tool_estimated', label: 'Estimated by a tool' },
  { value: 'vendor_reported', label: 'Reported by the vendor' },
  { value: 'manual', label: 'Entered by hand' },
  { value: 'unknown', label: 'Unknown' },
]
const MITIGATION = [
  { value: 'missing', label: 'No plan yet' },
  { value: 'planned', label: 'Planned' },
  { value: 'documented', label: 'Documented' },
]
/** Which figure each phase is tiered on: the API picks it from the lifecycle phase. */
const FIGURES: Array<[string, string]> = [
  ['total_kwh', 'Energy used (kWh)'],
  ['total_kg_co2e_location', 'Emissions, location-based (kg CO2e)'],
  ['kg_co2e_per_1000_requests', 'Emissions per 1,000 requests (kg CO2e)'],
  ['kg_co2e_per_1m_tokens', 'Emissions per 1M tokens (kg CO2e)'],
]

/** Starts an environmental assessment on one system: the same POST /assess the API scores and stores. */
export function EnvAssessForm({ orgId, systemId, onSaved, baseline }: { orgId: string; systemId: string; onSaved: () => void; baseline?: EnvAssessment }) {
  const prior = baseline?.assessment
  const plan = prior?.mitigations_json?.at(-1)
  const [description, setDescription] = useState(plan?.description ?? '')
  const [phase, setPhase] = useState(baseline?.lifecyclePhase ?? 'inference')
  const [provenance, setProvenance] = useState(baseline ? 'measured' : 'unknown')
  const gridKey = 'location_carbon_intensity_g_co2e_per_kwh'
  const gridRequired = Boolean(baseline?.metrics?.[gridKey])
  const comparable = FIGURES.filter(([key]) => (baseline?.metrics?.[key] ?? 0) > 0 &&
    (key.startsWith('kg_co2e_per_') || (key === 'total_kg_co2e_location' && ['training', 'fine_tune'].includes(phase))))
  const [mitigation, setMitigation] = useState('missing')
  const [source, setSource] = useState('')
  const [start, setStart] = useState('')
  const [end, setEnd] = useState('')
  const [uncertainty, setUncertainty] = useState('')
  const [figures, setFigures] = useState<Record<string, string>>({})
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  if (baseline && (!prior || !['measured', 'tool_estimated'].includes(baseline.provenanceClass ?? '') || !comparable.length)) {
    return <p>This version has no comparable baseline. Start an assessment with measured or tool-estimated emissions per unit, or total emissions for a training or fine-tuning run.</p>
  }

  const submit = async () => {
    const metrics: Record<string, number> = {}
    for (const [k, v] of Object.entries(figures)) if (v.trim() !== '' && Number.isFinite(Number(v))) metrics[k] = Number(v)
    if (baseline) {
      if (!description.trim() || !source.trim() || !uncertainty.trim() || !Number.isFinite(Number(uncertainty)) || Number(uncertainty) < 0 || Number(uncertainty) > 100) {
        return setError('Enter the completed action, measurement source and uncertainty from 0 to 100 percent.')
      }
      if (!comparable.some(([key]) => metrics[key] >= 0) || (gridRequired && !(metrics[gridKey] > 0))) {
        return setError('Enter a comparable measurement and any required grid factor.')
      }
    }
    setBusy(true)
    setError(null)
    try {
      await runEnvAssessment(orgId, systemId, {
        lifecycle_phase: phase,
        provenance_class: provenance,
        mitigation_readiness: baseline ? 'documented' : mitigation,
        ...(baseline && prior ? {
          boundary_json: prior.boundary_json,
          functional_unit: baseline.functionalUnit,
          impact_type: prior.impact_type,
          mitigations_json: [{ description: description.trim(), owner: plan?.owner, status: 'completed', baseline_assessment_id: baseline.assessmentId }],
        } : {}),
        measurement_source: source.trim() || 'unknown',
        ...(start ? { period_start: start } : {}),
        ...(end ? { period_end: end } : {}),
        ...(uncertainty.trim() !== '' && Number.isFinite(Number(uncertainty)) ? { uncertainty_pct: Number(uncertainty) } : {}),
        metrics,
      })
      onSaved()
    } catch (e) {
      setError(e instanceof Error ? e.message : 'The assessment was not saved')
    } finally {
      setBusy(false)
    }
  }

  return (
    <VStack gap={4}>
      {error && <Banner status="error" title="The assessment was not saved" description={error} />}
      {baseline ? (
        <>
          <p>Use the same boundary and unit as version {baseline.version}. Enter a new value for at least one of these baseline figures.</p>
          <ul>{comparable.map(([key, label]) => <li key={key}>{label} · {baseline.metrics?.[key]}</li>)}</ul>
          <TextInput label="Completed action" value={description} onChange={setDescription} />
          {gridRequired && <TextInput label="New grid factor (g CO2e per kWh)" value={figures[gridKey] ?? ''} onChange={(v) => setFigures((f) => ({ ...f, [gridKey]: v }))} />}
        </>
      ) : <Selector label="What is measured" options={PHASES} value={phase} onChange={setPhase} />}
      {FIGURES.map(([key, label]) => (
        <TextInput key={key} label={label} description="Leave empty if you do not have it." value={figures[key] ?? ''} onChange={(v) => setFigures((f) => ({ ...f, [key]: v }))} />
      ))}
      <Selector label="How the figures were obtained" options={baseline ? PROVENANCE.slice(0, 2) : PROVENANCE} value={provenance} onChange={setProvenance} />
      <TextInput label="Source of the figures" description="For example a tool, a cloud bill or a vendor report." value={source} onChange={setSource} />
      <TextInput label="Period start" placeholder="YYYY-MM-DD" value={start} onChange={setStart} />
      <TextInput label="Period end" placeholder="YYYY-MM-DD" value={end} onChange={setEnd} />
      <TextInput label="Uncertainty (percent)" value={uncertainty} onChange={setUncertainty} />
      {!baseline && <Selector label="Plan to reduce the impact" options={MITIGATION} value={mitigation} onChange={setMitigation} />}
      {!baseline && <p>A documented plan alone leaves a conditional result open. Return to the assessment to remeasure a completed mitigation or record an exception.</p>}
      <Button label={baseline ? 'Save remeasurement' : 'Save the assessment'} variant="primary" isDisabled={busy} onClick={() => void submit()} />
    </VStack>
  )
}
