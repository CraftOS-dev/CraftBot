/**
 * Settings > Memory: the memory-processing run.
 *
 * MemoryRunStatus is the status block at the top of the Memory Processing
 * card: while a run works, its progress, time left and three steps (named
 * by the backend's run_progress, never the agent's own notes); otherwise
 * whether memory is up to date, with the action that applies (Process now,
 * Try again). MemoryLastRun is the "Last run" section: the result badge and
 * the run's figures.
 */
import type { ReactNode } from 'react'
import {
  AlertTriangle,
  Brain,
  Check,
  CheckCircle2,
  Circle,
  CircleOff,
  Clock,
  Loader2,
  MinusCircle,
  RotateCcw,
  Square,
  X,
} from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Button, InfoTip } from '../../components/ui'
import { formatDateTime, formatNumber, formatTime } from '../../i18n/format'
import type {
  MemoryRunRecord,
  MemoryRunStatus as RunStatus,
  MemoryRunStep,
} from '../../store/slices/memorySettingsSlice'
import { SettingsEmpty, SettingsSection } from './SettingsLayout'
import pageStyles from './SettingsPage.module.css'
import styles from './MemorySettings.module.css'

/** Translate with a key built at run time (step ids, record states). */
type T = (key: string, options?: Record<string, unknown>) => string

function useSettingsT(): T {
  const { t } = useTranslation('settings')
  return t as unknown as T
}

/** "45 sec", "7 min 49 sec", "1 hr 5 min" in the active language. */
export function formatRunDuration(ms: number): string {
  const total = Math.max(0, Math.round(ms / 1000))
  const unit = (value: number, name: string) =>
    formatNumber(value, { style: 'unit', unit: name, unitDisplay: 'short' })
  if (total < 60) return unit(total, 'second')
  if (total < 3600) return `${unit(Math.floor(total / 60), 'minute')} ${unit(total % 60, 'second')}`
  return `${unit(Math.floor(total / 3600), 'hour')} ${unit(Math.floor((total % 3600) / 60), 'minute')}`
}

function StepIcon({ state }: { state: MemoryRunStep['state'] }) {
  if (state === 'active') return <Loader2 size={16} className={`${styles.stepIconActive} ${pageStyles.spinning}`} aria-hidden="true" />
  if (state === 'done') return <CheckCircle2 size={16} className={styles.stepIconDone} aria-hidden="true" />
  if (state === 'skipped') return <MinusCircle size={16} className={styles.stepIconIdle} aria-hidden="true" />
  return <Circle size={16} className={styles.stepIconIdle} aria-hidden="true" />
}

interface StatusProps {
  run: RunStatus | null
  lastRun: MemoryRunRecord | null
  memoryEnabled: boolean
  unprocessed: number
  threshold: number
  /** "today at 3:00 AM": when the daily run fires next. */
  nextRunWhen: string
  /** "3:00 AM": the daily run's time. */
  dailyClock: string
  starting: boolean
  stopping: boolean
  onProcess: () => void
  onStop: () => void
}

export function MemoryRunStatus({
  run,
  lastRun,
  memoryEnabled,
  unprocessed,
  threshold,
  nextRunWhen,
  dailyClock,
  starting,
  stopping,
  onProcess,
  onStop,
}: StatusProps) {
  const t = useSettingsT()
  const k = (key: string) => `memory.run.${key}`

  let icon: ReactNode
  let title: string
  let desc: string
  let action: ReactNode

  if (run) {
    icon = <Loader2 size={18} className={pageStyles.spinning} />
    title = t(k('titleRunning'))
    desc = t(k('stepOf'), { step: run.step, count: run.stepCount })
    action = (
      <Button
        variant="secondary"
        onClick={onStop}
        disabled={stopping}
        icon={stopping ? <Loader2 size={14} className={pageStyles.spinning} /> : <Square size={12} />}
      >
        {stopping ? t(k('stopping')) : t(k('stop'))}
      </Button>
    )
  } else {
    const failed = lastRun?.state === 'failed'
    const interrupted = lastRun?.state === 'interrupted'
    const gateReached = threshold === 0 ? unprocessed > 0 : unprocessed >= threshold
    if (!memoryEnabled) {
      icon = <CircleOff size={18} />
      title = t(k('titleOff'))
      desc = t(k('off'))
    } else if (failed || interrupted) {
      icon = <AlertTriangle size={18} />
      title = failed ? t(k('titleFailed')) : t(k('titleInterrupted'))
      desc = failed ? lastRun?.error || '' : t(k('interrupted'))
    } else {
      icon = unprocessed > 0 ? <Clock size={18} /> : <CheckCircle2 size={18} />
      title = unprocessed > 0
        ? t(k('titleWaiting'), { count: unprocessed })
        : t(k('titleUpToDate'))
      desc = gateReached
        ? t(k('nextRun'), { when: nextRunWhen })
        : threshold > 0
          ? t(k('nextRunAfter'), { count: threshold - unprocessed })
          : t(k('checksDaily'), { time: dailyClock })
    }
    const retry = memoryEnabled && (failed || interrupted)
    action = (
      <Button
        variant="secondary"
        onClick={onProcess}
        disabled={starting || !memoryEnabled}
        icon={starting
          ? <Loader2 size={14} className={pageStyles.spinning} />
          : retry ? <RotateCcw size={14} /> : <Brain size={14} />}
      >
        {retry ? t(k('tryAgain')) : t(k('processNow'))}
      </Button>
    )
  }

  return (
    <div className={styles.status}>
      <div className={styles.statusHead}>
        <span className={styles.statusIcon} aria-hidden="true">{icon}</span>
        <div className={styles.statusText}>
          <div className={styles.statusTitle}>{title}</div>
          {desc && <div className={styles.statusDesc} title={desc}>{desc}</div>}
        </div>
        <div className={styles.statusAction}>{action}</div>
      </div>
      {run && <RunProgress run={run} />}
    </div>
  )
}

function RunProgress({ run }: { run: RunStatus }) {
  const t = useSettingsT()
  const percent = Math.floor(run.progress * 100)
  const minutes = run.remainingSeconds === null ? null : Math.round(run.remainingSeconds / 60)
  const timeLeft = run.slow
    ? t('memory.run.slow')
    : minutes === null
      ? t('memory.run.estimating')
      : minutes < 1
        ? t('memory.run.underMinute')
        : t('memory.run.minutesLeft', { count: minutes })

  return (
    <>
      <div className={styles.progress}>
        <div className={styles.progressRow}>
          <div
            className={styles.bar}
            role="progressbar"
            aria-label={t('memory.run.progressLabel')}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={percent}
          >
            <div className={styles.barFill} style={{ width: `${percent}%` }} />
          </div>
          <span className={styles.percent}>{formatNumber(percent / 100, { style: 'percent' })}</span>
        </div>
        <div className={styles.captions}>
          <span>{t('memory.run.startedAt', { time: formatTime(new Date(run.startedAt)) })}</span>
          <span className={styles.timeLeft}>{timeLeft}</span>
        </div>
      </div>
      <ul className={styles.steps}>
        {run.steps.map(step => (
          <li
            key={step.id}
            className={`${styles.step} ${step.state === 'active' ? styles.stepActive : ''}`}
          >
            <StepIcon state={step.state} />
            <span className={styles.stepName}>
              {t(`memory.run.steps.${step.id}`)}
              {step.id === 'cleanup' && (
                <InfoTip
                  label={t('memory.run.steps.cleanup')}
                  lines={[t('memory.run.steps.cleanupTip', { max: formatNumber(run.maxItems) })]}
                />
              )}
            </span>
            <span className={styles.stepDetail}>{stepDetail(step, t)}</span>
          </li>
        ))}
      </ul>
    </>
  )
}


function stepDetail(step: MemoryRunStep, t: T): string {
  const d = (key: string, options?: Record<string, unknown>) => t(`memory.run.detail.${key}`, options)
  if (step.state === 'skipped') {
    return step.id === 'review' ? d('reviewSkipped') : d('skipped')
  }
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
      if (step.state === 'active') {
        return step.total ? d('linkActive', { done: formatNumber(step.done), count: step.total }) : d('linkWorking')
      }
      return d('linkPending')
  }
}

const BADGE_CLASS: Record<MemoryRunRecord['state'], string> = {
  completed: styles.badgeCompleted,
  failed: styles.badgeFailed,
  stopped: styles.badgeStopped,
  interrupted: styles.badgeInterrupted,
}

const BADGE_ICON: Record<MemoryRunRecord['state'], ReactNode> = {
  completed: <Check size={12} strokeWidth={2.6} />,
  failed: <X size={12} strokeWidth={2.6} />,
  stopped: <Square size={10} />,
  interrupted: <AlertTriangle size={12} />,
}

export function MemoryLastRun({ lastRun }: { lastRun: MemoryRunRecord | null }) {
  const t = useSettingsT()
  const k = (key: string, options?: Record<string, unknown>) => t(`memory.lastRun.${key}`, options)

  const badge = lastRun && (
    <span className={`${styles.badge} ${BADGE_CLASS[lastRun.state]}`}>
      {BADGE_ICON[lastRun.state]}
      {k(`outcome.${lastRun.state}`)}
    </span>
  )

  if (!lastRun) {
    return (
      <SettingsSection title={k('title')}>
        <SettingsEmpty>{k('none')}</SettingsEmpty>
      </SettingsSection>
    )
  }

  const notRecorded = k('notRecorded')
  const kept = lastRun.eventsProcessed === null ? 0 : lastRun.eventsStaged - lastRun.eventsProcessed
  const cells: { label: string; value: string; sub?: string }[] = [
    {
      label: k('started'),
      value: formatDateTime(new Date(lastRun.startedAt), {
        month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit',
      }),
      sub: k(`origin.${lastRun.origin}`),
    },
    {
      label: k('duration'),
      value: lastRun.endedAt
        ? formatRunDuration(Date.parse(lastRun.endedAt) - Date.parse(lastRun.startedAt))
        : notRecorded,
    },
    {
      label: k('usage'),
      value: lastRun.tokens === null
        ? notRecorded
        : k('tokens', { tokens: formatNumber(lastRun.tokens, { notation: 'compact', maximumFractionDigits: 1 }) }),
    },
    {
      label: k('reviewed'),
      value: lastRun.eventsStaged === 0
        ? k('noMessages')
        : lastRun.eventsProcessed === null
          ? notRecorded
          : k('reviewedValue', { done: formatNumber(lastRun.eventsProcessed), count: formatNumber(lastRun.eventsStaged) }),
      sub: kept > 0 ? k('kept', { count: kept }) : undefined,
    },
    {
      label: k('added'),
      value: lastRun.itemsAdded === null ? notRecorded : formatNumber(lastRun.itemsAdded),
      sub: lastRun.itemsUpdated
        ? k('updated', { count: lastRun.itemsUpdated })
        : lastRun.itemsAdded === null ? undefined : k('noneUpdated'),
    },
    {
      label: k('removed'),
      value: lastRun.itemsRemoved === null ? notRecorded : formatNumber(lastRun.itemsRemoved),
      sub: lastRun.pruning ? k('removedFull') : k('notFull'),
    },
  ]

  return (
    <SettingsSection title={k('title')} actions={badge}>
      <div className={styles.stats}>
        {cells.map(cell => (
          <div key={cell.label} className={styles.stat}>
            <span className={styles.statLabel}>{cell.label}</span>
            <span className={styles.statValue}>{cell.value}</span>
            {cell.sub && <span className={styles.statSub}>{cell.sub}</span>}
          </div>
        ))}
      </div>
    </SettingsSection>
  )
}
