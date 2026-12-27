import { useEffect, useState, type FormEvent } from 'react'
import { ExternalLink, Loader2, Pencil, Plus, RotateCcw, Trash2, X } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Button, ConfirmModal, IconButton } from '../../components/ui'
import { useToast } from '../../contexts/ToastContext'
import { useConfirmModal } from '../../hooks'
import type { AppAccount, ComposioApp } from './useComposioApps'
import type { AppEvent, ComposioTriggers, EventSetting, Trigger } from './useComposioTriggers'
import {
  SettingsSection,
  SettingsRow,
  SettingsField,
  SettingsBlockActions,
  SettingsEmpty,
  SettingsSelect,
  SettingsInput,
  SettingsToggle,
  settingsLayoutStyles as layout,
} from './SettingsLayout'
import styles from './SettingsPage.module.css'
import tabStyles from './IntegrationsSettings.module.css'

const spinner = <Loader2 size={14} className={styles.spinning} />
const shownValue = (value: unknown) =>
  value === undefined ? '' : typeof value === 'object' ? JSON.stringify(value) : String(value)
export const accountLabel = (account: AppAccount) => account.name || account.user || account.id

/** Asks for the approval; the code is shown before Composio's page opens, to compare the two. */
function useTurnOn(triggers: ComposioTriggers) {
  const { t } = useTranslation(['settings', 'common'])
  const { showToast } = useToast()
  const [asking, setAsking] = useState(false)
  const [busy, setBusy] = useState(false)
  const turnOn = async () => {
    setBusy(true)
    const error = await triggers.turnOn()
    setBusy(false)
    if (error) showToast('error', error)
    else setAsking(true)
  }
  const { access } = triggers
  const modal = (
    <ConfirmModal
      isOpen={asking && access?.status === 'waiting'}
      title={t('settings:integrations.composio.triggers.allowTitle')}
      message={t('settings:integrations.composio.triggers.allowMessage', { code: access?.code ?? '' })}
      confirmText={t('settings:integrations.composio.triggers.openPage')}
      onConfirm={() => {
        window.open(access?.link, '_blank', 'noopener')
        setAsking(false)
      }}
      onCancel={() => {
        setAsking(false)
        void triggers.stopWaiting()
      }}
    />
  )
  return { turnOn, busy, modal }
}

function Waiting({ triggers }: { triggers: ComposioTriggers }) {
  const { t } = useTranslation(['settings', 'common'])
  const { link, code } = triggers.access ?? {}
  return (
    <>
      <Button
        variant="secondary"
        icon={<ExternalLink size={14} />}
        onClick={() => window.open(link, '_blank', 'noopener')}
      >
        {t('settings:integrations.composio.triggers.openPage')}
      </Button>
      <span className={tabStyles.waiting} role="status" aria-label={t('settings:integrations.composio.triggers.waiting')}>
        {spinner}
        <span>{t('settings:integrations.composio.triggers.code', { code })}</span>
      </span>
      <IconButton
        icon={<X size={16} />}
        tooltip={t('common:actions.cancel')}
        aria-label={`${t('common:actions.cancel')}: ${t('settings:integrations.composio.triggers.title')}`}
        onClick={() => { void triggers.stopWaiting() }}
      />
    </>
  )
}

/** One trigger: what it watches for, what the agent does, and its changes. */
function TriggerRow({ trigger, appName, label, account, triggers }: {
  trigger: Trigger
  appName: string
  label?: string
  /** Named when the app has several accounts. */
  account?: string
  triggers: ComposioTriggers
}) {
  const { t } = useTranslation(['settings', 'common'])
  const { showToast } = useToast()
  const { modalProps, confirm } = useConfirmModal()
  const [busy, setBusy] = useState(false)
  const [draft, setDraft] = useState<string | null>(null)
  const name = label ?? trigger.name

  const run = async (work: Promise<string>, done?: string) => {
    setBusy(true)
    const error = await work
    setBusy(false)
    if (error) showToast('error', error)
    else if (done) showToast('success', done)
    return !error
  }
  const save = async () => {
    if (draft !== null && await run(triggers.instruct(trigger.id, draft))) setDraft(null)
  }

  if (draft !== null) {
    return (
      <SettingsField label={name}>
        <textarea
          autoFocus
          className={layout.textarea}
          rows={3}
          aria-label={t('settings:integrations.composio.triggers.instructions')}
          placeholder={t('settings:integrations.composio.triggers.instructionsPlaceholder')}
          value={draft}
          onChange={event => setDraft(event.target.value)}
        />
        <SettingsBlockActions>
          <Button variant="secondary" disabled={busy} onClick={() => setDraft(null)}>{t('common:actions.cancel')}</Button>
          <Button variant="primary" disabled={busy} icon={busy ? spinner : undefined} onClick={() => { void save() }}>
            {t('common:actions.save')}
          </Button>
        </SettingsBlockActions>
      </SettingsField>
    )
  }

  const details = [
    ...(account ? [account] : []),
    ...Object.entries(trigger.settings ?? {}).map(([key, value]) => `${key}: ${shownValue(value)}`),
  ]
  return (
    <SettingsRow label={name} muted={!!trigger.problem} tip={details.length ? details : undefined} warning={trigger.problem}>
      <span className={`${tabStyles.rowValue} ${tabStyles.triggerText}`} title={trigger.instructions}>
        {trigger.instructions || t('settings:integrations.composio.triggers.tellsYou')}
      </span>
      {busy && spinner}
      {trigger.problem && (
        <IconButton
          icon={<RotateCcw size={16} />}
          tooltip={t('settings:integrations.composio.triggers.restart')}
          aria-label={`${t('settings:integrations.composio.triggers.restart')}: ${name}`}
          disabled={busy}
          onClick={() => { void run(triggers.restart(trigger.id)) }}
        />
      )}
      <IconButton
        icon={<Pencil size={16} />}
        tooltip={t('common:actions.edit')}
        aria-label={`${t('common:actions.edit')}: ${name}`}
        disabled={busy}
        onClick={() => setDraft(trigger.instructions ?? '')}
      />
      <IconButton
        icon={<Trash2 size={16} />}
        tooltip={t('common:actions.delete')}
        aria-label={`${t('common:actions.delete')}: ${name}`}
        disabled={busy}
        onClick={() => confirm({
          title: t('settings:integrations.composio.triggers.deleteTitle'),
          message: t('settings:integrations.composio.triggers.deleteMessage', { name: trigger.name, app: appName }),
          confirmText: t('common:actions.delete'),
          variant: 'danger',
        }, () => { void run(triggers.remove(trigger.id), t('settings:integrations.composio.triggers.deleted')) })}
      />
      <ConfirmModal {...modalProps} />
    </SettingsRow>
  )
}

function SettingControl({ setting, value, onChange }: {
  setting: EventSetting
  value: unknown
  onChange: (value: unknown) => void
}) {
  const { t } = useTranslation('settings')
  const text = value === undefined ? '' : String(value)
  if (setting.options) {
    return (
      <SettingsSelect aria-label={setting.label} value={text} onChange={event => onChange(event.target.value)}>
        <option value="">{shownValue(setting.default) || '–'}</option>
        {setting.options.filter(option => option !== setting.default).map(option => (
          <option key={option} value={option}>{option}</option>
        ))}
      </SettingsSelect>
    )
  }
  if (setting.type === 'boolean') {
    return <SettingsToggle label={setting.label} checked={Boolean(value ?? setting.default)} onChange={onChange} />
  }
  const number = setting.type === 'number' || setting.type === 'integer'
  const example = shownValue(setting.example)
  return (
    <SettingsInput
      type={number ? 'number' : 'text'}
      step={number ? (setting.type === 'integer' ? 1 : 'any') : undefined}
      aria-label={setting.label}
      placeholder={shownValue(setting.default)
        || (example && t('integrations.composio.triggers.example', { value: example }))}
      value={text}
      onChange={event => onChange(event.target.value)}
    />
  )
}

function TriggerForm({ app, accounts, triggers, onClose }: {
  app: ComposioApp
  accounts: AppAccount[]
  triggers: ComposioTriggers
  onClose: () => void
}) {
  const { t } = useTranslation(['settings', 'common'])
  const { showToast } = useToast()
  const [events, setEvents] = useState<AppEvent[] | null>(null)
  const [problem, setProblem] = useState('')
  const [picked, setPicked] = useState('')
  const [account, setAccount] = useState((accounts.find(a => a.default) ?? accounts[0])?.id ?? '')
  const [values, setValues] = useState<Record<string, unknown>>({})
  const [instructions, setInstructions] = useState('')
  const [busy, setBusy] = useState(false)

  const { readEvents } = triggers
  useEffect(() => {
    let left = false
    void readEvents(app.slug).then(found => {
      if (left) return
      setEvents(found.events)
      setProblem(found.error)
    })
    return () => { left = true }
  }, [app.slug, readEvents])

  if (!events) return <SettingsEmpty>{t('settings:integrations.composio.triggers.loading')}</SettingsEmpty>
  if (!events.length) {
    return (
      <SettingsRow label={problem || t('settings:integrations.composio.triggers.noEvents', { name: app.name })}>
        <Button variant="secondary" onClick={onClose}>{t('common:actions.close')}</Button>
      </SettingsRow>
    )
  }

  const event = events.find(e => e.event === picked) ?? (events.length === 1 ? events[0] : undefined)
  const filled = (setting: EventSetting) => setting.type === 'boolean' || String(values[setting.key] ?? '').trim() !== ''
  const ready = event?.settings.every(s => !s.required || s.default !== undefined || filled(s))
  const submit = async (form: FormEvent) => {
    form.preventDefault()
    if (!event || !ready || busy) return
    // A switch left alone still has a value the user can see.
    const switches = event.settings.filter(s => s.type === 'boolean' && s.required).map(s => [s.key, Boolean(s.default)])
    setBusy(true)
    const error = await triggers.add(app.slug, {
      event: event.event,
      app_account: account,
      instructions,
      settings: { ...Object.fromEntries(switches), ...values },
    })
    setBusy(false)
    if (error) return showToast('error', error)
    showToast('success', t('settings:integrations.composio.triggers.added'))
    onClose()
  }

  return (
    <form onSubmit={submit}>
      <SettingsRow label={t('settings:integrations.composio.triggers.event')} tip={event?.description}>
        <SettingsSelect
          autoFocus
          aria-label={t('settings:integrations.composio.triggers.event')}
          value={event?.event ?? ''}
          onChange={change => { setPicked(change.target.value); setValues({}) }}
        >
          {!event && <option value="">{t('settings:integrations.composio.triggers.chooseEvent')}</option>}
          {events.map(e => <option key={e.event} value={e.event}>{e.name}</option>)}
        </SettingsSelect>
      </SettingsRow>
      {accounts.length > 1 && (
        <SettingsRow label={t('settings:integrations.composio.triggers.appAccount')}>
          <SettingsSelect
            aria-label={t('settings:integrations.composio.triggers.appAccount')}
            value={account}
            onChange={change => setAccount(change.target.value)}
          >
            {accounts.map(item => <option key={item.id} value={item.id}>{accountLabel(item)}</option>)}
          </SettingsSelect>
        </SettingsRow>
      )}
      {event?.settings.map(setting => (
        <SettingsRow
          key={`${event.event} ${setting.key}`}
          label={setting.required && setting.default === undefined ? `${setting.label} *` : setting.label}
          tip={setting.help}
        >
          <SettingControl
            setting={setting}
            value={values[setting.key]}
            onChange={value => setValues(previous => ({ ...previous, [setting.key]: value }))}
          />
        </SettingsRow>
      ))}
      <SettingsField label={t('settings:integrations.composio.triggers.instructions')}>
        <textarea
          className={layout.textarea}
          rows={3}
          aria-label={t('settings:integrations.composio.triggers.instructions')}
          placeholder={t('settings:integrations.composio.triggers.instructionsPlaceholder')}
          value={instructions}
          onChange={change => setInstructions(change.target.value)}
        />
        <SettingsBlockActions>
          <Button type="button" variant="secondary" disabled={busy} onClick={onClose}>{t('common:actions.cancel')}</Button>
          <Button type="submit" variant="primary" disabled={!ready || busy} icon={busy ? spinner : undefined}>
            {t('common:actions.add')}
          </Button>
        </SettingsBlockActions>
      </SettingsField>
    </form>
  )
}

/** The triggers of one connected app, and adding one. */
export function AppTriggers({ app, accounts, triggers }: {
  app: ComposioApp
  accounts: AppAccount[]
  triggers: ComposioTriggers
}) {
  const { t } = useTranslation('settings')
  const { turnOn, busy, modal } = useTurnOn(triggers)
  const [adding, setAdding] = useState(false)
  const status = triggers.access?.status
  const nameOf = (id?: string) => {
    const account = accounts.length > 1 && accounts.find(a => a.id === id)
    return account ? accountLabel(account) : undefined
  }

  return (
    <>
      {triggers.triggers.filter(trigger => trigger.app === app.slug).map(trigger => (
        <TriggerRow
          key={trigger.id}
          trigger={trigger}
          appName={app.name}
          account={nameOf(trigger.app_account)}
          triggers={triggers}
        />
      ))}
      {adding && status === 'on' ? (
        <TriggerForm
          app={app}
          accounts={accounts.filter(account => !account.status)}
          triggers={triggers}
          onClose={() => setAdding(false)}
        />
      ) : (
        <SettingsRow label="">
          {adding && status === 'waiting' ? <Waiting triggers={triggers} /> : (
            <Button
              variant="secondary"
              icon={busy ? spinner : <Plus size={14} />}
              disabled={busy || !status || !triggers.isConnected}
              onClick={() => {
                setAdding(true)
                if (status !== 'on') void turnOn()
              }}
            >
              {t('integrations.composio.triggers.add')}
            </Button>
          )}
        </SettingsRow>
      )}
      {modal}
    </>
  )
}

/** Turns triggers on and off for the whole Composio account. */
export function TriggersSection({ triggers, listening, orphans, nameOf }: {
  triggers: ComposioTriggers
  /** Whether the agent gets this account's events at all. */
  listening: boolean
  /** Triggers of apps that are no longer connected. */
  orphans: Trigger[]
  nameOf: (app: string) => string
}) {
  const { t } = useTranslation(['settings', 'common'])
  const { showToast } = useToast()
  const { modalProps, confirm } = useConfirmModal()
  const { turnOn, busy: opening, modal } = useTurnOn(triggers)
  const [leaving, setLeaving] = useState(false)
  const { access, problem } = triggers
  const status = access?.status
  const count = triggers.triggers.length

  const turnOff = () => confirm({
    title: t('settings:integrations.composio.triggers.turnOffTitle'),
    message: t('settings:integrations.composio.triggers.turnOffMessage'),
    confirmText: t('settings:integrations.composio.triggers.turnOff'),
    variant: 'danger',
  }, () => {
    void (async () => {
      setLeaving(true)
      const error = await triggers.turnOff()
      setLeaving(false)
      if (error) showToast('error', error)
      else showToast('success', t('settings:integrations.composio.triggers.turnedOff'))
    })()
  })

  const warning = problem
    || (access?.lost && t('settings:integrations.composio.triggers.lost'))
    || (status === 'on' && count > 0 && !listening && t('settings:integrations.composio.triggers.listenOff', {
      setting: t('settings:integrations.manage.listenLabel'),
      manage: t('settings:integrations.manageAccounts'),
    }))
    || undefined

  let control
  if (problem) {
    control = (
      <Button variant="secondary" onClick={() => { void triggers.reload() }}>{t('common:actions.retry')}</Button>
    )
  } else if (status === 'on') {
    control = (
      <>
        <span className={tabStyles.rowValue}>{t('settings:integrations.composio.triggers.count', { count })}</span>
        <Button variant="secondary" icon={leaving ? spinner : undefined} disabled={leaving} onClick={turnOff}>
          {t('settings:integrations.composio.triggers.turnOff')}
        </Button>
      </>
    )
  } else if (status === 'waiting') {
    control = <Waiting triggers={triggers} />
  } else {
    control = (
      <Button
        variant="secondary"
        icon={opening ? spinner : undefined}
        disabled={opening || !status || !triggers.isConnected}
        onClick={() => { void turnOn() }}
      >
        {t('settings:integrations.composio.triggers.turnOn')}
      </Button>
    )
  }

  return (
    <SettingsSection>
      <SettingsRow
        label={t('settings:integrations.composio.triggers.title')}
        tip={t('settings:integrations.composio.triggers.tip')}
        warning={warning}
      >
        {control}
      </SettingsRow>
      {orphans.map(trigger => (
        <TriggerRow
          key={trigger.id}
          trigger={trigger}
          appName={nameOf(trigger.app)}
          label={`${nameOf(trigger.app)}: ${trigger.name}`}
          triggers={triggers}
        />
      ))}
      {modal}
      <ConfirmModal {...modalProps} />
    </SettingsSection>
  )
}
