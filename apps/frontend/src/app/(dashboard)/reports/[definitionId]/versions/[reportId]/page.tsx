'use client'

import { useParams } from 'next/navigation'
import { ReportVersionPage } from './ReportVersionPage'

export default function Page() {
  const { definitionId, reportId } = useParams<{ definitionId: string; reportId: string }>()
  return <ReportVersionPage definitionId={definitionId} reportId={reportId} />
}
