import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { Box, Globe, Loader2, MoreHorizontal, Palette, Trash2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { useLocation, useNavigate } from 'react-router-dom'
import { useWebSocket } from '../../contexts/WebSocketContext'
import { SidebarPopover } from '../../components/layout/SidebarPopover'
import { useAppSelector } from '../../store/hooks'
import { frameworkAppKey, type FrameworkInstall } from '../../store/slices/agentAppSlice'
import type { FrameworkRegistryApp, SessionInfo } from '../../types'
import type { useSortableList } from '../../hooks'
import { FrameworkAppControls } from './FrameworkAppControls'
import { FrameworkAppDelete } from './FrameworkAppDialogs'
import { frameworkKey, frameworkRoute, sessionAppKey } from './frameworkIdentity'
import type { AppPageState } from '../../pages/AgentApp/FrameworkAppPage'
import { isAppBuild } from '../../store/selectors/sessions'
import navStyles from '../../components/layout/NavBar.module.css'
import styles from './FrameworkAppList.module.css'

export type SidebarAppEntry =
  | { kind: 'framework'; id: string; app: FrameworkRegistryApp }
  | { kind: 'pending'; id: string; session: SessionInfo }
  | { kind: 'installing'; id: string; install: FrameworkInstall }

/** Registry apps, pending builds and running installs share the existing sidebar layout. */
export function FrameworkAppList({ entries, renderPending, renderBuildDot, sortable, onOpen, onMenuOpen, otherMenuOpen, flyout = false }: {
  entries: SidebarAppEntry[]
  renderPending?: (session: SessionInfo) => ReactNode
  /** The state of an app's build under way; an app's sessions show theirs in their own rows. */
  renderBuildDot?: (app: FrameworkRegistryApp) => ReactNode
  sortable?: ReturnType<typeof useSortableList>
  onOpen?: () => void
  onMenuOpen?: () => void
  otherMenuOpen?: boolean
  flyout?: boolean
}) {
  const { t } = useTranslation(['agentapp', 'nav', 'common'])
  const navigate = useNavigate()
  const location = useLocation()
  const { requestAgentAppList } = useWebSocket()
  const selected = new URLSearchParams(location.search)
  // The app itself is open, or its build. A session that opens with the app is not the app.
  const viewedBuild = useAppSelector(state => state.sessions.sessions.find(session => isAppBuild(session) && location.pathname === `/session/${session.id}`))
  const viewedBuildApp = sessionAppKey(viewedBuild?.agentAppFrameworkKey)
  // Its own page, or a new session in it.
  const isOpen = (app: FrameworkRegistryApp) => ['/framework-app', '/session/new'].includes(location.pathname)
    && selected.get('path') === app.path && selected.get('id') === app.id
  const snapshot = useAppSelector(state => state.agentApp.framework)
  const jobs = useAppSelector(state => state.agentApp.frameworkLifecycle)
  const connected = useAppSelector(state => state.connection.connected)
  const [menu, setMenu] = useState<{ key: string; anchor: DOMRect } | null>(null)
  const [deleting, setDeleting] = useState<FrameworkRegistryApp | null>(null)
  const menuButton = useRef<HTMLButtonElement | null>(null)
  const menuApp = snapshot.apps.find(app => frameworkAppKey(app.path, app.id) === menu?.key)
  useEffect(() => { if (otherMenuOpen) setMenu(null) }, [otherMenuOpen])
  // Bring a new install's row into view once; later renders leave the scroll alone.
  const revealedInstalls = useRef(new Set<string>())
  const revealInstall = (id: string) => (el: HTMLElement | null) => {
    if (!el || flyout || revealedInstalls.current.has(id)) return
    revealedInstalls.current.add(id)
    el.scrollIntoView({ block: 'nearest' })
  }

  // Registry notices can move the row without scrolling.
  // Keep an open menu attached to its button when that happens.
  useLayoutEffect(() => {
    if (!menu || !menuButton.current) return
    const anchor = menuButton.current.getBoundingClientRect()
    if (anchor.top !== menu.anchor.top || anchor.left !== menu.anchor.left) {
      setMenu({ ...menu, anchor })
    }
  })

  useEffect(() => {
    if (!menu) return
    const close = () => setMenu(null)
    const escape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        close()
        menuButton.current?.focus()
      }
    }
    document.addEventListener('mousedown', close)
    document.addEventListener('keydown', escape)
    window.addEventListener('blur', close)
    window.addEventListener('resize', close)
    window.addEventListener('scroll', close, true)
    return () => {
      document.removeEventListener('mousedown', close)
      document.removeEventListener('keydown', escape)
      window.removeEventListener('blur', close)
      window.removeEventListener('resize', close)
      window.removeEventListener('scroll', close, true)
    }
  }, [menu])

  const hasApps = entries.length > 0
  if (!hasApps && snapshot.status === 'success' && !deleting) return null
  const stale = !connected || snapshot.status !== 'success'
  const statusLabel = (status: FrameworkRegistryApp['status']) => {
    const label = t(`registry.status.${status}`)
    return stale ? t('registry.lastKnown', { status: label }) : label
  }

  return <section className={styles.registry} aria-label={t('registry.title')}>
    {connected &&!snapshot.hasSnapshot && (snapshot.status === 'loading' || snapshot.status === 'idle') &&
      <p className={styles.notice} role="status"><Loader2 size={12} className={styles.spinner} />{t('registry.loading')}</p>}
    {snapshot.status === 'error' && <p className={styles.notice} role="alert" title={snapshot.error || undefined}>
      {t('registry.failed')}
    </p>}
    <ul className={`${styles.list} ${flyout ? styles.flyoutList : ''}`}>
      {entries.map(entry => {
        if (entry.kind === 'pending') return <li key={entry.id} ref={sortable?.rowRef(entry.id)} style={sortable?.rowStyle(entry.id)}>{renderPending?.(entry.session)}</li>
        if (entry.kind === 'installing') {
          const label = t('registry.installingApp', { name: entry.install.name })
          // Not a button: there is nothing to open until the registry lists the app.
          return <li key={entry.id} ref={sortable?.rowRef(entry.id)} style={sortable?.rowStyle(entry.id)}>
            <div ref={revealInstall(entry.id)} className={navStyles.sessionRow} role="status" aria-label={label} title={label}>
              <div className={`${flyout ? `${navStyles.flyoutItem} ${styles.flyoutButton}` : navStyles.agentAppTab} ${styles.installing}`}>
                <span className={flyout ? navStyles.flyoutItemIcon : navStyles.agentAppTabIcon}>
                  <Loader2 size={13} className={navStyles.spinner} aria-hidden="true" />
                </span>
                <span className={flyout ? navStyles.flyoutItemLabel : navStyles.agentAppTabLabel}>{entry.install.name}</span>
                <span className={styles.installingHint} aria-hidden="true">{t('registry.installing')}</span>
              </div>
            </div>
          </li>
        }
        const app = entry.app
        const key = frameworkAppKey(app.path, app.id)
        const busy = jobs[key]?.status === 'running'
        const active = isOpen(app)
          || viewedBuildApp === frameworkKey(app.path, app.id)
        const dimmed = app.status !== 'running' && !busy
        return <li key={entry.id} ref={sortable?.rowRef(entry.id)} style={sortable?.rowStyle(entry.id)} className={sortable?.draggingId === entry.id ? navStyles.rowDragging : undefined}>
          <div className={`${navStyles.sessionRow} ${navStyles.agentAppRow} ${active ? navStyles.agentAppRowActive : ''} ${dimmed ? navStyles.agentAppRowDimmed : ''}`}>
            <button className={flyout
              ? `${navStyles.flyoutItem} ${styles.flyoutButton} ${active ? navStyles.flyoutItemActive : ''} ${dimmed ? navStyles.flyoutItemDimmed : ''}`
              : `${navStyles.agentAppTab} ${active ? navStyles.agentAppTabActive : ''}`}
              title={`${app.name} · ${statusLabel(app.status)}\n${app.path}`}
              aria-label={t('registry.open', { name: app.name })}
              aria-current={active ? 'page' : undefined}
              {...sortable?.handleProps(entry.id)}
              onClick={() => {
                setMenu(null)
                navigate(frameworkRoute(app.path, app.id))
                onOpen?.()
              }}>
              <span className={flyout ? navStyles.flyoutItemIcon : navStyles.agentAppTabIcon}>
                {busy ? <Loader2 size={13} className={navStyles.spinner} /> : app.connection ? <Globe size={13} aria-hidden="true" /> : <Box size={13} aria-hidden="true" />}
              </span>
              <span className={flyout ? navStyles.flyoutItemLabel : navStyles.agentAppTabLabel}>{app.name}</span>
              {renderBuildDot?.(app)}
            </button>
            <button className={navStyles.sessionMenuButton}
              aria-label={`${t('nav:sessionMenu.options')}: ${app.name}`} title={t('nav:sessionMenu.options')}
              aria-haspopup="menu" aria-expanded={menu?.key === key}
              onMouseDown={event => event.stopPropagation()}
              onClick={event => {
                onMenuOpen?.()
                menuButton.current = event.currentTarget
                setMenu(menu?.key === key ? null : { key, anchor: event.currentTarget.getBoundingClientRect() })
              }}>
              <MoreHorizontal size={14} />
            </button>
          </div>
        </li>
      })}
    </ul>
    {menu && menuApp && <SidebarPopover anchor={menu.anchor} className={navStyles.sessionMenu} role="menu">
      <FrameworkAppControls app={menuApp} menu />
      <button className={navStyles.sessionMenuItem} disabled={stale || menuApp.status === 'missing'}
        onClick={() => {
          // The app's panel, open at its theme.
          setMenu(null)
          navigate(frameworkRoute(menuApp.path, menuApp.id), { state: { openTheme: true } satisfies AppPageState })
          onOpen?.()
        }}>
        <Palette size={13} />{t('page.theme')}
      </button>
      <button className={`${navStyles.sessionMenuItem} ${navStyles.sessionMenuItemDanger}`}
        disabled={stale || jobs[frameworkAppKey(menuApp.path, menuApp.id)]?.status === 'running'}
        onClick={() => { setDeleting(menuApp); setMenu(null) }}>
        <Trash2 size={13} />{menuApp.connection ? 'Disconnect' : t('common:actions.delete')}
      </button>
    </SidebarPopover>}
    {deleting && <FrameworkAppDelete app={deleting} onClose={() => setDeleting(null)} onDeleted={() => {
      setDeleting(null)
      requestAgentAppList()
      if (isOpen(deleting)) navigate('/')
    }} />}
  </section>
}
