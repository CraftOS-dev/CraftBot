import { Children, isValidElement, type ReactNode } from 'react'
import { Copy } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { IconButton } from '../../components/ui/IconButton'
import { SettingsRow, SettingsSection, SettingsToggle } from './SettingsLayout'
import { BackupControls, SharingControls } from './AgentAppSettingsControls'
import tabStyles from './AgentAppSettings.module.css'

// The pieces an Agent App's expanded settings are built from, shared by both
// app runtimes. They render the shared SettingsLayout sections and rows.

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
export function AppSettingsToggle({ label, description, warning, checked, disabled, onChange, children }: {
  label: string
  description?: string
  /** A problem with this setting (e.g. the last start failed), shown as a warning icon. */
  warning?: string
  checked: boolean
  disabled?: boolean
  onChange: (value: boolean) => void
  /** Kept for callers; every row in a card is already divided from the next. */
  divider?: boolean
  /** Extra controls placed before the switch (e.g. "View requests"). */
  children?: ReactNode
}) {
  return (
    <SettingsRow label={label} tip={description} warning={warning || undefined}>
      {children}
      <SettingsToggle label={label} checked={checked} disabled={disabled} onChange={onChange} />
    </SettingsRow>
  )
}

// Children that already render SettingsRows; anything else (a status line, a
// list) is padded to line up with the rows around it.
const ROW_COMPONENTS: ReadonlySet<unknown> = new Set([AppSettingsToggle, BackupControls, SharingControls, SettingsRow])

/** A titled card in an app's expanded settings. */
export function AppSettingsSection({ title, children }: { title: string; children: ReactNode }) {
  return (
    <SettingsSection title={title}>
      {/* `error && <p>` leaves '' behind while there is no error. */}
      {Children.toArray(children).filter(child => child !== '').map((child, index) =>
        isValidElement(child) && ROW_COMPONENTS.has(child.type)
          ? child
          : <div key={isValidElement(child) && child.key !== null ? child.key : index} className={tabStyles.extra}>{child}</div>,
      )}
    </SettingsSection>
  )
}
