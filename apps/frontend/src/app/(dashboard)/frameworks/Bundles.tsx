'use client'

import Link from 'next/link'
import { Banner } from '@astryxdesign/core/Banner'
import { Button } from '@astryxdesign/core/Button'
import { VStack } from '@astryxdesign/core/Layout'
import { Skeleton } from '@astryxdesign/core/Skeleton'
import { Heading, Text } from '@astryxdesign/core/Text'
import { useBundles, useInstaller } from '@/lib/api/hooks/usePacks'
import { CoverageBar } from '@/components/packs/parts'

/** Starter bundles: the packs a kind of system usually needs, installed together. */
export function Bundles({ known, onInstalled }: { known: Set<string>; onInstalled: () => void }) {
  const bundles = useBundles()
  const installer = useInstaller(() => {
    bundles.reload()
    onInstalled()
  })
  const list = bundles.data ?? []
  if (!bundles.loading && !bundles.error && list.length === 0) return null

  return (
    <section className="fm-card" aria-labelledby="fx-bundles">
      <VStack gap={3}>
        <VStack gap={1}>
          <Heading level={2} id="fx-bundles">Start from a kind of system</Heading>
          <Text type="supporting">Each bundle installs the packs that kind of system usually needs.</Text>
        </VStack>
        {bundles.loading && !bundles.data ? (
          <VStack gap={2} aria-busy="true" aria-label="Loading bundles">
            <Skeleton height={120} />
          </VStack>
        ) : bundles.error && !bundles.data ? (
          <Banner status="error" title="Bundles could not load" description={bundles.error} endContent={<Button label="Try again" size="sm" onClick={bundles.reload} />} />
        ) : (
          <div className="fx-suggest">
            {list.map((b) => {
              const complete = b.installedCount >= b.packs.length
              return (
                <div key={b.id} className="fm-card">
                  <VStack gap={2} hAlign="start">
                    <b>{b.name}</b>
                    <Text type="supporting">{b.for}</Text>
                    <Text type="supporting">
                      {b.installedCount} of {b.packs.length} packs installed
                    </Text>
                    {b.targets.map((t) => (
                      <VStack key={t.key} gap={1} style={{ width: '100%' }}>
                        {known.has(t.key) ? <Link href={`/frameworks/${encodeURIComponent(t.key)}`} style={{ fontWeight: 600, fontSize: 13 }}>{t.name}</Link> : <span style={{ fontWeight: 600, fontSize: 13 }}>{t.name}</span>}
                        <CoverageBar label={`${t.name} coverage`} installed={t.coveredInstalled} all={t.coveredAll} total={t.active} allLabel="with this bundle" />
                      </VStack>
                    ))}
                    <Button
                      size="sm"
                      variant={complete ? 'secondary' : 'primary'}
                      label={complete ? 'Bundle installed' : installer.busy === b.id ? 'Installing' : 'Install bundle'}
                      aria-label={`Install bundle ${b.name}`}
                      isDisabled={complete || installer.busy !== null}
                      onClick={() => installer.bundle(b.id)}
                    />
                  </VStack>
                </div>
              )
            })}
          </div>
        )}
        {installer.failure && <Banner status="error" title="The bundle was not installed" description={installer.failure} />}
      </VStack>
    </section>
  )
}
