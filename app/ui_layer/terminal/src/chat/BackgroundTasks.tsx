/**
 * The session's running background tasks, above the composer:
 *
 *   ◐ 2 background tasks
 *     ├ Started the research  with spawn subagent · Searched for ...   4m12s
 *     └ Started the dev server  with run shell · ready on http://...     12m
 *
 * Each task shows what it does (as its row says it) and the action it used,
 * what it is doing now (a sub-agent's newest step, or its newest output
 * line) and how long it has run. Shown
 * while the session has any, busy or idle; the agent stops them with
 * task_stop, and stopping the run stops the ones it waits for.
 */
import { Box, Text } from 'ink'
import { useTranslation } from 'react-i18next'
import type { ActionItem } from '../../../browser/frontend/src/types'
import { actionText, actionVia, backgroundDetail, formatDuration } from './activity'
import { useAppSelector } from '../state/hooks'
import { glyphs, ink } from '../theme/theme'
import { truncate, width } from '../text/width'
import { useTicker } from '../ui/useTicker'

/** Task rows shown under the title; more fold into the title's count. */
export const MAX_TASK_ROWS = 3

/** Rows the block takes, for the live region's height budget. */
export function backgroundTasksHeight(tasks: ActionItem[]): number {
  return tasks.length === 0 ? 0 : 1 + Math.min(tasks.length, MAX_TASK_ROWS)
}

export function BackgroundTasks({ tasks, columns }: { tasks: ActionItem[]; columns: number }) {
  const { t } = useTranslation('tui')
  const g = glyphs()
  const activityBySession = useAppSelector(s => s.activity.bySession)
  // The timers tick once a second.
  useTicker(1000, tasks.length > 0)
  if (tasks.length === 0) return null
  const now = Date.now()
  const shown = tasks.slice(0, MAX_TASK_ROWS)
  return (
    <Box flexDirection="column">
      <Text>
        <Text color={ink.brand}>{`${g.running} `}</Text>
        <Text bold>{t('background.title', { count: tasks.length })}</Text>
      </Text>
      {shown.map((item, index) => {
        const since = item.background?.startedAt ?? item.createdAt ?? now
        const timer = formatDuration(now - since)
        const room = Math.max(0, columns - 4 - width(timer) - 2)
        const text = truncate(actionText(item), room)
        const muted = [actionVia(item), backgroundDetail(item, activityBySession)].filter(Boolean).join(` ${g.sep} `)
        const rest = muted && room - width(text) > 4 ? `  ${truncate(muted, room - width(text) - 2)}` : ''
        return (
          <Box key={item.id}>
            <Text color={ink.border}>{`  ${index === shown.length - 1 ? g.last : g.tee} `}</Text>
            <Text>{text}</Text>
            <Text color={ink.muted}>{rest}</Text>
            <Text color={ink.dim}>{' '.repeat(Math.max(0, room - width(text) - width(rest)) + 2) + timer}</Text>
          </Box>
        )
      })}
    </Box>
  )
}
