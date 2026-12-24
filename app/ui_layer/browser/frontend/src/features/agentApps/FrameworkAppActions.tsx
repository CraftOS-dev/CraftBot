import { useEffect, useRef, useState } from 'react'
import { Download, MessageSquareText, Trash2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Button } from '../../components/ui/Button'
import { useAppSelector } from '../../store/hooks'
import { frameworkAppKey } from '../../store/slices/agentAppSlice'
import type { FrameworkRegistryApp } from '../../types'
import { frameworkRequest, type FrameworkAttachment, type FrameworkHostSnapshot } from './frameworkApi'
import { AppSettingsToggle } from '../../pages/Settings/AgentAppSettingsCard'
import { SettingsRow, SettingsSection } from '../../pages/Settings/SettingsLayout'
import { useToast } from '../../contexts/ToastContext'
import { AppFold } from './AppFold'
import { AppThemePicker } from './AppThemePicker'
import { FrameworkAppDelete } from './FrameworkAppDialogs'
import { FrameworkMaintenanceControls, type MaintenanceInfo } from './FrameworkMaintenanceControls'

interface AppDetails {
  /** What the app can ask CraftBot for. */
  jobs: { name: string; description: string }[]
  /** The owner locked the app's code. */
  codeLocked: boolean
}
interface CommandResult { status: string; stderr?: string; data?: { ok?: boolean; file?: string; path?: string; url?: string; backup?: string } }

export function useFrameworkAppSettings(path: string, appId: string, expanded: boolean, status: FrameworkRegistryApp['status'], remote = false) {
  const { t } = useTranslation('settings')
  const connected = useAppSelector(s => s.connection.connected)
  const [attachment, setAttachment] = useState<FrameworkAttachment>()
  const [loaded, setLoaded] = useState(false)
  const [maintenance, setMaintenance] = useState<MaintenanceInfo | null>(null)
  const [links, setLinks] = useState<MaintenanceInfo['links']>({})
  const [maintenanceError, setMaintenanceError] = useState('')
  const [busy, setBusy] = useState(false)
  const pending = useRef(false)
  const actionVersion = useRef(0)
  const [output, setOutput] = useState<CommandResult | null>(null)
  const [notice, setNotice] = useState('')
  const [error, setError] = useState('')
  const [details, setDetails] = useState<AppDetails | null>(null)
  useEffect(() => {
    if (!connected || !expanded) return
    let active = true
    setLoaded(false)
    void frameworkRequest<FrameworkHostSnapshot>({ operation: 'snapshot' }).then(value => {
      if (active) { setAttachment(value.attachments.find(a => a.path === path && a.appId === appId)); setLoaded(true) }
    }).catch(e => { if (active) setError(String(e)) })
    void frameworkRequest<AppDetails>({ operation: 'details', path, appId }).then(value => { if (active) setDetails(value) }).catch(e => { if (active) setError(String(e)) })
    if (remote) return () => { active = false }
    const refresh = () => frameworkRequest<MaintenanceInfo>({ operation: 'maintenance', path, appId }).then(value => { if (active) { setMaintenance(value); setMaintenanceError('') } }).catch(e => { if (active) setMaintenanceError(String(e)) })
    void refresh()
    const timer = window.setInterval(() => { if (!pending.current) void refresh() }, 30_000)
    return () => { active = false; window.clearInterval(timer) }
  }, [path, appId, connected, expanded, remote])
  useEffect(() => {
    if (!connected || !expanded || remote) return
    let active = true
    const refresh = () => {
      const version = actionVersion.current
      return frameworkRequest<MaintenanceInfo['links']>({ operation: 'sharing', path, appId, action: 'info' })
        .then(value => { if (active && version === actionVersion.current && !pending.current) setLinks(value) })
        .catch(e => { if (active && version === actionVersion.current && !pending.current) setError(String(e)) })
    }
    void refresh()
    const timer = window.setInterval(() => { if (!pending.current) void refresh() }, 30_000)
    return () => { active = false; window.clearInterval(timer) }
  }, [path, appId, connected, expanded, status, remote])
  const act = async (fn: () => Promise<unknown>) => {
    if (!connected || pending.current) return
    pending.current = true; actionVersion.current++; setBusy(true); setError(''); setNotice('')
    try { await fn() } catch (e) { setError(e instanceof Error ? e.message : String(e)) }
    finally { pending.current = false; setBusy(false) }
  }
  const manage = (verb: 'backup' | 'export' | 'restore', backupId?: string) => act(async () => {
    const result = await frameworkRequest<CommandResult>({ operation: 'manage', path, appId, verb, ...(backupId ? { backupId } : {}) }, 1_250_000)
    setOutput(result)
    if (result.status !== 'success' || result.data?.ok === false) throw new Error(result.stderr || t('agentApp.actionFailed'))
    if (verb === 'backup' || verb === 'restore') setMaintenance(await frameworkRequest({ operation: 'maintenance', path, appId }))
    setNotice(t(`agentApp.done.${verb}`))
  })
  const preference = (setting: string, value: boolean | string | number) => act(async () => setAttachment(await frameworkRequest({ operation: 'preference', path, appId, [setting]: value })))
  const autoStart = (value: boolean) => preference('autoStart', value)
  const deleteBackup = (backupId: string) => act(async () => {
    await frameworkRequest({ operation: 'backup_delete', path, appId, backupId })
    setMaintenance(await frameworkRequest({ operation: 'maintenance', path, appId }))
  })
  const share = (action: 'open' | 'close', channel: 'lan' | 'tunnel') => act(async () => {
    const links = await frameworkRequest<MaintenanceInfo['links']>({ operation: 'sharing', path, appId, action, channel }, 180_000)
    setLinks(links)
  })
  const consent = (allow: boolean, ownerTools: boolean) => act(async () => setAttachment(await frameworkRequest({ operation: 'consent', path, appId, allow, ownerTools })))
  const lockCode = (locked: boolean) => act(async () => {
    await frameworkRequest({ operation: 'lock_code', path, appId, locked })
    setDetails(value => value && { ...value, codeLocked: locked })
  })
  const refreshMaintenance = () => act(async () => { setMaintenance(await frameworkRequest({ operation: 'maintenance', path, appId })); setMaintenanceError('') })
  return { attachment, details, maintenance, links, maintenanceError, refreshMaintenance, preference, deleteBackup, share, loaded, busy, connected, output, notice, error, manage, autoStart, consent, lockCode }
}

/** Everything the person sets about an app, in sections: in its own panel and
 *  in Settings. */
export function FrameworkAppActions({ app, settings, stale, themeRequest, onDeleted }: {
  app: FrameworkRegistryApp
  settings: ReturnType<typeof useFrameworkAppSettings>
  /** The app list may be out of date: nothing that depends on it may run. */
  stale: boolean
  /** Opens the themes each time it changes to a new value. */
  themeRequest?: string
  onDeleted: () => void
}) {
  const { t } = useTranslation(['settings', 'agentapp', 'common'])
  const { showToast } = useToast()
  const { attachment, details, loaded, busy, connected, output, notice, error } = settings
  const lifecycleBusy = useAppSelector(state => state.agentApp.frameworkLifecycle[frameworkAppKey(app.path, app.id)]?.status === 'running')
  const [requestsOpen, setRequestsOpen] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const present = app.status !== 'missing'
  const disabled = !connected || busy
  const locked = stale || lifecycleBusy || busy
  const jobs = details?.jobs ?? []

  // Results are toasts: an error once per distinct message, a finished action
  // with its file or link as the detail line and a Copy action.
  useEffect(() => { if (error) showToast('error', error) }, [error, showToast])
  useEffect(() => {
    if (!notice) return
    const value = output?.data?.file || output?.data?.url || output?.data?.path
    showToast('success', notice, undefined, value ? {
      detail: value,
      actions: [{ label: t('common:actions.copy'), onClick: () => void navigator.clipboard.writeText(value) }],
    } : undefined)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [notice])

  return <>
    {present && <SettingsSection title={t('settings:agentApp.preferences')}>
      <AppThemePicker app={app} openRequest={themeRequest} />
      {!app.connection && <>
        <AppSettingsToggle label={t('settings:agentApp.autoLaunchLabel')} description={t('settings:agentApp.autoLaunchDesc')}
          warning={attachment?.startError}
          checked={attachment?.autoStart !== false} disabled={disabled || !loaded} onChange={value => void settings.autoStart(value)} />
        <AppSettingsToggle label={t('settings:agentApp.logCleanupLabel')} description={t('settings:agentApp.logCleanupDesc')}
          checked={attachment?.logCleanup === true} disabled={disabled || !loaded} onChange={value => void settings.preference('logCleanup', value)} />
      </>}
    </SettingsSection>}
    {present && <SettingsSection title={t('agentapp:triggerConsent.settingsTitle')}>
      <AppSettingsToggle label={t('agentapp:triggerConsent.settingsLabel')} description={t('settings:agentApp.requestsDesc')}
        warning={attachment?.bridgeError}
        checked={attachment?.tasksAllowed === true} disabled={disabled || !loaded || !details}
        onChange={allow => void settings.consent(allow, attachment?.ownerToolsAllowed === true)} />
      {jobs.length > 0 && <AppFold open={requestsOpen} onToggle={() => setRequestsOpen(value => !value)}
        label={requestsOpen ? t('agentapp:triggerConsent.hideRequests') : t('agentapp:triggerConsent.viewRequests', { count: jobs.length })}
        items={jobs.map(job => ({ key: job.name, icon: <MessageSquareText size={14} />, text: job.description }))} />}
      {!app.connection && <AppSettingsToggle label={t('settings:agentApp.ownerToolsLabel')} description={t('settings:agentApp.ownerToolsDesc')}
        checked={attachment?.ownerToolsAllowed === true} disabled={disabled || !loaded || !details || !attachment?.tasksAllowed}
        onChange={allow => void settings.consent(true, allow)} />}
    </SettingsSection>}
    {present && !app.connection && <SettingsSection title={t('settings:agentApp.sections.code')}>
      <AppSettingsToggle label={t('settings:agentApp.lockCodeLabel')} description={t('settings:agentApp.lockCodeDesc')}
        checked={details?.codeLocked === true} disabled={disabled || !details} onChange={value => void settings.lockCode(value)} />
    </SettingsSection>}
    {present && !app.connection && <FrameworkMaintenanceControls app={app} settings={settings} />}
    <SettingsSection title={t('settings:agentApp.sections.data')}>
      {present && !app.connection && <SettingsRow label={t('settings:agentApp.exportProject')} tip={t('settings:agentApp.exportHint')}>
        <Button variant="secondary" icon={<Download size={14} />} disabled={locked} onClick={() => void settings.manage('export')}>
          {t('settings:agentApp.export')}
        </Button>
      </SettingsRow>}
      <SettingsRow label={t(app.connection ? 'settings:agentApp.disconnectApp' : 'settings:agentApp.deleteProject')}
        tip={t(app.connection ? 'settings:agentApp.disconnectHint' : 'settings:agentApp.deleteHint')}>
        <Button variant="danger" icon={<Trash2 size={14} />} disabled={locked} onClick={() => setDeleting(true)}>
          {t(app.connection ? 'common:actions.disconnect' : 'common:actions.delete')}
        </Button>
      </SettingsRow>
    </SettingsSection>
    {deleting && <FrameworkAppDelete app={app} onClose={() => setDeleting(false)} onDeleted={() => { setDeleting(false); onDeleted() }} />}
  </>
}
