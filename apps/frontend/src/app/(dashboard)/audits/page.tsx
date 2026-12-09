'use client'

import '@/astryx/pages/frameworks.css'
import Link from 'next/link'
import { Suspense } from 'react'
import { useSearchParams } from 'next/navigation'
import { VStack } from '@astryxdesign/core/Layout'
import { Skeleton } from '@astryxdesign/core/Skeleton'
import { Heading, Text } from '@astryxdesign/core/Text'
import { AuditorPacks } from './AuditorPacks'
import { InternalAudit } from './InternalAudit'

function Audits() {
  const internal = useSearchParams().get('tab') === 'internal'
  return (
    <div className="fm-page">
      <VStack gap={5}>
        <VStack gap={1}>
          <Heading level={1}>Audits</Heading>
          <Text color="secondary">What you hand to an outside auditor, and the audits your own team runs.</Text>
        </VStack>
        <nav className="fx-chips" aria-label="Audits">
          <Link className="fx-chip" href="/audits" aria-current={internal ? undefined : 'true'}>Auditor packs</Link>
          <Link className="fx-chip" href="/audits?tab=internal" aria-current={internal ? 'true' : undefined}>Internal audit</Link>
        </nav>
        {internal ? <InternalAudit /> : <AuditorPacks />}
      </VStack>
    </div>
  )
}

export default function AuditsPage() {
  return (
    <Suspense fallback={<div className="fm-page"><Skeleton height={120} /></div>}>
      <Audits />
    </Suspense>
  )
}
