import { createSlice, PayloadAction } from '@reduxjs/toolkit'
import { register } from '../socket/messageRegistry'

// The agent's name is already in agentSlice, its look in
// features/mascot/colorStore. This slice covers the General tab's other
// cacheable pieces: the saved form values, the four agent markdown files
// (lazily loaded when the Advanced section opens) and the update-check result.

type AgentFileName = 'USER.md' | 'AGENT.md' | 'SOUL.md' | 'ROLE.md'

const AGENT_FILE_NAMES: readonly string[] = ['USER.md', 'AGENT.md', 'SOUL.md', 'ROLE.md']

/** The General form's saved values, as the server reports them. */
export interface GeneralSettingsValues {
  agentName: string
  language: string
  /** When CraftBot keeps the computer awake; empty until the server says. */
  keepAwake: KeepAwakeMode | ''
}

export type KeepAwakeMode = 'working' | 'always' | 'never'

interface GeneralSettingsState {
  settings: GeneralSettingsValues | null
  userMd: string
  agentMd: string
  soulMd: string
  roleMd: string
  hasLoadedUserMd: boolean
  hasLoadedAgentMd: boolean
  hasLoadedSoulMd: boolean
  hasLoadedRoleMd: boolean
  updateChecked: boolean
  updateAvailable: boolean
  latestVersion: string
  // Set only when the checkout is off the main update channel; names the
  // branch so the UI can explain why no update is offered.
  updateBranch: string
  // The update in progress: it waits for `updateSessions` chats at work, or
  // installs.
  updatePhase: UpdatePhase
  updateSessions: number
}

export type UpdatePhase = 'idle' | 'waiting' | 'installing'

const initialState: GeneralSettingsState = {
  settings: null,
  userMd: '',
  agentMd: '',
  soulMd: '',
  roleMd: '',
  hasLoadedUserMd: false,
  hasLoadedAgentMd: false,
  hasLoadedSoulMd: false,
  hasLoadedRoleMd: false,
  updateChecked: false,
  updateAvailable: false,
  latestVersion: '',
  updateBranch: '',
  updatePhase: 'idle',
  updateSessions: 0,
}

const generalSettingsSlice = createSlice({
  name: 'generalSettings',
  initialState,
  reducers: {
    applySettings(state, action: PayloadAction<Partial<GeneralSettingsValues>>) {
      const { agentName, language, keepAwake } = action.payload
      state.settings = {
        agentName: agentName ?? state.settings?.agentName ?? '',
        language: language ?? state.settings?.language ?? '',
        keepAwake: keepAwake ?? state.settings?.keepAwake ?? '',
      }
    },
    setAgentFile(state, action: PayloadAction<{ filename: AgentFileName; content: string }>) {
      const { filename, content } = action.payload
      if (filename === 'USER.md') {
        state.userMd = content
        state.hasLoadedUserMd = true
      } else if (filename === 'AGENT.md') {
        state.agentMd = content
        state.hasLoadedAgentMd = true
      } else if (filename === 'SOUL.md') {
        state.soulMd = content
        state.hasLoadedSoulMd = true
      } else if (filename === 'ROLE.md') {
        state.roleMd = content
        state.hasLoadedRoleMd = true
      }
    },
    setUpdateInfo(
      state,
      action: PayloadAction<{ updateAvailable: boolean; latestVersion: string; updateBranch: string }>
    ) {
      state.updateAvailable = action.payload.updateAvailable
      state.latestVersion = action.payload.latestVersion
      state.updateBranch = action.payload.updateBranch
      state.updateChecked = true
    },
    setUpdateState(state, action: PayloadAction<{ phase: UpdatePhase; sessions: number }>) {
      state.updatePhase = action.payload.phase
      state.updateSessions = action.payload.sessions
    },
    resetUpdateCheck(state) {
      state.updateChecked = false
      state.updateAvailable = false
      state.latestVersion = ''
      state.updateBranch = ''
    },
  },
})

export const { applySettings, setAgentFile, setUpdateInfo, setUpdateState, resetUpdateCheck } = generalSettingsSlice.actions
export default generalSettingsSlice.reducer

// `init` also settles the state after the restart that ends an update.
register('init', (data, dispatch) => {
  const d = data as { updateState?: { phase: UpdatePhase; sessions: number } }
  if (d.updateState) dispatch(setUpdateState(d.updateState))
})

register('update_state', (data, dispatch) => {
  dispatch(setUpdateState(data as { phase: UpdatePhase; sessions: number }))
})

// `theme` in these payloads is ignored: the theme is a local UI preference
// (ThemeContext) and the backend value is a hard-coded placeholder.
register('settings_get', (data, dispatch) => {
  const d = data as { success: boolean; settings?: Partial<GeneralSettingsValues> }
  if (d.success && d.settings) {
    const { agentName, language, keepAwake } = d.settings
    dispatch(applySettings({ agentName, language, keepAwake }))
  }
})

// A save from any tab echoes the saved values; apply them at once rather
// than waiting for the refetch its resource change triggers.
register('settings_update', (data, dispatch) => {
  const d = data as { success: boolean; settings?: Partial<GeneralSettingsValues> }
  if (d.success && d.settings) {
    const { agentName, language, keepAwake } = d.settings
    dispatch(applySettings({ agentName, language, keepAwake }))
  }
})

// Multi-handler: GeneralSettings cares about USER.md, AGENT.md, SOUL.md, ROLE.md.
// Filter strictly by filename so other tabs' agent_file_read traffic is
// ignored (handlers are additive across slices).
register('agent_file_read', (data, dispatch) => {
  const d = data as { filename: string; content: string; success: boolean }
  if (!d.success) return
  if (AGENT_FILE_NAMES.includes(d.filename)) {
    dispatch(setAgentFile({ filename: d.filename as AgentFileName, content: d.content }))
  }
})

register('agent_file_restore', (data, dispatch) => {
  const d = data as { filename: string; content: string; success: boolean }
  if (!d.success) return
  if (AGENT_FILE_NAMES.includes(d.filename)) {
    dispatch(setAgentFile({ filename: d.filename as AgentFileName, content: d.content }))
  }
})

register('update_check_result', (data, dispatch) => {
  const d = data as { updateAvailable: boolean; latestVersion: string; branch?: string | null }
  dispatch(setUpdateInfo({
    updateAvailable: d.updateAvailable,
    latestVersion: d.latestVersion,
    updateBranch: d.branch ?? '',
  }))
})
