// The real setup wizard, store and socket handlers; the backend's step flow is
// played here from the real agent bundle catalog, which the test passes in as
// window.onboardingCatalog. No backend processes or user data.
import React from 'react'
import { createRoot } from 'react-dom/client'
import { Provider } from 'react-redux'
import { MemoryRouter } from 'react-router-dom'
import { getSocketClient } from '../src/store/socket/socketInstance'
import { ToastProvider } from '../src/contexts/ToastContext'
import { ThemeProvider } from '../src/contexts/ThemeContext'
import { WebSocketProvider } from '../src/contexts/WebSocketContext'
import { setConnected } from '../src/store/slices/connectionSlice'
import i18n from '../src/i18n/config'
import '../src/styles/global.css'

type Priority = { id: string; bundle: string | null }
type Goal = { id: string; priorities: Priority[] }
type Bundle = { name: string; summary: string }
const catalog = (window as any).onboardingCatalog as { goals: Goal[]; bundles: Record<string, Bundle> }
const params = new URLSearchParams(location.search)
const bundleInstalls = params.get('bundle') !== 'failed'
// The role step's General Assistant: no bundle.
const DEFAULT_ROLE = 'default'

const requests: Record<string, unknown>[] = []
const client = getSocketClient()
client.connect = () => {}
Object.defineProperty(client, 'isConnected', { get: () => true })

// What the backend's controller holds between messages.
const flow: {
  step: 'agent_name' | 'goal' | 'priority' | 'bundle'
  agentName: Record<string, unknown> | null
  goal: string | null
  priority: string | null
  bundle: string | null
} = { step: 'agent_name', agentName: null, goal: null, priority: null, bundle: null }
const humanize = (id: string) => id.replace(/[_-]+/g, ' ').replace(/^./, c => c.toUpperCase())
const findGoal = (id: string | null) => catalog.goals.find(g => g.id === id) ?? null
const asksPriority = (goal: Goal | null) => !!goal && goal.priorities.length > 1

// The bundle the answers recommend, or the General Assistant.
function recommended(): string {
  const goal = findGoal(flow.goal)
  const priority = asksPriority(goal) ? goal!.priorities.find(p => p.id === flow.priority) : goal?.priorities[0]
  return priority?.bundle ?? DEFAULT_ROLE
}

// The step payload, shaped like BrowserAdapter._onboarding_step_payload.
function payload() {
  const base = { title: '', description: '', required: true, default: '', provider: null, supports_subscription_oauth: false, subscription_label: '', form_fields: null, goal: null as string | null }
  const option = (value: string, label: string, isDefault: boolean, extra: Record<string, unknown> = {}) =>
    ({ value, label, description: '', default: isDefault, icon: '', requires_setup: false, recommended: false, ...extra })
  if (flow.step === 'agent_name') {
    return {
      ...base, name: 'agent_name', required: false, index: 4, total: 5, options: [],
      default: { agent_name: 'CraftBot' },
      form_fields: [{ name: 'agent_name', label: 'Agent name', field_type: 'text', options: [], default: 'CraftBot', placeholder: 'Enter a name' }],
    }
  }
  const goal = findGoal(flow.goal)
  const skipsPriority = goal !== null && !asksPriority(goal)
  const total = skipsPriority ? 7 : 8
  if (flow.step === 'goal') {
    return {
      ...base, name: 'goal', index: 5, total, default: flow.goal ?? '',
      options: catalog.goals.map(g => option(g.id, humanize(g.id), g.id === flow.goal)),
    }
  }
  if (flow.step === 'priority') {
    const ordered = [...goal!.priorities.filter(p => p.id !== 'other'), ...goal!.priorities.filter(p => p.id === 'other')]
    return {
      ...base, name: 'priority', index: 6, total, goal: flow.goal, default: flow.priority ?? '',
      options: ordered.map(p => option(p.id, humanize(p.id), p.id === flow.priority)),
    }
  }
  const pick = flow.bundle ?? recommended()
  const roles: [string, Bundle][] = [
    [DEFAULT_ROLE, { name: 'General Assistant', summary: "Handles everyday tasks with CraftBot's built-in skills" }],
    ...Object.entries(catalog.bundles),
  ]
  return {
    ...base, name: 'bundle', index: total - 1, total, default: pick,
    options: roles.map(([slug, b]) => option(slug, b.name, slug === pick, { description: b.summary, recommended: slug === recommended() })),
  }
}

function chosenBundle(): string | null {
  if (!flow.agentName?.setup_more) return null
  return flow.bundle && flow.bundle in catalog.bundles ? flow.bundle : null
}

function complete() {
  const slug = chosenBundle()
  const name = String(flow.agentName?.agent_name || 'Agent')
  reply('onboarding_complete', { success: true, agentName: name, agentBundle: slug ? { slug, installed: bundleInstalls } : null })
}

const reply = (type: string, data: unknown) => setTimeout(() => receive({ type, data }), 30)

client.sendString = raw => {
  const message = JSON.parse(raw)
  requests.push(message)
  if (message.type === 'onboarding_step_get') reply('onboarding_step', { success: true, completed: false, step: payload() })
  if (message.type === 'onboarding_step_submit') {
    const value = message.value
    if (flow.step === 'agent_name') {
      flow.agentName = value
      if (!value.setup_more) return complete()
      flow.step = 'goal'
    } else if (flow.step === 'goal') {
      // A changed answer drops the answers built on the old one.
      if (value !== flow.goal) Object.assign(flow, { priority: null, bundle: null })
      flow.goal = value
      flow.step = asksPriority(findGoal(value)) ? 'priority' : 'bundle'
    } else if (flow.step === 'priority') {
      if (value !== flow.priority) flow.bundle = null
      flow.priority = value
      flow.step = 'bundle'
    } else {
      flow.bundle = value
      return complete()
    }
    reply('onboarding_submit', { success: true, nextStep: payload() })
  }
  if (message.type === 'onboarding_back') {
    flow.step = flow.step === 'bundle'
      ? (asksPriority(findGoal(flow.goal)) ? 'priority' : 'goal')
      : flow.step === 'priority' ? 'goal' : 'agent_name'
    reply('onboarding_back', { success: true, step: payload() })
  }
}

const { store } = await import('../src/store')
const { OnboardingPage } = await import('../src/pages/Onboarding')
const { MascotColorsOnPage } = await import('../src/features/mascot')
const { dispatchInbound } = await import('../src/store/socket/messageRegistry')
const receive = (envelope: { type: string; data: unknown }) => dispatchInbound(envelope, store.dispatch, store.getState)

await i18n.changeLanguage('en')
store.dispatch(setConnected(true))
Object.assign(window, { onboardingRequests: requests, onboardingStore: store })

createRoot(document.getElementById('root')!).render(<React.StrictMode><Provider store={store}><MemoryRouter>
  <ThemeProvider><ToastProvider><WebSocketProvider><MascotColorsOnPage /><OnboardingPage /></WebSocketProvider></ToastProvider></ThemeProvider>
</MemoryRouter></Provider></React.StrictMode>)
