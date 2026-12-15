import '@fontsource/noto-emoji/400.css'
import styles from './ChoiceGrid.module.css'

// One small icon in front of each choice of the optional setup ("Set up
// more"), as in craftbot-live's onboarding. Not words, so not translated; an
// id the table does not know simply shows none. Drawn by the monochrome Noto
// Emoji font (self-hosted): single-colour line drawings, the same on every
// device, instead of the device's own colour emoji.
const GOAL_ICONS: Record<string, string> = {
  company: '🏢',
  marketing: '📣',
  sales: '🤝',
  engineering: '💻',
  finance_legal: '⚖️',
  research_product: '🔍',
  operations: '⚙️',
  self_improvement: '🌱',
  fun: '🎉',
  other: '✨',
}

const PRIORITY_ICONS: Record<string, Record<string, string>> = {
  company: { run_company: '🧭', investors: '💼', financial_planning: '📊' },
  marketing: {
    all_marketing: '🎯',
    content: '✍️',
    social: '📱',
    seo: '🔎',
    ads: '💸',
    email: '📧',
    video: '🎬',
    pr: '📰',
    community: '👥',
    growth: '📈',
  },
  sales: { all_sales: '🏆', sales_ops: '📊', partnerships: '🤝', customer_success: '😊', support: '💬' },
  engineering: { python: '🐍', frontend: '🖥️', devops: '☁️', qa: '🐞', docs: '📘' },
  finance_legal: { bookkeeping: '🧾', tax: '🏛️', legal: '📜', compliance: '🛡️' },
  research_product: { research: '🔬', data: '📊', competitors: '👀', ux_research: '🗣️', product: '🗺️' },
  operations: {
    all_operations: '⚙️',
    projects: '📋',
    // Single code points only: the font is split into pieces by character,
    // so an emoji joined from several would draw as two symbols.
    hiring: '📝',
    documents: '📄',
    events: '🎟️',
    sourcing: '🔍',
    knowledge_base: '📚',
    localization: '🌍',
    grants: '🎁',
  },
  self_improvement: { learn: '🎓', habits: '⏰', writing: '✍️', personal_brand: '🌟' },
  fun: { trips: '✈️', create: '🎥', build: '🎮', explore: '🔭', events: '🎈' },
}

/** The "Something else" option every list ends with. */
export const OTHER_CHOICE = 'other'
const OTHER_ICON = '✨'

/** Icon for a goal, or for a priority of `goal`. */
export function choiceIcon(id: string, goal?: string | null): string | undefined {
  if (id === OTHER_CHOICE) return OTHER_ICON
  return goal ? PRIORITY_ICONS[goal]?.[id] : GOAL_ICONS[id]
}

/** A two-column grid of choice rows: a small icon, then the label. */
export function ChoiceGrid({
  options,
  value,
  onSelect,
  labelledBy,
}: {
  options: { id: string; label: string; icon?: string }[]
  value: string
  onSelect: (id: string) => void
  labelledBy?: string
}) {
  return (
    <div role="radiogroup" aria-labelledby={labelledBy} className={styles.options}>
      {options.map(option => {
        const selected = option.id === value
        return (
          <button
            key={option.id}
            type="button"
            role="radio"
            aria-checked={selected}
            onClick={() => onSelect(option.id)}
            className={`${styles.option} ${selected ? styles.optionSelected : ''}`}
          >
            {option.icon && (
              // Without the emoji-presentation selector (U+FE0F), which asks
              // the browser for a colour emoji font: these are drawn by the
              // monochrome Noto Emoji.
              <span aria-hidden="true" className={styles.optionIcon}>
                {option.icon.replace(/️/g, '')}
              </span>
            )}
            <span className={styles.optionLabel}>{option.label}</span>
          </button>
        )
      })}
    </div>
  )
}
