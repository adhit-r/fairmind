import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

// Read the two frontend sources without installing the frontend's icon or build dependencies.
const frontend = (path: string) => readFileSync(fileURLToPath(new URL(`../../frontend/${path}`, import.meta.url)), 'utf8')
const menu = [...frontend('src/astryx/nav.ts').matchAll(/\bhref:\s*['"](\/[^'"]*)['"]/g)].map(m => m[1]!)
const redirects = new Map([...frontend('next.config.js').matchAll(/\bsource:\s*['"](\/[^'"]+)['"],\s*destination:\s*['"]([^'"]+)['"]/g)]
  .map(m => [m[1]!, m[2]!]))

export const routeKey = (path: string) => path.replace(/^\//, '').replace(/\//g, '.') || 'home'

/** Pages shown in the menu, plus the evaluation views that still have their own tours. */
export function documentedPages() {
  if (!menu.length) throw new Error('Could not read the frontend menu')
  const pages = new Map<string, string>()
  for (const path of menu) {
    if (redirects.has(path)) throw new Error(`Menu links to retired address ${path}. Update it to ${redirects.get(path)}.`)
    pages.set(routeKey(path), path)
  }
  for (const key of ['agent-audits', 'environment']) {
    const target = redirects.get(`/${key}`)
    if (!target || !menu.includes(target.split('?')[0]!)) throw new Error(`Check the frontend destination for /${key}`)
    pages.set(key, target)
  }
  return pages
}
