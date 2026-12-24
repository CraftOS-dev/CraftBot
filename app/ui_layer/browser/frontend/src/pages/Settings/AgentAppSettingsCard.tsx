import type { ReactNode } from 'react'
import { Copy } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { IconButton } from '../../components/ui/IconButton'
import { SettingsRow, SettingsSection, SettingsToggle } from './SettingsLayout'
import tabStyles from './AgentAppSettings.module.css'

// The pieces an Agent App's settings are built from, in its own panel and in
// Settings. They render the shared SettingsLayout sections and rows.

/** The app's facts (ports, id, account) and its folder, one row each. */
export function AppSettingsInfo({ title, rows, path }: { title?: string; rows: { label: string; value: ReactNode }[]; path: string }) {
  const { t } = useTranslation('settings')
  return (
    <SettingsSection title={title}>
      {rows.map(row => (
        <SettingsRow key={row.label} label={row.label}>
          <span className={tabStyles.value}>{row.value}</span>
        </SettingsRow>
      ))}
      <SettingsRow label={t('agentApp.path')}>
        <span className={tabStyles.value} title={path}>{path}</span>
        <IconButton
          icon={<Copy size={16} />}
          tooltip={t('agentApp.copyPath')}
          aria-label={t('agentApp.copyPath')}
          onClick={() => void navigator.clipboard.writeText(path)}
        />
      </SettingsRow>
    </SettingsSection>
  )
}

/** One switch: the label explains it; a longer description is its tooltip. */
export function AppSettingsToggle({ label, description, warning, checked, disabled, onChange }: {
  label: string
  description?: string
  /** A problem with this setting (e.g. the last start failed), shown as a warning icon. */
  warning?: string
  checked: boolean
  disabled?: boolean
  onChange: (value: boolean) => void
}) {
  return (
    <SettingsRow label={label} tip={description} warning={warning || undefined}>
      <SettingsToggle label={label} checked={checked} disabled={disabled} onChange={onChange} />
    </SettingsRow>
  )
}
