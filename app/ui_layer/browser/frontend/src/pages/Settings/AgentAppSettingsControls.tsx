import { Archive, Check, Copy, Loader2, RotateCcw, Square, Trash2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Button } from '../../components/ui/Button'
import { IconButton } from '../../components/ui/IconButton'
import i18n from '../../i18n/config'
import { formatNumber, formatDateTime } from '../../i18n/format'
import {
  SettingsRow,
  SettingsToggle,
  SettingsSelect,
  SettingsInput,
  settingsLayoutStyles as layout,
} from './SettingsLayout'
import styles from './SettingsPage.module.css'
import tabStyles from './AgentAppSettings.module.css'

const INTERVAL_VALUES = ['hourly', '6h', 'daily', 'weekly'] as const

// Localized label for a backup trigger. i18n instance used directly since this
// is called from module-scope helpers; components re-render on language change.
export function triggerLabel(trigger: string): string {
  switch (trigger) {
    case 'scheduled': return i18n.t('settings:agentApp.trigger.scheduled')
    case 'pre_promote': return i18n.t('settings:agentApp.trigger.pre_promote')
    case 'manual': return i18n.t('settings:agentApp.trigger.manual')
    case 'pre_delete': return i18n.t('settings:agentApp.trigger.pre_delete')
    case 'pre_restore': return i18n.t('settings:agentApp.trigger.pre_restore')
    default: return trigger
  }
}

/** "Restoring…" row in a backup list while a restore runs. */
export function RestoreStatusLine({ busy, targetName }: { busy: boolean; targetName?: string }) {
  const { t } = useTranslation(['settings', 'common'])
  if (!busy) return null
  return (
    <SettingsRow
      icon={<Loader2 size={16} className={styles.spinning} />}
      label={targetName
        ? t('settings:agentApp.restoringInto', { name: targetName })
        : t('settings:agentApp.restoring')}
    />
  )
}

export function fmtSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

export function fmtWhen(msEpoch: number): string {
  return formatDateTime(new Date(msEpoch))
}

interface BackupControlsProps {
  project: Pick<AgentAppSettingsProject, 'name' | 'backupsEnabled' | 'backupInterval' | 'backupKeep'> & {
    /** Epoch seconds of the next scheduled backup. */
    nextBackupAt?: number
  }
  backups?: AgentAppBackupEntry[]
  busy: boolean
  disabled?: boolean
  restoring: boolean
  status: AgentAppBackupStatus
  onToggleSetting: (setting: string, value: boolean | string | number) => void
  handleBackupNow: () => void
  handleRestore: (filename: string, ts: number) => void
  handleDeleteEntry: (filename: string, ts: number) => void
}

/** Backup settings and the archive list: one row each. */
export function BackupControls({ project, backups, busy, disabled, restoring, status, onToggleSetting, handleBackupNow, handleRestore, handleDeleteEntry }: BackupControlsProps) {
  const { t } = useTranslation(['settings', 'common'])
  const summary = status.lastError
    ? t('settings:agentApp.lastBackupFailed', { error: status.lastError })
    : status.lastAt
      ? t('settings:agentApp.backupsKept', { value: formatNumber(status.count || 0), size: fmtSize(status.totalSize || 0) })
      : t('settings:agentApp.noBackupsYet')

  return (
    <>
      <SettingsRow label={t('settings:agentApp.scheduledBackups')}>
        <SettingsToggle
          label={t('settings:agentApp.scheduledBackups')}
          disabled={disabled}
          checked={project.backupsEnabled}
          onChange={checked => onToggleSetting('backupsEnabled', checked)}
        />
      </SettingsRow>

      {project.backupsEnabled && (
        <>
          <SettingsRow label={t('settings:agentApp.frequency')}>
            <SettingsSelect
              aria-label={t('settings:agentApp.frequency')}
              disabled={disabled}
              value={project.backupInterval}
              onChange={e => onToggleSetting('backupInterval', e.target.value)}
            >
              {INTERVAL_VALUES.map(v => (
                <option key={v} value={v}>{t(`settings:agentApp.interval.${v}`)}</option>
              ))}
            </SettingsSelect>
          </SettingsRow>

          <SettingsRow label={t('settings:agentApp.backupsToKeep')} tip={t('settings:agentApp.backupsToKeepDesc')}>
            <SettingsInput
              type="number"
              className={tabStyles.number}
              aria-label={t('settings:agentApp.backupsToKeep')}
              disabled={disabled}
              min={1}
              max={30}
              value={project.backupKeep}
              onChange={e => {
                const v = parseInt(e.target.value, 10)
                if (Number.isFinite(v) && v >= 1 && v <= 30)
                  onToggleSetting('backupKeep', v)
              }}
            />
          </SettingsRow>

          {project.nextBackupAt && (
            <SettingsRow label={t('settings:agentApp.nextBackup')}>
              <span className={layout.meta}>{fmtWhen(project.nextBackupAt * 1000)}</span>
            </SettingsRow>
          )}
        </>
      )}

      {/* What is kept (or the last failure) + Back up now */}
      <SettingsRow label={summary} warning={status.lastError ? summary : undefined}>
        <Button
          variant="secondary"
          icon={busy ? <Loader2 size={14} className={styles.spinning} /> : <Archive size={14} />}
          onClick={handleBackupNow}
          disabled={busy || disabled}
        >
          {t('settings:agentApp.backupNow')}
        </Button>
      </SettingsRow>

      {/* Restore progress (busy is shared with Back up now; this row only
          shows for actual restores) */}
      <RestoreStatusLine busy={busy && restoring} targetName={project.name} />

      {/* Archive list */}
      {(backups || []).map(b => (
        <SettingsRow key={b.filename} label={fmtWhen(b.ts)}>
          <span className={layout.meta} title={b.filename}>
            {triggerLabel(b.trigger)} · {fmtSize(b.size)}
          </span>
          <IconButton
            icon={<RotateCcw size={16} />}
            onClick={() => handleRestore(b.filename, b.ts)}
            disabled={busy || disabled}
            tooltip={t('settings:agentApp.restoreThisBackup')}
            aria-label={t('settings:agentApp.restoreThisBackup')}
          />
          <IconButton
            icon={<Trash2 size={16} />}
            onClick={() => handleDeleteEntry(b.filename, b.ts)}
            disabled={busy || disabled}
            tooltip={t('settings:agentApp.deleteThisBackup')}
            aria-label={t('settings:agentApp.deleteThisBackup')}
          />
        </SettingsRow>
      ))}
    </>
  )
}

// One row per channel, in display order. Both are shared the same way: by a
// link that carries its secret; closing a channel revokes every visitor.
const SHARE_CHANNELS = [
  { id: 'lan', label: 'settings:agentApp.lan', hint: 'settings:agentApp.lanHint', create: 'settings:agentApp.createLanLink' },
  { id: 'tunnel', label: 'settings:agentApp.public', hint: 'settings:agentApp.publicHint', create: 'settings:agentApp.createTunnel' },
] as const satisfies readonly { id: ShareChannel; label: string; hint: string; create: string }[]

export type ShareChannel = 'lan' | 'tunnel'
export interface SharingInfo {
  links: Partial<Record<ShareChannel, string | null>>
  error: { channel: ShareChannel; message: string } | null
}
interface SharingControlsProps extends SharingInfo {
  pending: ShareChannel | null
  copied: ShareChannel | null
  disabled?: boolean
  handleCopy: (url: string, channel: ShareChannel) => void
  handleOpen: (channel: ShareChannel) => void
  handleClose: (channel: ShareChannel) => void
}

/** One row per share channel: its link with Copy and Stop, or Create. */
export function SharingControls({ links, error, pending, copied, disabled, handleCopy, handleOpen, handleClose }: SharingControlsProps) {
  const { t } = useTranslation(['settings', 'common'])
  return (
    <>
      {SHARE_CHANNELS.map(({ id, label, hint, create }) => {
        const link = links[id]
        return (
          <SettingsRow
            key={id}
            label={t(label)}
            tip={t(hint)}
            warning={error?.channel === id ? error.message : undefined}
          >
            {link ? (
              <>
                <code className={tabStyles.value} title={link}>{link}</code>
                <IconButton
                  icon={copied === id ? <Check size={16} /> : <Copy size={16} />}
                  tooltip={t('common:actions.copy')}
                  aria-label={`${t('common:actions.copy')}: ${t(label)}`}
                  onClick={() => handleCopy(link, id)}
                />
                <IconButton
                  icon={<Square size={16} />}
                  disabled={disabled || pending !== null}
                  tooltip={t('settings:agentApp.stop')}
                  aria-label={`${t('settings:agentApp.stop')}: ${t(label)}`}
                  onClick={() => handleClose(id)}
                />
              </>
            ) : (
              <Button
                variant="secondary"
                onClick={() => handleOpen(id)}
                disabled={disabled || pending !== null}
                icon={pending === id ? <Loader2 size={14} className={styles.spinning} /> : undefined}
              >
                {pending === id ? t('settings:agentApp.starting') : t(create)}
              </Button>
            )}
          </SettingsRow>
        )
      })}
    </>
  )
}

export interface AgentAppBackupStatus {
  lastAt?: number | null
  lastError?: string | null
  count?: number
  totalSize?: number
}

export interface AgentAppBackupEntry {
  filename: string
  ts: number // ms epoch
  trigger: 'scheduled' | 'pre_promote' | 'manual' | 'pre_delete' | 'pre_restore'
  size: number
}

export interface AgentAppSettingsProject {
  id: string
  name: string
  status: string
  port: number | null
  backendPort: number | null
  path: string
  projectType?: string
  autoLaunch: boolean
  logCleanup: boolean
  backupsEnabled: boolean
  backupInterval: 'hourly' | '6h' | 'daily' | 'weekly'
  backupKeep: number
  backupStatus?: AgentAppBackupStatus
}
