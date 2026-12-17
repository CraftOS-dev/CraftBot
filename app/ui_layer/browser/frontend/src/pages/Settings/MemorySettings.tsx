import { useState, useEffect, useRef } from 'react'
import type { PointerEvent as RPointerEvent, KeyboardEvent as RKeyboardEvent } from 'react'
import {
  Loader2,
  RotateCcw,
} from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Button, ConfirmModal } from '../../components/ui'
import { useToast } from '../../contexts/ToastContext'
import { useConfirmModal, useServerDraft } from '../../hooks'
import { formatNumber, formatTime } from '../../i18n/format'
import styles from './SettingsPage.module.css'
import memoryStyles from './MemorySettings.module.css'
import {
  SettingsPanel,
  SettingsSection,
  SettingsRow,
  SettingsBlock,
  SettingsEmpty,
  SettingsToggle,
  SettingsInput,
  settingsLayoutStyles as layout,
} from './SettingsLayout'
import { useSettingsWebSocket } from './useSettingsWebSocket'
import { RemoteChangeHint } from './RemoteChangeHint'
import { useAppSelector } from '../../store/hooks'
import {
  selectMemoryEnabled,
  selectMemoryHasLoadedMode,
  selectMemoryLastRun,
  selectMemoryRun,
  selectMemorySchedule,
  selectMemoryThresholdMax,
  selectMemoryUnprocessedEvents,
} from '../../store/selectors/memorySettings'
import type { MemorySchedule } from '../../store/slices/memorySettingsSlice'
import { RESOURCES, useResource } from '../../store/resources'
import { MemoryLastRun, MemoryRunStatus } from './MemoryRun'

const DEFAULT_SCHEDULE: MemorySchedule = { time: '03:00', threshold: 25 }

export function MemorySettings() {
  const { t } = useTranslation(['settings', 'common'])
  const { send, onMessage, isConnected } = useSettingsWebSocket()
  const { showToast } = useToast()

  // Slice-backed: cached across remounts, refreshed by ResourceSync.
  const memoryEnabled = useAppSelector(selectMemoryEnabled)
  const hasLoadedMode = useAppSelector(selectMemoryHasLoadedMode)
  const isLoadingMode = !hasLoadedMode
  const savedSchedule = useAppSelector(selectMemorySchedule)
  const thresholdMax = useAppSelector(selectMemoryThresholdMax)
  const unprocessed = useAppSelector(selectMemoryUnprocessedEvents)
  const run = useAppSelector(selectMemoryRun)
  const lastRun = useAppSelector(selectMemoryLastRun)
  const hasLoadedSchedule = savedSchedule !== null
  useResource(RESOURCES.memoryMode)
  useResource(RESOURCES.memorySchedule)

  // UI state (transient)
  const [isResetting, setIsResetting] = useState(false)
  const [isProcessing, setIsProcessing] = useState(false)
  const [isStopping, setIsStopping] = useState(false)

  // Daily auto-processing time + threshold: a draft over the saved schedule,
  // so a change made elsewhere shows up here unless this form is mid-edit.
  const schedule = useServerDraft(savedSchedule ?? DEFAULT_SCHEDULE)
  const { time: autoTime, threshold } = schedule.value
  const setAutoTime = (time: string) => schedule.set(s => ({ ...s, time }))
  const setThreshold = (value: number) => schedule.set(s => ({ ...s, threshold: value }))
  const resetSchedule = schedule.reset
  // The value this tab's auto-save sent, until its reply arrives. The draft
  // settles only if it still holds that value (the user may have kept editing).
  const savingScheduleRef = useRef<MemorySchedule | null>(null)
  const scheduleValueRef = useRef(schedule.value)
  scheduleValueRef.current = schedule.value
  const saveTimerRef = useRef<number | undefined>(undefined)
  // Custom threshold slider (drag the picker along the track).
  const gateBarRef = useRef<HTMLDivElement>(null)
  const gateThumbRef = useRef<HTMLDivElement>(null)
  const gateDraggingRef = useRef(false)
  // Pointer's distance from the marker's center when a drag starts on the
  // marker itself, so grabbing it off-center doesn't make it jump.
  const gateGrabOffsetRef = useRef(0)

  // Confirm modal
  const { modalProps: confirmModalProps, confirm } = useConfirmModal()

  // Side-effect handlers (toasts, this tab's save result). Enabled state and
  // the schedule are owned by memorySettingsSlice via the registry. Memory
  // items are managed in the dedicated Memory panel, not here.
  useEffect(() => {
    const cleanups = [
      onMessage('memory_mode_set', (data: unknown) => {
        const d = data as { success: boolean; enabled: boolean; error?: string }
        if (d.success) showToast('success', d.enabled ? t('settings:memory.toast.enabled') : t('settings:memory.toast.disabled'))
        else showToast('error', d.error || t('settings:memory.toast.modeFailed'))
      }),
      onMessage('memory_reset', (data: unknown) => {
        const d = data as { success: boolean; error?: string }
        setIsResetting(false)
        if (d.success) showToast('success', t('settings:memory.toast.resetDone'))
        else showToast('error', d.error || t('settings:memory.toast.resetFailed'))
      }),
      onMessage('memory_process_trigger', (data: unknown) => {
        const d = data as { success: boolean; message?: string; error?: string }
        setIsProcessing(false)
        if (d.success) {
          showToast('success', d.message || t('settings:memory.toast.processStarted'))
          // Show the run that just started without waiting for the next poll.
          send('memory_schedule_get')
        } else {
          showToast('error', d.error || t('settings:memory.toast.processFailed'))
        }
      }),
      onMessage('memory_process_stop', (data: unknown) => {
        const d = data as { success: boolean; error?: string }
        setIsStopping(false)
        if (!d.success) showToast('error', d.error || t('settings:memory.toast.stopFailed'))
        send('memory_schedule_get')
      }),
      onMessage('memory_schedule_set', (data: unknown) => {
        const sent = savingScheduleRef.current
        if (!sent) return
        savingScheduleRef.current = null
        const d = data as { success: boolean; error?: string }
        if (!d.success) {
          showToast('error', d.error || t('settings:memory.toast.scheduleFailed'))
          return
        }
        const current = scheduleValueRef.current
        if (current.time === sent.time && current.threshold === sent.threshold) resetSchedule()
      }),
    ]
    return () => cleanups.forEach(c => c())
  }, [onMessage, showToast, resetSchedule, send])

  const handleToggleMemory = (enabled: boolean) => {
    send('memory_mode_set', { enabled })
  }

  const handleProcessMemory = () => {
    confirm({
      title: t('settings:memory.processConfirmTitle'),
      message: t('settings:memory.processConfirmMessage'),
      confirmText: t('settings:memory.processConfirmButton'),
      variant: 'default',
    }, () => {
      setIsProcessing(true)
      send('memory_process_trigger')
    })
  }

  const handleStopMemory = () => {
    setIsStopping(true)
    send('memory_process_stop')
  }

  // ── Threshold slider: drag the picker to set the minimum-events gate ──
  const setThresholdFromPointer = (clientX: number) => {
    const el = gateBarRef.current
    if (!el) return
    const rect = el.getBoundingClientRect()
    const x = clientX - gateGrabOffsetRef.current
    const pct = rect.width > 0 ? (x - rect.left) / rect.width : 0
    setThreshold(Math.round(Math.min(1, Math.max(0, pct)) * thresholdMax))
  }
  const onGatePointerDown = (e: RPointerEvent<HTMLDivElement>) => {
    if (!memoryEnabled) return
    gateDraggingRef.current = true
    e.currentTarget.setPointerCapture(e.pointerId)
    const thumb = gateThumbRef.current
    if (thumb && thumb.contains(e.target as Node)) {
      const r = thumb.getBoundingClientRect()
      gateGrabOffsetRef.current = e.clientX - (r.left + r.width / 2)
    } else {
      gateGrabOffsetRef.current = 0
    }
    setThresholdFromPointer(e.clientX)
  }
  const onGatePointerMove = (e: RPointerEvent<HTMLDivElement>) => {
    if (!gateDraggingRef.current) return
    setThresholdFromPointer(e.clientX)
  }
  const onGatePointerUp = (e: RPointerEvent<HTMLDivElement>) => {
    gateDraggingRef.current = false
    if (e.currentTarget.hasPointerCapture(e.pointerId)) {
      e.currentTarget.releasePointerCapture(e.pointerId)
    }
  }
  const onGateKeyDown = (e: RKeyboardEvent<HTMLDivElement>) => {
    if (!memoryEnabled) return
    if (e.key === 'ArrowLeft' || e.key === 'ArrowDown') {
      e.preventDefault()
      setThreshold(Math.max(0, threshold - 1))
    } else if (e.key === 'ArrowRight' || e.key === 'ArrowUp') {
      e.preventDefault()
      setThreshold(Math.min(thresholdMax, threshold + 1))
    }
  }

  // Auto-save the daily time / threshold while they're edited (debounced).
  // A clean draft is the saved value, so loads and remote changes aren't
  // echoed back.
  useEffect(() => {
    if (!schedule.isDirty) return
    window.clearTimeout(saveTimerRef.current)
    saveTimerRef.current = window.setTimeout(() => {
      const [h, m] = autoTime.split(':').map(n => parseInt(n, 10) || 0)
      savingScheduleRef.current = { time: autoTime, threshold }
      send('memory_schedule_set', { hour: h, minute: m, threshold })
    }, 500)
    return () => window.clearTimeout(saveTimerRef.current)
  }, [autoTime, threshold, schedule.isDirty, send])

  // Keep the live "events waiting" count current while the panel is open.
  // The count grows as the agent works and nothing announces it, so this
  // stays a poll (the schedule itself is refreshed by resource changes).
  useEffect(() => {
    if (!isConnected) return
    const id = window.setInterval(() => send('memory_schedule_get'), 4000)
    return () => window.clearInterval(id)
  }, [isConnected, send])

  // ── Gate status: is the next scheduled run going to fire? ──
  // Threshold 0 means "no minimum": the run fires whenever anything is
  // pending. Otherwise the daily run is skipped until the waiting-event
  // count reaches the threshold.
  const gateReached = threshold === 0 ? unprocessed > 0 : unprocessed >= threshold
  const [dailyHour, dailyMinute] = autoTime.split(':').map(n => parseInt(n, 10) || 0)
  const dailyClock = (() => {
    const clockDate = new Date()
    clockDate.setHours(dailyHour, dailyMinute, 0, 0)
    return formatTime(clockDate)
  })()
  const nextRunPhrase = (() => {
    const now = new Date()
    const beforeToday = now.getHours() < dailyHour
      || (now.getHours() === dailyHour && now.getMinutes() < dailyMinute)
    return beforeToday
      ? t('settings:memory.nextRunToday', { time: dailyClock })
      : t('settings:memory.nextRunTomorrow', { time: dailyClock })
  })()
  const gateStatus = gateReached
    ? t('settings:memory.gateReady', { when: nextRunPhrase })
    : threshold === 0
      ? t('settings:memory.gateNoEvents')
      : t('settings:memory.eventsNeeded', { count: threshold - unprocessed })
  const events = t('settings:memory.unprocessedEvents', { count: unprocessed })
  const readout = threshold === 0
    ? t('settings:memory.readoutNoMin', { events })
    : t('settings:memory.readoutWithMin', { events, threshold: formatNumber(threshold) })

  const handleResetMemory = () => {
    confirm({
      title: t('settings:memory.resetConfirmTitle'),
      message: t('settings:memory.resetConfirmMessage'),
      confirmText: t('common:actions.reset'),
      variant: 'danger',
    }, () => {
      setIsResetting(true)
      send('memory_reset')
    })
  }

  return (
    <SettingsPanel title={t('settings:nav.memory')}>
      <SettingsSection title={t('settings:memory.sections.general')}>
        <SettingsRow label={t('settings:memory.enableLabel')} tip={t('settings:memory.enableDesc')}>
          <SettingsToggle
            checked={memoryEnabled}
            onChange={handleToggleMemory}
            disabled={isLoadingMode}
            label={t('settings:memory.enableLabel')}
          />
        </SettingsRow>
      </SettingsSection>

      <SettingsSection title={t('settings:memory.processingTitle')} tip={t('settings:memory.processingDesc')}>
        {!hasLoadedSchedule ? (
          <SettingsEmpty>
            <span className={memoryStyles.loading}>
              <Loader2 size={14} className={styles.spinning} />
              {t('settings:memory.loadingSchedule')}
            </span>
          </SettingsEmpty>
        ) : (
          <>
            <MemoryRunStatus
              run={run}
              lastRun={lastRun}
              memoryEnabled={memoryEnabled}
              unprocessed={unprocessed}
              threshold={threshold}
              nextRunWhen={nextRunPhrase}
              dailyClock={dailyClock}
              starting={isProcessing}
              stopping={isStopping}
              onProcess={handleProcessMemory}
              onStop={handleStopMemory}
            />
            <SettingsRow label={t('settings:memory.dailyTime')} muted={!memoryEnabled}>
              {schedule.remoteChanged && <RemoteChangeHint onLoadLatest={schedule.acceptRemote} />}
              <SettingsInput
                type="time"
                value={autoTime}
                onChange={e => setAutoTime(e.target.value)}
                disabled={!memoryEnabled}
                aria-label={t('settings:memory.dailyTime')}
              />
            </SettingsRow>
          </>
        )}
      </SettingsSection>

      {hasLoadedSchedule && <MemoryLastRun lastRun={lastRun} />}

      {hasLoadedSchedule && (
        <SettingsSection
          title={t('settings:memory.minEvents')}
          tip={gateStatus}
          actions={<span className={layout.meta}>{readout}</span>}
        >
          <SettingsBlock>
            <div
              ref={gateBarRef}
              className={`${memoryStyles.track} ${!memoryEnabled ? memoryStyles.trackDisabled : ''}`}
              role="slider"
              aria-label={t('settings:memory.minEvents')}
              aria-valuemin={0}
              aria-valuemax={thresholdMax}
              aria-valuenow={threshold}
              tabIndex={memoryEnabled ? 0 : -1}
              onPointerDown={onGatePointerDown}
              onPointerMove={onGatePointerMove}
              onPointerUp={onGatePointerUp}
              onKeyDown={onGateKeyDown}
            >
              <div
                className={memoryStyles.fill}
                style={{ width: `${Math.min(100, (unprocessed / thresholdMax) * 100)}%` }}
              />
              <div
                ref={gateThumbRef}
                className={memoryStyles.thumb}
                style={{ left: `${(threshold / thresholdMax) * 100}%` }}
              >
                <svg className={memoryStyles.tag} width="14" height="16" viewBox="0 0 14 16" aria-hidden="true">
                  <path d="M3 0H11A3 3 0 0 1 14 3V10L7 16L0 10V3A3 3 0 0 1 3 0Z" />
                </svg>
                <div className={memoryStyles.line} />
              </div>
            </div>
          </SettingsBlock>
        </SettingsSection>
      )}

      <SettingsSection title={t('settings:memory.sections.data')}>
        <SettingsRow label={t('settings:memory.resetTitle')} tip={t('settings:memory.resetDesc')}>
          <Button
            variant="danger"
            onClick={handleResetMemory}
            disabled={isResetting}
            icon={isResetting ? <Loader2 size={14} className={styles.spinning} /> : <RotateCcw size={14} />}
          >
            {isResetting ? t('settings:memory.resetting') : t('common:actions.reset')}
          </Button>
        </SettingsRow>
      </SettingsSection>

      <ConfirmModal {...confirmModalProps} />
    </SettingsPanel>
  )
}
