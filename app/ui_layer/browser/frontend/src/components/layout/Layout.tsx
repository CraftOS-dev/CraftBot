import { ReactNode, useEffect, useState } from 'react'
import { useLocation } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import { Menu } from 'lucide-react'
import { NavBar } from './NavBar'
import { MobileBarContext } from './MobileBar'
import { BusyBanner } from './BusyBanner'
import { useTourEnvAction } from '../../tour'
import { usePersistedState } from '../../hooks'
import { UI_STATE } from '../../store/uiState'
import { RESOURCES, useResource } from '../../store/resources'
import { useNarrowScreen } from '../../features/agentApps/appSplit'
import { ApprovalNotices } from '../Chat/ApprovalCard'
import styles from './Layout.module.css'

interface LayoutProps {
  children: ReactNode
}

export function Layout({ children }: LayoutProps) {
  const { t } = useTranslation(['nav', 'common'])
  const location = useLocation()
  // A narrow screen: the sidebar is a drawer, and one bar at the top holds the
  // button that opens it and what the page puts beside it (MobileBar).
  const narrow = useNarrowScreen()
  const [barSlot, setBarSlot] = useState<HTMLDivElement | null>(null)
  const [mobileOpen, setMobileOpen] = useState(false)
  const [collapsedPreference, setCollapsedPreference] = usePersistedState(UI_STATE.sidebar.collapsed)
  // Set when the guided tour reveals the sidebar. It overrides the saved
  // preference on screen without overwriting it, until the user toggles.
  const [revealedByTour, setRevealedByTour] = useState(false)
  // The drawer is always shown in full.
  const collapsed = collapsedPreference && !revealedByTour && !narrow

  // Pending security approvals, app-wide: their cards show in whichever chat
  // is open, and come back after a reconnect.
  useResource(RESOURCES.securityApprovals)

  // Close the mobile drawer on route change so navigating doesn't leave
  // the overlay covering the content.
  useEffect(() => {
    setMobileOpen(false)
  }, [location.pathname])

  // Close on Esc for accessibility.
  useEffect(() => {
    if (!mobileOpen) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setMobileOpen(false)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [mobileOpen])

  const toggleCollapsed = () => {
    setRevealedByTour(false)
    setCollapsedPreference(!collapsed)
  }

  // Let the guided tour reveal the sidebar before highlighting a nav item.
  useTourEnvAction('ensureSidebarVisible', () => {
    setRevealedByTour(true)
    if (narrow) setMobileOpen(true)
  })

  return (
    <div className={styles.layout}>
      <BusyBanner />
      <ApprovalNotices />
      {narrow && (
        <header className={styles.mobileBar}>
          <button
            type="button"
            className={styles.menuButton}
            onClick={() => setMobileOpen(true)}
            aria-label={t('nav:layout.openMenu')}
            aria-expanded={mobileOpen}
          >
            <Menu size={18} />
          </button>
          <div ref={setBarSlot} className={styles.mobileBarSlot} />
        </header>
      )}
      <div
        className={`${styles.backdrop} ${mobileOpen ? styles.backdropVisible : ''}`}
        onClick={() => setMobileOpen(false)}
        aria-hidden="true"
      />
      <aside
        className={`${styles.sidebar} ${mobileOpen ? styles.sidebarOpen : ''} ${collapsed ? styles.sidebarCollapsed : ''}`}
      >
        <NavBar
          collapsed={collapsed}
          onToggleCollapsed={toggleCollapsed}
          onClose={narrow ? () => setMobileOpen(false) : undefined}
        />
      </aside>
      <main className={styles.content}>
        <MobileBarContext.Provider value={narrow ? barSlot : null}>
          {children}
        </MobileBarContext.Provider>
      </main>
    </div>
  )
}
