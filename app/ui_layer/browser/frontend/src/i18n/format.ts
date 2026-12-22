import i18n from './config'

// Date/number formatting follows the active UI language, not the browser locale.
// Intl handles every language we ship (en, ja, zh-CN, zh-TW, ko, es, id)
// natively, including the Simplified/Traditional Chinese distinction.
function activeLocale(): string {
  return i18n.language || 'en'
}

// Building an Intl formatter costs far more than using one, and the chat
// timeline formats a time for every message and a date for every day
// divider each time it renders. One formatter is built per locale and set
// of options, and reused.
const formatters = new Map<string, Intl.NumberFormat | Intl.DateTimeFormat>()

function formatterFor<T extends Intl.NumberFormat | Intl.DateTimeFormat>(
  kind: string, options: object | undefined, build: (locale: string) => T,
): T {
  const locale = activeLocale()
  const key = kind + '|' + locale + '|' + JSON.stringify(options ?? null)
  let formatter = formatters.get(key) as T | undefined
  if (!formatter) {
    formatter = build(locale)
    formatters.set(key, formatter)
  }
  return formatter
}

const dateFormatter = (options: Intl.DateTimeFormatOptions) =>
  formatterFor('date', options, locale => new Intl.DateTimeFormat(locale, options))

export function formatNumber(value: number, options?: Intl.NumberFormatOptions): string {
  return formatterFor('number', options, locale => new Intl.NumberFormat(locale, options)).format(value)
}

export function formatDate(
  value: Date | number,
  options: Intl.DateTimeFormatOptions = { year: 'numeric', month: 'long', day: 'numeric' },
): string {
  return dateFormatter(options).format(value)
}

export function formatTime(
  value: Date | number,
  options: Intl.DateTimeFormatOptions = { hour: 'numeric', minute: '2-digit' },
): string {
  return dateFormatter(options).format(value)
}

export function formatDateTime(
  value: Date | number,
  options: Intl.DateTimeFormatOptions = {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
  },
): string {
  return dateFormatter(options).format(value)
}

/** Locale-aware string comparison for sorting user-facing lists. */
export function localeCompare(a: string, b: string): number {
  return a.localeCompare(b, activeLocale())
}

/** Join fragments into a natural-language list ("a, b, and c") in the active locale. */
export function formatList(
  items: string[],
  type: 'conjunction' | 'disjunction' = 'conjunction',
): string {
  return new Intl.ListFormat(activeLocale(), { style: 'long', type }).format(items)
}
