'use client'

import { useState } from 'react'
import { Button } from '@astryxdesign/core/Button'
import { Drawer } from '@astryxdesign/core/Drawer'
import { HStack, VStack } from '@astryxdesign/core/Layout'
import { TextInput } from '@astryxdesign/core/TextInput'
import { EnvAssessForm } from '@/astryx/EnvAssessForm'
import { recordEnvMitigation, reviewEnvAssessment, runEnvAssessment, type EnvAssessment, type EnvGate } from '@/astryx/data/environment'

type Action = 'Record mitigation' | 'Remeasure' | 'Request exception' | 'Review assessment'
type Props = { latest: EnvAssessment; gate: EnvGate; orgId: string; systemId: string; onSaved: () => void }

export function EnvCondition({ latest, gate, orgId, systemId, onSaved }: Props) {
  const [action, setAction] = useState<Action | null>(null)
  const [owner, setOwner] = useState('')
  const [details, setDetails] = useState('')
  const [expiry, setExpiry] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const exception = latest.exception
  const mitigation = latest.assessment?.mitigations_json?.at(-1)
  const review = action === 'Review assessment'
  const requesting = action === 'Request exception'
  const open = (next: Action | null) => {
    setError('')
    setDetails('')
    setOwner('')
    setExpiry('')
    setAction(next)
  }
  const save = async () => {
    if (!details.trim() || (!review && !owner.trim())) return setError('Fill in all fields.')
    if (requesting && (!expiry || expiry < new Date().toISOString().slice(0, 10))) return setError('Choose an expiry date today or later.')
    setBusy(true)
    try {
      if (review) {
        await reviewEnvAssessment(orgId, systemId, latest.assessmentId, details.trim())
      } else if (requesting) {
        await runEnvAssessment(orgId, systemId, {
          ...latest.assessment, reviewer_state: 'draft',
          exception: { owner: owner.trim(), expiry, rationale: details.trim() },
        })
      } else {
        await recordEnvMitigation(orgId, systemId, latest.assessmentId, details.trim(), owner.trim())
      }
      open(null)
      onSaved()
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not save this change.')
    } finally {
      setBusy(false)
    }
  }
  const actions: Action[] = gate.blocked
    ? ['Record mitigation', 'Remeasure', 'Request exception']
    : latest.reviewerState === 'accepted' ? [] : ['Review assessment']
  return (
    <section aria-label="Environmental condition" className="fm-env-full">
      <VStack gap={3}>
        <strong>{gate.blocked ? 'Environmental review required' : 'Environmental condition met'}</strong>
        {mitigation && <p>Latest action · {mitigation.description} ({mitigation.status}){mitigation.measured_reduction_pct != null && ` · ${mitigation.measured_reduction_pct}% measured reduction`}</p>}
        {exception?.expiry && <p>Exception · {exception.owner} · {gate.blocked ? 'Expired' : 'Valid through'} {exception.expiry} · {exception.rationale}</p>}
        {gate.blocked && <p>Documentation alone leaves this condition open. Complete the action and show a reduction above measurement uncertainty, or record a valid exception.</p>}
        <HStack wrap="wrap" gap={2}>
          {actions.map((label) => <Button key={label} label={label} variant="secondary" size="sm" onClick={() => open(label)} />)}
        </HStack>
      </VStack>
      <Drawer label={action ?? 'Environmental condition'} isOpen={!!action} onOpenChange={(v) => !v && !busy && open(null)} width={460} padding={5}>
        {action && <VStack gap={4}>
          <h2>{action} · Version {latest.version}</h2>
          {action === 'Remeasure' ? (
            <EnvAssessForm orgId={orgId} systemId={systemId} baseline={latest} onSaved={onSaved} />
          ) : (
            <>
              {requesting && <p>Saving applies the exception immediately through the expiry date. It creates a new assessment version. The assessment still needs review.</p>}
              {review && <p>This records your acceptance of this environmental assessment. System release is a separate decision.</p>}
              {!review && <TextInput label="Owner" value={owner} onChange={setOwner} />}
              <TextInput label={requesting ? 'Rationale' : review ? 'Attestation' : 'Planned action'} value={details} onChange={setDetails} />
              {requesting && <label>Expiry date <input type="date" value={expiry} onChange={(e) => setExpiry(e.target.value)} /></label>}
              {error && <p role="alert">{error}</p>}
              <Button label={requesting ? 'Record exception' : review ? 'Accept assessment' : 'Save mitigation'} isDisabled={busy} onClick={() => void save()} />
            </>
          )}
        </VStack>}
      </Drawer>
    </section>
  )
}
