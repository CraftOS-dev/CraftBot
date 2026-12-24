/**
 * The memory-processing run as form rows: while a run works, its progress,
 * time left and three steps; otherwise whether memory is up to date and when
 * it runs next; and the figures of the last run. The words are the browser's
 * (settings:memory.run and settings:memory.lastRun), as are the rules
 * (pages/Settings/MemoryRun.tsx). Pure, so it can be tested on its own.
 */
import { formatDateTime, formatNumber, formatTime } from '../../../../browser/frontend/src/i18n/format'
import type { MemoryRunRecord, MemoryRunStatus, MemoryRunStep } from '../../../../browser/frontend/src/store/slices/memorySettingsSlice'
import { glyphs } from '../../theme/theme'
import type { FormRow, Tone } from './coreForm'
import { ASCII_METER, UNICODE_METER, meter } from './coreLogic'

type Translate = (key: string, options?: Record<string, unknown>) => string

const run = (key: string) => `settings:memory.run.${key}`
const last = (key: string) => `settings:memory.lastRun.${key}`

/** "45 sec", "7 min 49 sec", "1 hr 5 min" in the active language. */
export function runDuration(ms: number): string {
  const total = Math.max(0, Math.round(ms / 1000))
  const unit = (value: number, name: string) => formatNumber(value, { style: 'unit', unit: name, unitDisplay: 'short' })
  if (total < 60) return unit(total, 'second')
  if (total < 3600) return `${unit(Math.floor(total / 60), 'minute')} ${unit(total % 60, 'second')}`
  return `${unit(Math.floor(total / 3600), 'hour')} ${unit(Math.floor((total % 3600) / 60), 'minute')}`
}

function stepDetail(step: MemoryRunStep, t: Translate): string {
  const d = (key: string, options?: Record<string, unknown>) => t(run(`detail.${key}`), options)
  if (step.state === 'skipped') return d(step.id === 'review' ? 'reviewSkipped' : 'skipped')
  const total = step.total ?? 0
  switch (step.id) {
    case 'review':
      if (step.state === 'done') return d('reviewDone', { count: step.result ?? 0 })
      if (step.state === 'active') return d('reviewActive', { done: formatNumber(step.done), count: total })
      return d('reviewPending', { count: total })
    case 'cleanup':
      if (step.state === 'done') return d('cleanupDone', { count: step.done })
      if (step.state === 'active') return d('cleanupActive', { done: formatNumber(step.done), count: total })
      return d('cleanupPending')
    case 'link':
      if (step.state === 'done') return total > 0 ? d('linkDone', { count: total }) : d('linkNone')
      if (step.state === 'active') return step.total ? d('linkActive', { done: formatNumber(step.done), count: step.total }) : d('linkWorking')
      return d('linkPending')
  }
}

/** The run under way: its progress and its three steps. */
export function runRows(t: Translate, status: MemoryRunStatus, columns: number): FormRow[] {
  const g = glyphs()
  const minutes = status.remainingSeconds === null ? null : Math.round(status.remainingSeconds / 60)
  const timeLeft = status.slow ? t(run('slow'))
    : minutes === null ? t(run('estimating'))
    : minutes < 1 ? t(run('underMinute'))
    : t(run('minutesLeft'), { count: minutes })
  const percent = formatNumber(Math.floor(status.progress * 100) / 100, { style: 'percent' })
  const bar = meter(status.progress, Math.max(10, Math.min(40, columns - 40)), null, g.vbar === '|' ? ASCII_METER : UNICODE_METER)
  return [
    { kind: 'info', label: t(run('titleRunning')), value: t(run('stepOf'), { step: status.step, count: status.stepCount }), tone: 'brand', detail: t(run('startedAt'), { time: formatTime(new Date(status.startedAt)) }) },
    { kind: 'note', text: `${bar}  ${percent}  ${timeLeft}`, tone: 'brand', maxLines: 1 },
    ...status.steps.map((step): FormRow => ({
      kind: 'note',
      text: `${step.state === 'done' ? g.done : step.state === 'active' ? g.running : step.state === 'skipped' ? g.notice : g.pending} ${t(run(`steps.${step.id}`))}  ${stepDetail(step, t)}`,
      tone: step.state === 'done' ? 'success' : step.state === 'active' ? 'normal' : 'muted',
      maxLines: 1,
    })),
  ]
}

/** What memory waits for while no run works: a title, what happens next, and
 *  whether the last run is one to try again. */
export function idleStatus(t: Translate, options: {
  enabled: boolean
  lastRun: MemoryRunRecord | null
  unprocessed: number
  threshold: number
  /** "today at 3:00 AM": when the daily run fires next. */
  when: string
  /** "3:00 AM": the daily run's time. */
  clock: string
}): { title: string; detail: string; tone: Tone; retry: boolean } {
  const { enabled, lastRun, unprocessed, threshold, when, clock } = options
  if (!enabled) return { title: t(run('titleOff')), detail: t(run('off')), tone: 'muted', retry: false }
  if (lastRun?.state === 'failed') return { title: t(run('titleFailed')), detail: lastRun.error ?? '', tone: 'error', retry: true }
  if (lastRun?.state === 'interrupted') return { title: t(run('titleInterrupted')), detail: t(run('interrupted')), tone: 'warn', retry: true }
  const reached = threshold === 0 ? unprocessed > 0 : unprocessed >= threshold
  return {
    title: unprocessed > 0 ? t(run('titleWaiting'), { count: unprocessed }) : t(run('titleUpToDate')),
    detail: reached ? t(run('nextRun'), { when })
      : threshold > 0 ? t(run('nextRunAfter'), { count: threshold - unprocessed })
      : t(run('checksDaily'), { time: clock }),
    tone: reached ? 'success' : 'normal',
    retry: false,
  }
}

const OUTCOME_TONE: Record<MemoryRunRecord['state'], Tone> = { completed: 'success', failed: 'error', stopped: 'muted', interrupted: 'warn' }

/** The figures of the last run that ended. */
export function lastRunRows(t: Translate, record: MemoryRunRecord | null): FormRow[] {
  if (!record) return [{ kind: 'heading', text: t(last('title')) }, { kind: 'note', text: t(last('none')), tone: 'muted' }]
  const missing = t(last('notRecorded'))
  const kept = record.eventsProcessed === null ? 0 : record.eventsStaged - record.eventsProcessed
  const info = (label: string, value: string, detail?: string, tone?: Tone): FormRow => ({ kind: 'info', label: t(last(label)), value, detail, tone })
  return [
    { kind: 'heading', text: t(last('title')) },
    info('started', formatDateTime(new Date(record.startedAt), { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' }), t(last(`origin.${record.origin}`))),
    info('duration', record.endedAt ? runDuration(Date.parse(record.endedAt) - Date.parse(record.startedAt)) : missing, t(last(`outcome.${record.state}`)), OUTCOME_TONE[record.state]),
    info('usage', record.tokens === null ? missing : t(last('tokens'), { tokens: formatNumber(record.tokens, { notation: 'compact', maximumFractionDigits: 1 }) })),
    info(
      'reviewed',
      record.eventsStaged === 0 ? t(last('noMessages'))
        : record.eventsProcessed === null ? missing
        : t(last('reviewedValue'), { done: formatNumber(record.eventsProcessed), count: formatNumber(record.eventsStaged) }),
      kept > 0 ? t(last('kept'), { count: kept }) : undefined,
    ),
    info(
      'added',
      record.itemsAdded === null ? missing : formatNumber(record.itemsAdded),
      record.itemsUpdated ? t(last('updated'), { count: record.itemsUpdated }) : record.itemsAdded === null ? undefined : t(last('noneUpdated')),
    ),
    info('removed', record.itemsRemoved === null ? missing : formatNumber(record.itemsRemoved), t(last(record.pruning ? 'removedFull' : 'notFull'))),
  ]
}
