'use client'

import Link from 'next/link'
import { fmtWhen } from '@/astryx/data/evaluations'
import type { EngineRun, EvaluationResults } from '@/lib/api/hooks/usePacks'
import { evidenceRecordHref } from '@/lib/assurance/evidenceLinks'

type Props = {
  result: EvaluationResults['systems'][number] | EngineRun
  compact?: boolean
  className?: string
  idClassName?: string
}

export function EvaluationEvidenceLink({ result, compact, className = 'fm-ev-source', idClassName = 'fm-ev-id' }: Props) {
  // A recorded run's ID is its own evidence ID, even if a newer result exists.
  const [evidenceId, at] = 'id' in result ? [result.id, result.createdAt] : [result.evidenceId, result.at]
  const date = fmtWhen(at)
  return (
    <Link
      className={className}
      href={evidenceRecordHref(result.systemId, evidenceId)}
      onClick={(e) => e.stopPropagation()}
      title={`Evidence ${evidenceId} for ${result.systemName}`}
    >
      Evidence {!compact && <span className={idClassName}>{evidenceId}</span>}
      {date ? <> · <time dateTime={at}>{date}</time></> : ' · Date unavailable'}
    </Link>
  )
}
