import React, { useState, useEffect } from 'react'
import {
  Loader2,
  Plus,
  Edit2,
  Trash2,
  RotateCcw,
  X,
} from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Button, ConfirmModal, IconButton } from '../../components/ui'
import { useConfirmModal, usePersistedState, useServerDraft } from '../../hooks'
import i18n from '../../i18n/config'
import { formatNumber, formatDateTime } from '../../i18n/format'
import styles from './SettingsPage.module.css'
import tabStyles from './ProactiveSettings.module.css'
import {
  SettingsPanel,
  SettingsSection,
  SettingsRow,
  SettingsBlock,
  SettingsField,
  SettingsEmpty,
  SettingsToggle,
  SettingsSelect,
  SettingsInput,
  settingsLayoutStyles as layout,
} from './SettingsLayout'
import { useSettingsWebSocket } from './useSettingsWebSocket'
import { RemoteChangeHint } from './RemoteChangeHint'
import { useToast } from '../../contexts/ToastContext'
import { RESOURCES, useResource } from '../../store/resources'
import { useAppDispatch, useAppSelector } from '../../store/hooks'
import {
  setCronJobEnabled,
  type CronJob,
  type ProactiveSchedule,
} from '../../store/slices/proactiveSettingsSlice'
import {
  selectSchedulerEnabled,
  selectSchedules,
  selectCronJobs,
  selectProactiveHasLoadedMode,
  selectProactiveHasLoadedConfig,
  selectCronJobsLoaded,
  selectProactiveSchedule,
  selectHeartbeatOptions,
  selectHeartbeatChecklist,
} from '../../store/selectors/proactiveSettings'
import { UI_STATE } from '../../store/uiState'

// Types come from the slice now.

const DEFAULT_SCHEDULE: ProactiveSchedule = {
  heartbeatMinutes: 30,
  dayPlannerTime: '07:00',
  weekPlannerDay: 'sunday',
  weekPlannerTime: '17:00',
  monthPlannerDay: 1,
  monthPlannerTime: '08:00',
}

const WEEKDAYS = ['monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday'] as const
const MONTH_DAYS = Array.from({ length: 31 }, (_, i) => i + 1)

// What this tab's auto-save sent, per control.
interface SentTiming {
  heartbeat?: number
  day?: string
  week?: { day: string; time: string }
  month?: { day: number; time: string }
}

const sameValue = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b)

type PlannerId = 'day-planner' | 'week-planner' | 'month-planner'
type ScheduleId = 'heartbeat' | PlannerId

const clockParts = (time: string) => time.split(':').map(n => parseInt(n, 10) || 0)

// Heartbeat interval option label ("Every 30 minutes", "Every 2 hours").
function formatInterval(minutes: number): string {
  return minutes < 60
    ? i18n.t('settings:proactive.heartbeat.everyMinutes', { count: minutes })
    : i18n.t('settings:proactive.heartbeat.everyHours', { count: minutes / 60 })
}

// Recurring task (cron job) row helpers
const FREQUENCY_ORDER = ['hourly', 'daily', 'weekly', 'monthly'] as const
const pad2 = (n: number) => String(n).padStart(2, '0')

// When a job runs within its frequency: ":15", "13:00", "Friday, 17:00",
// "Day 1, 09:00". Read as the scheduler does: no time is 00:00, no weekday
// Monday, no day the 1st.
function jobWhen(job: CronJob): string {
  const [h, m] = clockParts(job.time || '00:00')
  const time = `${pad2(h)}:${pad2(m)}`
  if (job.frequency === 'hourly') return `:${pad2(m)}`
  if (job.frequency === 'weekly') {
    const day = WEEKDAYS.find(d => d === job.day?.toLowerCase()) ?? 'monday'
    return i18n.t('settings:proactive.cronJobs.dayTime', { day: i18n.t(`settings:proactive.weekdays.${day}`), time })
  }
  if (job.frequency === 'monthly') {
    const day = i18n.t('settings:proactive.planners.monthDay', { day: formatNumber(Number(job.day) || 1) })
    return i18n.t('settings:proactive.cronJobs.dayTime', { day, time })
  }
  return time
}

// "Last run Nov 12, 13:00", or "Not run yet".
function jobLastRun(job: CronJob): string {
  if (!job.lastRun) return i18n.t('settings:proactive.cronJobs.neverRun')
  const date = formatDateTime(new Date(job.lastRun), {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    hourCycle: 'h23',
  })
  return i18n.t('settings:proactive.cronJobs.lastRun', { date })
}

// The chat a job runs in: "Main chat", or that chat's title.
function jobChat(job: CronJob): string {
  if (job.sessionId === 'main') return i18n.t('settings:proactive.cronJobs.mainChat')
  return job.sessionTitle || i18n.t('settings:proactive.cronJobs.untitledChat')
}

// Frequency first (hourly to monthly), then time of day, then name.
function compareJobs(a: CronJob, b: CronJob): number {
  const fa = FREQUENCY_ORDER.indexOf(a.frequency as typeof FREQUENCY_ORDER[number])
  const fb = FREQUENCY_ORDER.indexOf(b.frequency as typeof FREQUENCY_ORDER[number])
  return fa - fb
    || (a.time || '00:00').localeCompare(b.time || '00:00')
    || a.name.localeCompare(b.name)
}

// Priority level mappings
type PriorityLevel = 'high' | 'medium' | 'low'
const PRIORITY_VALUES: Record<PriorityLevel, number> = {
  high: 30,
  medium: 50,
  low: 70,
}

function getPriorityLevel(value: number): PriorityLevel {
  if (value <= 35) return 'high'
  if (value <= 55) return 'medium'
  return 'low'
}

// Cron Job Form Modal Component
interface CronJobFormModalProps {
  job: CronJob | null
  onClose: () => void
  onSave: (jobData: Partial<CronJob>) => void
}

interface CronJobForm {
  name: string
  frequency: string
  instruction: string
  enabled: boolean
  priorityLevel: PriorityLevel
  notifyBeforeRunning: boolean
  time: string
  day: string
}

function jobToForm(job: CronJob | null): CronJobForm {
  return {
    name: job?.name || '',
    frequency: job?.frequency || 'daily',
    instruction: job?.instruction || '',
    enabled: job?.enabled ?? true,
    priorityLevel: job ? getPriorityLevel(job.priority) : 'medium',
    notifyBeforeRunning: job ? job.permissionTier >= 1 : true,
    time: job?.time || '',
    day: job?.day || '',
  }
}

function CronJobFormModal({ job, onClose, onSave }: CronJobFormModalProps) {
  const { t } = useTranslation(['settings', 'common'])
  // Drafted over the live job, so an edit made elsewhere (another tab, the
  // agent) is flagged instead of silently lost on save.
  const form = useServerDraft(jobToForm(job))
  const { name, frequency, instruction, enabled, priorityLevel, notifyBeforeRunning, time, day } = form.value
  const setField = <K extends keyof CronJobForm>(key: K) => (value: CronJobForm[K]) =>
    form.set(prev => ({ ...prev, [key]: value }))
  const setName = setField('name')
  const setFrequency = setField('frequency')
  const setInstruction = setField('instruction')
  const setEnabled = setField('enabled')
  const setPriorityLevel = setField('priorityLevel')
  const setNotifyBeforeRunning = setField('notifyBeforeRunning')
  const setTime = setField('time')
  const setDay = setField('day')

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault()
    onSave({
      name,
      frequency,
      instruction,
      enabled,
      priority: PRIORITY_VALUES[priorityLevel],
      permissionTier: notifyBeforeRunning ? 1 : 0,
      time: time || undefined,
      day: day || undefined,
    })
  }

  return (
    <div className={styles.modalOverlay} onClick={onClose}>
      <div className={styles.modalContent} onClick={e => e.stopPropagation()}>
        <div className={styles.modalHeader}>
          <h3>{job ? t('settings:proactive.cronJobForm.editTitle') : t('settings:proactive.cronJobForm.addTitle')}</h3>
          <button className={styles.modalClose} onClick={onClose}>
            <X size={18} />
          </button>
        </div>
        <form onSubmit={handleSubmit}>
          <div className={`${styles.modalBody} ${layout.inModal}`}>
            <SettingsSection>
              <SettingsRow label={t('settings:proactive.cronJobForm.name')}>
                <SettingsInput
                  type="text"
                  aria-label={t('settings:proactive.cronJobForm.name')}
                  value={name}
                  onChange={e => setName(e.target.value)}
                  placeholder={t('settings:proactive.cronJobForm.namePlaceholder')}
                  required
                />
              </SettingsRow>
              <SettingsField
                label={t('settings:proactive.cronJobForm.instruction')}
                tip={t('settings:proactive.cronJobForm.instructionHint')}
              >
                <textarea
                  className={layout.textarea}
                  aria-label={t('settings:proactive.cronJobForm.instruction')}
                  value={instruction}
                  onChange={e => setInstruction(e.target.value)}
                  placeholder={t('settings:proactive.cronJobForm.instructionPlaceholder')}
                  rows={4}
                  required
                />
              </SettingsField>
            </SettingsSection>

            <SettingsSection title={t('settings:proactive.cronJobForm.schedule')}>
              <SettingsRow label={t('settings:proactive.cronJobForm.frequency')}>
                <SettingsSelect
                  aria-label={t('settings:proactive.cronJobForm.frequency')}
                  value={frequency}
                  onChange={e => setFrequency(e.target.value)}
                >
                  <option value="hourly">{t('settings:proactive.frequency.hourly')}</option>
                  <option value="daily">{t('settings:proactive.frequency.daily')}</option>
                  <option value="weekly">{t('settings:proactive.frequency.weekly')}</option>
                  <option value="monthly">{t('settings:proactive.frequency.monthly')}</option>
                </SettingsSelect>
              </SettingsRow>
              {frequency !== 'hourly' && (
                <SettingsRow label={t('settings:proactive.cronJobForm.time')}>
                  <SettingsInput
                    type="time"
                    aria-label={t('settings:proactive.cronJobForm.time')}
                    value={time}
                    onChange={e => setTime(e.target.value)}
                  />
                </SettingsRow>
              )}
              {frequency === 'weekly' && (
                <SettingsRow label={t('settings:proactive.cronJobForm.dayOfWeek')}>
                  <SettingsSelect
                    aria-label={t('settings:proactive.cronJobForm.dayOfWeek')}
                    value={day}
                    onChange={e => setDay(e.target.value)}
                  >
                    <option value="">{t('settings:proactive.cronJobForm.selectDay')}</option>
                    {WEEKDAYS.map(d => (
                      <option key={d} value={d}>{t(`settings:proactive.weekdays.${d}`)}</option>
                    ))}
                  </SettingsSelect>
                </SettingsRow>
              )}
            </SettingsSection>

            <SettingsSection title={t('settings:proactive.cronJobForm.options')}>
              <SettingsRow label={t('settings:proactive.cronJobForm.priority')}>
                <SettingsSelect
                  aria-label={t('settings:proactive.cronJobForm.priority')}
                  value={priorityLevel}
                  onChange={e => setPriorityLevel(e.target.value as PriorityLevel)}
                >
                  <option value="high">{t('settings:proactive.priority.high')}</option>
                  <option value="medium">{t('settings:proactive.priority.medium')}</option>
                  <option value="low">{t('settings:proactive.priority.low')}</option>
                </SettingsSelect>
              </SettingsRow>
              <SettingsRow
                label={t('settings:proactive.cronJobForm.notifyLabel')}
                tip={t('settings:proactive.cronJobForm.notifyDesc')}
              >
                <SettingsToggle
                  label={t('settings:proactive.cronJobForm.notifyLabel')}
                  checked={notifyBeforeRunning}
                  onChange={setNotifyBeforeRunning}
                />
              </SettingsRow>
              <SettingsRow label={t('settings:proactive.cronJobForm.enabledLabel')}>
                <SettingsToggle
                  label={t('settings:proactive.cronJobForm.enabledLabel')}
                  checked={enabled}
                  onChange={setEnabled}
                />
              </SettingsRow>
            </SettingsSection>
          </div>

          <div className={styles.modalFooter}>
            {form.remoteChanged && <RemoteChangeHint onLoadLatest={form.acceptRemote} />}
            <Button variant="secondary" type="button" onClick={onClose}>
              {t('common:actions.cancel')}
            </Button>
            <Button variant="primary" type="submit">
              {job ? t('common:actions.saveChanges') : t('settings:proactive.cronJobs.add')}
            </Button>
          </div>
        </form>
      </div>
    </div>
  )
}

export function ProactiveSettings() {
  const { t } = useTranslation(['settings', 'common'])
  const { send, onMessage } = useSettingsWebSocket()
  const dispatch = useAppDispatch()
  const { showToast } = useToast()

  // Slice-backed
  const schedulerEnabled = useAppSelector(selectSchedulerEnabled)
  const schedules = useAppSelector(selectSchedules)
  const cronJobs = useAppSelector(selectCronJobs)
  const hasLoadedMode = useAppSelector(selectProactiveHasLoadedMode)
  const hasLoadedConfig = useAppSelector(selectProactiveHasLoadedConfig)
  const hasLoadedJobs = useAppSelector(selectCronJobsLoaded)
  const isLoadingScheduler = !hasLoadedMode || !hasLoadedConfig
  const isLoadingJobs = !hasLoadedJobs

  // The slice caches mode, schedules and cronJobs; ResourceSync fetches them when
  // unloaded or stale and refetches them whenever they change (any tab, a reset).
  useResource(RESOURCES.proactiveMode)
  useResource(RESOURCES.schedulerConfig)
  useResource(RESOURCES.cronJobs)
  useResource(RESOURCES.proactiveSchedule)
  useResource(RESOURCES.heartbeatChecklist)

  // The Heartbeat checklist: a draft over PROACTIVE.md's "Heartbeat" section,
  // saved when the box loses focus (typing never round-trips mid-line).
  const savedChecklist = useAppSelector(selectHeartbeatChecklist)
  const hasLoadedChecklist = savedChecklist !== null
  const checklistDraft = useServerDraft(savedChecklist ?? '')
  const resetChecklist = checklistDraft.reset
  const sentChecklistRef = React.useRef<string | null>(null)
  const checklistValueRef = React.useRef(checklistDraft.value)
  checklistValueRef.current = checklistDraft.value
  const saveChecklist = () => {
    if (!checklistDraft.isDirty) return
    sentChecklistRef.current = checklistDraft.value
    send('heartbeat_checklist_set', { checklist: checklistDraft.value })
  }

  // Heartbeat interval + planner schedules: one draft per control over the
  // saved values, so a change made elsewhere shows up here unless that
  // control is mid-edit. Auto-saved while edited, like Settings → Memory's
  // daily time.
  const savedTiming = useAppSelector(selectProactiveSchedule)
  const heartbeatOptions = useAppSelector(selectHeartbeatOptions)
  const hasLoadedTiming = savedTiming !== null
  const saved = savedTiming ?? DEFAULT_SCHEDULE
  const heartbeatDraft = useServerDraft(saved.heartbeatMinutes)
  const dayDraft = useServerDraft(saved.dayPlannerTime)
  const weekDraft = useServerDraft({ day: saved.weekPlannerDay, time: saved.weekPlannerTime })
  const monthDraft = useServerDraft({ day: saved.monthPlannerDay, time: saved.monthPlannerTime })
  const resetHeartbeat = heartbeatDraft.reset
  const resetDay = dayDraft.reset
  const resetWeek = weekDraft.reset
  const resetMonth = monthDraft.reset
  // What this tab's auto-save sent, until its reply arrives. A draft settles
  // only if it still holds that value (the user may have kept editing).
  const sentTimingRef = React.useRef<SentTiming | null>(null)
  const timingValueRef = React.useRef<SentTiming>({})
  timingValueRef.current = {
    heartbeat: heartbeatDraft.value,
    day: dayDraft.value,
    week: weekDraft.value,
    month: monthDraft.value,
  }
  const timingTimerRef = React.useRef<number | undefined>(undefined)

  // UI state (transient)
  const [showJobForm, setShowJobForm] = useState(false)
  const [editingJob, setEditingJob] = useState<CronJob | null>(null)
  // The form drafts over the live job; the snapshot stands in if it's removed.
  const liveEditingJob = editingJob ? cronJobs.find(x => x.id === editingJob.id) ?? editingJob : null
  const [isResettingJobs, setIsResettingJobs] = useState(false)
  // Set while this tab's add/update is in flight, so another tab's save
  // doesn't close this tab's form.
  const savingJobRef = React.useRef(false)

  // Confirm modal
  const { modalProps: confirmModalProps, confirm } = useConfirmModal()

  // Results of this view's own actions (close the form, clear the reset
  // spinner). List state is owned by proactiveSettingsSlice via the registry.
  useEffect(() => {
    const closeFormOnSaved = (data: unknown) => {
      if (!savingJobRef.current) return
      savingJobRef.current = false
      if ((data as { success: boolean }).success) {
        setShowJobForm(false)
        setEditingJob(null)
      }
    }
    const cleanups = [
      onMessage('cron_job_add', closeFormOnSaved),
      onMessage('cron_job_update', closeFormOnSaved),
      onMessage('cron_jobs_reset', () => setIsResettingJobs(false)),
      onMessage('heartbeat_checklist_set', (data: unknown) => {
        const sent = sentChecklistRef.current
        if (sent === null) return
        sentChecklistRef.current = null
        const d = data as { success: boolean; error?: string }
        if (!d.success) {
          showToast('error', d.error || t('settings:proactive.toast.checklistFailed'))
          return
        }
        if (checklistValueRef.current === sent) resetChecklist()
      }),
      onMessage('proactive_schedule_set', (data: unknown) => {
        const sent = sentTimingRef.current
        if (!sent) return
        sentTimingRef.current = null
        const d = data as { success: boolean; error?: string }
        if (!d.success) {
          showToast('error', d.error || t('settings:proactive.toast.scheduleFailed'))
          return
        }
        const current = timingValueRef.current
        if (sent.heartbeat !== undefined && current.heartbeat === sent.heartbeat) resetHeartbeat()
        if (sent.day !== undefined && current.day === sent.day) resetDay()
        if (sent.week !== undefined && sameValue(current.week, sent.week)) resetWeek()
        if (sent.month !== undefined && sameValue(current.month, sent.month)) resetMonth()
      }),
    ]
    return () => cleanups.forEach(c => c())
  }, [onMessage, showToast, t, resetHeartbeat, resetDay, resetWeek, resetMonth, resetChecklist])

  // Auto-save the heartbeat interval / planner schedules while edited
  // (debounced). Clean drafts are the saved values, so loads and remote
  // changes aren't echoed back; only the edited controls are sent.
  const anyTimingDirty = heartbeatDraft.isDirty || dayDraft.isDirty || weekDraft.isDirty || monthDraft.isDirty
  useEffect(() => {
    if (!anyTimingDirty) return
    window.clearTimeout(timingTimerRef.current)
    timingTimerRef.current = window.setTimeout(() => {
      const update: Record<string, number | string> = {}
      const sent: SentTiming = {}
      if (heartbeatDraft.isDirty) {
        update.heartbeatMinutes = heartbeatDraft.value
        sent.heartbeat = heartbeatDraft.value
      }
      if (dayDraft.isDirty && dayDraft.value) {
        const [h, m] = clockParts(dayDraft.value)
        update.dayPlannerHour = h
        update.dayPlannerMinute = m
        sent.day = dayDraft.value
      }
      if (weekDraft.isDirty && weekDraft.value.time) {
        const [h, m] = clockParts(weekDraft.value.time)
        update.weekPlannerDay = weekDraft.value.day
        update.weekPlannerHour = h
        update.weekPlannerMinute = m
        sent.week = weekDraft.value
      }
      if (monthDraft.isDirty && monthDraft.value.time) {
        const [h, m] = clockParts(monthDraft.value.time)
        update.monthPlannerDay = monthDraft.value.day
        update.monthPlannerHour = h
        update.monthPlannerMinute = m
        sent.month = monthDraft.value
      }
      if (Object.keys(update).length === 0) return
      sentTimingRef.current = sent
      send('proactive_schedule_set', update)
    }, 500)
    return () => window.clearTimeout(timingTimerRef.current)
  }, [
    anyTimingDirty,
    heartbeatDraft.isDirty, heartbeatDraft.value,
    dayDraft.isDirty, dayDraft.value,
    weekDraft.isDirty, weekDraft.value,
    monthDraft.isDirty, monthDraft.value,
    send,
  ])

  const getSchedule = (id: string) => schedules.find(s => s.id === id)

  const handleToggleScheduler = (enabled: boolean) => {
    send('proactive_mode_set', { enabled })
  }

  const handleToggleSchedule = (scheduleId: ScheduleId, enabled: boolean) => {
    send('scheduler_config_update', {
      updates: { schedules: [{ id: scheduleId, enabled }] }
    })
  }

  const handleAddJob = () => {
    setEditingJob(null)
    setShowJobForm(true)
  }

  const handleEditJob = (job: CronJob) => {
    setEditingJob(job)
    setShowJobForm(true)
  }

  const handleToggleJob = (jobId: string, enabled: boolean) => {
    send('cron_job_update', { jobId, updates: { enabled } })
    dispatch(setCronJobEnabled({ jobId, enabled }))
  }

  // A job whose chat was deleted keeps everything but runs in main from now.
  const handleMoveJobToMain = (jobId: string) => {
    send('cron_job_update', { jobId, updates: { sessionId: 'main' } })
  }

  const handleDeleteJob = (jobId: string) => {
    confirm({
      title: t('settings:proactive.cronJobs.deleteTitle'),
      message: t('settings:proactive.cronJobs.deleteMessage'),
      confirmText: t('common:actions.delete'),
      variant: 'danger',
    }, () => {
      send('cron_job_remove', { jobId })
    })
  }

  const handleResetJobs = () => {
    confirm({
      title: t('settings:proactive.reset.confirmTitle'),
      message: t('settings:proactive.reset.confirmMessage'),
      confirmText: t('common:actions.reset'),
      variant: 'danger',
    }, () => {
      setIsResettingJobs(true)
      send('cron_jobs_reset')
    })
  }

  // Search state for proactive cronJobs
  const [jobSearchQuery, setJobSearchQuery] = usePersistedState(UI_STATE.settings.cronJobSearch)

  const filteredJobs = jobSearchQuery
    ? cronJobs.filter(t =>
        t.name.toLowerCase().includes(jobSearchQuery.toLowerCase()) ||
        t.instruction.toLowerCase().includes(jobSearchQuery.toLowerCase())
      )
    : cronJobs

  // Every known frequency, hourly to monthly, then by time of day.
  const listedJobs = filteredJobs
    .filter(job => (FREQUENCY_ORDER as readonly string[]).includes(job.frequency))
    .sort(compareJobs)

  // "Daily · 09:00": the schedule, shown muted beside the task's controls.
  const jobSchedule = (job: CronJob) =>
    `${t(`settings:proactive.frequency.${job.frequency as typeof FREQUENCY_ORDER[number]}`)} · ${jobWhen(job)}`

  // The task's details stay one hover away: its instruction, its chat, its runs.
  const jobTip = (job: CronJob): string[] => [
    job.instruction,
    ...(job.available ? [t('settings:proactive.cronJobs.runsIn', { chat: jobChat(job) })] : []),
    job.runCount > 0
      ? `${jobLastRun(job)} · ${t('settings:proactive.cronJobs.runs', { count: job.runCount })}`
      : jobLastRun(job),
  ]

  const sectionTip = (section: 'cronJobs' | 'heartbeat' | 'planners') => [
    t(`settings:proactive.${section}.tip.line1`),
    t(`settings:proactive.${section}.tip.line2`),
    t(`settings:proactive.${section}.tip.line3`),
  ]

  const plannerRows: { id: PlannerId; label: string }[] = [
    { id: 'day-planner', label: t('settings:proactive.planners.dayLabel') },
    { id: 'week-planner', label: t('settings:proactive.planners.weekLabel') },
    { id: 'month-planner', label: t('settings:proactive.planners.monthLabel') },
  ]

  // A planner row's controls: its day (weekly, monthly), its time, and its
  // out-of-date hint.
  const plannerControls = (id: PlannerId, label: string, disabled: boolean) => {
    const runsOnLabel = `${label}: ${t('settings:proactive.planners.runsOn')}`
    const timeLabel = `${label}: ${t('settings:proactive.planners.time')}`
    if (id === 'day-planner') {
      return (
        <>
          {dayDraft.remoteChanged && <RemoteChangeHint onLoadLatest={dayDraft.acceptRemote} />}
          <SettingsInput type="time" aria-label={timeLabel} value={dayDraft.value} onChange={e => dayDraft.set(e.target.value)} disabled={disabled} />
        </>
      )
    }
    if (id === 'week-planner') {
      return (
        <>
          {weekDraft.remoteChanged && <RemoteChangeHint onLoadLatest={weekDraft.acceptRemote} />}
          <SettingsSelect aria-label={runsOnLabel} value={weekDraft.value.day} onChange={e => weekDraft.set(v => ({ ...v, day: e.target.value }))} disabled={disabled}>
            {WEEKDAYS.map(day => <option key={day} value={day}>{t(`settings:proactive.weekdays.${day}`)}</option>)}
          </SettingsSelect>
          <SettingsInput type="time" aria-label={timeLabel} value={weekDraft.value.time} onChange={e => weekDraft.set(v => ({ ...v, time: e.target.value }))} disabled={disabled} />
        </>
      )
    }
    return (
      <>
        {monthDraft.remoteChanged && <RemoteChangeHint onLoadLatest={monthDraft.acceptRemote} />}
        <SettingsSelect aria-label={runsOnLabel} title={t('settings:proactive.planners.monthDayHint')} value={monthDraft.value.day} onChange={e => monthDraft.set(v => ({ ...v, day: Number(e.target.value) }))} disabled={disabled}>
          {MONTH_DAYS.map(day => <option key={day} value={day}>{t('settings:proactive.planners.monthDay', { day: formatNumber(day) })}</option>)}
        </SettingsSelect>
        <SettingsInput type="time" aria-label={timeLabel} value={monthDraft.value.time} onChange={e => monthDraft.set(v => ({ ...v, time: e.target.value }))} disabled={disabled} />
      </>
    )
  }

  const heartbeatEnabled = getSchedule('heartbeat')?.enabled ?? false
  const checklistEmpty = !checklistDraft.value.trim()

  return (
    <SettingsPanel title={t('settings:nav.proactive')}>
      {/* Master toggle: the one switch for recurring tasks, heartbeat and planners */}
      <SettingsSection>
        <SettingsRow label={t('settings:proactive.enableLabel')}>
          <SettingsToggle
            label={t('settings:proactive.enableLabel')}
            checked={schedulerEnabled}
            onChange={handleToggleScheduler}
            disabled={isLoadingScheduler}
          />
        </SettingsRow>
      </SettingsSection>

      {/* Everything below runs only while proactive mode is on */}
      <div className={schedulerEnabled ? undefined : tabStyles.off}>
        <SettingsSection
          title={t('settings:proactive.cronJobs.title')}
          tip={sectionTip('cronJobs')}
          actions={
            <Button variant="secondary" onClick={handleAddJob} icon={<Plus size={14} />} disabled={!schedulerEnabled}>
              {t('settings:proactive.cronJobs.add')}
            </Button>
          }
        >
          {cronJobs.length > 0 && (
            <SettingsBlock>
              <SettingsInput
                wide
                type="search"
                aria-label={t('settings:proactive.cronJobs.search')}
                placeholder={t('settings:proactive.cronJobs.search')}
                value={jobSearchQuery}
                onChange={(e) => setJobSearchQuery(e.target.value)}
              />
            </SettingsBlock>
          )}
          {isLoadingJobs ? (
            <SettingsEmpty>{t('settings:proactive.cronJobs.loading')}</SettingsEmpty>
          ) : listedJobs.length === 0 ? (
            <SettingsEmpty>{t('settings:proactive.cronJobs.empty')}</SettingsEmpty>
          ) : (
            listedJobs.map(job => (
              <SettingsRow
                key={job.id}
                label={job.name}
                tip={jobTip(job)}
                warning={job.available ? undefined : t('settings:proactive.cronJobs.unavailable')}
                muted={!job.enabled || !job.available}
              >
                {job.available ? (
                  <span className={layout.meta}>{jobSchedule(job)}</span>
                ) : (
                  <Button variant="secondary" onClick={() => handleMoveJobToMain(job.id)}>
                    {t('settings:proactive.cronJobs.moveToMain')}
                  </Button>
                )}
                <IconButton
                  icon={<Edit2 size={16} />}
                  tooltip={t('common:actions.edit')}
                  aria-label={`${t('common:actions.edit')}: ${job.name}`}
                  onClick={() => handleEditJob(job)}
                />
                <IconButton
                  icon={<Trash2 size={16} />}
                  tooltip={t('common:actions.delete')}
                  aria-label={`${t('common:actions.delete')}: ${job.name}`}
                  onClick={() => handleDeleteJob(job.id)}
                />
                <SettingsToggle
                  label={job.name}
                  checked={job.enabled}
                  onChange={(checked) => handleToggleJob(job.id, checked)}
                />
              </SettingsRow>
            ))
          )}
        </SettingsSection>

        {/* Heartbeat: on every tick the agent reads the checklist below */}
        {hasLoadedTiming && hasLoadedChecklist && (
          <>
            <SettingsSection title={t('settings:proactive.heartbeat.title')} tip={sectionTip('heartbeat')}>
              <SettingsRow
                label={t('settings:proactive.heartbeat.label')}
                warning={heartbeatEnabled && checklistEmpty ? t('settings:proactive.heartbeat.idle') : undefined}
              >
                <SettingsToggle
                  label={t('settings:proactive.heartbeat.label')}
                  checked={heartbeatEnabled}
                  onChange={(checked) => handleToggleSchedule('heartbeat', checked)}
                  disabled={isLoadingScheduler || !schedulerEnabled}
                />
              </SettingsRow>
              <SettingsRow label={t('settings:proactive.heartbeat.interval')}>
                {heartbeatDraft.remoteChanged && <RemoteChangeHint onLoadLatest={heartbeatDraft.acceptRemote} />}
                <SettingsSelect
                  aria-label={t('settings:proactive.heartbeat.interval')}
                  value={heartbeatDraft.value}
                  onChange={e => heartbeatDraft.set(Number(e.target.value))}
                  disabled={!schedulerEnabled || !heartbeatEnabled}
                >
                  {heartbeatOptions.map(minutes => (
                    <option key={minutes} value={minutes}>{formatInterval(minutes)}</option>
                  ))}
                </SettingsSelect>
              </SettingsRow>
            </SettingsSection>

            <SettingsSection
              title={t('settings:proactive.heartbeat.checklistLabel')}
              tip={t('settings:proactive.heartbeat.checklistHint')}
            >
              <SettingsBlock>
                <textarea
                  className={layout.textarea}
                  aria-label={t('settings:proactive.heartbeat.checklistLabel')}
                  rows={5}
                  placeholder={t('settings:proactive.heartbeat.checklistPlaceholder')}
                  value={checklistDraft.value}
                  onChange={e => checklistDraft.set(e.target.value)}
                  onBlur={saveChecklist}
                  disabled={!schedulerEnabled}
                />
                {checklistDraft.remoteChanged && <RemoteChangeHint onLoadLatest={checklistDraft.acceptRemote} />}
              </SettingsBlock>
            </SettingsSection>
          </>
        )}

        {/* Planners: one row each (name, day, time, on/off) */}
        {hasLoadedTiming && (
          <SettingsSection title={t('settings:proactive.plannersTitle')} tip={sectionTip('planners')}>
            {plannerRows.map(item => {
              const enabled = getSchedule(item.id)?.enabled ?? false
              return (
                <SettingsRow key={item.id} label={item.label} muted={!enabled}>
                  {plannerControls(item.id, item.label, !schedulerEnabled || !enabled)}
                  <SettingsToggle
                    label={item.label}
                    checked={enabled}
                    onChange={(checked) => handleToggleSchedule(item.id, checked)}
                    disabled={isLoadingScheduler || !schedulerEnabled}
                  />
                </SettingsRow>
              )
            })}
          </SettingsSection>
        )}
      </div>

      {/* Reset to default: restores PROACTIVE.md from the template */}
      <SettingsSection>
        <SettingsRow
          label={t('settings:proactive.reset.title')}
          tip={[t('settings:proactive.reset.desc'), t('settings:proactive.reset.tip.line2')]}
        >
          <Button
            variant="danger"
            onClick={handleResetJobs}
            disabled={isResettingJobs}
            icon={isResettingJobs ? <Loader2 size={14} className={styles.spinning} /> : <RotateCcw size={14} />}
          >
            {isResettingJobs ? t('settings:proactive.reset.resetting') : t('common:actions.reset')}
          </Button>
        </SettingsRow>
      </SettingsSection>

      {/* Cron Job Form Modal */}
      {showJobForm && (
        <CronJobFormModal
          job={liveEditingJob}
          onClose={() => {
            setShowJobForm(false)
            setEditingJob(null)
          }}
          onSave={(jobData) => {
            savingJobRef.current = true
            if (editingJob) {
              send('cron_job_update', { jobId: editingJob.id, updates: jobData })
            } else {
              send('cron_job_add', { job: jobData })
            }
          }}
        />
      )}

      {/* Confirm Modal */}
      <ConfirmModal {...confirmModalProps} />
    </SettingsPanel>
  )
}
