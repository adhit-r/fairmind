import type { RunStatus } from '@/lib/api/hooks/usePacks'

export const STATUS_WORD: Record<RunStatus, string> = {
  queued: 'Queued',
  running: 'Running',
  waiting: 'Waiting',
  blocked: 'Blocked',
  done: 'Done',
  failed: 'Failed',
}
export const STATUS_COLOR: Record<RunStatus, 'blue' | 'yellow' | 'red' | 'green' | 'gray'> = {
  queued: 'gray',
  running: 'blue',
  waiting: 'yellow',
  blocked: 'red',
  done: 'green',
  failed: 'red',
}
