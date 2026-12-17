import { useEffect, useRef, useState } from 'react'
import { MessageSquareText } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Button } from '../../components/ui/Button'
import { useAppSelector } from '../../store/hooks'
import type { FrameworkRegistryApp } from '../../types'
import { frameworkRequest, type FrameworkAttachment, type FrameworkHostSnapshot } from './frameworkApi'
import { AppSettingsSection, AppSettingsToggle } from '../../pages/Settings/AgentAppSettingsCard'
import { SettingsRow } from '../../pages/Settings/SettingsLayout'
import { useToast } from '../../contexts/ToastContext'
import { FrameworkMaintenanceControls, type MaintenanceInfo } from './FrameworkMaintenanceControls'

interface AppDetails {
  capabilities: { declared: Record<string, { description?: string }> }
}
interface CommandResult { status: string; stderr?: string; data?: { ok?: boolean; file?: string; path?: string; url?: string; backup?: string } }

export function useFrameworkAppSettings(path: string, appId: string, expanded: boolean, status: FrameworkRegistryApp['status'], remote = false) {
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
  const manage = (verb: string, backupId?: string) => act(async () => {
    const result = await frameworkRequest<CommandResult>({ operation: 'manage', path, appId, verb, ...(backupId ? { backupId } : {}) }, 1_250_000)
    setOutput(result)
    if (result.status !== 'success' || result.data?.ok === false) throw new Error(result.stderr || 'The app could not complete this action.')
    if (verb === 'backup' || verb === 'restore') setMaintenance(await frameworkRequest({ operation: 'maintenance', path, appId }))
    setNotice(({ backup: 'Backup created', export: 'Package exported', restore: 'Backup restored' } as Record<string, string>)[verb] || 'Completed')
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
  const refreshMaintenance = () => act(async () => { setMaintenance(await frameworkRequest({ operation: 'maintenance', path, appId })); setMaintenanceError('') })
  return { attachment, details, maintenance, links, maintenanceError, refreshMaintenance, preference, deleteBackup, share, loaded, busy, connected, output, notice, error, manage, autoStart, consent }
}

export function FrameworkAppActions({ app, settings }: { app: FrameworkRegistryApp; settings: ReturnType<typeof useFrameworkAppSettings> }) {
  const { t } = useTranslation(['settings', 'agentapp', 'common'])
  const { showToast } = useToast()
  const { attachment, details, loaded, busy, connected, output, notice, error } = settings
  const [requestsOpen, setRequestsOpen] = useState(false)
  const disabled = !connected || busy
  const declaredRequests = Object.entries(details?.capabilities.declared || {})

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
    {!app.connection && <AppSettingsSection title={t('settings:agentApp.preferences')}>
      <AppSettingsToggle label={t('settings:agentApp.autoLaunchLabel')} description={t('settings:agentApp.autoLaunchDesc')}
        warning={attachment?.startError}
        checked={attachment?.autoStart !== false} disabled={disabled || !loaded} onChange={value => void settings.autoStart(value)} />
      <AppSettingsToggle label={t('settings:agentApp.logCleanupLabel')} description={t('settings:agentApp.logCleanupDesc')}
        checked={attachment?.logCleanup === true} disabled={disabled || !loaded} divider onChange={value => void settings.preference('logCleanup', value)} />
    </AppSettingsSection>}
    <AppSettingsSection title={t('agentapp:triggerConsent.settingsTitle')}>
      <AppSettingsToggle label={t('agentapp:triggerConsent.settingsLabel')}
        warning={attachment?.bridgeError}
        checked={attachment?.tasksAllowed === true} disabled={disabled || !loaded || !details}
        onChange={allow => void settings.consent(allow, attachment?.ownerToolsAllowed === true)}>
        {declaredRequests.length > 0 && <Button variant="secondary" aria-expanded={requestsOpen} onClick={() => setRequestsOpen(value => !value)}>
          {requestsOpen ? t('agentapp:triggerConsent.hideRequests') : t('agentapp:triggerConsent.viewRequests', { count: declaredRequests.length })}
        </Button>}
      </AppSettingsToggle>
      {requestsOpen && declaredRequests.map(([name, capability]) => (
        <SettingsRow key={name} icon={<MessageSquareText size={16} />}
          label={<span title={capability?.description || name}>{capability?.description || name}</span>} />
      ))}
      {!app.connection && <AppSettingsToggle label="Owner access to local tools" description="Allow the app owner to read and write local files and run commands with CraftBot's permissions."
        checked={attachment?.ownerToolsAllowed === true} disabled={disabled || !loaded || !details || !attachment?.tasksAllowed} divider
        onChange={allow => void settings.consent(true, allow)} />}
    </AppSettingsSection>
    {!app.connection && <FrameworkMaintenanceControls app={app} settings={settings} />}
  </>
}
