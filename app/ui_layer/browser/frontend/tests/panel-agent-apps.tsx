// Real chat, app page, store and app host; no backend processes or user data.
import React from 'react'
import { createRoot } from 'react-dom/client'
import { Provider } from 'react-redux'
import { MemoryRouter, Routes, Route, useNavigate, Navigate, useParams } from 'react-router-dom'
import { getSocketClient } from '../src/store/socket/socketInstance'
import { ToastProvider } from '../src/contexts/ToastContext'
import { ThemeProvider } from '../src/contexts/ThemeContext'
import { WebSocketProvider } from '../src/contexts/WebSocketContext'
import { setConnected } from '../src/store/slices/connectionSlice'
import i18n from '../src/i18n/config'
import '../src/styles/global.css'
import layoutStyles from '../src/components/layout/Layout.module.css'

const requests: Record<string, unknown>[] = []
const frameworkState = { attachments: [], jobs: [] as Record<string, unknown>[], deliveries: [] }
// The marketplace catalogue; installing an entry starts a job the test finishes.
const catalogue = [
  { id: 'kanban-board', name: 'Kanban Board', description: 'Plan work on a board', publisher: 'CraftOS', icon: 'lucide:KanbanSquare', tags: ['productivity'] },
  { id: 'habit-tracker', name: 'Habit Tracker', description: 'Track daily habits', publisher: 'CraftOS', icon: 'lucide:CalendarCheck', tags: ['productivity'] },
]
// What the host answers about an app, by operation (tests may change it).
const appAnswers: Record<string, unknown> = {
  details: { jobs: [{ name: 'summarize', description: 'Summarize a note' }, { name: 'tag', description: 'Suggest tags for a note' }], codeLocked: false },
  maintenance: { port: 3101, backups: [{ filename: 'b1.zip', ts: 1798000000000, size: 2048, trigger: 'scheduled' }], backupStatus: { lastAt: 1798000000, count: 1, totalSize: 2048, lastError: null }, links: {}, backupSupport: { mode: 'cli' } },
  info: {
    adapter: '0.2.0', address: 'http://127.0.0.1:3101', transports: ['cli', 'http'], about: 'Write notes and find them again.',
    version: '1.4.0', builtFor: '0.2.0', startedAt: '2026-12-23T01:00:00Z', signIn: 'none',
    integrations: [{ id: 'github', name: 'GitHub' }], interface: 'React 19', blueprint: 'blueprint-pocketbase-kit', pocketbase: '0.30.0', source: { kind: 'marketplace', url: 'https://github.com/CraftOS-dev/notes' },
    installedAt: '2026-12-01T01:00:00Z', codeLocked: false, path: 'C:/test/notes', manual: 'AGENT_APP.md',
  },
  live_info: { framework: '0.2.5', protocol: '0.1', adapterUpdate: '0.2.1', transports: ['cli', 'http'], dataBytes: 3 * 1024 * 1024, check: { ok: true, at: '2026-12-20T01:00:00Z', steps: [] } },
  commands: ['notes', 'tags', 'search', 'reports', 'settings', 'inbox', 'imports', 'calendar'].map((name, i) => ({ name, summary: `everything about ${name}`, commands: [
    { name: `${name}.list`, description: `List ${name}: newest first.`, kind: 'read', params: [{ name: 'limit', required: false, description: 'How many' }] },
    { name: `${name}.update`, description: `Change one of the ${name}.`, kind: i ? 'change' : 'propose', params: [{ name: 'id', required: true, description: 'Which one' }, { name: 'text', required: false, description: '' }] },
  ] })),
  check: { ok: false, at: '2026-12-23T02:00:00Z', steps: [{ name: 'framework files (present and valid)', state: 'passed', detail: '' }, { name: 'build (manifest pipeline)', state: 'failed', detail: 'src/main.ts: missing file' }, { name: 'describe budget (every level)', state: 'unchecked', detail: 'the app is not running' }] },
  lock_code: { locked: true },
  update_adapter: { version: '0.2.1' },
}
const client = getSocketClient()
const socketHandlers = new Set<(message: any) => void>()
client.onAnyMessage = handler => { socketHandlers.add(handler); return () => { socketHandlers.delete(handler) } }
client.connect = () => {}
client.sendString = payload => { const message = JSON.parse(payload); requests.push(message); answerSession(message) }
client.send = (type, data = {}) => { requests.push({ type, ...data }); answerSession({ type, ...data }) }
client.sendNow = (type, data = {}) => {
  requests.push({ type, ...data })
  if (type === 'agent_app_framework_request' && data.operation === 'sharing' && data.action === 'info') {
    setTimeout(() => receive({ type: 'agent_app_framework_response', data: { requestId: data.requestId, status: 'success', result: {} } }), 0)
  }
  if (type === 'agent_app_framework_request' && data.operation === 'snapshot') {
    setTimeout(() => receive({ type: 'agent_app_framework_response', data: { requestId: data.requestId, status: 'success', result: frameworkState } }), 0)
  }
  if (type === 'agent_app_framework_request' && typeof data.operation === 'string' && data.operation in appAnswers) {
    setTimeout(() => receive({ type: 'agent_app_framework_response', data: { requestId: data.requestId, status: 'success', result: appAnswers[data.operation as string] } }), 0)
  }
  if (type === 'agent_app_framework_request' && data.operation === 'preference' && appAnswers.failPreference) {
    setTimeout(() => receive({ type: 'agent_app_framework_response', data: { requestId: data.requestId, status: 'error', message: appAnswers.failPreference } }), 0)
    return true
  }
  if (type === 'agent_app_framework_request' && (data.operation === 'preference' || data.operation === 'consent')) {
    const { uiTheme, tasksAllowed, ...rest } = { tasksAllowed: data.allow, ...data } as Record<string, unknown>
    setTimeout(() => receive({ type: 'agent_app_framework_response', data: { requestId: data.requestId, status: 'success', result: { key: 'k', path: data.path, appId: data.appId, name: 'Notes', uiTheme, tasksAllowed, ownerToolsAllowed: data.ownerTools, autoStart: rest.autoStart, backupsEnabled: rest.backupsEnabled, nextBackupAt: 1798100000 } } }), 0)
  }
  if (type === 'agent_app_framework_request' && data.operation === 'catalogue') {
    setTimeout(() => receive({ type: 'agent_app_framework_response', data: { requestId: data.requestId, status: 'success', result: { status: 'success', data: { apps: catalogue, source: { location: 'test-marketplace' } } } } }), 0)
  }
  if (type === 'agent_app_framework_request' && data.operation === 'inspect') {
    setTimeout(() => receive({ type: 'agent_app_framework_response', data: { requestId: data.requestId, status: 'success', result: { status: 'success', data: { installable: true, kind: 'agent-app' } } } }), 0)
  }
  if (type === 'agent_app_framework_request' && data.operation === 'install') {
    const source = data.package as { id: string }
    const job = { id: `install-${source.id}`, status: 'running', request: source, steps: [] }
    frameworkState.jobs.push(job)
    setTimeout(() => receive({ type: 'agent_app_framework_response', data: { requestId: data.requestId, status: 'success', result: job } }), 0)
  }
  return true
}
Object.defineProperty(client, 'isConnected', { get: () => true })
const { store } = await import('../src/store')
const { ChatPage } = await import('../src/pages/Chat/ChatPage')
const { AgentAppPage } = await import('../src/pages/AgentApp/AgentAppPage')
const { FrameworkAppPage } = await import('../src/pages/AgentApp/FrameworkAppPage')
const { SettingsPage } = await import('../src/pages/Settings/SettingsPage')
const { dispatchInbound } = await import('../src/store/socket/messageRegistry')
const permissionsMenu = new URLSearchParams(location.search).has('permissions-menu')
const NavBar = permissionsMenu ? (await import('../src/components/layout/NavBar')).NavBar : null
const Layout = (await import('../src/components/layout/Layout')).Layout
const mobileLayout = new URLSearchParams(location.search).has('mobile-layout')
const TourProvider = (await import('../src/tour')).TourProvider
const receive = (envelope: { type: string; data: unknown }) => dispatchInbound(envelope, store.dispatch, store.getState)
const projects = [
  { id: 'notes', name: 'Notes', description: 'Write notes', path: 'C:/test/notes', status: 'running', url: `http://localhost:${location.port}/tests/fixtures/panel-app.html`, readyAt: 1, createdAt: 1, sessionId: 'notes-chat', uiTheme: { themeId: 'craftbot' } },
  { id: 'calendar', name: 'Calendar', description: 'Plan work', path: 'C:/test/calendar', status: 'running', url: `http://localhost:${location.port}/tests/fixtures/panel-app.html?calendar`, readyAt: 1, createdAt: 1 },
  { id: 'weather', name: 'Weather', description: 'Forecast', path: 'C:/test/weather', status: 'stopped', createdAt: 1 },
]
await i18n.changeLanguage('en')
store.dispatch(setConnected(true))
receive({ type: 'agent_app_framework_list', data: { status: 'success', data: { apps: projects, connected: [], aliases: Object.fromEntries(projects.map(p => [p.id, `framework:${JSON.stringify([p.path, p.id])}`])) } } })
// Sessions the way the server holds them: the app each opens with survives a
// reload (this tab's storage stands in for the server's).
const keyOf = (app: { path: string; appId: string }) => JSON.stringify(['test-home', app.path, app.appId])
const notesKey = keyOf({ path: 'C:/test/notes', appId: 'notes' })
const sessions: Record<string, any>[] = JSON.parse(sessionStorage.getItem('test-sessions') || 'null') ?? [
  ...['dest', 'other'].map(id => ({ id, type: 'chat', title: id, createdAt: '2026-10-26', lastActiveAt: '2026-10-26', shownAppKey: null, linkedAppKeys: [] })),
  { id: 'notes-chat', type: 'agent_app', title: 'notes-chat', createdAt: '2026-10-26', lastActiveAt: '2026-10-26', agentAppFrameworkKey: notesKey, shownAppKey: notesKey, linkedAppKeys: [notesKey] },
]
const saveSessions = () => sessionStorage.setItem('test-sessions', JSON.stringify(sessions))
function answerSession(message: any) {
  if (message.type === 'session_app_set') {
    const session = sessions.find(item => item.id === message.sessionId)
    if (!session) return
    session.shownAppKey = message.app && keyOf(message.app)
    if (message.app) session.linkedAppKeys = [session.shownAppKey, ...session.linkedAppKeys.filter((key: string) => key !== session.shownAppKey)]
    saveSessions()
    setTimeout(() => receive({ type: 'session_updated', data: { session: structuredClone(session) } }), 0)
  }
  if (message.type === 'session_previews') {
    const previews = Object.fromEntries(message.sessionIds.map((id: string) => [id, { style: 'agent', content: `**Last** words of ${id}`, timestamp: 1797000000 }]))
    setTimeout(() => receive({ type: 'session_previews', data: { previews } }), 0)
  }
  if (message.type === 'message' && String(message.sessionId).startsWith('new') && !appAnswers.holdMessages) {
    const key = message.agentApp ? keyOf(message.agentApp) : null
    const session = { id: `made-${sessions.length}`, type: key ? 'agent_app' : 'chat', title: 'New chat', createdAt: '2026-12-23', lastActiveAt: '2026-12-23', agentAppFrameworkKey: key, shownAppKey: key, linkedAppKeys: key ? [key] : [] }
    sessions.push(session)
    saveSessions()
    // Through the socket's handlers, as a real message comes.
    setTimeout(() => {
      for (const envelope of [
        { type: 'session_created', data: { session: structuredClone(session), clientId: message.clientId } },
        { type: 'chat_message', data: { messageId: `echo-${message.clientId}`, sessionId: session.id, sender: 'You', style: 'user', content: message.content, timestamp: Date.now() / 1000, clientId: message.clientId } },
      ]) socketHandlers.forEach(handler => handler(envelope))
    }, 0)
  }
}
receive({ type: 'session_list', data: { sessions: structuredClone(sessions) } })
for (const sessionId of ['dest', 'other', 'notes-chat']) receive({ type: 'chat_history', data: { sessionId, messages: [], hasMore: false } })
Object.assign(window, { panelRequests: requests, panelReceive: receive, panelSocketReceive: (message: any) => socketHandlers.forEach(handler => handler(message)), panelProjects: projects, panelStore: store, frameworkState, appAnswers })
function SessionFixture() {
  const { id } = useParams()
  return <ChatPage sessionId={id!} />
}
function Fixture() {
  const navigate = useNavigate()
  const [collapsed, setCollapsed] = React.useState(false)
  const content = <div style={{ display: 'flex', flexDirection: 'column', height: '100%', overflow: 'hidden' }}>
    <nav style={{ height: 40, flexShrink: 0 }}><button onClick={() => navigate('/session/dest')}>Back to chat</button><button onClick={() => navigate('/session/other')}>Other chat</button><button onClick={() => navigate('/agent-app/notes')}>Notes app page</button></nav>
    <div style={{ flex: 1, minHeight: 0 }}><Routes>
      <Route path="/session/:id" element={<SessionFixture />} />
      <Route path="/agent-app/:projectId" element={<AgentAppPage />} />
      <Route path="/framework-app" element={<FrameworkAppPage />} />
      <Route path="/apps" element={<Navigate to="/settings?tab=agent_app" replace />} />
      <Route path="/settings" element={<SettingsPage />} />
    </Routes></div>
  </div>
  return <>
    {mobileLayout ? <Layout>{content}</Layout> : <div className={layoutStyles.layout}>
      {NavBar && TourProvider && <aside className={`${layoutStyles.sidebar} ${collapsed ? layoutStyles.sidebarCollapsed : ''}`}>
        <NavBar collapsed={collapsed} onToggleCollapsed={() => setCollapsed(value => !value)} />
      </aside>}
      <main className={layoutStyles.content}>{content}</main>
    </div>}
  </>
}
createRoot(document.getElementById('root')!).render(<React.StrictMode><Provider store={store}><MemoryRouter initialEntries={[new URLSearchParams(location.search).get('route') || '/session/dest']}>
  <ThemeProvider><ToastProvider><WebSocketProvider><TourProvider autoStartEnabled={false}><Fixture /></TourProvider></WebSocketProvider></ToastProvider></ThemeProvider>
</MemoryRouter></Provider></React.StrictMode>)
