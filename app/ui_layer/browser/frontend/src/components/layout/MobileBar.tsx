import { createContext, useContext, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import styles from './Layout.module.css'

/** The place beside the menu button in a narrow screen's top bar; null on a
 *  wide screen, which has no top bar. */
export const MobileBarContext = createContext<HTMLElement | null>(null)

/** What a page shows in the top bar of a narrow screen: its name, its own
 *  controls, or both. Renders nothing on a wide screen. */
export function MobileBar({ title, children }: { title?: string; children?: ReactNode }) {
  const slot = useContext(MobileBarContext)
  if (!slot) return null
  return createPortal(<>
    {title !== undefined && <h1 className={styles.mobileTitle}>{title}</h1>}
    {children}
  </>, slot)
}
