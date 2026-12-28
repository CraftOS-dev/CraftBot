import { useState, type ReactNode } from 'react'
import { Check, CheckCircle, Circle, Copy, ExternalLink, Loader2, Minus, RefreshCw, X, XCircle } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Button } from '../../../components/ui/Button'
import { IconButton } from '../../../components/ui/IconButton'
import { useToast } from '../../../contexts/ToastContext'
import { formatDate, formatDateTime } from '../../../i18n/format'
import { useAppSelector } from '../../../store/hooks'
import { SettingsRow, SettingsSection, settingsLayoutStyles as layout } from '../../../pages/Settings/SettingsLayout'
import { fmtSize } from '../../../pages/Settings/AgentAppSettingsControls'
import type { FrameworkRegistryApp } from '../../../types'
import { AppFold } from '../AppFold'
import { frameworkRequest } from '../frameworkApi'
import { AppCapabilities, type CapabilitiesView } from './AppCapabilities'
import type { AppCheck, useAppInfo } from './useAppInfo'
import styles from './AppPanel.module.css'

const TRANSPORTS: Record<string, string> = { http: 'HTTP', mcp: 'MCP' }

/** What there is to know about an app: what it is for, every command CraftBot
 *  can run on it, and its facts. Each shows as soon as it is known, with a
 *  placeholder for one still on its way. A fact nobody knows has no row. */
export function AppInfoTab({ app, info: { info, loading, loadingLive, commands, error, setLive, reload }, capabilities, onCapabilities }: {
  app: FrameworkRegistryApp
  info: ReturnType<typeof useAppInfo>
  capabilities: CapabilitiesView
  onCapabilities: (view: CapabilitiesView) => void
}) {
  const { t } = useTranslation(['agentapp', 'settings', 'common'])
  const { showToast } = useToast()
  const copy = (value: string) => void navigator.clipboard.writeText(value).then(() => showToast('success', t('common:actions.copied')))
  const failure = error && <div className={styles.failure} role="alert">
    <span>{error}</span><Button variant="secondary" size="sm" onClick={reload}>{t('common:actions.retry')}</Button>
  </div>
  if (app.status === 'missing') return <div className={styles.empty}><p>{t('agentapp:registry.view.missing')}</p></div>
  const { source, signIn, integrations } = info
  const remote = !!app.connection
  const running = app.status === 'running'
  const address = info.address ?? app.url
  const path = info.path ?? (remote ? undefined : app.path)
  return <div className={`${layout.inModal} ${styles.sections}`}>
    {failure}
    {(info.about || (loading && !remote)) && <SettingsSection title={t('agentapp:info.about')}>
      <p className={styles.about}>{info.about || <><Pending wide /><Pending wide /></>}</p>
    </SettingsSection>}
    <AppCapabilities app={app} groups={commands} codeLocked={info.codeLocked === true} view={capabilities} onView={onCapabilities}>
      <SettingsSection title={t('agentapp:info.versions')}>
        <Fact label={t('agentapp:info.app')} value={info.version} loading={loading && !remote} />
        <Fact label={t('agentapp:info.framework')} tip={t('agentapp:info.frameworkTip')} value={info.framework} loading={loadingLive && !remote} />
        <Fact label={t('agentapp:info.adapter')} tip={t('agentapp:info.adapterTip')} value={info.adapter} loading={remote ? loadingLive : loading}>
          {info.adapterUpdate && <AdapterUpdate app={app} version={info.adapterUpdate} onUpdated={() => { setLive({ adapterUpdate: null }); reload() }} />}
        </Fact>
        <Fact label={t('agentapp:info.protocol')} value={info.protocol} loading={loadingLive && running} />
        <Fact label={t('agentapp:info.builtFor')} tip={t('agentapp:info.builtForTip')} value={info.builtFor} loading={loading && !remote} />
      </SettingsSection>
      <SettingsSection title={t('agentapp:info.running')}>
        <Fact label={t('agentapp:info.address')} mono value={address?.replace(/^http:\/\//, '')}>
          {address && <>
            <IconButton size="sm" icon={<Copy size={16} />} tooltip={t('agentapp:info.copyAddress')} aria-label={t('agentapp:info.copyAddress')} onClick={() => copy(address)} />
            <IconButton size="sm" icon={<ExternalLink size={16} />} tooltip={t('agentapp:info.openOutside')} aria-label={t('agentapp:info.openOutside')}
              onClick={() => window.open(address, '_blank', 'noopener')} />
          </>}
        </Fact>
        {!remote && <Fact label={t('agentapp:info.since')} loading={loading}
          value={app.status === 'stopped' ? t('agentapp:info.notRunning') : info.startedAt && formatDateTime(new Date(info.startedAt))} />}
        <Fact label={t('agentapp:info.data')} tip={t('agentapp:info.dataTip')} value={info.dataBytes == null ? null : fmtSize(info.dataBytes)} loading={loadingLive && !remote} />
      </SettingsSection>
      {!remote && <SafetyCheck app={app} check={info.check ?? null} loading={loadingLive} onCheck={check => setLive({ check })} />}
      <SettingsSection title={t('agentapp:info.access')}>
        {!remote && (signIn === 'multi-user' || loading
          ? <Fact label={t('agentapp:info.signIn')} value={loading ? null : t('agentapp:info.signInEach')} loading={loading} />
          : <Fact label={t('agentapp:info.signIn')} tip={t('agentapp:info.signInOpenTip')} value={t('agentapp:info.signInOpen')} />)}
        <Fact label={t('agentapp:info.account')} value={info.account} />
        <Fact label={t('agentapp:info.accessUntil')} value={info.accessUntil && formatDateTime(new Date(info.accessUntil))} />
        <Fact label={t('agentapp:info.transports')} loading={remote ? loadingLive : loading}
          value={info.transports?.map(kind => TRANSPORTS[kind] ?? t('agentapp:info.commandLine')).join(', ')} />
        {integrations && <SettingsRow label={t('agentapp:info.accounts')} tip={t('agentapp:info.accountsTip')}>
          {integrations.length ? <span className={styles.chips}>{integrations.map(item => <span key={item.id} className={styles.chip}>{item.name}</span>)}</span>
            : <span className={styles.value}>{t('common:status.none')}</span>}
        </SettingsRow>}
      </SettingsSection>
      {(info.interface || info.pocketbase || info.blueprint) && <SettingsSection title={t('agentapp:info.builtWith')}>
        <Fact label={t('agentapp:info.interface')} value={info.interface} />
        <Fact label={t('agentapp:info.database')} value={info.pocketbase && `PocketBase ${info.pocketbase}`} />
        <Fact label={t('agentapp:info.blueprint')} mono value={info.blueprint} />
      </SettingsSection>}
      {path && <SettingsSection title={t('agentapp:info.source')}>
        <Fact label={t('agentapp:info.installedFrom')} value={source && sourceLabel(t, source.kind)} loading={loading} />
        <Fact label={t('agentapp:info.repository')} mono value={source?.url?.replace('https://github.com/', '')}>
          <IconButton size="sm" icon={<ExternalLink size={16} />} tooltip={t('agentapp:info.openRepository')} aria-label={t('agentapp:info.openRepository')}
            onClick={() => window.open(source!.url!, '_blank', 'noopener')} />
        </Fact>
        <Fact label={t('agentapp:info.installed')} loading={loading} value={info.installedAt && formatDate(new Date(info.installedAt), { year: 'numeric', month: 'short', day: 'numeric' })} />
        <Fact label={t('agentapp:info.folder')} mono value={path}>
          <IconButton size="sm" icon={<Copy size={16} />} tooltip={t('settings:agentApp.copyPath')} aria-label={t('settings:agentApp.copyPath')} onClick={() => copy(path)} />
        </Fact>
        <Fact label={t('agentapp:info.manual')} tip={t('agentapp:info.manualTip')} mono value={info.manual} />
        <Fact label={t('settings:agentApp.projectId')} mono value={app.id}>
          <IconButton size="sm" icon={<Copy size={16} />} tooltip={t('agentapp:info.copyId')} aria-label={t('agentapp:info.copyId')} onClick={() => copy(app.id)} />
        </Fact>
      </SettingsSection>}
    </AppCapabilities>
  </div>
}

type Translate = ReturnType<typeof useTranslation<['agentapp', 'settings', 'common']>>['t']

function sourceLabel(t: Translate, kind?: string | null): string {
  switch (kind) {
    case 'marketplace': return t('agentapp:info.from.marketplace')
    case 'folder': return t('agentapp:info.from.folder')
    case 'zip': return t('agentapp:info.from.zip')
    case 'github': return 'GitHub'
    case 'git': return t('agentapp:info.from.git')
    default: return t('agentapp:info.from.made')
  }
}

/** Where something still on its way will show. */
function Pending({ wide }: { wide?: boolean }) {
  const { t } = useTranslation('common')
  return <span className={`${styles.pending} ${wide ? styles.pendingWide : ''}`} role="status" aria-label={t('status.loading')} />
}

/** One fact; nothing when it is unknown. */
function Fact({ label, value, tip, mono, loading, children }: { label: string; value?: string | null; tip?: string; mono?: boolean; loading?: boolean; children?: ReactNode }) {
  if (!value && !loading) return null
  return <SettingsRow label={label} tip={tip}>
    {value ? <><span className={mono ? styles.mono : styles.value} title={value}>{value}</span>{children}</> : <Pending />}
  </SettingsRow>
}

/** Bring the app's adapter to the one CraftBot ships. */
function AdapterUpdate({ app, version, onUpdated }: { app: FrameworkRegistryApp; version: string; onUpdated: () => void }) {
  const { t } = useTranslation('agentapp')
  const { showToast } = useToast()
  const connected = useAppSelector(state => state.connection.connected)
  const [busy, setBusy] = useState(false)
  const update = async () => {
    setBusy(true)
    try {
      await frameworkRequest({ operation: 'update_adapter', path: app.path, appId: app.id }, 1_250_000)
      showToast('success', t('info.adapterUpdated'))
      onUpdated()
    } catch (reason) {
      showToast('error', reason instanceof Error ? reason.message : String(reason))
    } finally { setBusy(false) }
  }
  return <Button variant="secondary" size="sm" disabled={!connected || busy} onClick={() => void update()}
    icon={<RefreshCw size={12} className={busy ? styles.spinner : undefined} />}>
    {busy ? t('info.updating') : t('info.updateTo', { version })}
  </Button>
}

// The framework names each step in its own output; what follows the name in
// brackets explains it to a builder.
const STEPS = {
  'framework files': 'files',
  ownership: 'system',
  'version control': 'repository',
  build: 'build',
  'operations resolve': 'commands',
  'operations resolve + events declared': 'commands',
  'describe budget': 'screens',
  transports: 'transports',
  'multi-user access': 'signIn',
} as const

function useStepLabel() {
  const { t } = useTranslation('agentapp')
  return (name: string): string => {
    const id = STEPS[name.split(' (')[0] as keyof typeof STEPS]
    return id ? t(`check.steps.${id}`) : name.endsWith('self-test') || name.endsWith('self-tests') ? t('check.steps.selfTests') : name
  }
}

/** The framework's own check of the app's files, build and commands. */
function SafetyCheck({ app, check, loading, onCheck }: { app: FrameworkRegistryApp; check: AppCheck | null; loading: boolean; onCheck: (check: AppCheck) => void }) {
  const { t } = useTranslation('agentapp')
  const { showToast } = useToast()
  const connected = useAppSelector(state => state.connection.connected)
  const [busy, setBusy] = useState(false)
  const [open, setOpen] = useState(false)
  const stepLabel = useStepLabel()
  const run = async () => {
    setBusy(true)
    try {
      onCheck(await frameworkRequest<AppCheck>({ operation: 'check', path: app.path, appId: app.id }, 1_250_000))
      setOpen(true)
    } catch (reason) {
      showToast('error', reason instanceof Error ? reason.message : String(reason))
    } finally { setBusy(false) }
  }
  const date = check && formatDate(new Date(check.at), { year: 'numeric', month: 'short', day: 'numeric' })
  const label = busy ? t('check.checking') : !check ? t('check.never') : t(check.ok ? 'check.passed' : 'check.failed', { date })
  const icon = busy ? <Loader2 size={15} className={styles.spinner} />
    : !check ? <Circle size={15} /> : check.ok ? <CheckCircle size={15} className={styles.good} /> : <XCircle size={15} className={styles.bad} />
  return <SettingsSection title={t('check.title')}>
    <SettingsRow label={loading && !busy ? <Pending /> : label} icon={icon} tip={t('check.tip')}>
      <Button variant="secondary" disabled={!connected || busy || loading} onClick={() => void run()}>
        {busy ? t('check.checking') : t(check ? 'check.again' : 'check.run')}
      </Button>
    </SettingsRow>
    {!!check?.steps.length && !busy && <AppFold open={open} onToggle={() => setOpen(value => !value)}
      label={open ? t('check.hideSteps') : t('check.viewSteps', { count: check.steps.length })}
      items={check.steps.map(step => ({
        key: step.name,
        icon: step.state === 'passed' ? <Check size={14} className={styles.good} /> : step.state === 'failed' ? <X size={14} className={styles.bad} /> : <Minus size={14} />,
        text: <>
          {step.state === 'unchecked' ? t('check.unchecked', { step: stepLabel(step.name) }) : stepLabel(step.name)}
          {step.state === 'failed' && step.detail && <span className={styles.detail}>{step.detail}</span>}
        </>,
      }))} />}
  </SettingsSection>
}
