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
 * while the session has any, busy or idle. The agent stops them with
 * task_stop, stopping the run stops the ones it waits for, and the person
 * stops one from here: Tab picks a task, x stops it (useTaskPicker).
 */
import { useEffect, useState } from 'react'
import { Box, Text, type Key } from 'ink'
import { useTranslation } from 'react-i18next'
import type { ActionItem } from '../../../browser/frontend/src/types'
import { actionText, actionVia, backgroundDetail, formatDuration } from './activity'
import { stopBackgroundTask } from './intents'
import { useAppSelector } from '../state/hooks'
import { glyphs, ink } from '../theme/theme'
import { truncate, width } from '../text/width'
import { useTicker } from '../ui/useTicker'
import { rowStyle } from '../ui/selection'

/** Task rows shown under the title; more fold into the title's count. */
export const MAX_TASK_ROWS = 3

/** Rows the block takes, for the live region's height budget. */
export function backgroundTasksHeight(tasks: ActionItem[]): number {
  return tasks.length === 0 ? 0 : 1 + Math.min(tasks.length, MAX_TASK_ROWS)
}

/** Picking one of the running tasks to stop it. */
export interface TaskPicker {
  /** The picked task's row; null while the composer has the keys. */
  index: number | null
  /** Give the tasks the keys; false when there is none to stop. */
  focus: () => boolean
  /** A key while a task is picked. */
  key: (input: string, key: Key) => void
}

export function useTaskPicker(sessionId: string, tasks: ActionItem[]): TaskPicker {
  const [index, setIndex] = useState<number | null>(null)
  const stoppable = tasks.slice(0, MAX_TASK_ROWS)
  useEffect(() => {
    if (tasks.length === 0) setIndex(null)
  }, [tasks.length])
  useEffect(() => setIndex(null), [sessionId])
  const at = index === null || stoppable.length === 0 ? null : Math.min(index, stoppable.length - 1)
  return {
    index: at,
    focus: () => {
      if (stoppable.length === 0) return false
      setIndex(0)
      return true
    },
    key: (input, key) => {
      if (at === null) return
      if (key.upArrow || input === 'k') setIndex(Math.max(0, at - 1))
      else if (key.downArrow || input === 'j') setIndex(Math.min(stoppable.length - 1, at + 1))
      else if (input === 'x') {
        const taskId = stoppable[at].background?.taskId
        if (taskId) stopBackgroundTask(sessionId, taskId)
        setIndex(null)
      } else if (key.escape || key.tab) setIndex(null)
    },
  }
}

export function BackgroundTasks({ tasks, columns, picked = null }: { tasks: ActionItem[]; columns: number; picked?: number | null }) {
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
        <Text color={ink.dim}>{truncate(`  ${t(picked === null ? 'background.hint' : 'background.pickedHint')}`, Math.max(0, columns - 4 - width(t('background.title', { count: tasks.length }))))}</Text>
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
            {index === picked ? <Text color={ink.focus} bold>{`  ${g.pointer} `}</Text> : <Text color={ink.border}>{`  ${index === shown.length - 1 ? g.last : g.tee} `}</Text>}
            <Text {...rowStyle(index === picked)}>{text}</Text>
            <Text color={ink.muted}>{rest}</Text>
            <Text color={ink.dim}>{' '.repeat(Math.max(0, room - width(text) - width(rest)) + 2) + timer}</Text>
          </Box>
        )
      })}
    </Box>
  )
}
