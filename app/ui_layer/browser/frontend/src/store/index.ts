import { configureStore } from '@reduxjs/toolkit'
import connectionReducer from './slices/connectionSlice'
import messagesReducer from './slices/messagesSlice'
import activityReducer from './slices/activitySlice'
import sessionsReducer from './slices/sessionsSlice'
import usageStatsReducer from './slices/usageStatsSlice'
import onboardingReducer from './slices/onboardingSlice'
import localLlmReducer from './slices/localLlmSlice'
import agentAppReducer from './slices/agentAppSlice'
import agentReducer from './slices/agentSlice'
import workspaceReducer from './slices/workspaceSlice'
import mcpSettingsReducer from './slices/mcpSettingsSlice'
import memorySettingsReducer from './slices/memorySettingsSlice'
import skillsSettingsReducer from './slices/skillsSettingsSlice'
import commandsSettingsReducer from './slices/commandsSettingsSlice'
import proactiveSettingsReducer from './slices/proactiveSettingsSlice'
import securityReducer from './slices/securitySlice'
import phoneReducer from './slices/phoneSlice'
import generalSettingsReducer from './slices/generalSettingsSlice'
import modelSettingsReducer from './slices/modelSettingsSlice'
import reasoningReducer from './slices/reasoningSlice'
import integrationsSettingsReducer from './slices/integrationsSettingsSlice'
import chatInputReducer from './slices/chatInputSlice'
import playbooksReducer from './slices/playbooksSlice'
import miniBrowserReducer from './slices/miniBrowserSlice'
import streamReducer from './slices/streamSlice'
import uiReducer from './slices/uiSlice'
import { socketMiddleware } from './socket/socketMiddleware'
import './socket/versionWatch'
import './socket/readReceipts'
import './socket/desktopNotifications'
import { createUiPersistenceMiddleware, loadPersistedUiState } from './uiState'

// Redux Toolkit's development-only safety checks walk the state on every
// dispatch. These subtrees are large and change on almost every socket
// message, so checking them dominated development builds; skip them.
const LARGE_STATE_PATHS = [
  'messages',
  'activity',
  'agentApp',
  'memorySettings',
  'workspace',
  'ui',
]

export const store = configureStore({
  reducer: {
    connection: connectionReducer,
    messages: messagesReducer,
    activity: activityReducer,
    sessions: sessionsReducer,
    usageStats: usageStatsReducer,
    onboarding: onboardingReducer,
    localLlm: localLlmReducer,
    agentApp: agentAppReducer,
    agent: agentReducer,
    workspace: workspaceReducer,
    mcpSettings: mcpSettingsReducer,
    memorySettings: memorySettingsReducer,
    skillsSettings: skillsSettingsReducer,
    commandsSettings: commandsSettingsReducer,
    proactiveSettings: proactiveSettingsReducer,
    security: securityReducer,
    phone: phoneReducer,
    generalSettings: generalSettingsReducer,
    modelSettings: modelSettingsReducer,
    reasoning: reasoningReducer,
    integrationsSettings: integrationsSettingsReducer,
    chatInput: chatInputReducer,
    playbooks: playbooksReducer,
    miniBrowser: miniBrowserReducer,
    stream: streamReducer,
    ui: uiReducer,
  },
  // Remembered UI state (panel sizes, filters, scroll…) is restored before
  // the first render, so nothing flashes from its default.
  preloadedState: { ui: loadPersistedUiState() },
  middleware: (getDefault) => getDefault({
    immutableCheck: { ignoredPaths: LARGE_STATE_PATHS },
    serializableCheck: { ignoredPaths: LARGE_STATE_PATHS },
  }).concat(socketMiddleware, createUiPersistenceMiddleware()),
})

export type RootState = ReturnType<typeof store.getState>
export type AppDispatch = typeof store.dispatch
