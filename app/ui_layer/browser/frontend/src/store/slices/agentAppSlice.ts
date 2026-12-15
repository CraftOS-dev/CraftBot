import { createSlice, PayloadAction } from '@reduxjs/toolkit'
import { reconcileFrameworkIframes, frameworkFrameId, removeIframe } from '../../features/agentApps/frameHost'
import { setConnected } from './connectionSlice'
import type { AgentAppBuildEvent, BuildSnapshot, FrameworkRegistryApp, FrameworkConnectedApp, FrameworkRegistryResponse, FrameworkLifecycleResult } from '../../types'
import { register } from '../socket/messageRegistry'

// Local types — these aren't in src/types but the backend sends them.
// Shape mirrors the agent's todo tool: content is the imperative label,
// active_form the present-continuous label shown while in progress.
export interface AgentAppTodo {
  id: string
  content?: string
  active_form?: string
  status: 'pending' | 'in_progress' | 'completed'
}

// A build's feed for the construction dock: what the builder did, each row
// carrying the picture of the build at that moment.
export interface BuildFeed {
  events: AgentAppBuildEvent[]
  snapshot: BuildSnapshot | null
}

/**
 * An install started from this window (marketplace, folder or ZIP), shown in
 * the sidebar as a placeholder row until the registry lists the app.
 * 'finishing': the job ended with an app; waiting for the refreshed list.
 */
export interface FrameworkInstall {
  jobId: string
  name: string
  status: 'running' | 'finishing'
  appKey?: string
}

const FEED_KEPT = 200

interface AgentAppState {
  frameworkSessions: Record<string, string>
  frameworkLifecycle: Record<string, FrameworkLifecycleResult>
  framework: {
    hasSnapshot: boolean
    apps: FrameworkRegistryApp[]
    aliases: Record<string, string>
    connected: FrameworkConnectedApp[]
    status: 'idle' | 'loading' | 'success' | 'error'
    error: string | null
    warning: string | null
  }
  frameworkInstalls: Record<string, FrameworkInstall>
  todos: Record<string, AgentAppTodo[]>
  buildFeeds: Record<string, BuildFeed>
}

const initialState: AgentAppState = {
  frameworkSessions: {},
  frameworkLifecycle: {},
  framework: { apps: [], aliases: {}, connected: [], status: 'idle', error: null, warning: null, hasSnapshot: false },
  frameworkInstalls: {},
  todos: {},
  buildFeeds: {},
}

const agentAppSlice = createSlice({
  name: 'agentApp',
  initialState,
  reducers: {
    receiveFrameworkTheme(state, action: PayloadAction<Pick<FrameworkRegistryApp, 'path' | 'id' | 'uiTheme'>>) {
      const app = state.framework.apps.find(app => app.path === action.payload.path && app.id === action.payload.id)
      if (app) app.uiTheme = action.payload.uiTheme
    },
    receiveFrameworkAttachment(state, action: PayloadAction<{ path: string; appId: string; sessionId: string }>) {
      const { path, appId, sessionId } = action.payload
      state.frameworkSessions[frameworkAppKey(path, appId)] = sessionId
    },
    receiveFrameworkLifecycle(state, action: PayloadAction<FrameworkLifecycleResult>) {
      const result = action.payload
      const key = frameworkAppKey(result.path, result.appId)
      const previous = state.frameworkLifecycle[key]
      if (result.status !== 'running' && previous?.status === 'running' && previous.requestId !== result.requestId) return
      state.frameworkLifecycle[key] = result
      if (result.status === 'running' && result.operation === 'stop') removeIframe(frameworkFrameId(result.path, result.appId))
    },
    receiveFrameworkList(state, action: PayloadAction<FrameworkRegistryResponse>) {
      const result = action.payload
      // Keep the last authoritative list usable during a background refresh.
      if (result.status === 'loading' && state.framework.hasSnapshot) return
      state.framework.status = result.status
      if (result.status === 'success') {
        state.framework.hasSnapshot = true
        const registered = new Set(result.data.apps.map(app => frameworkAppKey(app.path, app.id)))
        for (const key of Object.keys(state.frameworkSessions)) {
          if (!registered.has(key)) delete state.frameworkSessions[key]
        }
        reconcileFrameworkIframes(result.data.apps)
        state.framework.apps = result.data.apps
        state.framework.aliases = result.data.aliases || {}
        state.framework.connected = result.data.connected
        state.framework.error = null
        state.framework.warning = result.stderr?.trim() || null
        // A list that arrives after an install ended includes its app, so the
        // placeholder row hands over to the real one.
        for (const install of Object.values(state.frameworkInstalls)) {
          if (install.status === 'finishing') delete state.frameworkInstalls[install.jobId]
        }
      } else if (result.status === 'error') {
        // Keep the last successful snapshot, explicitly marked stale in the UI.
        state.framework.error = result.message
      }
    },
    frameworkInstallStarted(state, action: PayloadAction<{ jobId: string; name: string }>) {
      const { jobId, name } = action.payload
      state.frameworkInstalls[jobId] = { jobId, name, status: 'running' }
    },
    /** The job ended. With an app, keep the row until the registry lists it. */
    frameworkInstallFinished(state, action: PayloadAction<{ jobId: string; path?: string; appId?: string }>) {
      const { jobId, path, appId } = action.payload
      const install = state.frameworkInstalls[jobId]
      if (!install) return
      const appKey = path && appId ? frameworkAppKey(path, appId) : null
      if (!appKey || state.framework.apps.some(app => frameworkAppKey(app.path, app.id) === appKey)) {
        delete state.frameworkInstalls[jobId]
        return
      }
      install.status = 'finishing'
      install.appKey = appKey
    },
    setTodos(state, action: PayloadAction<{ projectId: string; todos: AgentAppTodo[] }>) {
      state.todos[action.payload.projectId] = action.payload.todos
    },
    receiveBuildEvent(state, action: PayloadAction<{ projectId: string; event: AgentAppBuildEvent }>) {
      const { projectId, event } = action.payload
      const feed = state.buildFeeds[projectId] ?? (state.buildFeeds[projectId] = { events: [], snapshot: null })
      if (feed.events.some(e => e.id === event.id)) return
      feed.events = [...feed.events, event].slice(-FEED_KEPT)
      if (event.snapshot) feed.snapshot = event.snapshot
    },
    /** The whole feed so far, on opening a build or reconnecting. */
    receiveBuildFeed(state, action: PayloadAction<{ projectId: string; events: AgentAppBuildEvent[]; snapshot: BuildSnapshot | null }>) {
      const { projectId, events, snapshot } = action.payload
      const seen = new Set(events.map(e => e.id))
      // Keep rows that arrived while the replay was on its way.
      const later = (state.buildFeeds[projectId]?.events ?? []).filter(e => !seen.has(e.id))
      state.buildFeeds[projectId] = { events: [...events, ...later].slice(-FEED_KEPT), snapshot: later[later.length - 1]?.snapshot ?? snapshot }
    },
  },
  extraReducers: (builder) => {
    // Events may be missed while disconnected; trust the next list fully. The
    // backend pushes that list on every connect. App views come from the list,
    // so they survive the disconnect and nothing re-probes a healthy app.
    builder.addCase(setConnected, (state, action) => {
      if (!action.payload) {
        state.frameworkSessions = {}
        for (const operation of Object.values(state.frameworkLifecycle)) {
          if (operation.status === 'running') operation.status = 'unknown'
        }
        state.framework.status = 'idle'
      }
    })
  },
})
export const { receiveFrameworkTheme, receiveFrameworkAttachment, receiveFrameworkLifecycle, receiveFrameworkList, frameworkInstallStarted, frameworkInstallFinished, setTodos, receiveBuildEvent, receiveBuildFeed } = agentAppSlice.actions

export default agentAppSlice.reducer

export function frameworkAppKey(path: string, id: string) { return JSON.stringify([path, id]) }

// --- inbound message handlers --------------------------------------------

register('agent_app_framework_lifecycle', (data, dispatch) => {
  dispatch(receiveFrameworkLifecycle(data as FrameworkLifecycleResult))
})

register('agent_app_framework_list', (data, dispatch) => {
  dispatch(receiveFrameworkList(data as FrameworkRegistryResponse))
})

register('agent_app_build_event', (data, dispatch) => {
  dispatch(receiveBuildEvent(data as { projectId: string; event: AgentAppBuildEvent }))
})

register('agent_app_todos', (data, dispatch) => {
  const u = data as { projectId: string; todos: AgentAppTodo[] }
  dispatch(setTodos(u))
})
