import { useMemo } from 'react'
import type { AgentState, ChatMessage } from '../types'
import type { ActivityOverview } from '../store/selectors/activity'
import { normalizeActionName } from '../components/activity/actionNames'

interface DerivedStateOptions {
  /** Cross-session activity summary (selectActivityOverview): the in-progress
   *  items plus the newest activity time — all the derivation reads. */
  activity: ActivityOverview
  /** The newest message across sessions (selectLatestMessage). */
  lastMessage: ChatMessage | undefined
  connected: boolean
}

/**
 * Pure derivation of the agent's state from activity items and messages.
 *
 * This is more robust than relying on separate status_update messages because:
 * 1. Single source of truth - the activity and message state contain all state
 * 2. Always in sync - computed state can never be stale
 */
function deriveAgentState(
  activity: ActivityOverview,
  lastMessage: ChatMessage | undefined,
  connected: boolean,
): AgentState {
  if (!connected) return 'error'

  // Waiting/running items are always in `live`, so scanning it is the same
  // as scanning every item.
  const { live } = activity

  // Priority 1: an item is waiting on the user's reply.
  if (live.some(a => a.status === 'waiting')) return 'waiting'

  // Priority 2: something is running right now. send_message doesn't count
  // as a running tool (the chat bubble is its visible form); if it's the
  // only thing running, the reasoning check below reports "thinking".
  const toolRunning = live.some(a =>
    a.itemType === 'action' &&
    a.status === 'running' &&
    normalizeActionName(a.name) !== 'send_message',
  )
  if (toolRunning) return 'working'
  // A reasoning block is streaming — the agent is thinking.
  if (live.some(a => a.status === 'running')) return 'thinking'

  // Priority 3: the last message is from the user and the agent hasn't
  // visibly acted since — it's still preparing a response. This covers
  // the gap right after a send, before the first action item arrives.
  if (lastMessage && lastMessage.style === 'user') {
    // ChatMessage.timestamp is epoch seconds; ActionItem times are ms.
    // Some item was created or completed since ⇔ the newest such time is.
    const agentActedSince = activity.latestAt >= lastMessage.timestamp * 1000
    if (!agentActedSince) return 'working'
  }

  return 'idle'
}

/** The agent's state across every chat (the mascot reads it). */
export function useDerivedAgentState(options: DerivedStateOptions): AgentState {
  const { activity, lastMessage, connected } = options

  return useMemo(
    () => deriveAgentState(activity, lastMessage, connected),
    [activity, lastMessage, connected],
  )
}

// NOTE: the chat's typing indicator is NOT derived here — it is run-scoped
// and driven by the backend's session_busy events
// (agentSlice.runStateBySession), so it stays steady across turn boundaries.
