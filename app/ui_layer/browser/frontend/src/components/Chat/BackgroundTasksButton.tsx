import { useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Activity, ChevronDown, Square } from 'lucide-react'
import { StatusIndicator } from '../ui'
import {
  ActionLogo,
  Elapsed,
  displayActionName,
  getActionPreview,
  useBackgroundDetail,
} from '../activity/ActivityBlocks'

/** Longest input a row's tooltip shows. */
const TOOLTIP_MAX = 1000
import { parseDict } from '../activity/parse'
import { useAppSelector } from '../../store/hooks'
import { sessionBackgroundTasks } from '../../store/selectors/activity'
import type { ActionItem } from '../../types'
import styles from './BackgroundTasksButton.module.css'

// The session's running background tasks (its sub-agents' included), in the
// chat input right of the reasoning picker: a button with their count that
// opens the list. Each task is one line: its action, what it is doing now (a
// sub-agent's newest step, or its newest output line), how long it has run,
// and a Stop control; the input it was started with shows on hover. Hidden
// while the session has none.
export function BackgroundTasksButton({
  sessionId,
  compact,
  onStop,
}: {
  sessionId: string
  /** A narrow composer: the icon and the count only. */
  compact: boolean
  onStop: (sessionId: string, taskId: string) => void
}) {
  const { t } = useTranslation(['chat'])
  const [open, setOpen] = useState(false)
  const wrapRef = useRef<HTMLDivElement>(null)
  const bySession = useAppSelector(state => state.activity.bySession)
  const tasks = useMemo(() => sessionBackgroundTasks(bySession, sessionId), [bySession, sessionId])
  const count = tasks.length

  useEffect(() => {
    if (!open) return
    const onPointer = (e: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) setOpen(false)
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false)
    }
    document.addEventListener('mousedown', onPointer)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('mousedown', onPointer)
      document.removeEventListener('keydown', onKey)
    }
  }, [open])

  // The last task ended: the list closes with the button.
  useEffect(() => {
    if (count === 0) setOpen(false)
  }, [count])

  if (count === 0) return null
  const summary = t('chat:backgroundTasks.summary', { count })

  return (
    <div className={`${styles.wrap}${compact ? ` ${styles.compact}` : ''}`} ref={wrapRef}>
      <button
        type="button"
        className={styles.button}
        onClick={() => setOpen(value => !value)}
        title={summary}
        aria-label={summary}
        aria-haspopup="dialog"
        aria-expanded={open}
      >
        <Activity size={14} />
        <span>{compact ? count : t('chat:backgroundTasks.button', { count })}</span>
        <ChevronDown size={12} className={styles.chevron} />
      </button>
      {open && (
        <div className={styles.menu} role="dialog" aria-label={summary}>
          <div className={styles.header}>{summary}</div>
          <ul className={styles.list}>
            {tasks.map(item => (
              <TaskRow key={item.id} item={item} onStop={onStop} />
            ))}
          </ul>
        </div>
      )}
    </div>
  )
}

// The input the task was started with (its action's display param), whole
// rather than its first line, for the row's tooltip.
function inputTooltip(item: ActionItem): string | undefined {
  const input = parseDict(item.input)
  const value = item.displayParam && input ? input[item.displayParam] : undefined
  const text = typeof value === 'string' ? value.trim() : getActionPreview(item, input)
  if (!text) return undefined
  return text.length > TOOLTIP_MAX ? `${text.slice(0, TOOLTIP_MAX)}…` : text
}

function TaskRow({
  item,
  onStop,
}: {
  item: ActionItem
  onStop: (sessionId: string, taskId: string) => void
}) {
  const { t } = useTranslation(['chat'])
  const name = displayActionName(item.name)
  const detail = useBackgroundDetail(item)
  const taskId = item.background?.taskId
  const since = item.background?.startedAt ?? item.createdAt
  return (
    <li className={styles.task} title={inputTooltip(item)}>
      <span className={styles.taskStatus}>
        <StatusIndicator status="running" size="sm" />
      </span>
      <ActionLogo item={item} />
      <span className={styles.taskName}>{name}</span>
      {detail && <span className={styles.taskDetail}>{detail}</span>}
      {since != null && <Elapsed since={since} />}
      {taskId && (
        <button
          type="button"
          className={styles.stop}
          onClick={() => onStop(item.sessionId, taskId)}
          title={t('chat:backgroundTasks.stop')}
          aria-label={t('chat:backgroundTasks.stopAria', { name })}
        >
          <Square size={11} />
        </button>
      )}
    </li>
  )
}
