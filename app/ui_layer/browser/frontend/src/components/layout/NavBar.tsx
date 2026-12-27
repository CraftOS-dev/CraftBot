import React, { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { useLocation, useNavigate } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import {
  MessageSquare,
  MessageCircle,
  FolderOpen,
  Settings,
  Waypoints,
  Box,
  PanelLeftClose,
  PanelLeftOpen,
  ChevronRight,
  Plus,
  MoreHorizontal,
  X,
  Info,
  Pencil,
  SquarePen,
  Eraser,
  Trash2,
  Sparkles,
  Pin,
  PinOff,
} from 'lucide-react'
import { useWebSocket } from '../../contexts/WebSocketContext'
import { useTheme } from '../../contexts/ThemeContext'
import { prewarmChat } from '../Chat/ChatPrewarm'
import { FrameworkAppList, type SidebarAppEntry } from '../../features/agentApps/FrameworkAppList'
import { frameworkKey, frameworkRoute, sessionAppKey } from '../../features/agentApps/frameworkIdentity'
import { CreateAgentAppModal } from '../ui/CreateAgentAppModal'
import { tourAnchorProps, useTourEnvAction, type TourAnchorId } from '../../tour'
import { applySavedOrder, usePersistedState, useSkillCreator, useSortableList } from '../../hooks'
import { SkillCreatorModal } from '../ui/SkillCreatorModal'
import type { FrameworkRegistryApp, SessionInfo } from '../../types'
import { useAppSelector } from '../../store/hooks'
import { UI_STATE } from '../../store/uiState'
import { selectSkillMeta } from '../../store/selectors/agent'
import { isAppBuild, sessionApp, selectMainSession, selectChatSessions, selectPendingFrameworkApps, selectSessions } from '../../store/selectors/sessions'
import { selectLastMessageIdBySession } from '../../store/selectors/messages'
import { selectBackgroundTaskCounts } from '../../store/selectors/activity'
import { TopBar } from './TopBar'
import { SidebarPopover } from './SidebarPopover'
import styles from './NavBar.module.css'

interface NavItem {
  id: string
  label: string
  icon: React.ReactNode
  path: string
  tourAnchor?: TourAnchorId
}

// Sidebar title with a typewriter reveal: when the auto-title replaces the
// "New chat" placeholder, the new name types in character by character with
// a blinking caret. Manual renames and any other title change swap
// instantly — the animation marks only the LLM-generated christening.
function AnimatedSessionTitle({ title }: { title: string }) {
  const [display, setDisplay] = useState(title)
  const [typing, setTyping] = useState(false)
  const prevRef = useRef(title)

  useEffect(() => {
    const prev = prevRef.current
    prevRef.current = title
    if (title === prev) return
    if (prev.trim().toLowerCase() !== 'new chat') {
      setDisplay(title)
      return
    }
    setTyping(true)
    setDisplay('')
    let i = 0
    const id = window.setInterval(() => {
      i += 1
      setDisplay(title.slice(0, i))
      if (i >= title.length) {
        window.clearInterval(id)
        setTyping(false)
      }
    }, 40)
    return () => {
      window.clearInterval(id)
      setTyping(false)
    }
  }, [title])

  return (
    <>
      {display}
      {typing && <span className={styles.titleCaret} aria-hidden="true" />}
    </>
  )
}

interface NavBarProps {
  collapsed?: boolean
  onToggleCollapsed?: () => void
  /** The sidebar is a drawer (a narrow screen): closes it. */
  onClose?: () => void
}

// Per-row "…" context menu state: which session's menu is open, and where.
interface SessionMenuState {
  sessionId: string
  /** The "…" button's rect; the menu opens below it. */
  anchor: DOMRect
}

// How many Agent App items show before the "Show more" row takes over.
const GROUP_PREVIEW_COUNT = 5

// Chats never truncate behind a "Show more" — the full list is always
// reachable. Rows mount in pages of this size as the sidebar scrolls.
const CHAT_PAGE_SIZE = 30

export function NavBar({ collapsed = false, onToggleCollapsed, onClose }: NavBarProps) {
  const { t } = useTranslation(['nav', 'common', 'agentapp'])
  const location = useLocation()
  const navigate = useNavigate()

  const utilityNavItems: NavItem[] = useMemo(() => [
    { id: 'memory', label: t('nav:items.memory'), icon: <Waypoints size={16} />, path: '/memory', tourAnchor: 'nav-memory' },
    { id: 'workspace', label: t('nav:items.workspace'), icon: <FolderOpen size={16} />, path: '/workspace', tourAnchor: 'nav-workspace' },
  ], [t])

  const settingsItem: NavItem = useMemo(
    () => ({ id: 'settings', label: t('nav:items.settings'), icon: <Settings size={16} />, path: '/settings' }),
    [t],
  )
  const {
    requestAgentAppList,
    deleteSession,
    renameSession,
    clearSession,
  } = useWebSocket()
  // Apps, pinned chats and unpinned chats each keep their saved drag-and-drop
  // order. Unpinned chats not in the saved order yet go first, by latest
  // activity, so before any drag they simply follow activity.
  const [agentAppOrder, setAgentAppOrder] = usePersistedState(UI_STATE.nav.agentAppOrder)
  const [pinnedChatIds, setPinnedChatIds] = usePersistedState(UI_STATE.nav.pinnedChats)
  const [unpinnedChatOrder, setUnpinnedChatOrder] = usePersistedState(UI_STATE.nav.unpinnedChatOrder)
  const framework = useAppSelector(state => state.agentApp.framework)
  const sessions = useAppSelector(selectSessions)
  // Builds under way: they show with the apps, every other session with the chats.
  const appBuilds = useMemo(() => sessions.filter(isAppBuild), [sessions])
  const pendingFrameworkApps = useAppSelector(selectPendingFrameworkApps)
  const frameworkInstalls = useAppSelector(state => state.agentApp.frameworkInstalls)
  const installingApps = useMemo(() => Object.values(frameworkInstalls), [frameworkInstalls])
  const frameworkEmpty = framework.status === 'success'
    && framework.apps.length === 0 && pendingFrameworkApps.length === 0 && installingApps.length === 0
  // Running installs always go last and are never saved in the drag order:
  // their rows are replaced by the installed app.
  const sidebarApps = useMemo(() => [
    ...applySavedOrder<SidebarAppEntry>([
      ...framework.apps.map(app => ({ kind: 'framework' as const, id: frameworkKey(app.path, app.id), app })),
      ...pendingFrameworkApps.map(session => ({ kind: 'pending' as const, id: `pending:${session.id}`, session })),
    ], agentAppOrder, entry => entry.id, 'last'),
    ...installingApps.map(install => ({ kind: 'installing' as const, id: `installing:${install.jobId}`, install })),
  ], [framework.apps, pendingFrameworkApps, installingApps, agentAppOrder])
  const skillMeta = useAppSelector(selectSkillMeta)
  const [lastSeenBySession] = usePersistedState(UI_STATE.chat.lastSeenMessageIds)
  const { theme } = useTheme()
  const [createAppOpen, setCreateAppOpen] = useState(false)
  // Which Agent App row's "…" menu is open (and its button's rect), and the
  // app queued for a delete confirmation (delete is destructive, so it always
  // confirms).

  const mainSession = useAppSelector(selectMainSession)
  const chatSessions = useAppSelector(selectChatSessions)
  // Pinned chats sit right below Main in their saved order, then the unpinned
  // chats in theirs. Ids of chats that no longer exist are skipped.
  const pinnedChatSet = useMemo(() => new Set(pinnedChatIds), [pinnedChatIds])
  const pinnedChats = useMemo(() => {
    const byId = new Map(chatSessions.map(session => [session.id, session]))
    return pinnedChatIds.flatMap(id => byId.get(id) ?? [])
  }, [chatSessions, pinnedChatIds])
  const unpinnedChats = useMemo(
    () => applySavedOrder(
      chatSessions.filter(session => !pinnedChatSet.has(session.id)),
      unpinnedChatOrder, session => session.id, 'first',
    ),
    [chatSessions, pinnedChatSet, unpinnedChatOrder],
  )
  // A new message from the agent moves its unpinned chat to the top; pinned
  // chats, Main and Agent Apps keep their place. Only messages that arrive
  // after the sidebar mounts count.
  const agentUpdates = useAppSelector(state => state.messages.agentUpdates)
  const [mountedUpdateSeq] = useState(() => Math.max(0, ...Object.values(agentUpdates)))
  const movedUpdateSeq = useRef(mountedUpdateSeq)
  useEffect(() => {
    const since = movedUpdateSeq.current
    movedUpdateSeq.current = Math.max(since, ...Object.values(agentUpdates))
    const moved = unpinnedChats
      .filter(session => (agentUpdates[session.id] ?? 0) > since)
      .sort((a, b) => agentUpdates[b.id] - agentUpdates[a.id])
      .map(session => session.id)
    if (!moved.length) return
    const current = unpinnedChats.map(session => session.id)
    const next = [...moved, ...current.filter(id => !moved.includes(id))]
    if (next.some((id, i) => id !== current[i])) setUnpinnedChatOrder(next)
  }, [agentUpdates, unpinnedChats, setUnpinnedChatOrder])
  const lastMessageIdBySession = useAppSelector(selectLastMessageIdBySession)
  const runStateBySession = useAppSelector(state => state.agent.runStateBySession)
  const backgroundTaskCounts = useAppSelector(selectBackgroundTaskCounts)

  // Sidebar group open/closed: persisted preferences, so they survive reloads.
  const [chatsExpanded, setChatsExpanded] = usePersistedState(UI_STATE.nav.chatsExpanded)
  const [agentAppExpanded, setAgentAppExpanded] = usePersistedState(UI_STATE.nav.agentAppExpanded)
  // Agent App "Show more" state: only the first GROUP_PREVIEW_COUNT items
  // render until expanded. Not persisted — collapses back to 5 on reload.
  const [showAllAgentApp, setShowAllAgentApp] = useState(false)
  // A newly started install opens the Agent App group (past "Show more" if
  // needed, since installs sort last) so its loading row is visible.
  const seenInstalls = useRef(new Set<string>())
  useEffect(() => {
    const fresh = installingApps.filter(install => !seenInstalls.current.has(install.jobId))
    if (!fresh.length) return
    fresh.forEach(install => seenInstalls.current.add(install.jobId))
    setAgentAppExpanded(true)
    if (sidebarApps.length > GROUP_PREVIEW_COUNT) setShowAllAgentApp(true)
  }, [installingApps])
  // Chats scroll pagination: how many unpinned chat rows are currently
  // mounted (pinned rows always render). Grows by CHAT_PAGE_SIZE whenever
  // the sidebar scrolls near its bottom.
  const [chatVisibleCount, setChatVisibleCount] = useState(CHAT_PAGE_SIZE)
  // Ref mirror so the scroll handler (bound once via ResizeObserver) sees
  // the current total without re-subscribing.
  const chatTotalRef = useRef(0)
  chatTotalRef.current = unpinnedChats.length

  // Collapsed-sidebar flyout (ChatGPT-style): each group collapses to one
  // icon button whose click opens a popover listing the group's items.
  const [flyout, setFlyout] = useState<
    { kind: 'agentapp' | 'chats'; top: number; left: number } | null
  >(null)

  const FLYOUT_MAX_HEIGHT = 420

  const openFlyout = (
    kind: 'agentapp' | 'chats',
    e: React.MouseEvent<HTMLButtonElement>,
  ) => {
    if (flyout?.kind === kind) {
      setFlyout(null)
      return
    }
    if (kind === 'agentapp') requestAgentAppList()
    const rect = e.currentTarget.getBoundingClientRect()
    setFlyout({
      kind,
      top: Math.max(8, Math.min(rect.top, window.innerHeight - 8 - FLYOUT_MAX_HEIGHT)),
      left: rect.right + 8,
    })
  }

  // Close the flyout on outside click, Escape, or when the sidebar expands.
  useEffect(() => {
    if (!flyout) return
    const close = () => setFlyout(null)
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setFlyout(null)
    }
    document.addEventListener('mousedown', close)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('mousedown', close)
      document.removeEventListener('keydown', onKey)
    }
  }, [flyout])

  useEffect(() => {
    if (!collapsed) setFlyout(null)
  }, [collapsed])

  const [menu, setMenu] = useState<SessionMenuState | null>(null)
  // The Main row's ⓘ icon rect while it's hovered (shows the tooltip).
  const [mainTip, setMainTip] = useState<DOMRect | null>(null)
  const [renamingId, setRenamingId] = useState<string | null>(null)
  const [renameDraft, setRenameDraft] = useState('')
  const renameInputRef = useRef<HTMLInputElement>(null)

  const skillCreator = useSkillCreator()
  const reservedSkillNames = useMemo(
    () => new Set(skillMeta.reservedSkillNames),
    [skillMeta.reservedSkillNames],
  )

  const logoSrc = theme === 'light'
    ? '/craftbot_logo_text_no_border_light.png'
    : '/craftbot_logo_text_no_border_dark.png'

  const scrollRef = useRef<HTMLDivElement>(null)

  const [canScrollUp, setCanScrollUp] = useState(false)
  const [canScrollDown, setCanScrollDown] = useState(false)

  const visibleSidebarApps = showAllAgentApp ? sidebarApps : sidebarApps.slice(0, GROUP_PREVIEW_COUNT)
  const visibleUnpinnedChats = unpinnedChats.slice(0, chatVisibleCount)

  // Drag-to-reorder apps and unpinned chats. The rendered rows are always a
  // prefix of the full list ("Show more" / scroll pagination), so the
  // reordered prefix followed by the untouched tail is the new full order.
  const withTail = (prefix: string[], all: string[]) => {
    const moved = new Set(prefix)
    return [...prefix, ...all.filter(id => !moved.has(id))]
  }
  const agentAppSortable = useSortableList({
    ids: visibleSidebarApps.map(p => p.id),
    onReorder: ids => setAgentAppOrder(withTail(ids, sidebarApps.map(p => p.id)).filter(id => !id.startsWith('installing:'))),
    scrollRef,
  })
  // Drag-to-reorder pinned chats. Only pinned rows join the list, so a lifted
  // row stays between Main and the first unpinned chat. Every pinned row is
  // rendered, so the dropped order is the whole pinned list.
  const pinnedChatSortable = useSortableList({
    ids: pinnedChats.map(session => session.id),
    onReorder: setPinnedChatIds,
    scrollRef,
  })
  // Unpinned chats drag among themselves, below the last pinned chat.
  const unpinnedChatSortable = useSortableList({
    ids: visibleUnpinnedChats.map(session => session.id),
    onReorder: ids => setUnpinnedChatOrder(withTail(ids, unpinnedChats.map(session => session.id))),
    scrollRef,
  })

  const isActive = (path: string) => {
    if (path === '/') {
      return location.pathname === '/'
    }
    return location.pathname.startsWith(path)
  }

  // The Agent App project currently open (from the route).
  const activeAgentAppId = location.pathname.startsWith('/agent-app/')
    ? location.pathname.slice('/agent-app/'.length)
    : null
  const appParams = new URLSearchParams(location.search)
  const appParam = appParams.get('path') && appParams.get('id') ? frameworkKey(appParams.get('path')!, appParams.get('id')!) : ''
  const newSessionOpen = location.pathname === '/session/new'
  // An app's row is active while the app itself is open, its build, or a new
  // session in it. Its sessions are active among the chats.
  const viewedBuildApp = sessionAppKey(appBuilds.find(session => location.pathname === `/session/${session.id}`)?.agentAppFrameworkKey)
  const activeSidebarAppId = location.pathname === '/framework-app' || (newSessionOpen && appParam)
    ? appParam
    : viewedBuildApp ? viewedBuildApp
    : pendingFrameworkApps.some(session => location.pathname === `/session/${session.id}`)
      ? `pending:${location.pathname.slice('/session/'.length)}` : activeAgentAppId

  // When the open project sorts past the collapsed fold (e.g. a freshly
  // created app the user was just auto-switched to), expand "Show more" so it
  // is visible in its natural position. Only fires on navigation / list change,
  // so a manual "Show less" afterwards is respected.
  useEffect(() => {
    if (!activeSidebarAppId) return
    const idx = sidebarApps.findIndex(p => p.id === activeSidebarAppId)
    if (idx >= GROUP_PREVIEW_COUNT) setShowAllAgentApp(true)
  }, [activeSidebarAppId, sidebarApps])

  const sessionPath = (sessionId: string) =>
    sessionId === 'main' ? '/' : `/session/${sessionId}`

  const isSessionOpen = (sessionId: string) => isActive(sessionPath(sessionId))

  // A session shows the unread dot when it has messages newer than its
  // lastSeen marker and isn't the currently open session.
  const hasUnread = (sessionId: string): boolean => {
    if (isSessionOpen(sessionId)) return false
    const lastId = lastMessageIdBySession[sessionId]
    if (!lastId) return false
    return lastSeenBySession[sessionId] !== lastId
  }

  // Per-session status dot precedence: an in-flight run (orange, pulsing)
  // outranks an unread message (green, steady), which outranks background
  // tasks running while the session is otherwise idle (orange ring, steady).
  // An Agent App's row passes its build's session id; a row with none of
  // these shows no dot.
  type SessionDotKind = 'busy' | 'unread' | 'background' | null
  const sessionDotKind = (sessionId: string | null | undefined): SessionDotKind => {
    if (!sessionId) return null
    if (runStateBySession[sessionId]) return 'busy'
    if (hasUnread(sessionId)) return 'unread'
    if (backgroundTaskCounts[sessionId]) return 'background'
    return null
  }
  const backgroundLabel = (ids: (string | null | undefined)[]): string =>
    t('nav:dots.backgroundTasks', {
      count: ids.reduce((sum, id) => sum + (id ? backgroundTaskCounts[id] ?? 0 : 0), 0),
    })
  const renderSessionDot = (sessionId: string | null | undefined): React.ReactNode => {
    const kind = sessionDotKind(sessionId)
    if (kind === 'busy') return <span className={styles.busyDot} aria-label={t('nav:dots.agentWorking')} />
    if (kind === 'unread') return <span className={styles.unreadDot} aria-label={t('nav:dots.newMessages')} />
    if (kind === 'background') {
      const label = backgroundLabel([sessionId])
      return <span className={styles.backgroundDot} aria-label={label} title={label} />
    }
    return null
  }

  const buildOf = (app: FrameworkRegistryApp) =>
    appBuilds.find(session => sessionAppKey(session.agentAppFrameworkKey) === frameworkKey(app.path, app.id))

  // Collapsed group buttons show one aggregate corner dot: busy wins over
  // unread, and unread over background tasks, across the group's sessions.
  const aggregateDotKind = (ids: (string | null | undefined)[]): SessionDotKind => {
    let unread = false
    let background = false
    for (const id of ids) {
      const kind = sessionDotKind(id)
      if (kind === 'busy') return 'busy'
      if (kind === 'unread') unread = true
      if (kind === 'background') background = true
    }
    return unread ? 'unread' : background ? 'background' : null
  }
  const renderCollapsedDot = (ids: (string | null | undefined)[]): React.ReactNode => {
    const kind = aggregateDotKind(ids)
    if (kind === 'busy') return <span className={styles.collapsedBusyDot} aria-label={t('nav:dots.agentWorking')} />
    if (kind === 'unread') return <span className={styles.collapsedUnreadDot} aria-label={t('nav:dots.newMessages')} />
    if (kind === 'background') {
      const label = backgroundLabel(ids)
      return <span className={styles.collapsedBackgroundDot} aria-label={label} title={label} />
    }
    return null
  }

  // Lazy session creation: "New Chat" only opens the draft view at
  // /session/new. The real session is created by the backend on the first
  // message sent from that view (session_created then navigates us there).
  const startNewChat = () => {
    setChatsExpanded(true)
    navigate('/session/new')
  }

  // Let the guided tour open a fresh New Chat via the exact same action as the
  // button, so the chat is demonstrated on a clean draft, not the Main session.
  useTourEnvAction('openNewChat', startNewChat)

  // Let the tour expand the Chats group so the pinned Main row is on screen
  // before it highlights it.
  useTourEnvAction('ensureChatsExpanded', () => setChatsExpanded(true))

  // The tour shares the normal framework entry point.
  useTourEnvAction('openAgentAppModal', () => setCreateAppOpen(true))
  useTourEnvAction('closeAgentAppModal', () => setCreateAppOpen(false))

  // Close any open context menu when clicking anywhere else. The window-blur
  // guard covers clicks into the cross-origin Agent App iframe, whose mousedown
  // never reaches our document (also closes on tab switch, which is fine).
  useEffect(() => {
    if (!menu) return
    const close = () => setMenu(null)
    document.addEventListener('mousedown', close)
    window.addEventListener('blur', close)
    return () => {
      document.removeEventListener('mousedown', close)
      window.removeEventListener('blur', close)
    }
  }, [menu])

  // Same for the Agent App row's "…" menu, with one extra guard: the Agent App
  // view is a cross-origin iframe, so clicks inside it never reach our document
  // and can't fire the mousedown close. Clicking into the iframe blurs the top
  // window, so we close on window blur too (this also closes on tab switch,
  // which is fine).


  useEffect(() => {
    if (renamingId) {
      renameInputRef.current?.focus()
      renameInputRef.current?.select()
    }
  }, [renamingId])

  const startRename = (session: SessionInfo) => {
    setMenu(null)
    setRenamingId(session.id)
    setRenameDraft(session.title)
  }

  const commitRename = () => {
    if (renamingId && renameDraft.trim()) {
      renameSession(renamingId, renameDraft.trim())
    }
    setRenamingId(null)
    setRenameDraft('')
  }

  const cancelRename = () => {
    setRenamingId(null)
    setRenameDraft('')
  }

  const handleClearSession = (sessionId: string) => {
    setMenu(null)
    clearSession(sessionId)
  }

  // Pinning adds the chat last among the pinned chats, right above the
  // unpinned ones.
  const handleTogglePin = (sessionId: string) => {
    setMenu(null)
    setPinnedChatIds(ids => ids.includes(sessionId)
      ? ids.filter(id => id !== sessionId)
      : [...ids, sessionId])
  }

  const handleDeleteSession = (sessionId: string) => {
    setMenu(null)
    if (pinnedChatSet.has(sessionId)) setPinnedChatIds(ids => ids.filter(id => id !== sessionId))
    const own = sessionApp(sessions.find(session => session.id === sessionId))
    const app = own && framework.apps.find(item => item.path === own.path && item.id === own.appId)
    deleteSession(sessionId)
    // Deleting the open session goes back to its app, or to Main.
    if (isSessionOpen(sessionId)) navigate(app ? frameworkRoute(app.path, app.id) : '/')
  }

  const handleCreateSkill = (sessionId: string) => {
    setMenu(null)
    skillCreator.open(sessionId)
  }

  const updateOverflow = () => {
    const el = scrollRef.current
    if (!el) return
    const maxScroll = el.scrollHeight - el.clientHeight
    setCanScrollUp(el.scrollTop > 1)
    setCanScrollDown(el.scrollTop < maxScroll - 1)
    // Chats scroll pagination: nearing the bottom mounts the next page.
    // Functional update no-ops once every chat row is mounted.
    if (maxScroll - el.scrollTop < 80) {
      setChatVisibleCount(c => (c < chatTotalRef.current ? c + CHAT_PAGE_SIZE : c))
    }
  }

  useLayoutEffect(() => {
    updateOverflow()
  }, [sidebarApps.length, chatSessions.length, pinnedChats.length, chatsExpanded, agentAppExpanded, showAllAgentApp, chatVisibleCount])

  useEffect(() => {
    const el = scrollRef.current
    if (!el || typeof ResizeObserver === 'undefined') return
    const ro = new ResizeObserver(updateOverflow)
    ro.observe(el)
    window.addEventListener('resize', updateOverflow)
    return () => {
      ro.disconnect()
      window.removeEventListener('resize', updateOverflow)
    }
  }, [])

  // Popovers are placed once, in viewport coordinates, so they'd drift off
  // their row if the sidebar scrolled or the window resized: close them.
  const popoverOpen = menu !== null || mainTip !== null
  useEffect(() => {
    if (!popoverOpen) return
    const el = scrollRef.current
    const close = () => {
      setMenu(null)
      setMainTip(null)
    }
    el?.addEventListener('scroll', close)
    window.addEventListener('resize', close)
    return () => {
      el?.removeEventListener('scroll', close)
      window.removeEventListener('resize', close)
    }
  }, [popoverOpen])

  // "…" context menu attached to a session row. `isMain` limits the menu
  // to Clear conversation + Create skill for the pinned Main session. An
  // app's build cannot be pinned.
  const renderSessionMenu = (session: SessionInfo, isMain: boolean) => {
    if (menu?.sessionId !== session.id) return null
    const pinned = pinnedChatSet.has(session.id)
    return (
      <SidebarPopover anchor={menu.anchor} className={styles.sessionMenu} role="menu">
        {!isMain && !isAppBuild(session) && (
          <button className={styles.sessionMenuItem} onClick={() => handleTogglePin(session.id)}>
            {pinned ? <PinOff size={13} /> : <Pin size={13} />}
            {' '}{pinned ? t('nav:sessionMenu.unpin') : t('nav:sessionMenu.pin')}
          </button>
        )}
        {!isMain && (
          <button className={styles.sessionMenuItem} onClick={() => startRename(session)}>
            <Pencil size={13} /> {t('common:actions.rename')}
          </button>
        )}
        <button className={styles.sessionMenuItem} onClick={() => handleClearSession(session.id)}>
          <Eraser size={13} /> {t('nav:sessionMenu.clearConversation')}
        </button>
        {!isMain && (
          <button
            className={`${styles.sessionMenuItem} ${styles.sessionMenuItemDanger}`}
            onClick={() => handleDeleteSession(session.id)}
          >
            <Trash2 size={13} /> {t('common:actions.delete')}
          </button>
        )}
        <button className={styles.sessionMenuItem} onClick={() => handleCreateSkill(session.id)}>
          <Sparkles size={13} /> {t('nav:sessionMenu.createSkill')}
        </button>
      </SidebarPopover>
    )
  }

  const renderSessionRow = (session: SessionInfo, opts: { isMain: boolean; isApp?: boolean; flyout?: boolean }) => {
    const path = sessionPath(session.id)
    const active = isActive(path)
    const renaming = renamingId === session.id
    const pinned = !opts.isMain && !opts.isApp && pinnedChatSet.has(session.id)
    // Pinned and unpinned chats each drag within their own group. Main stays
    // first; a pending app row drags with the Agent App list.
    const sortable = opts.isMain || opts.isApp ? null : pinned ? pinnedChatSortable : unpinnedChatSortable
    const dragging = sortable?.draggingId === session.id
    return (
      <div
        key={session.id}
        ref={sortable?.rowRef(session.id)}
        style={sortable?.rowStyle(session.id)}
        className={`${styles.sessionRow} ${active ? styles.sessionRowActive : ''} ${opts.isMain ? styles.sessionRowMain : ''} ${dragging ? styles.rowDragging : ''}`}
        title={opts.isMain ? t('nav:items.main') : session.title}
        // The pointer on a chat's row: get that chat ready before the click.
        onPointerEnter={opts.isApp ? undefined : () => prewarmChat(session.id)}
        {...(opts.isMain ? tourAnchorProps('nav-main-session') : {})}
      >
        {renaming ? (
          <input
            ref={renameInputRef}
            className={styles.renameInput}
            value={renameDraft}
            onChange={e => setRenameDraft(e.target.value)}
            onKeyDown={e => {
              if (e.key === 'Enter') commitRename()
              else if (e.key === 'Escape') cancelRename()
            }}
            onBlur={commitRename}
          />
        ) : (
          <>
            <button
              className={opts.flyout ? `${styles.flyoutItem} ${active ? styles.flyoutItemActive : ''}` : opts.isApp ? `${styles.agentAppTab} ${active ? styles.agentAppTabActive : ''}` : styles.sessionRowButton}
              {...(opts.isApp ? agentAppSortable.handleProps(`pending:${session.id}`)
                : sortable?.handleProps(session.id))}
              onClick={() => { navigate(path); if (opts.flyout) setFlyout(null) }}
              title={opts.isMain ? t('nav:items.main') : session.title}
            >
              <span className={opts.flyout ? styles.flyoutItemIcon : opts.isApp ? styles.agentAppTabIcon : styles.icon}>
                {opts.isApp ? <Box size={13} /> : opts.isMain ? <MessageSquare size={16} />
                  : pinned ? <Pin size={14} /> : sessionApp(session) ? <Box size={14} /> : <MessageCircle size={14} />}
              </span>
              <span className={opts.flyout ? styles.flyoutItemLabel : opts.isApp ? styles.agentAppTabLabel : styles.label}>
                {opts.isMain ? t('nav:items.main') : <AnimatedSessionTitle title={session.title} />}
              </span>
              {opts.isMain && (
                <span
                  className={styles.mainInfo}
                  aria-label={t('nav:mainTooltip.aria')}
                  title=""
                  onMouseEnter={e => setMainTip(e.currentTarget.getBoundingClientRect())}
                  onMouseLeave={() => setMainTip(null)}
                >
                  <Info size={12} />
                  {mainTip && (
                    <SidebarPopover anchor={mainTip} className={styles.mainInfoTooltip} role="tooltip">
                      <strong>{t('nav:mainTooltip.title')}</strong>
                      <span className={styles.mainInfoLine}>
                        {t('nav:mainTooltip.line1')}
                      </span>
                      <span className={styles.mainInfoLine}>
                        {t('nav:mainTooltip.line2')}
                      </span>
                      <span className={styles.mainInfoLine}>
                        {t('nav:mainTooltip.line3')}
                      </span>
                    </SidebarPopover>
                  )}
                </span>
              )}
              {renderSessionDot(session.id)}
            </button>
            <button
              className={styles.sessionMenuButton}
              onClick={(e) => {
                e.stopPropagation()
                const anchor = e.currentTarget.getBoundingClientRect()
                setMenu(prev =>
                  prev?.sessionId === session.id
                    ? null
                    : { sessionId: session.id, anchor })
              }}
              aria-label={t('nav:sessionMenu.sessionOptions')}
              title={t('nav:sessionMenu.options')}
            >
              <MoreHorizontal size={14} />
            </button>
            {renderSessionMenu(session, opts.isMain)}
          </>
        )}
      </div>
    )
  }


  // The Main session is always present in the UI (pinned first) even if the
  // backend hasn't confirmed it yet — its id is the well-known "main".
  const mainSessionInfo: SessionInfo = mainSession ?? {
    id: 'main',
    type: 'main',
    title: 'Main',
    createdAt: '',
    lastActiveAt: '',
    reasoningEffort: null,
    lastRequest: null,
    lastFold: null,
    folding: false,
  }

  return (
    <>
      <nav className={`${styles.navBar} ${collapsed ? styles.collapsed : ''}`}>
        {/* Top: logo (left) + collapse toggle, or the drawer's close button (right). */}
        {onToggleCollapsed && (
          <div className={styles.collapseRow}>
            {!collapsed && (
              <a
                href="https://craftbot.live"
                target="_blank"
                rel="noopener noreferrer"
                className={styles.logoLink}
                aria-label={t('nav:sidebar.websiteLabel')}
              >
                <img
                  src={logoSrc}
                  alt="CraftBot"
                  className={styles.logo}
                  draggable={false}
                />
              </a>
            )}
            {onClose ? (
              <button type="button" className={styles.collapseButton} onClick={onClose} aria-label={t('nav:layout.closeMenu')}>
                <X size={18} />
              </button>
            ) : (
              <button
                type="button"
                className={styles.collapseButton}
                onClick={onToggleCollapsed}
                aria-label={collapsed ? t('nav:sidebar.expand') : t('nav:sidebar.collapse')}
                aria-pressed={collapsed}
                title={collapsed ? t('nav:sidebar.expand') : t('nav:sidebar.collapse')}
              >
                {collapsed ? <PanelLeftOpen size={16} /> : <PanelLeftClose size={16} />}
              </button>
            )}
          </div>
        )}

        {/* Scrollable region with fades */}
        <div className={styles.scrollArea}>
          <div
            ref={scrollRef}
            className={styles.scrollContent}
            onScroll={updateOverflow}
          >
            {/* New Chat — action item pinned at the very top */}
            <button
              className={`${styles.navItem} ${newSessionOpen && !appParam ? styles.active : ''}`}
              onClick={startNewChat}
              title={t('nav:items.newChat')}
              {...tourAnchorProps('nav-new-chat')}
            >
              <span className={styles.icon}><SquarePen size={16} /></span>
              <span className={styles.label}>{t('nav:items.newChat')}</span>
            </button>

            {/* Utility items */}
            {utilityNavItems.map(item => (
              <button
                key={item.id}
                className={`${styles.navItem} ${isActive(item.path) ? styles.active : ''}`}
                onClick={() => navigate(item.path)}
                title={item.label}
                {...(item.tourAnchor ? tourAnchorProps(item.tourAnchor) : {})}
              >
                <span className={styles.icon}>{item.icon}</span>
                <span className={styles.label}>{item.label}</span>
              </button>
            ))}

            <div className={styles.innerDivider} aria-hidden="true" />

            {collapsed ? (
              <>
                {/* Collapsed: each group is one icon button opening a flyout */}
                <button
                  className={`${styles.navItem} ${flyout?.kind === 'agentapp' ? styles.active : ''}`}
                  onClick={e => openFlyout('agentapp', e)}
                  onMouseDown={e => e.stopPropagation()}
                  title={t('nav:groups.agentApp')}
                  aria-label={t('nav:groups.agentApp')}
                  aria-haspopup="menu"
                  aria-expanded={flyout?.kind === 'agentapp'}
                >
                  <span className={styles.icon}><Box size={16} /></span>
                  {renderCollapsedDot(appBuilds.map(session => session.id))}
                </button>
                <button
                  className={`${styles.navItem} ${flyout?.kind === 'chats' ? styles.active : ''}`}
                  onClick={e => openFlyout('chats', e)}
                  onMouseDown={e => e.stopPropagation()}
                  title={t('nav:groups.chats')}
                  aria-label={t('nav:groups.chats')}
                  aria-haspopup="menu"
                  aria-expanded={flyout?.kind === 'chats'}
                >
                  <span className={styles.icon}><MessageCircle size={16} /></span>
                  {renderCollapsedDot(['main', ...chatSessions.map(s => s.id)])}
                </button>
              </>
            ) : (
              <>
            {/* Agent App group */}
            <div className={styles.groupRow} {...tourAnchorProps('nav-agent-app')}>
              <button
                className={styles.groupToggle}
                onClick={() => {
                  if (!agentAppExpanded) requestAgentAppList()
                  setAgentAppExpanded(v => !v)
                }}
                aria-expanded={agentAppExpanded}
              >
                <ChevronRight
                  size={14}
                  className={`${styles.groupChevron} ${agentAppExpanded ? styles.groupChevronOpen : ''}`}
                />
                <span className={styles.icon}><Box size={16} /></span>
                <span className={styles.label}>{t('nav:groups.agentApp')}</span>
              </button>
              <button
                className={styles.groupAddButton}
                onClick={() => setCreateAppOpen(true)}
                aria-label={t('nav:sidebar.addAgentApp')}
                title={t('nav:sidebar.addAgentApp')}
              >
                <Plus size={14} />
              </button>
            </div>
            {agentAppExpanded && (
              <div className={styles.groupChildren}>
                <FrameworkAppList entries={visibleSidebarApps} sortable={agentAppSortable}
                  renderPending={session => renderSessionRow(session, { isMain: false, isApp: true })}
                  renderBuildDot={app => renderSessionDot(buildOf(app)?.id)}
                  otherMenuOpen={!!menu} onMenuOpen={() => { setMenu(null) }} />
                {sidebarApps.length > GROUP_PREVIEW_COUNT && (
                  <button
                    className={styles.showMoreRow}
                    onClick={() => setShowAllAgentApp(v => !v)}
                  >
                    {showAllAgentApp
                      ? t('common:actions.showLess')
                      : t('nav:sidebar.showMoreCount', { count: sidebarApps.length - GROUP_PREVIEW_COUNT })}
                  </button>
                )}
                {frameworkEmpty && (
                  <div className={styles.groupEmpty}>{t('nav:sidebar.noAgentAppApps')}</div>
                )}
              </div>
            )}

            <div className={styles.innerDivider} aria-hidden="true" />

            {/* Chats group: Main always first inside it, then the pinned
                chats, then the rest */}
            <div className={styles.groupRow} {...tourAnchorProps('nav-chats')}>
              <button
                className={styles.groupToggle}
                onClick={() => setChatsExpanded(v => !v)}
                aria-expanded={chatsExpanded}
              >
                <ChevronRight
                  size={14}
                  className={`${styles.groupChevron} ${chatsExpanded ? styles.groupChevronOpen : ''}`}
                />
                <span className={styles.icon}><MessageCircle size={16} /></span>
                <span className={styles.label}>{t('nav:groups.chats')}</span>
              </button>
              <button
                className={styles.groupAddButton}
                onClick={startNewChat}
                aria-label={t('nav:sidebar.newChat')}
                title={t('nav:sidebar.newChat')}
              >
                <Plus size={14} />
              </button>
            </div>
            {chatsExpanded && (
              <div className={styles.groupChildren}>
                {renderSessionRow(mainSessionInfo, { isMain: true })}
                {pinnedChats.map(session =>
                  renderSessionRow(session, { isMain: false })
                )}
                {visibleUnpinnedChats.map(session =>
                  renderSessionRow(session, { isMain: false })
                )}
              </div>
            )}
              </>
            )}
          </div>

          <div
            className={`${styles.fade} ${styles.fadeLeft} ${canScrollUp ? styles.fadeVisible : ''}`}
            aria-hidden="true"
          />
          <div
            className={`${styles.fade} ${styles.fadeRight} ${canScrollDown ? styles.fadeVisible : ''}`}
            aria-hidden="true"
          />
        </div>

        {/* Bottom toolbar: version + action icons */}
        <TopBar collapsed={collapsed} />

        {/* Settings, pinned at very bottom */}
        <div className={styles.navRight}>
          <button
            className={`${styles.navItem} ${isActive(settingsItem.path) ? styles.active : ''}`}
            onClick={() => navigate(settingsItem.path)}
            title={settingsItem.label}
          >
            <span className={styles.icon}>{settingsItem.icon}</span>
            <span className={styles.label}>{settingsItem.label}</span>
          </button>
        </div>
      </nav>

      {/* Collapsed-sidebar flyout menu (rendered in a portal so it can sit
          beside the narrow nav). */}
      {flyout && createPortal(
        <div
          className={styles.flyout}
          style={{ top: flyout.top, left: flyout.left }}
          onMouseDown={e => e.stopPropagation()}
          role="menu"
        >
          <div className={styles.flyoutHeader}>
            {flyout.kind === 'agentapp' ? t('nav:groups.agentApp') : t('nav:groups.chats')}
            {flyout.kind === 'agentapp' && <button className={styles.groupAddButton}
              onClick={() => { setFlyout(null); setCreateAppOpen(true) }}
              aria-label={t('nav:sidebar.addAgentApp')} title={t('nav:sidebar.addAgentApp')}>
              <Plus size={14} />
            </button>}
          </div>
          <div className={styles.flyoutList}>
            {flyout.kind === 'agentapp' ? (
              <>
                <FrameworkAppList entries={sidebarApps} flyout onOpen={() => setFlyout(null)}
                  renderPending={session => renderSessionRow(session, { isMain: false, isApp: true, flyout: true })}
                  renderBuildDot={app => renderSessionDot(buildOf(app)?.id)} />
                {frameworkEmpty && (
                  <div className={styles.flyoutEmpty}>{t('nav:sidebar.noAgentAppApps')}</div>
                )}
              </>
            ) : (
              [mainSessionInfo, ...pinnedChats, ...unpinnedChats].map(session => {
                const isMain = session.id === 'main'
                const pinned = pinnedChatSet.has(session.id)
                const path = sessionPath(session.id)
                return (
                  <button
                    key={session.id}
                    className={`${styles.flyoutItem} ${isActive(path) ? styles.flyoutItemActive : ''} ${isMain ? styles.flyoutItemMain : ''}`}
                    onClick={() => {
                      setFlyout(null)
                      navigate(path)
                    }}
                    title={isMain ? t('nav:items.main') : session.title}
                  >
                    <span className={styles.flyoutItemIcon}>
                      {isMain ? <MessageSquare size={13} /> : pinned ? <Pin size={13} /> : sessionApp(session) ? <Box size={13} /> : <MessageCircle size={13} />}
                    </span>
                    <span className={styles.flyoutItemLabel}>
                      {isMain ? t('nav:items.main') : <AnimatedSessionTitle title={session.title} />}
                    </span>
                    {renderSessionDot(session.id)}
                  </button>
                )
              })
            )}
          </div>
        </div>,
        document.body,
      )}



      <CreateAgentAppModal isOpen={createAppOpen} onClose={() => setCreateAppOpen(false)} />

      <SkillCreatorModal
        isOpen={skillCreator.isOpen}
        sourceSkills={[]}
        reservedNames={reservedSkillNames}
        status={skillCreator.status}
        serverError={skillCreator.serverError}
        successInfo={skillCreator.successInfo}
        onClose={skillCreator.close}
        onSubmit={skillCreator.submit}
      />
    </>
  )
}
