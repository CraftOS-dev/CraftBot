import { createSlice, PayloadAction } from '@reduxjs/toolkit'
import type {
  AgentStatus,
  InitialState,
  SkillMeta,
  OnboardingCompleteResponse,
} from '../../types'
import { register } from '../socket/messageRegistry'
import i18n from '../../i18n/config'

/** A session's run lifecycle as the chat UI sees it. 'stopping' covers the
 *  window between a user force-stop request and the backend confirming the
 *  run is fully shut (turn cancelled, child processes killed). */
export type SessionRunState = 'running' | 'stopping' | 'idle'

interface AgentSliceState {
  name: string
  profilePictureUrl: string
  profilePictureHasCustom: boolean
  status: AgentStatus
  guiMode: boolean
  footageUrl: string | null
  skillMeta: SkillMeta
  /** Per-session run state (server-driven; optimistic on send/stop).
   *  Absent = idle. Drives the chat's typing indicator and the send/stop
   *  button without flickering between turns. */
  runStateBySession: Record<string, Exclude<SessionRunState, 'idle'>>
  /** Running runs that are between turns, waiting for their background
   *  tasks: session id -> task ids. Absent = not waiting. The chat's
   *  in-progress row says "Waiting for N background tasks" instead of
   *  "Working". */
  waitingOnBySession: Record<string, string[]>
}

const initialState: AgentSliceState = {
  name: 'Agent',
  profilePictureUrl: '/api/agent-profile-picture',
  profilePictureHasCustom: false,
  status: { state: 'idle', message: i18n.t('common:status.connecting'), loading: false },
  guiMode: false,
  footageUrl: null,
  skillMeta: {
    internalWorkflowIds: [],
    internalSkillNames: [],
    reservedSkillNames: [],
  },
  runStateBySession: {},
  waitingOnBySession: {},
}

const agentSlice = createSlice({
  name: 'agent',
  initialState,
  reducers: {
    setStatus(state, action: PayloadAction<{ message: string; loading: boolean }>) {
      state.status.message = action.payload.message
      state.status.loading = action.payload.loading
    },
    setStatusState(state, action: PayloadAction<AgentStatus['state']>) {
      state.status.state = action.payload
    },
    setFootageUrl(state, action: PayloadAction<string | null>) {
      state.footageUrl = action.payload
    },
    setGuiMode(state, action: PayloadAction<boolean>) {
      state.guiMode = action.payload
    },
    setSkillMeta(state, action: PayloadAction<SkillMeta>) {
      state.skillMeta = action.payload
    },
    setName(state, action: PayloadAction<string>) {
      state.name = action.payload
    },
    setProfilePicture(state, action: PayloadAction<{ url: string; hasCustom: boolean }>) {
      state.profilePictureUrl = action.payload.url
      state.profilePictureHasCustom = action.payload.hasCustom
    },
    setSessionRunState(
      state,
      action: PayloadAction<{
        sessionId: string
        state: SessionRunState
        /** For 'running': the task ids the run waits for ([] = working).
         *  Omitted (an optimistic update): unchanged. */
        waitingOn?: string[]
      }>,
    ) {
      const { sessionId, state: runState, waitingOn } = action.payload
      if (runState === 'idle') {
        delete state.runStateBySession[sessionId]
      } else {
        state.runStateBySession[sessionId] = runState
      }
      if (runState !== 'running' || (waitingOn && waitingOn.length === 0)) {
        delete state.waitingOnBySession[sessionId]
      } else if (waitingOn) {
        state.waitingOnBySession[sessionId] = waitingOn
      }
    },
    seedBusySessions(
      state,
      action: PayloadAction<{ busy: string[]; waiting?: Record<string, string[]> }>,
    ) {
      const { busy, waiting = {} } = action.payload
      state.runStateBySession = Object.fromEntries(
        busy.map(id => [id, 'running' as const]),
      )
      state.waitingOnBySession = Object.fromEntries(
        Object.entries(waiting).filter(([id, ids]) => busy.includes(id) && ids.length > 0),
      )
    },
  },
})

export const {
  setStatus,
  setStatusState,
  setFootageUrl,
  setGuiMode,
  setSkillMeta,
  setName,
  setProfilePicture,
  setSessionRunState,
  seedBusySessions,
} = agentSlice.actions

export default agentSlice.reducer

// --- inbound message handlers --------------------------------------------

register('init', (data, dispatch) => {
  const d = data as InitialState & {
    agentProfilePictureUrl?: string
    agentProfilePictureHasCustom?: boolean
  }
  dispatch(setName(d.agentName || 'Agent'))
  dispatch(setProfilePicture({
    url: d.agentProfilePictureUrl || '/api/agent-profile-picture',
    hasCustom: d.agentProfilePictureHasCustom ?? false,
  }))
  dispatch(setStatus({ message: d.status || i18n.t('nav:agentStatus.ready'), loading: false }))
  dispatch(setStatusState(d.agentState || 'idle'))
  dispatch(setGuiMode(d.guiMode || false))
  dispatch(seedBusySessions({
    busy: d.busySessions || [],
    waiting: d.waitingSessions || {},
  }))
})

// A rename saved from any tab reaches the sidebar and chat right away.
register('settings_update', (data, dispatch) => {
  const d = data as { success?: boolean; settings?: { agentName?: string } }
  if (d.success && d.settings?.agentName) dispatch(setName(d.settings.agentName))
})

register('session_busy', (data, dispatch) => {
  const d = data as {
    sessionId?: string
    busy?: boolean
    state?: SessionRunState
    waitingOn?: string[]
  }
  if (d.sessionId) {
    // `state` is authoritative; `busy` is the older boolean kept alongside.
    const runState: SessionRunState = d.state ?? (d.busy ? 'running' : 'idle')
    dispatch(setSessionRunState({
      sessionId: d.sessionId,
      state: runState,
      waitingOn: d.waitingOn ?? [],
    }))
  }
})

register('agent_state', (data, dispatch) => {
  const d = data as { state?: AgentStatus['state']; statusMessage?: string }
  if (d.state) dispatch(setStatusState(d.state))
  if (typeof d.statusMessage === 'string') {
    dispatch(setStatus({ message: d.statusMessage, loading: d.state === 'working' || d.state === 'thinking' }))
  }
})

register('status_update', (data, dispatch) => {
  const { message, loading } = data as { message: string; loading: boolean }
  dispatch(setStatus({ message, loading }))
})

register('footage_update', (data, dispatch) => {
  const { image } = data as { image: string }
  dispatch(setFootageUrl(image))
})

register('footage_clear', (_data, dispatch) => {
  dispatch(setFootageUrl(null))
})

register('footage_visibility', (data, dispatch) => {
  const { visible } = data as { visible: boolean }
  dispatch(setGuiMode(visible))
})

register('skill_meta', (data, dispatch) => {
  const d = data as SkillMeta
  dispatch(setSkillMeta({
    internalWorkflowIds: d.internalWorkflowIds || [],
    internalSkillNames: d.internalSkillNames || [],
    reservedSkillNames: d.reservedSkillNames || [],
  }))
})

register('agent_profile_picture_upload', (data, dispatch) => {
  const r = data as { success: boolean; url?: string; has_custom?: boolean }
  if (r.success && r.url) {
    dispatch(setProfilePicture({ url: r.url, hasCustom: r.has_custom ?? true }))
  }
})

register('agent_profile_picture_remove', (data, dispatch) => {
  const r = data as { success: boolean; url?: string; has_custom?: boolean }
  if (r.success) {
    dispatch(setProfilePicture({
      url: r.url || '/api/agent-profile-picture',
      hasCustom: r.has_custom ?? false,
    }))
  }
})

register('onboarding_complete', (data, dispatch) => {
  const r = data as OnboardingCompleteResponse & {
    agentProfilePictureUrl?: string
    agentProfilePictureHasCustom?: boolean
  }
  if (!r.success) return
  if (r.agentName) dispatch(setName(r.agentName))
  if (r.agentProfilePictureUrl !== undefined) {
    dispatch(setProfilePicture({
      url: r.agentProfilePictureUrl,
      hasCustom: r.agentProfilePictureHasCustom ?? false,
    }))
  }
})
