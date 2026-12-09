import '@/astryx/pages/frameworks.css'
import Link from 'next/link'

export type Category = 'all' | 'agent-audits' | 'environment'
const LABEL: Record<Category, string> = { all: 'All evaluations', 'agent-audits': 'Agent audits', environment: 'Environment' }

/** The catalogue's categories. Agent audits and Environment are evaluations with their own setup, so each has its own view. */
export function Categories({ current }: { current: Category }) {
  return (
    <nav className="fx-chips" aria-label="Category">
      {(Object.keys(LABEL) as Category[]).map((c) => (
        <Link key={c} className="fx-chip" href={c === 'all' ? '/evaluations' : `/evaluations?category=${c}`} aria-current={c === current ? 'true' : undefined}>
          {LABEL[c]}
        </Link>
      ))}
    </nav>
  )
}
