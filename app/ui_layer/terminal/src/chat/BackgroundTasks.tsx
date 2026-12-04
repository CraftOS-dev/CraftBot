/**
 * The session's running background tasks, above the composer:
 *
 *   ◐ 2 background tasks
 *     ├ Spawn subagent  compare espresso machines · Web search · ...   4m12s
 *     └ Run shell       npm run dev · ready on http://localhost:3000     12m
 *
 * Each task shows its action and input, what it is doing now (a sub-agent's
 * newest step, or its newest output line) and how long it has run. Shown
 * while the session has any, busy or idle; the agent stops them with
 * task_stop, and stopping the run stops the ones it waits for.
 */
import { Box, Text } from 'ink'
import { useTranslation } from 'react-i18next'
import type { ActionItem } from '../../../browser/frontend/src/types'
import { actionPreview, backgroundDetail, displayActionName, formatDuration } from './activity'
import { useAppSelector } from '../state/hooks'
import { glyphs, ink } from '../theme/theme'
import { padEnd, truncate, width } from '../text/width'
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
  const nameCol = Math.min(18, Math.max(10, ...shown.map(i => width(displayActionName(i.name)))) + 2)
  return (
    <Box flexDirection="column">
      <Text>
        <Text color={ink.brand}>{`${g.running} `}</Text>
        <Text bold>{t('background.title', { count: tasks.length })}</Text>
      </Text>
      {shown.map((item, index) => {
        const since = item.background?.startedAt ?? item.createdAt ?? now
        const timer = formatDuration(now - since)
        const detail = backgroundDetail(item, activityBySession)
        const text = [actionPreview(item), detail].filter(Boolean).join(` ${g.sep} `)
        const textCols = Math.max(0, columns - 6 - nameCol - width(timer) - 2)
        const line = truncate(text, textCols)
        return (
          <Box key={item.id}>
            <Text color={ink.border}>{`  ${index === shown.length - 1 ? g.last : g.tee} `}</Text>
            <Text>{padEnd(displayActionName(item.name), nameCol)}</Text>
            <Text color={ink.muted}>{line}</Text>
            <Text color={ink.dim}>{' '.repeat(Math.max(0, textCols - width(line)) + 2) + timer}</Text>
          </Box>
        )
      })}
    </Box>
  )
}
