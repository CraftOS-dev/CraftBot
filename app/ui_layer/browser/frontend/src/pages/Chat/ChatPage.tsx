import { useSearchParams } from 'react-router-dom'
import { Chat } from '../../components/Chat'
import { useAppSelector } from '../../store/hooks'
import { isAppBuild, selectSessionById, sessionApp } from '../../store/selectors/sessions'
import { appDraftId, frameworkKey } from '../../features/agentApps/frameworkIdentity'
import { AppSessionPage, FrameworkSessionPage } from '../AgentApp/FrameworkAppPage'
import styles from './ChatPage.module.css'

interface ChatPageProps {
  /** Session this page renders — "main" for the pinned main session,
   *  otherwise a chat session id from the /session/:id route. */
  sessionId: string
}

// Chat owns the conversation and its panel: generated outputs, the chat's
// browser, or an Agent App. A session of an app shows beside that app; once
// the app is deleted, its conversation is still here to read.
export function ChatPage({ sessionId }: ChatPageProps) {
  const session = useAppSelector(state => selectSessionById(state, sessionId))
  // A new session in an app, not written in yet (newSessionRoute).
  const [params] = useSearchParams()
  const path = params.get('path'), appId = params.get('id')
  const draftApp = sessionId === 'new' && path && appId ? { path, appId } : null
  const app = draftApp ?? sessionApp(session)
  const deleted = useAppSelector(state => !!app && state.agentApp.framework.hasSnapshot
    && !state.agentApp.framework.apps.some(item => item.path === app.path && item.id === app.appId))
  if (session && isAppBuild(session)) return <FrameworkSessionPage sessionId={sessionId} />
  // Keyed by the app: it stays as it is from one of its sessions to the next,
  // and from a new session to the one its first message makes.
  if (app && !deleted) {
    return <AppSessionPage key={frameworkKey(app.path, app.appId)} app={app} sessionId={draftApp ? appDraftId(app.path, app.appId) : sessionId} />
  }
  return (
    <div className={styles.chatPage}>
      <div className={styles.chatPanel}>
        <Chat sessionId={sessionId} showAgentApps={!sessionApp(session)} />
      </div>
    </div>
  )
}
