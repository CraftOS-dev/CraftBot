// Settings > Integrations > Composio with the real store and components; a
// small stand-in answers for the backend. No backend, no Composio, no user data.
import React from 'react'
import { createRoot } from 'react-dom/client'
import { Provider } from 'react-redux'
import { MemoryRouter } from 'react-router-dom'
import { getSocketClient } from '../src/store/socket/socketInstance'
import type { RawMessageHandler } from '../src/store/socket/SocketClient'
import { ToastProvider } from '../src/contexts/ToastContext'
import { ThemeProvider } from '../src/contexts/ThemeContext'
import { setConnected } from '../src/store/slices/connectionSlice'
import i18n from '../src/i18n/config'
import '../src/styles/global.css'

type Data = Record<string, unknown>
interface Account { id: string; name?: string; user?: string; status?: string }

const params = new URLSearchParams(location.search)
const requests: Data[] = []
const link = `${location.origin}/tests/panel-composio-apps.html?signin=1`

const backend = {
  signedIn: params.get('composio') !== 'none',
  /** The error every request gets, when set. */
  down: null as null | { error: string; signed_out: boolean },
  /** Apps whose user has finished signing in on Composio's page. */
  finished: [] as string[],
  accounts: {
    gmail: [{ id: 'ca_1', user: 'ada@example.com' }],
    notion: [{ id: 'ca_2', name: 'work', status: 'expired' }],
  } as Record<string, Account[]>,
  /** The user approved triggers on Composio's page. */
  approved: params.get('triggers') === 'on',
  waiting: false,
  triggers: [] as Data[],
}
const opened = new Set<string>()

const apps = [
  ['gmail', 'Gmail', 'Email', 'browser', 23, 2],
  ['github', 'GitHub', 'Developer tools', 'browser', 800, 46],
  ['slack', 'Slack', 'Team chat', 'browser', 130, 9],
  ['twitter', 'Twitter', 'Social media', 'own_app', 70, 0],
  ['hackernews', 'Hacker News', 'News', 'none', 6, 0],
  ['notion', 'Notion', 'Documents', 'browser', 40, 5],
  ...Array.from({ length: 200 }, (_, i) => [`tool_${i}`, `Tool ${i}`, 'Other', 'key', 5, 0]),
]

const events = [
  { event: 'GMAIL_NEW_GMAIL_MESSAGE', name: 'New Gmail Message', description: 'Fires when a message arrives.', instant: true, settings: [
    { key: 'query', label: 'Query', type: 'string', help: 'Gmail search query', example: 'is:unread' },
    { key: 'user_id', label: 'User ID', type: 'string', default: 'me' },
  ] },
  { event: 'GMAIL_LABEL_CHANGED', name: 'Label Changed', instant: false, settings: [
    { key: 'label', label: 'Label', type: 'string', required: true },
    { key: 'kind', label: 'Kind', type: 'string', options: ['added', 'removed'], default: 'added' },
    { key: 'limit', label: 'Limit', type: 'integer' },
    { key: 'nested', label: 'Nested labels', type: 'boolean' },
  ] },
]

const connection = (app: string) => {
  const accounts = backend.accounts[app] ?? []
  const status = !accounts.length ? 'not_connected' : accounts.some(a => !a.status) ? 'connected' : 'expired'
  return accounts.length ? { app, status, accounts } : { app, status }
}

function answer(data: Data): Data {
  const app = String(data.app ?? '')
  if (backend.down) return { success: false, ...backend.down }
  const state = () => ({
    success: true,
    triggers: backend.approved ? backend.triggers : [],
    access: backend.approved ? { status: 'on' } : backend.waiting ? { status: 'waiting', link, code: 'K7QX2P' } : { status: 'off' },
  })
  switch (data.action) {
    case 'triggers':
      return state()
    case 'triggers_on':
      backend.waiting = true
      return state()
    case 'triggers_cancel':
      backend.waiting = false
      return state()
    case 'triggers_off':
      Object.assign(backend, { waiting: false, approved: false, triggers: [] })
      return state()
    case 'trigger_events':
      return { success: true, events: app === 'gmail' ? events : [] }
    case 'trigger_add':
      if ((data.settings as Data).query === 'refuse') return { success: false, error: 'Composio refused: bad query' }
      backend.triggers = [...backend.triggers, {
        id: `ti_${backend.triggers.length}`, app, event: data.event, name: events.find(e => e.event === data.event)!.name,
        app_account: data.app_account, instructions: data.instructions, settings: data.settings,
      }]
      return state()
    case 'trigger_edit':
      backend.triggers = backend.triggers.map(x => x.id === data.trigger_id ? { ...x, instructions: data.instructions } : x)
      return state()
    case 'trigger_restart':
      backend.triggers = backend.triggers.map(x => x.id === data.trigger_id ? { ...x, problem: undefined } : x)
      return state()
    case 'trigger_delete':
      backend.triggers = backend.triggers.filter(x => x.id !== data.trigger_id)
      return state()
    case 'catalog':
      return { success: true, apps, remembered: Object.keys(backend.accounts), logo_url: params.get('logos') ?? '' }
    case 'status':
      return { success: true, connections: (data.apps as string[]).map(connection) }
    case 'connect':
      if (app === 'tool_1') return { success: false, error: 'Tool 1 is not available right now.' }
      opened.add(app)
      return { success: true, link, connection: { app, status: 'waiting' } }
    case 'sign_in_state':
      if (backend.finished.includes(app) && opened.delete(app)) {
        const mine = backend.accounts[app] ??= []
        mine.push({ id: `ca_${app}_${mine.length}`, user: `new@${app}.com` })
      }
      return { success: true, connection: opened.has(app) ? { app, status: 'waiting' } : connection(app) }
    case 'rename':
      backend.accounts[app] = backend.accounts[app].map(a => a.id === data.app_account ? { ...a, name: String(data.nickname) } : a)
      return { success: true, connection: connection(app) }
    case 'disconnect':
      backend.accounts[app] = backend.accounts[app].filter(a => a.id !== data.app_account)
      backend.triggers = backend.triggers.filter(x => x.app_account !== data.app_account)
      return { success: true, connection: connection(app) }
  }
  return { success: false, error: 'Unknown action.' }
}

if (params.get('signin')) {
  document.body.textContent = 'Composio sign-in page'
} else {
  // Through the socket middleware, like the live socket.
  const listeners = new Set<RawMessageHandler>()
  const client = getSocketClient()
  client.connect = () => {}
  client.onAnyMessage = callback => { listeners.add(callback); return () => { listeners.delete(callback) } }
  const receive = (type: string, data: unknown) => listeners.forEach(listener => listener({ type, data }))

  const integration = (id: string, name: string, connected: boolean, accounts: unknown[] = []) => ({
    id, name, description: '', auth_type: id === 'composio' ? 'both' : 'token', connected, accounts, icon: id,
    fields: id === 'composio' ? [{ key: 'api_key', label: 'Consumer API key', placeholder: 'ck_...', password: true }] : [],
  })
  const list = () => {
    const accounts = params.get('accounts') === '2'
      ? [{ identity: 'user_1', alias: 'home', isPrimary: true, listen: false }, { identity: 'user_2', alias: 'office', isPrimary: false, listen: false }]
      : [{ identity: 'user_1', alias: null, isPrimary: true, listen: params.get('listen') !== 'off' }]
    receive('integration_list', { success: true, connected: backend.signedIn ? 1 : 0, total: 2, integrations: [
      integration('composio', 'Composio', backend.signedIn, backend.signedIn ? accounts : []),
      integration('stripe', 'Stripe', false),
    ] })
  }

  client.send = (type, data = {}) => {
    requests.push({ type, ...data })
    setTimeout(() => {
      if (type === 'integration_list') list()
      if (type === 'integration_connect_oauth' || type === 'integration_connect_token') {
        backend.signedIn = true
        backend.down = null
        receive('integration_connect_result', { success: true, id: data.id, message: 'Composio connected' })
        list()
      }
      if (type === 'composio_apps') {
        receive('composio_apps_result', { request_id: data.request_id, action: data.action, account: data.account, app: data.app, ...answer(data) })
      }
    }, 20)
  }
  Object.defineProperty(client, 'isConnected', { get: () => true })

  const { store } = await import('../src/store')
  const { IntegrationsSettings } = await import('../src/pages/Settings/IntegrationsSettings')
  await i18n.changeLanguage(params.get('lang') || 'en')
  store.dispatch(setConnected(true))
  Object.assign(window, { composioBackend: backend, composioRequests: requests })
  list()

  const width = Number(params.get('width') || 680)
  createRoot(document.getElementById('root')!).render(<React.StrictMode><Provider store={store}><MemoryRouter initialEntries={[`/settings?${params}`]}>
    <ThemeProvider><ToastProvider>
      <div style={{ width, padding: 24, background: 'var(--bg-primary)', minHeight: '100dvh' }}><IntegrationsSettings /></div>
    </ToastProvider></ThemeProvider>
  </MemoryRouter></Provider></React.StrictMode>)
}
