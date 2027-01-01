import { ANTENNA_D, CHEST_D, FOREHEAD_D, LEFT_EYE_D, RIGHT_EYE_D } from './mascotPaths'

// The user's own colors for the mascot: one for its body, one for its antenna
// and eyes. Everything a mascot is drawn with follows from the two, as CSS
// variables on the page (mascotStyleSheet), so every mascot on screen, also
// one that is moving, changes together.

export interface MascotColors {
  /** '#RRGGBB' */
  body: string
  /** The antenna and the eyes, '#RRGGBB'. */
  accent: string
}

export const ORIGINAL_COLORS: MascotColors = { body: '#FFFEFE', accent: '#FF4F19' }

export const BODY_COLORS = ['#FFFEFE', '#FFE7C2', '#FFC9BC', '#D9C7FF', '#BFE0FF', '#BFEFCB', '#5B5F6B', '#1B1C20']
export const ACCENT_COLORS = ['#FF4F19', '#E8A400', '#28B86B', '#2F86FF', '#8E57FF', '#FF4FA0', '#FFFFFF', '#1B1C20']

const HEX = /^#[0-9a-f]{6}$/i

/** Colors as they were saved; a missing or damaged one is the original. */
export function readMascotColors(value: unknown): MascotColors {
  const saved = (value ?? {}) as Partial<Record<keyof MascotColors, unknown>>
  const read = (key: keyof MascotColors) => {
    const color = saved[key]
    return typeof color === 'string' && HEX.test(color) ? color.toUpperCase() : ORIGINAL_COLORS[key]
  }
  return { body: read('body'), accent: read('accent') }
}

export const isOriginal = (colors: MascotColors) =>
  colors.body === ORIGINAL_COLORS.body && colors.accent === ORIGINAL_COLORS.accent

// ── Staying visible ─────────────────────────────────────────────────

const channels = (hex: string) => [1, 3, 5].map(at => parseInt(hex.slice(at, at + 2), 16))

function luminance(hex: string): number {
  const [r, g, b] = channels(hex).map(value => {
    const v = value / 255
    return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4
  })
  return 0.2126 * r + 0.7152 * g + 0.0722 * b
}

/** 1 (the same) to 21 (black on white). */
export function contrast(a: string, b: string): number {
  const [light, dark] = [luminance(a), luminance(b)].sort((x, y) => y - x)
  return (light + 0.05) / (dark + 0.05)
}

function mix(from: string, to: string, amount: number): string {
  const target = channels(to)
  return `#${channels(from).map((v, i) => Math.round(v + (target[i] - v) * amount).toString(16).padStart(2, '0')).join('')}`.toUpperCase()
}

const FACE_CONTRAST = 1.9
const EDGE_CONTRAST = 1.4

/** The eyes have the antenna's color, made darker or lighter only as far as
 *  the face needs to be seen on the body. */
export function eyeColor({ body, accent }: MascotColors): string {
  const towards = luminance(body) > 0.3 ? '#000000' : '#FFFFFF'
  for (let amount = 0; amount < 1; amount += 0.05) {
    const color = amount ? mix(accent, towards, amount) : accent
    if (contrast(color, body) >= FACE_CONTRAST) return color
  }
  return towards
}

// The page behind the mascot in each theme, and the line that sets off a part
// that has nearly the same color (variables.css: --bg-primary, text colors).
const THEMES = {
  light: { page: '#FFFFFF', line: 'var(--text-muted, #75726D)' },
  dark: { page: '#191919', line: 'var(--text-tertiary, #7E7D7A)' },
}

/** The page's rules for these colors, one per theme: a theme switch needs no
 *  script. */
export function mascotStyleSheet(colors: MascotColors): string {
  const eyes = eyeColor(colors)
  return Object.entries(THEMES).map(([theme, { page, line }]) => {
    const edge = (color: string) => (contrast(color, page) < EDGE_CONTRAST ? line : 'transparent')
    return `[data-theme="${theme}"]{--mascot-body:${colors.body};--mascot-accent:${colors.accent};--mascot-eyes:${eyes};`
      + `--mascot-body-edge:${edge(colors.body)};--mascot-accent-edge:${edge(colors.accent)}}`
  }).join('')
}

/** The mascot as a picture, for the browser tab: a data: URL. It stands on
 *  whatever color the browser gives its tabs, so it always has a thin edge. */
export function mascotIcon(colors: MascotColors): string {
  const part = (d: string, fill: string, transform: string) =>
    `<path d="${d}" fill="${fill}" stroke="#808080" stroke-width="3" paint-order="stroke" transform="${transform}"/>`
  const eye = (d: string, transform: string) => `<path d="${d}" fill="${eyeColor(colors)}" transform="${transform}"/>`
  return `data:image/svg+xml,${encodeURIComponent(
    `<svg xmlns="http://www.w3.org/2000/svg" viewBox="-8 0 180 200">`
    + part(FOREHEAD_D, colors.accent, 'translate(52,31) scale(1,0.94)')
    + part(CHEST_D, colors.body, 'translate(52,31) scale(1,0.94)')
    + eye(LEFT_EYE_D, 'translate(82,93)') + eye(RIGHT_EYE_D, 'translate(123.25,92.75)')
    + part(ANTENNA_D, colors.accent, 'translate(52,2)') + '</svg>',
  )}`
}
