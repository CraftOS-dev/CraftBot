/**
 * The building blocks every Settings tab is laid out with, so all tabs share
 * one structure:
 *
 *   SettingsPanel    tab title (+ count, + actions on the right)
 *   SettingsSearch   full-width search field under the title (list tabs)
 *   SettingsSection  small heading above one card
 *   SettingsRow      label on the left, its control on the right
 *   SettingsBlock    a large control (editor, list, slider) under its heading
 *   SettingsFooter   card-bottom action row (Save, Test), right-aligned
 *   SettingsEmpty    the card body when a list has nothing to show
 *
 * Controls: SettingsToggle, SettingsSelect, SettingsInput.
 *
 * Rules: labels do the explaining. No secondary description lines; when a
 * setting genuinely needs more, pass `tip` and it shows as an (i) tooltip.
 * Transient results (saved, failed) are toasts, never inline text.
 */
import type { InputHTMLAttributes, ReactNode, SelectHTMLAttributes } from 'react'
import { AlertTriangle, ChevronDown, Search } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { InfoTip } from '../../components/ui'
import styles from './SettingsLayout.module.css'

type Tip = string | string[]

/** The (i) tooltip; its accessible name says what it explains ("About Checklist"). */
function TipIcon({ label, tip }: { label: string; tip: Tip }) {
  const { t } = useTranslation('settings')
  return <InfoTip label={t('layout.about', { name: label })} lines={Array.isArray(tip) ? tip : [tip]} />
}

/** A state that needs attention: a warning triangle with the reason as its tooltip. */
function WarningIcon({ label, warning }: { label: string; warning: Tip }) {
  const { t } = useTranslation('settings')
  return (
    <InfoTip
      label={t('layout.attention', { name: label })}
      lines={Array.isArray(warning) ? warning : [warning]}
      icon={<AlertTriangle size={13} className={styles.warningIcon} />}
    />
  )
}

const labelText = (label: ReactNode) => (typeof label === 'string' ? label : '')

export function SettingsPanel({
  title,
  count,
  actions,
  children,
}: {
  title: string
  /** Muted figure next to the title, e.g. "12 / 32". */
  count?: ReactNode
  actions?: ReactNode
  children: ReactNode
}) {
  return (
    <div className={styles.panel}>
      <header className={styles.panelHeader}>
        <h2 className={styles.panelTitle}>
          {title}
          {count !== undefined && count !== null && <span className={styles.panelCount}>{count}</span>}
        </h2>
        {actions && <div className={styles.panelActions}>{actions}</div>}
      </header>
      {children}
    </div>
  )
}

export function SettingsSearch({
  value,
  onChange,
  placeholder,
  inputProps,
}: {
  value: string
  onChange: (value: string) => void
  placeholder: string
  /** Extra attributes for the field (e.g. password-manager opt-outs). */
  inputProps?: InputHTMLAttributes<HTMLInputElement> & Record<`data-${string}`, string>
}) {
  return (
    <div className={styles.search}>
      <Search size={14} className={styles.searchIcon} />
      <input
        type="text"
        aria-label={placeholder}
        {...inputProps}
        className={styles.searchInput}
        value={value}
        onChange={e => onChange(e.target.value)}
        placeholder={placeholder}
      />
    </div>
  )
}

export function SettingsSection({
  title,
  tip,
  actions,
  children,
}: {
  title?: string
  tip?: Tip
  /** Small controls on the heading line, right-aligned (e.g. "Add rule"). */
  actions?: ReactNode
  children: ReactNode
}) {
  return (
    <section className={styles.section}>
      {(title || actions) && (
        <div className={styles.sectionHeading}>
          {title && (
            <h3 className={styles.sectionTitle}>
              {title}
              {tip && <TipIcon label={title} tip={tip} />}
            </h3>
          )}
          {actions && <div className={styles.sectionActions}>{actions}</div>}
        </div>
      )}
      <div className={styles.card}>{children}</div>
    </section>
  )
}

export function SettingsRow({
  label,
  tip,
  warning,
  icon,
  muted,
  children,
}: {
  label: ReactNode
  tip?: Tip
  /** A state that needs attention (e.g. "needs setup"): a warning triangle with this tooltip. */
  warning?: Tip
  /** Leading icon or logo (list rows). */
  icon?: ReactNode
  /** Dims the label, e.g. a disabled item in a list. */
  muted?: boolean
  children?: ReactNode
}) {
  return (
    <div className={styles.row}>
      <div className={`${styles.rowLabel} ${muted ? styles.rowLabelMuted : ''}`}>
        {icon && <span className={styles.rowIcon}>{icon}</span>}
        <span className={styles.rowLabelText}>{label}</span>
        {tip && <TipIcon label={labelText(label)} tip={tip} />}
        {warning && <WarningIcon label={labelText(label)} warning={warning} />}
      </div>
      {children && <div className={styles.rowControl}>{children}</div>}
    </div>
  )
}

export function SettingsBlock({ children }: { children: ReactNode }) {
  return <div className={styles.block}>{children}</div>
}

export function SettingsFooter({ children }: { children: ReactNode }) {
  return <div className={styles.footer}>{children}</div>
}

export function SettingsEmpty({ children }: { children: ReactNode }) {
  return <div className={styles.empty}>{children}</div>
}

export function SettingsToggle({
  checked,
  onChange,
  disabled,
  label,
}: {
  checked: boolean
  onChange: (checked: boolean) => void
  disabled?: boolean
  /** Accessible name; the row label usually says the same. */
  label: string
}) {
  return (
    <input
      type="checkbox"
      role="switch"
      className={styles.toggle}
      checked={checked}
      disabled={disabled}
      aria-label={label}
      onChange={e => onChange(e.target.checked)}
    />
  )
}

export function SettingsSelect({ className, children, ...props }: SelectHTMLAttributes<HTMLSelectElement>) {
  return (
    <span className={styles.selectWrap}>
      <select {...props} className={`${styles.select} ${className ?? ''}`}>
        {children}
      </select>
      <ChevronDown size={14} className={styles.selectChevron} />
    </span>
  )
}

export function SettingsInput({
  wide,
  className,
  ...props
}: InputHTMLAttributes<HTMLInputElement> & {
  /** Fill the width (inside a SettingsBlock) instead of the 240px row field. */
  wide?: boolean
}) {
  return <input {...props} className={`${styles.input} ${wide ? styles.inputWide : ''} ${className ?? ''}`} />
}

/** Shared class names for tab-specific pieces that must match (textareas, mono logs). */
export const settingsLayoutStyles = styles
