import type { ReactNode } from 'react'
import { ChevronRight } from 'lucide-react'
import { SettingsBlock } from '../../pages/Settings/SettingsLayout'
import styles from './AppSettings.module.css'

/** A line in a settings section that opens a short list under it. */
export function AppFold({ label, open, onToggle, items }: {
  label: string
  open: boolean
  onToggle: () => void
  items: { key: string; icon: ReactNode; text: ReactNode }[]
}) {
  return <SettingsBlock>
    <div className={styles.foldGroup}>
      <button type="button" className={styles.fold} aria-expanded={open} onClick={onToggle}>
        {label}
        <ChevronRight size={14} className={`${styles.chevron} ${open ? styles.chevronOpen : ''}`} />
      </button>
      {open && <ul className={styles.foldList}>
        {items.map(item => <li key={item.key} className={styles.foldItem}>{item.icon}<span>{item.text}</span></li>)}
      </ul>}
    </div>
  </SettingsBlock>
}
