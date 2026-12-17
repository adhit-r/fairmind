'use client'

import { useState } from 'react'
import { usePathname } from 'next/navigation'
import { CircleHelp } from 'lucide-react'
import { Button } from '@astryxdesign/core/Button'
import { Drawer, DrawerHeader } from '@astryxdesign/core/Drawer'
import { Heading, Text } from '@astryxdesign/core/Text'
import { DOCS_ORIGIN, helpFor } from './helpText'
import { ALL, isOn } from './nav'

/** The "?" in the shell and the panel it opens. A page with no entry in helpText.ts shows nothing. */
export function PageHelp() {
  const pathname = usePathname() ?? ''
  const [open, setOpen] = useState(false)
  const help = helpFor(pathname)
  if (!help) return null
  const name = ALL.find((p) => isOn(pathname, p))?.label ?? 'this page'
  return (
    <>
      <Button label="About this page" icon={<CircleHelp size={16} />} isIconOnly variant="ghost" onClick={() => setOpen(true)} />
      <Drawer isOpen={open} onOpenChange={setOpen} label="About this page" width={380}>
        <DrawerHeader title="About this page" onOpenChange={setOpen} />
        {/* Mounted only while open, so a closed panel's text never sits hidden in the page. */}
        {open && <div className="fm-help">
          <Text>{help.about}</Text>
          <Heading level={3}>Terms on this page</Heading>
          <dl>
            {help.terms.map((t) => (
              <div key={t.term}>
                <dt>{t.term}</dt>
                <dd>{t.meaning}</dd>
              </div>
            ))}
          </dl>
          {help.docs && (
            <a href={`${DOCS_ORIGIN}/docs/${help.docs}`} target="_blank" rel="noreferrer">
              Open the docs page for {name}
            </a>
          )}
        </div>}
      </Drawer>
    </>
  )
}
