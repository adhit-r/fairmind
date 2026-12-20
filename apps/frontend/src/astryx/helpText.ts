/**
 * Help for each page, shown in the "About this page" panel. Static copy keyed by route: a page with no entry shows no "?".
 * `docs` is a path under the docs site and names a page that exists in apps/docs/content; leave it out when none does.
 */
export type PageHelp = {
  about: string
  terms: Array<{ term: string; meaning: string }>
  docs?: string
}

/** Where the documentation site lives; the same address the website links to. */
export const DOCS_ORIGIN = 'https://docs.fairmind.xyz'

const SYSTEM = { term: 'System', meaning: 'The registered asset: the AI system everything else is recorded against.' }
const LEDGER = { term: 'Ledger', meaning: 'The hash-chained record an auditor verifies. Each entry is linked to the one before it.' }
const ACTOR = { term: 'Actor', meaning: 'A person, or the FairMind agent acting for one.' }

export const PAGE_HELP: Record<string, PageHelp> = {
  '/dashboard': {
    about: 'Every registered system against every release check on one board. Open a cell to see what stands behind it.',
    terms: [SYSTEM, { term: 'Evaluation run', meaning: 'One attempt at running an evaluation.' }, { term: 'Workflow run', meaning: 'Coordinates steps and the people who decide at them.' }],
    docs: 'app/home/home',
  },
  '/needs-you': {
    about: 'Everything that waits on a person, in one list: candidates to decide, approvals to give, and tasks that are overdue.',
    terms: [
      { term: 'Candidate', meaning: 'Sightings grouped together, pending a person’s decision.' },
      { term: 'Sighting', meaning: 'One observation of an AI system.' },
      ACTOR,
    ],
    docs: 'app/home/needs-you',
  },
  '/systems': {
    about: 'The register of your AI systems, by where each came from and how far it has got. Register a new one or open one to see its file.',
    terms: [SYSTEM, { term: 'Sighting', meaning: 'One observation of an AI system, before anyone has registered it.' }],
    docs: 'app/inventory/systems',
  },
  '/discovery': {
    about: 'Connect sources such as MLflow, GitHub or Hugging Face so FairMind can find AI systems that are not registered yet. A person decides what each candidate becomes.',
    terms: [
      { term: 'Sighting', meaning: 'One observation of an AI system in a connected source.' },
      { term: 'Candidate', meaning: 'Sightings grouped together, pending a person’s decision.' },
      SYSTEM,
    ],
    docs: 'app/inventory/discovery',
  },
  '/shadow-ai': {
    about: 'AI use found on company laptops and in browsers that is not on your register. Review each finding and register it, or mark it as handled.',
    terms: [{ term: 'Sighting', meaning: 'One observation of AI in use on a device.' }, SYSTEM, ACTOR],
    docs: 'journeys/shadow-ai-laptops',
  },
  '/frameworks': {
    about: 'The rules and standards you answer to, how much of each the installed packs cover, and where each system stands against them.',
    terms: [
      { term: 'Workflow pack', meaning: 'A set of governance workflows that has been installed.' },
      SYSTEM,
    ],
    docs: 'app/rules/frameworks',
  },
  '/policies': {
    about: 'Your organisation’s AI policies, who has read them, and whether their rules hold on every system.',
    terms: [SYSTEM, ACTOR],
    docs: 'app/rules/policies',
  },
  '/plan': {
    about: 'A governance plan built from a few questions. Each control moves from to do to proven as evidence is filed against it.',
    terms: [SYSTEM, LEDGER],
    docs: 'app/rules/plan',
  },
  '/evaluations': {
    about: 'The catalogue of evaluations, which of them can run today, and the latest result for each system.',
    terms: [
      { term: 'Evaluation', meaning: 'Defines a check.' },
      { term: 'Evaluation run', meaning: 'One attempt at an evaluation.' },
      SYSTEM,
    ],
    docs: 'app/testing/evaluations',
  },
  '/runs': {
    about: 'Follow each workflow run, decide at its gates and read the ledger. In Evaluation runs, choose a system to start a check or inspect past runs.',
    terms: [
      { term: 'Workflow run', meaning: 'Coordinates steps and people.' },
      { term: 'Evaluation run', meaning: 'One attempt at an evaluation.' },
      LEDGER,
      ACTOR,
    ],
    docs: 'app/testing/runs',
  },
  '/findings': {
    about: 'Everything raised against your systems, most serious first, with the remediation tasks for each.',
    terms: [SYSTEM, { term: 'Evaluation run', meaning: 'The attempt that produced a finding.' }],
    docs: 'app/release/findings',
  },
  '/decisions': {
    about: 'Every release approval request for your systems and the sealed record of what was decided and by whom.',
    terms: [SYSTEM, LEDGER, ACTOR],
    docs: 'app/release/decisions',
  },
  '/monitoring': {
    about: 'Whether each system still behaves as it did when it was released, using snapshots you upload.',
    terms: [SYSTEM, { term: 'Evaluation run', meaning: 'One attempt at checking a snapshot.' }],
    docs: 'app/release/monitoring',
  },
  '/reports': {
    about: 'Build reports from templates, keep the saved ones, and approve the version that others will rely on.',
    terms: [
      { term: 'Report template', meaning: 'The layout and sections a report is built from.' },
      { term: 'Saved report', meaning: 'A report made from a template for one system or scope.' },
      { term: 'Approved version', meaning: 'The version a person has approved and sealed.' },
    ],
    docs: 'journeys/reports-approvals',
  },
  '/evidence': {
    about: 'The artifacts that back one system’s release decision: collect them, tag them and link them to the checks they support.',
    terms: [SYSTEM, LEDGER, { term: 'Auditor pack', meaning: 'Frozen evidence that has been shared with an auditor.' }],
    docs: 'app/records/evidence',
  },
  '/audits': {
    about: 'What you hand to an outside auditor, and the audits your own team runs.',
    terms: [
      { term: 'Auditor pack', meaning: 'Frozen and shared, so an auditor can verify it offline.' },
      LEDGER,
      ACTOR,
    ],
    docs: 'app/records/auditor-packs',
  },
  '/settings': {
    about: 'Your organisation, its AI provider, connections, people, API keys and audit log.',
    terms: [ACTOR, LEDGER],
    docs: 'app/settings/settings',
  },
  '/autopilot': {
    about: 'Decide how much each system lets agents do, and see what the agents have run.',
    terms: [{ term: 'Workflow run', meaning: 'Coordinates steps and people.' }, SYSTEM, ACTOR],
    docs: 'app/agents/autopilot',
  },
  '/ask': {
    about: 'Ask a question in plain language about your systems, checks and evidence. Answers link to the records they came from.',
    terms: [SYSTEM, { term: 'Evaluation run', meaning: 'One attempt at an evaluation.' }],
    docs: 'app/agents/ask',
  },
}

const within = (path: string, route: string) => path === route || path.startsWith(`${route}/`)

/** The help for a path: its own entry, else the page it sits under. A system file has none of its own. */
export function helpFor(path: string): PageHelp | undefined {
  const route = Object.keys(PAGE_HELP).find((r) => within(path, r))
  return route ? PAGE_HELP[route] : undefined
}
