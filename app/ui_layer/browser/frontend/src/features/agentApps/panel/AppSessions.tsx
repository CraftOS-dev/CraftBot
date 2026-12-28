import { useEffect } from 'react'
import { useNavigate } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import { Box, Loader2, MessageCircle, MessageSquare, Pin, SquarePen } from 'lucide-react'
import { prewarmChat } from '../../../components/Chat/ChatPrewarm'
import { useWebSocket } from '../../../contexts/WebSocketContext'
import { usePersistedState } from '../../../hooks'
import { formatDate, formatTime } from '../../../i18n/format'
import { useAppDispatch, useAppSelector } from '../../../store/hooks'
import { selectLastMessageIdBySession, selectSessionPreview } from '../../../store/selectors/messages'
import { selectAppSessions, sessionApp } from '../../../store/selectors/sessions'
import { setUiState } from '../../../store/slices/uiSlice'
import { selectSessionStatus } from '../../../store/slices/streamSlice'
import { getSocketClient } from '../../../store/socket/socketInstance'
import { UI_STATE } from '../../../store/uiState'
import type { FrameworkRegistryApp, SessionInfo } from '../../../types'
import { frameworkKey, newSessionRoute, sessionAppKey } from '../frameworkIdentity'
import { previewText } from './previewText'
import styles from './AppPanel.module.css'

/** The app's sessions, its main one first. Each opens under Chat & Task with the
 *  app beside it. */
export function AppSessions({ app }: { app: FrameworkRegistryApp }) {
  const { t } = useTranslation('agentapp')
  const navigate = useNavigate()
  const connected = useAppSelector(state => state.connection.connected)
  const sessions = useAppSelector(state => selectAppSessions(state, frameworkKey(app.path, app.id)))
  // The newest message of each session, which is not here until it is opened.
  const ids = sessions.map(session => session.id).sort().join(' ')
  useEffect(() => {
    if (connected && ids) getSocketClient().send('session_previews', { sessionIds: ids.split(' ') })
  }, [connected, ids])
  return <div className={styles.list}>
    <button type="button" className={`${styles.row} ${styles.newSession}`}
      onClick={() => navigate(newSessionRoute(app.path, app.id), { state: { focusComposer: true } })}>
      <span className={styles.rowIcon}><SquarePen size={14} /></span>
      <span className={styles.title}>{t('panel.new')}</span>
    </button>
    {sessions.map(session => <SessionRow key={session.id} app={app} session={session} />)}
    {!sessions.length && <div className={styles.empty}>
      <Box size={20} aria-hidden="true" />
      <p>{t('panel.noSessions')}</p>
    </div>}
  </div>
}

/** A session's own times are UTC, which they do not say. */
const sessionDate = (at: string) => new Date(/(Z|[+-]\d\d:\d\d)$/.test(at) ? at : `${at}Z`)

const sameDay = (a: Date, b: Date) => a.toDateString() === b.toDateString()

function SessionRow({ app, session }: { app: FrameworkRegistryApp; session: SessionInfo }) {
  const { t } = useTranslation(['agentapp', 'chat', 'nav'])
  const dispatch = useAppDispatch()
  const navigate = useNavigate()
  const { setSessionApp } = useWebSocket()
  const preview = useAppSelector(state => selectSessionPreview(state, session.id))
  const busy = useAppSelector(state => !!state.agent.runStateBySession[session.id])
  const step = useAppSelector(state => selectSessionStatus(state, session.id))
  const lastMessageId = useAppSelector(state => selectLastMessageIdBySession(state)[session.id])
  const [lastSeen] = usePersistedState(UI_STATE.chat.lastSeenMessageIds)
  const [pinned] = usePersistedState(UI_STATE.nav.pinnedChats)
  const unread = !!lastMessageId && lastSeen[session.id] !== lastMessageId

  const at = preview ? new Date(preview.timestamp * 1000) : session.lastActiveAt ? sessionDate(session.lastActiveAt) : null
  const now = new Date()
  const yesterday = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1)
  const when = busy ? t('agentapp:panel.now')
    : !at ? ''
    : sameDay(at, now) ? formatTime(at)
    : sameDay(at, yesterday) ? t('chat:dateDivider.yesterday')
    : formatDate(at, at.getFullYear() === now.getFullYear() ? { month: 'short', day: 'numeric' } : { year: 'numeric', month: 'short', day: 'numeric' })
  const text = preview ? previewText(preview.content) : ''
  const last = busy ? step || t('chat:working.label')
    : !text ? t('agentapp:panel.noMessages')
    : preview?.style === 'user' ? t('agentapp:panel.you', { text }) : text
  const main = session.type === 'main'
  const title = main ? t('nav:items.main') : session.title
  // The icons it has in the sidebar: the app's own sessions have its cube.
  const Icon = main ? MessageSquare : pinned.includes(session.id) ? Pin : sessionApp(session) ? Box : MessageCircle

  const open = () => {
    // A chat opens with this app again, also after another one was opened in
    // it or its panel was closed. The app's own sessions always have it.
    if (!sessionApp(session)) {
      if (sessionAppKey(session.shownAppKey) !== frameworkKey(app.path, app.id)) setSessionApp(session.id, { path: app.path, appId: app.id })
      dispatch(setUiState(UI_STATE.chat.panelMode(session.id), 'apps'))
    }
    navigate(main ? '/' : `/session/${session.id}`)
  }
  return <button type="button" className={styles.row} onClick={open} onPointerEnter={() => prewarmChat(session.id)}>
    <span className={styles.rowIcon}>{busy ? <Loader2 size={14} className={styles.spinner} /> : <Icon size={14} />}</span>
    <span className={styles.rowText}>
      <span className={styles.line}>
        <span className={styles.title} title={title}>{title}</span>
        {session.agentAppMain && <span className={styles.requests} title={t('agentapp:panel.requestsHint')}>{t('agentapp:panel.requests')}</span>}
        <span className={styles.when}>{when}</span>
      </span>
      <span className={styles.line}>
        <span className={styles.last}>{last}</span>
        {unread && !busy && <span className={styles.unread} role="img" aria-label={t('nav:dots.newMessages')} title={t('nav:dots.newMessages')} />}
      </span>
    </span>
  </button>
}
