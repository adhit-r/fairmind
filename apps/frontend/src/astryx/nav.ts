import {
  ClipboardCheck,
  ClipboardList,
  EyeOff,
  FileBarChart,
  FileCheck2,
  FlaskConical,
  Gauge,
  Home,
  Inbox,
  ListTodo,
  Layers,
  Leaf,
  ListChecks,
  MessageSquare,
  Package,
  PlayCircle,
  Radar,
  Rocket,
  Scale,
  ScrollText,
  Settings,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Stamp,
  type LucideIcon,
} from 'lucide-react'

/** A page in the menu. `count` names a live count the shell reads from the API; the shell never shows a made-up number. */
export type Place = { href: string; label: string; icon: LucideIcon; count?: 'needs' | 'systems' | 'waitingCandidates' | 'runs' | 'findings' | 'shadow' }
export type Group = { key: string; short: string; title: string; icon: LucideIcon; places: Place[] }

export const NAV: Group[] = [
  {
    key: 'start',
    short: 'Home',
    title: 'Home',
    icon: Home,
    places: [
      { href: '/dashboard', label: 'Home', icon: Gauge },
      { href: '/needs-you', label: 'Review queue', icon: Inbox, count: 'needs' },
      { href: '/tasks', label: 'Tasks', icon: ListTodo },
    ],
  },
  {
    key: 'inventory',
    short: 'Inventory',
    title: 'Inventory',
    icon: Layers,
    places: [
      { href: '/systems', label: 'AI systems', icon: Layers, count: 'systems' },
      { href: '/discovery', label: 'Discovery', icon: Radar, count: 'waitingCandidates' },
      { href: '/shadow-ai', label: 'Shadow AI', icon: EyeOff, count: 'shadow' },
    ],
  },
  {
    key: 'rules',
    short: 'Rules',
    title: 'Rules',
    icon: Scale,
    places: [
      { href: '/frameworks', label: 'Frameworks', icon: Scale },
      { href: '/policies', label: 'Policies', icon: ScrollText },
      { href: '/plan', label: 'Plan', icon: ListChecks },
    ],
  },
  {
    key: 'testing',
    short: 'Testing',
    title: 'Testing',
    icon: FlaskConical,
    places: [
      { href: '/evaluations', label: 'Evaluations', icon: FlaskConical },
      { href: '/runs', label: 'Runs', icon: PlayCircle, count: 'runs' },
      { href: '/agent-audits', label: 'Agent audits', icon: ShieldCheck },
      { href: '/environment', label: 'Environment', icon: Leaf },
      { href: '/findings', label: 'Findings', icon: ShieldAlert, count: 'findings' },
    ],
  },
  {
    key: 'release',
    short: 'Release',
    title: 'Release and operate',
    icon: Rocket,
    places: [
      { href: '/decisions', label: 'Decisions', icon: Stamp },
      { href: '/monitoring', label: 'Monitoring', icon: Gauge },
    ],
  },
  {
    key: 'records',
    short: 'Records',
    title: 'Records',
    icon: FileCheck2,
    places: [
      { href: '/reports', label: 'Reports', icon: FileBarChart },
      { href: '/evidence', label: 'Evidence', icon: ClipboardCheck },
      { href: '/auditor-packs', label: 'Auditor packs', icon: Package },
      { href: '/internal-audit', label: 'Internal audit', icon: ClipboardList },
    ],
  },
]

export const SETTINGS: Place = { href: '/settings', label: 'Settings', icon: Settings }

/** Pages outside the groups: Autopilot opens from the agents line in the panel, Ask from search. Both stay in search and page titles. */
const OUTSIDE: Place[] = [
  { href: '/autopilot', label: 'Autopilot', icon: Sparkles },
  { href: '/ask', label: 'Ask FairMind', icon: MessageSquare },
]

export const ALL: Place[] = [...NAV.flatMap((g) => g.places), ...OUTSIDE, SETTINGS]

const within = (path: string, href: string) => path === href || path.startsWith(`${href}/`)

/** The group a path belongs to. A system file keeps Inventory lit; a page outside the menu lights nothing. */
export function groupOf(path: string): Group | null {
  return NAV.find((g) => g.places.some((p) => within(path, p.href))) ?? null
}

export function isOn(path: string, place: Place) {
  return within(path, place.href)
}
