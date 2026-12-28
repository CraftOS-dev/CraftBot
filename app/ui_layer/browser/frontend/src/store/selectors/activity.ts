import { createSelector } from '@reduxjs/toolkit'
import type { RootState } from '../index'
import type { ActionItem } from '../../types'

const EMPTY_ACTIVITY: ActionItem[] = []

const createdAtOf = (item: ActionItem): number => item.createdAt ?? 0

const byCreatedAt = (a: ActionItem, b: ActionItem) => createdAtOf(a) - createdAtOf(b)

// Activity (action + reasoning items) of one session in createdAt order.
export const selectSessionActivity = (state: RootState, sessionId: string): ActionItem[] =>
  state.activity.bySession[sessionId] ?? EMPTY_ACTIVITY

function sameCounts(a: Record<string, number>, b: Record<string, number>): boolean {
  const keys = Object.keys(a)
  return keys.length === Object.keys(b).length && keys.every(key => a[key] === b[key])
}

// The chat a running background task belongs to (a sub-agent's task: the
// chat that spawned the sub-agent), or undefined when the item is none.
function runningTaskOwner(item: ActionItem): string | undefined {
  if (!item.background || item.status !== 'running') return undefined
  return item.background.ownerSessionId || item.sessionId
}

// The background tasks running for a chat, its sub-agents' included, oldest
// first. Shared by the browser's and the terminal's task lists.
export function sessionBackgroundTasks(
  bySession: Record<string, ActionItem[]>,
  sessionId: string,
): ActionItem[] {
  const tasks: ActionItem[] = []
  for (const bucket of Object.values(bySession)) {
    for (const item of bucket) {
      if (runningTaskOwner(item) === sessionId) tasks.push(item)
    }
  }
  return tasks.sort(byCreatedAt)
}

// How many background tasks run for each chat, its sub-agents' included
// (chats with none are absent). Keeps the previous object while the counts
// are unchanged.
export const selectBackgroundTaskCounts = createSelector(
  (state: RootState) => state.activity.bySession,
  (bySession): Record<string, number> => {
    const counts: Record<string, number> = {}
    for (const bucket of Object.values(bySession)) {
      for (const item of bucket) {
        const owner = runningTaskOwner(item)
        if (owner) counts[owner] = (counts[owner] ?? 0) + 1
      }
    }
    return counts
  },
  { memoizeOptions: { resultEqualityCheck: sameCounts } },
)

// Statuses whose item can still produce output.
const LIVE_STATUSES: ReadonlySet<string> = new Set(['running', 'waiting', 'paused', 'pending'])

// Cross-session summary for the mascot's agent state: everything it reads,
// from one linear pass with no global sort.
export interface ActivityOverview {
  /** Items still in progress (running/waiting/paused/pending), in createdAt
   *  order. Running background tasks are left out: a task does not mean the
   *  agent is working right now. */
  live: ActionItem[]
  /** Newest createdAt or completedAt over all items (ms); -Infinity when empty. */
  latestAt: number
  /** Action items with status 'completed'. */
  completedActions: number
  /** Items of any type with status 'cancelled' or 'error'. */
  abortedItems: number
}

function sameOverview(a: ActivityOverview, b: ActivityOverview): boolean {
  if (
    a.latestAt !== b.latestAt ||
    a.completedActions !== b.completedActions ||
    a.abortedItems !== b.abortedItems ||
    a.live.length !== b.live.length
  ) {
    return false
  }
  return a.live.every((item, i) => item === b.live[i])
}

// Keeps the previous object while the summary is unchanged, so an update to a
// finished item (e.g. late output) doesn't re-render global consumers.
export const selectActivityOverview = createSelector(
  (state: RootState) => state.activity.bySession,
  (bySession): ActivityOverview => {
    const live: ActionItem[] = []
    let latestAt = -Infinity
    let completedActions = 0
    let abortedItems = 0
    for (const bucket of Object.values(bySession)) {
      for (const item of bucket) {
        latestAt = Math.max(latestAt, item.createdAt ?? 0, item.completedAt ?? 0)
        if (LIVE_STATUSES.has(item.status) && !(item.background && item.status === 'running')) live.push(item)
        if (item.itemType === 'action' && item.status === 'completed') completedActions++
        if (item.status === 'cancelled' || item.status === 'error') abortedItems++
      }
    }
    live.sort(byCreatedAt)
    return { live, latestAt, completedActions, abortedItems }
  },
  { memoizeOptions: { resultEqualityCheck: sameOverview } },
)
