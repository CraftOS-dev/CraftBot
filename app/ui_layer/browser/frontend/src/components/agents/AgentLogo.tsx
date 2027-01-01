import { Bot } from 'lucide-react'
import styles from './AgentLogo.module.css'

// The logo of another agent, keyed by its id in the import
// (app/agent_import/harnesses.py). Static files from ./icons (source and
// license in icons/NOTICE.md), drawn inline: a single-colour logo follows the
// theme's text colour.
const RAW = import.meta.glob('./icons/*.svg', { query: '?raw', import: 'default', eager: true }) as Record<string, string>

export function AgentLogo({ id, size = 28 }: { id: string; size?: number }) {
  const svg = RAW[`./icons/${id}.svg`]
  const box = { width: size, height: size }
  if (!svg) return <span className={styles.logo} style={box} aria-hidden="true"><Bot size={size} strokeWidth={1.5} /></span>
  return <span className={styles.logo} style={box} aria-hidden="true" dangerouslySetInnerHTML={{ __html: svg }} />
}
