import { type Finding, type FindingType, type ShadowAI, type Stance } from '@/astryx/data/review'

export const TYPE_LABEL: Record<FindingType, string> = {
  personal_account: 'people on personal accounts',
  leaver_key: "leavers' keys still active",
  leaver_seat: "leavers' seats still held",
  gateway_bypass: 'calls skipping the gateway',
  not_allowed: "tools you don't allow",
  self_consent: 'apps people let in on their own',
  unregistered_mcp: 'MCP servers not in your registry',
}

export const TYPES = Object.keys(TYPE_LABEL) as FindingType[]

export const SEV_LABEL = { critical: 'Critical', high: 'High', medium: 'Medium' } as const

export const CONF = ['possible', 'likely', 'confirmed'] as const

export const STANCE_LABEL: Record<Stance, string> = { approved: 'Approved', limited: 'Approved for some teams', not_allowed: 'Not allowed', not_reviewed: 'Not reviewed' }

const observed = (c: ShadowAI['coverage'], kind: string) => !!(c.observedKinds ?? c.sourceKinds)?.includes(kind)
const cloudDiscovery = (c: ShadowAI['coverage']) => observed(c, 'defender_cloud_apps')
const accountSource = (c: ShadowAI['coverage']) => !!c.laptopScript || observed(c, 'osquery_agent') || !!c.browsers

/** What each check needs, for the coverage list. */
export const CHECKS: { type: FindingType; needs: string; on: (c: ShadowAI['coverage']) => boolean }[] = [
  {
    type: 'personal_account',
    needs: 'an approved tool and account data from a laptop or browser, or a seat list (Cursor, Copilot or ChatGPT Enterprise) with proxy logs, Defender for Cloud Apps or a laptop source, or proxy logs with a user column, Okta, and an approved tool marked "company accounts sign in through Okta"',
    on: (c) => (c.proxyLogs && c.okta && c.ssoTools > 0) || (!!c.seatLists?.length && (c.proxyLogs || cloudDiscovery(c) || c.laptops > 0)) || (accountSource(c) && c.approvedTools > 0),
  },
  { type: 'leaver_key', needs: 'OpenAI Admin API or LiteLLM, and Okta or Entra ID with the people step on', on: (c) => c.people > 0 && (c.gateway || observed(c, 'openai')) },
  { type: 'leaver_seat', needs: 'a seat list, and Okta or Entra ID with the people step on', on: (c) => !!c.seatLists?.length && c.people > 0 },
  { type: 'gateway_bypass', needs: 'proxy logs and a LiteLLM gateway', on: (c) => c.proxyLogs && c.gateway },
  { type: 'not_allowed', needs: 'any sign-in, traffic or laptop source, and a tool marked not allowed', on: (c) => (c.proxyLogs || cloudDiscovery(c) || c.okta || c.entra || c.laptops > 0 || !!c.browsers) && (c.blockedTools ?? c.approvedTools) > 0 },
  { type: 'self_consent', needs: 'Entra ID', on: (c) => c.entra },
  { type: 'unregistered_mcp', needs: 'an MCP registry, and GitHub, the agent or the laptop script', on: (c) => c.mcpRegistry && (observed(c, 'github') || !!c.laptopScript || observed(c, 'osquery_agent')) },
]

// Older backends only report historical coverage. Never count those inputs as current.
export function currentChecks(coverage: ShadowAI['coverage']) {
  if (!coverage.current || !coverage.sources) return []
  const inputs = { ...coverage, ...coverage.current }
  return CHECKS.filter((check) => check.on(inputs))
}

export function timestamp(value?: string | null) {
  if (!value || !Number.isFinite(Date.parse(value))) return 'Unknown'
  return new Date(value).toISOString().slice(0, 19).replace('T', ' ') + ' UTC'
}

export function nudgeText(f: Finding): string {
  const tool = f.title.replace(/^Personal | account$/g, '')
  return `Hi,\n\nIt looks like ${tool} on your account is being used with a personal login rather than your company account. Please sign in with your company account, so your work stays under the company's agreement with the vendor.\n\nIf this is wrong, reply to this email and let us know.`
}

export function saveFile(name: string, body: string) {
  const url = URL.createObjectURL(new Blob([body], { type: 'text/plain' }))
  const a = document.createElement('a')
  a.href = url
  a.download = name
  a.click()
  URL.revokeObjectURL(url)
}

export function size(n: number): string {
  return n >= 1e9 ? `${(n / 1e9).toFixed(1)} GB` : n >= 1e6 ? `${Math.round(n / 1e6)} MB` : 'Size not known'
}
