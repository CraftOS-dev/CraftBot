import { Fragment, useEffect, useState, type KeyboardEvent, type ReactNode } from 'react'
import {
  AlertTriangle,
  CheckCircle2,
  Info,
  Loader2,
  Plus,
  RefreshCw,
  RotateCcw,
  Shield,
  ShieldCheck,
  ShieldPlus,
  Wrench,
  X,
  XCircle,
} from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Button, ConfirmModal, InfoTip } from '../../components/ui'
import { useConfirmModal } from '../../hooks'
import i18n from '../../i18n/config'
import { RESOURCES, useResource } from '../../store/resources'
import { useAppSelector } from '../../store/hooks'
import type {
  SecurityCheck,
  SecurityEffect,
  SecurityLevel,
  SecurityPolicy,
  SecuritySettingKey,
} from '../../store/slices/securitySlice'
import styles from './SettingsPage.module.css'
import sec from './SecuritySettings.module.css'
import {
  SettingsBlock,
  SettingsEmpty,
  SettingsPanel,
  SettingsRow,
  SettingsSection,
  SettingsSelect,
  SettingsToggle,
  settingsLayoutStyles as layout,
} from './SettingsLayout'
import { useSettingsWebSocket } from './useSettingsWebSocket'

const LEVELS: SecurityLevel[] = ['standard', 'enhanced', 'strict']
const LEVEL_RANK: Record<SecurityLevel, number> = { standard: 0, enhanced: 1, strict: 2 }
const LEVEL_ICONS = { standard: Shield, enhanced: ShieldCheck, strict: ShieldPlus } as const

/** "Ask before" options, in the order the page lists them. */
const EFFECTS: SecurityEffect[] = ['execute', 'write_files', 'send_external', 'change_agent', 'use_credentials']

/** Approval timeout choices in seconds (the backend accepts 10–3600). */
const TIMEOUT_OPTIONS = [30, 60, 120, 300, 600, 900, 1800, 3600]

/** Retention choices in days; 0 keeps everything. */
const RETENTION_OPTIONS = [0, 7, 14, 30, 90, 180, 365]

type ToggleKey =
  | 'limit_third_party_runs'
  | 'check_commands'
  | 'verify_mcp_servers'
  | 'check_mcp_packages'
  | 'scan_skills'
  | 'verify_downloads'
  | 'redact_tool_output'
  | 'strip_chat_tokens'
  | 'protect_secret_files'
  | 'protect_os_credentials'
  | 'guard_memory'
  | 'confine_writes'
  | 'network_guard'
  | 'allow_other_apps'
  | 'scrub_child_env'
  | 'log_prompts'

type ListKey = 'extra_protected_paths' | 'workspace_paths' | 'allowed_domains' | 'allowed_local_hosts' | 'email_allowed_senders'

/** Allow-lists: empty means everything is allowed, so the page says so. */
type AllowListKey = 'allowed_domains' | 'email_allowed_senders'
const isAllowList = (key: ListKey): key is AllowListKey =>
  key === 'allowed_domains' || key === 'email_allowed_senders'

// "30 seconds", "5 minutes", "1 hour".
function formatTimeout(seconds: number): string {
  if (seconds >= 3600 && seconds % 3600 === 0) {
    return i18n.t('settings:security.autoMode.hours', { count: seconds / 3600 })
  }
  if (seconds >= 60 && seconds % 60 === 0) {
    return i18n.t('settings:security.autoMode.minutes', { count: seconds / 60 })
  }
  return i18n.t('settings:security.autoMode.seconds', { count: seconds })
}

function formatRetention(days: number): string {
  return days === 0
    ? i18n.t('settings:security.fields.retention_days.forever')
    : i18n.t('settings:security.fields.retention_days.days', { count: days })
}

function withCurrent(options: number[], current: number): number[] {
  return options.includes(current) ? options : [...options, current].sort((a, b) => a - b)
}

type Send = (type: string, data?: Record<string, unknown>) => void
type OnMessage = (type: string, handler: (data: unknown) => void) => () => void

export function SecuritySettings() {
  const { t } = useTranslation(['settings', 'common'])
  const { send, onMessage } = useSettingsWebSocket()
  const { modalProps: confirmModalProps, confirm } = useConfirmModal()

  // Cached in securitySlice; ResourceSync refetches it whenever the settings
  // change (this tab, another window or the terminal).
  useResource(RESOURCES.securityState)
  const policy = useAppSelector(state => state.security.policy)
  const hasLoaded = useAppSelector(state => state.security.hasLoaded)
  const error = useAppSelector(state => state.security.error)

  // Each change sends just that setting; the reply updates every window.
  const update = <K extends SecuritySettingKey>(key: K, value: SecurityPolicy[K]) => {
    send('security_update', { changes: { [key]: value } })
  }

  const levelName = (level: SecurityLevel) => t(`settings:security.level.${level}.name`)

  // Raising security applies at once; lowering it asks first.
  const chooseLevel = (level: SecurityLevel) => {
    if (!policy || level === policy.level) return
    const apply = () => send('security_set_level', { level })
    if (LEVEL_RANK[level] >= LEVEL_RANK[policy.level]) {
      apply()
      return
    }
    confirm({
      title: t('settings:security.level.lowerTitle', { level: levelName(level) }),
      message: t('settings:security.level.lowerMessage', { from: levelName(policy.level) }),
      confirmText: t('settings:security.level.lowerConfirm', { level: levelName(level) }),
      variant: 'danger',
    }, apply)
  }

  if (!hasLoaded || !policy) {
    return (
      <SettingsPanel title={t('settings:security.title')}>
        <SettingsSection>
          <SettingsEmpty>{t('settings:security.loading')}</SettingsEmpty>
        </SettingsSection>
      </SettingsPanel>
    )
  }

  const toggleEffect = (effect: SecurityEffect, on: boolean) => {
    const current = policy.approval_effects.filter(e => e !== effect)
    update('approval_effects', (on ? [...current, effect] : current).sort())
  }

  const label = (key: ToggleKey | ListKey | 'retention_days') => t(`settings:security.fields.${key}.label`)

  const tip = (key: ToggleKey | 'allowed_local_hosts' | 'email_allowed_senders' | 'retention_days') =>
    t(`settings:security.fields.${key}.tip`)

  // A protection; a list that only applies while it is on shows under it.
  const toggleRow = (key: ToggleKey, list?: ListKey) => (
    <Fragment key={key}>
      <SettingsRow label={label(key)} tip={tip(key)}>
        <SettingsToggle label={label(key)} checked={policy[key]} onChange={on => update(key, on)} />
      </SettingsRow>
      {list && policy[key] && listField(list)}
    </Fragment>
  )

  const listField = (key: ListKey, about?: string) => (
    <SettingsBlock key={key}>
      <ListField
        label={label(key)}
        tip={about}
        nested={!about}
        placeholder={t(`settings:security.fields.${key}.placeholder`)}
        emptyText={isAllowList(key) ? t(`settings:security.fields.${key}.empty`) : undefined}
        items={policy[key]}
        onChange={items => update(key, items)}
      />
    </SettingsBlock>
  )

  const group = (id: 'files' | 'content' | 'network' | 'messages' | 'tools' | 'logs', rows: ReactNode) => (
    <SettingsSection title={t(`settings:security.groups.${id}`)}>{rows}</SettingsSection>
  )

  return (
    <SettingsPanel title={t('settings:security.title')}>
      {error && <div className={sec.error} role="alert">{error}</div>}

      {/* Level: presets over the settings below */}
      <section className={layout.section}>
        <div className={layout.sectionHeading}>
          <h3 className={layout.sectionTitle}>{t('settings:security.level.title')}</h3>
          {policy.customized && (
            <Button
              variant="ghost"
              size="sm"
              icon={<RotateCcw size={14} />}
              onClick={() => send('security_set_level', { level: policy.level })}
            >
              {t('settings:security.level.reset')}
            </Button>
          )}
        </div>
        <div className={sec.levelGrid} role="radiogroup" aria-label={t('settings:security.level.title')}>
          {LEVELS.map(level => {
            const active = policy.level === level
            const Icon = LEVEL_ICONS[level]
            return (
              <button
                key={level}
                type="button"
                role="radio"
                aria-checked={active}
                className={`${sec.levelCard} ${active ? sec.levelCardActive : ''}`}
                onClick={() => chooseLevel(level)}
              >
                <span className={sec.levelHead}>
                  <Icon size={16} className={sec.levelIcon} />
                  <span className={sec.levelName}>{levelName(level)}</span>
                  {active && policy.customized && (
                    <span className={sec.levelCustom}>{t('settings:security.level.custom')}</span>
                  )}
                </span>
                <span className={sec.levelDesc}>{t(`settings:security.level.${level}.desc`)}</span>
              </button>
            )
          })}
        </div>
      </section>

      {/* Auto mode; off, chosen actions wait for an approval card */}
      <SettingsSection>
        <SettingsRow label={t('settings:security.autoMode.label')} tip={t('settings:security.autoMode.desc')}>
          <SettingsToggle
            label={t('settings:security.autoMode.label')}
            checked={policy.auto_mode}
            onChange={on => update('auto_mode', on)}
          />
        </SettingsRow>
        {!policy.auto_mode && (
          <>
            <SettingsBlock>
              <div className={sec.askTitle}>{t('settings:security.autoMode.askTitle')}</div>
              <div className={sec.askGrid}>
                {EFFECTS.map(effect => (
                  <label key={effect} className={sec.check}>
                    <input
                      type="checkbox"
                      checked={policy.approval_effects.includes(effect)}
                      onChange={e => toggleEffect(effect, e.target.checked)}
                    />
                    <span>{t(`settings:security.effects.${effect}`)}</span>
                  </label>
                ))}
                <span className={sec.labelTip}>
                  <label className={sec.check}>
                    <input
                      type="checkbox"
                      checked={policy.ask_after_untrusted}
                      onChange={e => update('ask_after_untrusted', e.target.checked)}
                    />
                    <span>{t('settings:security.autoMode.askAfterUntrusted')}</span>
                  </label>
                  <InfoTip
                    label={t('settings:security.about', { name: t('settings:security.autoMode.askAfterUntrusted') })}
                    lines={[t('settings:security.autoMode.askAfterUntrustedTip')]}
                  />
                </span>
              </div>
            </SettingsBlock>
            <SettingsRow label={t('settings:security.autoMode.timeout')}>
              <SettingsSelect
                aria-label={t('settings:security.autoMode.timeout')}
                value={policy.approval_timeout_s}
                onChange={e => update('approval_timeout_s', Number(e.target.value))}
              >
                {withCurrent(TIMEOUT_OPTIONS, policy.approval_timeout_s).map(seconds => (
                  <option key={seconds} value={seconds}>{formatTimeout(seconds)}</option>
                ))}
              </SettingsSelect>
            </SettingsRow>
          </>
        )}
      </SettingsSection>

      {/* Each protection on its own */}
      {group('files', <>
        {toggleRow('protect_secret_files', 'extra_protected_paths')}
        {toggleRow('protect_os_credentials')}
        {toggleRow('confine_writes', 'workspace_paths')}
      </>)}
      {group('content', <>
        {toggleRow('redact_tool_output')}
        {toggleRow('strip_chat_tokens')}
        {toggleRow('guard_memory')}
      </>)}
      {group('network', <>
        {toggleRow('network_guard', 'allowed_domains')}
        {listField('allowed_local_hosts', tip('allowed_local_hosts'))}
        {toggleRow('allow_other_apps')}
      </>)}
      {group('messages', <>
        {toggleRow('limit_third_party_runs')}
        {listField('email_allowed_senders', tip('email_allowed_senders'))}
      </>)}
      {group('tools', <>
        {toggleRow('check_commands')}
        {toggleRow('scrub_child_env')}
        {toggleRow('verify_mcp_servers')}
        {toggleRow('check_mcp_packages')}
        {toggleRow('scan_skills')}
        {toggleRow('verify_downloads')}
      </>)}
      {group('logs', <>
        {toggleRow('log_prompts')}
        <SettingsRow label={label('retention_days')} tip={tip('retention_days')}>
          <SettingsSelect
            aria-label={label('retention_days')}
            value={policy.retention_days}
            onChange={e => update('retention_days', Number(e.target.value))}
          >
            {withCurrent(RETENTION_OPTIONS, policy.retention_days).map(days => (
              <option key={days} value={days}>{formatRetention(days)}</option>
            ))}
          </SettingsSelect>
        </SettingsRow>
      </>)}

      <SecurityCheckSection send={send} onMessage={onMessage} />

      <ConfirmModal {...confirmModalProps} />
    </SettingsPanel>
  )
}

// ── List setting ───────────────────────────────────────────────────

interface ListFieldProps {
  label: string
  tip?: string
  /** Belongs to the setting above it. */
  nested: boolean
  placeholder: string
  emptyText?: string
  items: string[]
  onChange: (items: string[]) => void
}

/** Paths, domains or addresses: entries as chips, then an add box. */
function ListField({ label, tip, nested, placeholder, emptyText, items, onChange }: ListFieldProps) {
  const { t } = useTranslation(['settings'])
  const [draft, setDraft] = useState('')
  const [duplicate, setDuplicate] = useState(false)

  const add = () => {
    const value = draft.trim()
    if (!value) return
    if (items.includes(value)) {
      setDuplicate(true)
      return
    }
    onChange([...items, value])
    setDraft('')
  }

  const onKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'Enter' && !e.nativeEvent.isComposing) {
      e.preventDefault()
      add()
    }
  }

  return (
    <div className={`${sec.list} ${nested ? sec.listNested : ''}`}>
      <div className={sec.row}>
        <span className={sec.labelTip}>
          <span className={nested ? sec.listLabel : sec.rowLabel}>{label}</span>
          {tip && <InfoTip label={t('settings:security.about', { name: label })} lines={[tip]} />}
        </span>
        {items.length === 0 && emptyText && <span className={sec.chipEmpty}>{emptyText}</span>}
      </div>
      <div className={sec.chips}>
        {items.map(item => (
          <span key={item} className={sec.chip} title={item}>
            <span className={sec.chipValue}>{item}</span>
            <button
              type="button"
              className={sec.chipRemove}
              aria-label={t('settings:security.list.remove', { item })}
              onClick={() => onChange(items.filter(i => i !== item))}
            >
              <X size={12} />
            </button>
          </span>
        ))}
      </div>
      <div className={sec.addRow}>
        <input
          type="text"
          value={draft}
          placeholder={placeholder}
          aria-label={label}
          onChange={e => {
            setDraft(e.target.value)
            setDuplicate(false)
          }}
          onKeyDown={onKeyDown}
        />
        <Button
          variant="secondary"
          size="sm"
          icon={<Plus size={14} />}
          onClick={add}
          disabled={!draft.trim()}
          aria-label={t('settings:security.list.add')}
        />
      </div>
      {duplicate && <span className={sec.formError}>{t('settings:security.list.duplicate')}</span>}
    </div>
  )
}

// ── Security check ─────────────────────────────────────────────────

const CHECK_ICONS = {
  ok: CheckCircle2,
  info: Info,
  warn: AlertTriangle,
  fail: XCircle,
} as const

function SecurityCheckSection({ send, onMessage }: { send: Send; onMessage: OnMessage }) {
  const { t } = useTranslation(['settings'])
  // Runs the check when the tab opens and again after any security change.
  useResource(RESOURCES.securityChecks)
  const checks = useAppSelector(state => state.security.checks)
  const hasLoaded = useAppSelector(state => state.security.hasLoadedChecks)
  // 'run' while "Run again" is in flight, else the fix being applied.
  const [busy, setBusy] = useState<string | null>(null)

  useEffect(() => onMessage('security_check', () => setBusy(null)), [onMessage])

  const runAgain = () => {
    setBusy('run')
    send('security_check_run')
  }

  const fix = (check: SecurityCheck) => {
    if (!check.fix_id) return
    setBusy(check.fix_id)
    send('security_check_fix', { id: check.fix_id })
  }

  return (
    <SettingsSection
      title={t('settings:security.check.title')}
      actions={
        <Button
          variant="ghost"
          size="sm"
          onClick={runAgain}
          disabled={busy !== null}
          icon={<RefreshCw size={14} className={busy === 'run' ? styles.spinning : undefined} />}
        >
          {busy === 'run' ? t('settings:security.check.running') : t('settings:security.check.runAgain')}
        </Button>
      }
    >
      {!hasLoaded ? (
        <SettingsEmpty>{t('settings:security.check.running')}</SettingsEmpty>
      ) : checks.length === 0 ? (
        <SettingsEmpty>{t('settings:security.check.empty')}</SettingsEmpty>
      ) : (
        <>
          {checks.map(check => {
            const status = check.status in CHECK_ICONS ? check.status : 'info'
            const Icon = CHECK_ICONS[status]
            // Passing checks speak for themselves; only problems say more.
            const showDetail = (status === 'warn' || status === 'fail') && check.detail
            return (
              <div key={check.id} className={sec.checkItem}>
                <Icon
                  size={16}
                  className={`${sec.checkIcon} ${sec[`status_${status}`]}`}
                  aria-label={t(`settings:security.check.status.${status}`)}
                />
                <div className={sec.checkText}>
                  <span className={sec.rowLabel}>{check.title}</span>
                  {showDetail && <span className={sec.rowDesc}>{check.detail}</span>}
                </div>
                {check.fix_id && (
                  <Button
                    variant="primary"
                    size="sm"
                    onClick={() => fix(check)}
                    disabled={busy !== null}
                    icon={busy === check.fix_id
                      ? <Loader2 size={14} className={styles.spinning} />
                      : <Wrench size={14} />}
                  >
                    {t('settings:security.check.fix')}
                  </Button>
                )}
              </div>
            )
          })}
        </>
      )}
    </SettingsSection>
  )
}
