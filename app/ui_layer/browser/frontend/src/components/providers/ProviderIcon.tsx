import { Sparkles } from 'lucide-react'
import styles from './ProviderIcon.module.css'

// A model provider's brand mark, keyed by provider id (the backend's
// PROVIDER_INFO keys). The marks are static SVG files bundled from
// ./icons (sources and licenses in icons/NOTICE.md) and drawn inline, so a
// single-colour mark (fill="currentColor") follows the theme's text colour.
const RAW = import.meta.glob('./icons/*.svg', {
  query: '?raw',
  import: 'default',
  eager: true,
}) as Record<string, string>

const SVG_BY_ID: Record<string, string> = Object.fromEntries(
  Object.entries(RAW).map(([path, svg]) => [path.replace(/^.*\/(.+)\.svg$/, '$1'), svg]),
)

export function ProviderIcon({ id, size = 16 }: { id: string; size?: number }) {
  const svg = SVG_BY_ID[id]
  const box = { width: size, height: size }
  if (!svg) {
    return (
      <span className={styles.icon} style={box} aria-hidden="true">
        <Sparkles size={Math.round(size * 0.85)} />
      </span>
    )
  }
  return (
    <span
      className={styles.icon}
      style={box}
      aria-hidden="true"
      dangerouslySetInnerHTML={{ __html: svg }}
    />
  )
}
