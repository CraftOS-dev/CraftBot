/**
 * The building blocks every Settings tab is laid out with, so all tabs share
 * one structure:
 *
 *   SettingsPanel    tab title (+ count, + actions on the right)
 *   SettingsSearch   full-width search field under the title (list tabs)
 *   SettingsSection  small heading above one card
 *   SettingsRow      label on the left, its control on the right
 *   SettingsBlock    a large control (editor, list, slider) under its heading
 *   SettingsField    a long value (textarea, list) under its own label
 *   SettingsFooter   card-bottom action row (Save, Test), right-aligned
 *   SettingsEmpty    the card body when a list has nothing to show
 *
 * Controls: SettingsToggle, SettingsSelect, SettingsSegmented, SettingsInput.
 *
 * Rules: labels do the explaining. No secondary description lines; when a
 * setting genuinely needs more, pass `tip` and it shows as an (i) tooltip.
 * Transient results (saved, failed) are toasts, never inline text.
 *
 * In a dialog, give the body `settingsLayoutStyles.inModal`: sections become
 * plain groups on the dialog (no cards), set apart by space, and the
 * dialog's actions go in its footer.
 */
import type { InputHTMLAttributes, ReactNode, SelectHTMLAttributes } from 'react'
import { AlertTriangle, ChevronDown, ChevronRight, Search } from 'lucide-react'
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
  parent,
  count,
  actions,
  children,
}: {
  title: string
  /** A breadcrumb back to the page this one was opened from ("Agent App › Restaurant OS"). */
  parent?: { label: string; onClick: () => void }
  /** Muted figure next to the title, e.g. "12 / 32". */
  count?: ReactNode
  actions?: ReactNode
  children: ReactNode
}) {
  return (
    <div className={styles.panel}>
      <header className={styles.panelHeader}>
        <h2 className={styles.panelTitle}>
          {parent && (
            <>
              <button type="button" className={styles.crumb} onClick={parent.onClick}>{parent.label}</button>
              <ChevronRight size={16} className={styles.crumbSeparator} aria-hidden />
            </>
          )}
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
  collapsed,
  onToggle,
  children,
}: {
  title?: string
  tip?: Tip
  /** Small controls on the heading line, right-aligned (e.g. "Add rule"). */
  actions?: ReactNode
  /**
   * A collapsible partition (e.g. Advanced): the heading is the toggle and the
   * card shows only while open.
   */
  collapsed?: boolean
  onToggle?: () => void
  children: ReactNode
}) {
  const collapsible = !!onToggle && !!title
  return (
    <section className={styles.section}>
      {collapsible ? (
        <button
          type="button"
          className={styles.sectionToggle}
          aria-expanded={!collapsed}
          onClick={onToggle}
        >
          <h3 className={styles.sectionTitle}>{title}</h3>
          <ChevronRight size={14} className={`${styles.chevron} ${collapsed ? '' : styles.chevronOpen}`} />
        </button>
      ) : (title || actions) && (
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
      {!(collapsible && collapsed) && <div className={styles.card}>{children}</div>}
    </section>
  )
}

export function SettingsRow({
  label,
  tip,
  warning,
  icon,
  muted,
  onClick,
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
  /** Makes the whole row toggle something (an accordion item); its own button stays the keyboard target. */
  onClick?: () => void
  children?: ReactNode
}) {
  return (
    <div className={`${styles.row} ${onClick ? styles.rowClickable : ''}`} onClick={onClick}>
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

/** A long value (a textarea, a list) under its own label, in a section with other rows. */
export function SettingsField({
  label,
  tip,
  children,
}: {
  label: string
  tip?: Tip
  children: ReactNode
}) {
  return (
    <div className={styles.field}>
      <div className={styles.fieldLabel}>
        {label}
        {tip && <TipIcon label={label} tip={tip} />}
      </div>
      {children}
    </div>
  )
}

/** Actions under a block's content (an inline editor's Restore and Save), right-aligned. */
export function SettingsBlockActions({ children }: { children: ReactNode }) {
  return <div className={styles.blockActions}>{children}</div>
}

/** The disclosure chevron: right when closed, down when open. */
export function SettingsChevron({ open }: { open: boolean }) {
  return <ChevronRight size={16} className={`${styles.chevron} ${open ? styles.chevronOpen : ''}`} />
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

/**
 * Two or three mutually exclusive choices (a radio group drawn as a
 * segmented control). An option can carry a status dot, e.g. the one in use.
 */
export function SettingsSegmented<T extends string>({
  value,
  options,
  onChange,
  label,
}: {
  value: T
  options: { value: T; label: string; /** Shown in place of the label. */ icon?: ReactNode; dot?: 'on' | 'warn'; dotLabel?: string }[]
  onChange: (value: T) => void
  /** Accessible name of the group. */
  label: string
}) {
  const move = (from: number, step: number) => {
    const next = options[(from + step + options.length) % options.length]
    onChange(next.value)
  }
  return (
    <div className={styles.segmented} role="radiogroup" aria-label={label}>
      {options.map((option, index) => {
        const selected = option.value === value
        return (
          <button
            key={option.value}
            type="button"
            role="radio"
            aria-checked={selected}
            aria-label={option.icon ? option.label : undefined}
            title={option.icon ? option.label : undefined}
            tabIndex={selected ? 0 : -1}
            className={`${styles.segment} ${selected ? styles.segmentOn : ''}`}
            onClick={() => onChange(option.value)}
            onKeyDown={e => {
              if (e.key === 'ArrowRight' || e.key === 'ArrowDown') { e.preventDefault(); move(index, 1) }
              if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') { e.preventDefault(); move(index, -1) }
            }}
          >
            {option.dot && (
              <span
                className={`${styles.segmentDot} ${option.dot === 'warn' ? styles.dotWarn : styles.dotOn}`}
                title={option.dotLabel}
                aria-label={option.dotLabel}
                role="img"
              />
            )}
            {option.icon ?? option.label}
          </button>
        )
      })}
    </div>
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
