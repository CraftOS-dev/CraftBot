import type { ActionItem, ChatMessage, SessionInfo } from '../../types'

// One row of the linear session timeline: a chat message or an inline
// activity item (action / reasoning block), merged by timestamp.
export type TimelineEntry =
  | { kind: 'message'; ts: number; message: ChatMessage }
  | { kind: 'activity'; ts: number; item: ActionItem }

/** A fork's messages with a system message where the fork begins: under the
 *  ones it copied, above the ones said in it. */
export function withForkMark(messages: ChatMessage[], sessionId: string, forkedFrom: SessionInfo['forkedFrom'], text: string): ChatMessage[] {
  if (!forkedFrom) return messages
  const { at } = forkedFrom
  const mark: ChatMessage = { style: 'fork', messageId: `fork:${at}`, sender: 'System', content: text, timestamp: at, sessionId }
  return [...messages.filter(m => m.timestamp <= at), mark, ...messages.filter(m => m.timestamp > at)]
}

/** i18next's own "t", for keys of more than one namespace. */
export type Translate = (key: string, options?: Record<string, unknown>) => string

export const forkSourceTitle = (source: SessionInfo, t: Translate): string => source.type === 'main' ? t('nav:items.main') : source.title

/** What it says. The chat it was forked from may be deleted by now. */
export const forkedFromText = (source: SessionInfo | undefined, t: Translate): string =>
  source ? t('chat:fork.from', { title: forkSourceTitle(source, t) }) : t('chat:fork.fromUnknown')

const messageTs = (message: ChatMessage) => message.timestamp * 1000
const activityTs = (item: ActionItem) => item.createdAt ?? 0

function isOrdered<T>(list: T[], ts: (entry: T) => number): boolean {
  for (let i = 1; i < list.length; i++) {
    if (ts(list[i - 1]) > ts(list[i])) return false
  }
  return true
}

/**
 * One session's messages and activity as a single timeline in timestamp order.
 * Message timestamps are epoch seconds; activity createdAt is epoch ms —
 * normalized to ms.
 *
 * Both buckets are normally already ordered by their slices, so this is a
 * linear merge instead of a sort. On equal timestamps the message goes first,
 * as the stable sort of [...messages, ...activity] did; an out-of-order bucket
 * falls back to exactly that sort.
 */
export function mergeTimeline(messages: ChatMessage[], activity: ActionItem[]): TimelineEntry[] {
  const entries: TimelineEntry[] = []
  if (!isOrdered(messages, messageTs) || !isOrdered(activity, activityTs)) {
    for (const message of messages) {
      entries.push({ kind: 'message', ts: messageTs(message), message })
    }
    for (const item of activity) {
      entries.push({ kind: 'activity', ts: activityTs(item), item })
    }
    return entries.sort((a, b) => a.ts - b.ts)
  }

  let m = 0
  let a = 0
  while (m < messages.length && a < activity.length) {
    const ts = messageTs(messages[m])
    if (ts <= activityTs(activity[a])) {
      entries.push({ kind: 'message', ts, message: messages[m++] })
    } else {
      const item = activity[a++]
      entries.push({ kind: 'activity', ts: activityTs(item), item })
    }
  }
  for (; m < messages.length; m++) {
    entries.push({ kind: 'message', ts: messageTs(messages[m]), message: messages[m] })
  }
  for (; a < activity.length; a++) {
    entries.push({ kind: 'activity', ts: activityTs(activity[a]), item: activity[a] })
  }
  return entries
}
