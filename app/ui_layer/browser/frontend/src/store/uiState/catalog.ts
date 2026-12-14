import type { MetricsTimePeriod, ReasoningChoice } from '../../types'
import { REASONING_CHOICES } from '../../types'
import type { DashboardLayoutsStorage } from '../../pages/Dashboard/layout/types'
import type { SettingsCategory } from '../../pages/Settings/types'
import { defineUiState, defineUiStateFamily, oneOf } from './defineUiState'

/**
 * Every piece of UI state the web interface remembers — the single place to
 * see what is persisted, under which key, and for how long.
 *
 * Pages unmount when the user navigates, so state declared here lives in the
 * Redux `ui` slice instead of component state, and is persisted according to
 * its lifetime ('preference' → survives reloads, 'session' → this browser
 * tab only). Keys are stored as `craftbot.ui.<key>`.
 *
 * To remember something new:
 *   1. Declare it below under its feature, as `<feature>.<name>`.
 *   2. Use it: `const [value, setValue] = usePersistedState(UI_STATE.feature.name)`
 *      (or `usePersistedSet` for id sets, `useScrollRestoration` for scroll).
 *
 * Not everything belongs here: loading flags, open modals, half-typed form
 * input and server data should stay in component state or their data slice.
 */

export type ThemePreference = 'dark' | 'light' | 'system'

/** What a chat's panel shows: 'auto' = its newest Generative UI
 *  output when it has one, else nothing; 'closed' = conversation only. */
export type ChatPanelMode = 'auto' | 'output' | 'browser' | 'apps' | 'closed'

export interface ChatReplyTarget {
  displayName: string
  originalContent: string
}

/** A question card's progress before its set is sent. */
export interface QuestionProgress {
  /** Index of the question on show. */
  step: number
  /** By question: the options picked and the typed answer; null = none yet or skipped. */
  answers: (string[] | null)[]
  /** By question: text typed in "Something else". */
  drafts: string[]
}

export interface OpenRouterFilters {
  free: boolean
  vision: boolean
  tools: boolean
  cache: boolean
  /** '' = any upstream provider. */
  upstream: string
}

const METRICS_PERIODS: MetricsTimePeriod[] = ['1h', '1d', '1w', '1m', 'total']

export const UI_STATE = {
  theme: defineUiState<ThemePreference>('theme', 'dark', 'preference', {
    isValid: oneOf(['dark', 'light', 'system']),
  }),

  sidebar: {
    collapsed: defineUiState('sidebar.collapsed', false, 'preference'),
  },

  nav: {
    chatsExpanded: defineUiState('nav.chatsExpanded', true, 'preference'),
    agentAppExpanded: defineUiState('nav.agentAppExpanded', true, 'preference'),
    /** Agent App ids in drag-and-drop order; apps created since go last. */
    agentAppOrder: defineUiState<string[]>('nav.agentAppOrder', [], 'preference'),
    /** Pinned chat session ids in drag-and-drop order. Pinned chats sit
     *  between Main and the other chats; pinning adds a chat last. */
    pinnedChats: defineUiState<string[]>('nav.pinnedChats', [], 'preference'),
    /** Unpinned chat session ids in drag-and-drop order; chats not in it yet
     *  (created since the last drag) go first, by latest activity. */
    unpinnedChatOrder: defineUiState<string[]>('nav.unpinnedChatOrder', [], 'preference'),
  },

  tour: {
    /** By tour id. */
    completed: defineUiStateFamily('tour.completed', false, 'preference'),
  },

  chat: {
    /** Speech-recognition language code; '' follows the browser language. */
    micLanguage: defineUiState('chat.micLanguage', '', 'preference'),
    /** The draft chat's reasoning choice, carried into the session its first
     *  message creates; null (untouched: the model's default level) again once
     *  that session exists. */
    draftReasoningEffort: defineUiState<ReasoningChoice | null>('chat.draftReasoningEffort', null, 'session', {
      isValid: oneOf([null, ...REASONING_CHOICES]),
    }),
    /** Sent inputs for ↑/↓ recall, oldest first, shared by all sessions. */
    inputHistory: defineUiState<string[]>('chat.inputHistory', [], 'session'),
    /** By session id: ids of the expanded "Action steps" chunks. */
    expandedChunks: defineUiStateFamily<string[]>('chat.expandedChunks', [], 'session'),
    /** By session id: timeline scroll offset; null = following the newest message. */
    scrollOffset: defineUiStateFamily<number | null>('chat.scrollOffset', null, 'session', {
      isValid: value => value === null || typeof value === 'number',
    }),
    /** By session id: the armed "Replying to…" target. */
    replyTarget: defineUiStateFamily<ChatReplyTarget | null>('chat.replyTarget', null, 'session', {
      isValid: value => value === null || typeof value === 'object',
    }),
    /** By message id: "Show message" details disclosure. */
    messageDetailsExpanded: defineUiStateFamily('chat.messageDetailsExpanded', false, 'session'),
    /** By [session id, artifact id]: progress survives tabs/restarts in this browser profile. */
    artifactState: defineUiStateFamily<Record<string, unknown>>('chat.artifactState', {}, 'preference', {
      persistDefault: true,
      writeThrough: true,
    }),
    /** By session id: what the panel shows (outputs, the chat's browser or
     *  its Agent App, one at a time). */
    panelMode: defineUiStateFamily<ChatPanelMode>('chat.panelMode', 'auto', 'session', {
      isValid: oneOf(['auto', 'output', 'browser', 'apps', 'closed']),
    }),
    /** By session id: the installed app's project id the panel shows ('' =
     *  none picked). Never app data or runtime URLs. */
    panelApp: defineUiStateFamily('chat.panelApp', '', 'session'),
    /** By session id: the output revision on show ('' = the newest). */
    outputSelection: defineUiStateFamily('chat.outputSelection', '', 'session'),
    /** The chat's width in px beside its panel. */
    conversationWidth: defineUiState('chat.conversationWidth', 640, 'preference', {
      isValid: value => typeof value === 'number' && value > 0,
    }),
    /** The panel's share of the height when stacked above the chat. */
    stackedPanelShare: defineUiState('chat.stackedPanelShare', 0.5, 'preference', {
      isValid: value => typeof value === 'number' && value > 0 && value < 1,
    }),
    /** By question message id: the answers picked and typed on its question
     *  card so far, and the question on show, until the set is sent. */
    questionProgress: defineUiStateFamily<QuestionProgress>('chat.questionProgress', { step: 0, answers: [], drafts: [] }, 'session', {
      isValid: value => typeof value === 'object' && value !== null
        && typeof (value as QuestionProgress).step === 'number'
        && Array.isArray((value as QuestionProgress).answers)
        && (value as QuestionProgress).answers.every(answer => answer === null || Array.isArray(answer))
        && Array.isArray((value as QuestionProgress).drafts),
    }),
    /** Newest message id seen per session (unread dots); synced across tabs. */
    lastSeenMessageIds: defineUiState<Record<string, string>>('chat.lastSeenMessageIds', {}, 'preference'),
  },

  agentApp: {
    chatPanelOpen: defineUiState('agentApp.chatPanelOpen', true, 'preference'),
    /** Desktop chat panel width in px. */
    chatPanelWidth: defineUiState('agentApp.chatPanelWidth', 350, 'preference'),
    /** Mobile chat panel height as a share of the page. */
    chatPanelMobileRatio: defineUiState('agentApp.chatPanelMobileRatio', 0.4, 'preference'),
  },

  memory: {
    /** Right sidebar width in px. */
    panelWidth: defineUiState('memory.panelWidth', 340, 'preference'),
    hideCoreFiles: defineUiState('memory.hideCoreFiles', true, 'preference'),
    showMemories: defineUiState('memory.showMemories', true, 'preference'),
    showEntities: defineUiState('memory.showEntities', true, 'preference'),
    showFiles: defineUiState('memory.showFiles', true, 'preference'),
    showEntityLinks: defineUiState('memory.showEntityLinks', true, 'preference'),
    showFileLinks: defineUiState('memory.showFileLinks', true, 'preference'),
    /** Folder paths expanded in the file tree. */
    expandedFolders: defineUiState<string[]>('memory.expandedFolders', [], 'preference'),
    selectedNodeId: defineUiState<string | null>('memory.selectedNodeId', null, 'session', {
      isValid: value => value === null || typeof value === 'string',
    }),
    search: defineUiState('memory.search', '', 'session'),
    fileTreeScrollTop: defineUiState('memory.fileTreeScrollTop', 0, 'session'),
  },

  dashboard: {
    /** Named layouts; validated against STORAGE_VERSION by useDashboardLayouts. */
    layouts: defineUiState<DashboardLayoutsStorage | null>('dashboard.layouts', null, 'preference', {
      isValid: value => typeof value === 'object',
    }),
    /** '' = the first layout. */
    activeLayoutId: defineUiState('dashboard.activeLayoutId', '', 'preference'),
    /** By widget id: the selected time range. */
    metricsPeriod: defineUiStateFamily<MetricsTimePeriod>('dashboard.metricsPeriod', 'total', 'preference', {
      isValid: oneOf(METRICS_PERIODS),
    }),
    /** By widget id: "View all" expanded. */
    showAll: defineUiStateFamily('dashboard.showAll', false, 'session'),
    introShowDetails: defineUiState('dashboard.introShowDetails', false, 'session'),
    scrollTop: defineUiState('dashboard.scrollTop', 0, 'session'),
  },

  workspace: {
    /** By directory path. */
    fileListScrollTop: defineUiStateFamily('workspace.fileListScrollTop', 0, 'session'),
    /** Checked file paths. */
    selectedPaths: defineUiState<string[]>('workspace.selectedPaths', [], 'session'),
    mobileShowPreview: defineUiState('workspace.mobileShowPreview', false, 'session'),
  },

  settings: {
    /** Membership is checked by SettingsPage, so a removed tab falls back to General. */
    activeCategory: defineUiState<SettingsCategory>('settings.activeCategory', 'general', 'preference'),
    /** By category: the page scroll offset. */
    scrollTop: defineUiStateFamily('settings.scrollTop', 0, 'session'),
    generalShowAdvanced: defineUiState('settings.general.showAdvanced', false, 'preference'),
    /** By provider: "Use API key instead" expanded. */
    modelApiKeyExpanded: defineUiState<Record<string, boolean>>('settings.model.apiKeyExpanded', {}, 'preference'),
    /** By picker ('llm' | 'vlm'). */
    openRouterSearch: defineUiStateFamily('settings.openRouter.search', '', 'session'),
    /** By picker ('llm' | 'vlm'). */
    openRouterFilters: defineUiStateFamily<OpenRouterFilters>('settings.openRouter.filters', {
      free: false,
      vision: false,
      tools: false,
      cache: false,
      upstream: '',
    }, 'preference'),
    skillsSearch: defineUiState('settings.skills.search', '', 'session'),
    mcpSearch: defineUiState('settings.mcp.search', '', 'session'),
    integrationsSearch: defineUiState('settings.integrations.search', '', 'session'),
    cronJobSearch: defineUiState('settings.proactive.cronJobSearch', '', 'session'),
    /** Project ids whose cards are expanded. */
    agentAppExpandedProjects: defineUiState<string[]>('settings.agentApp.expandedProjects', [], 'preference'),
    /** By orphaned project id. */
    agentAppOrphanBackupsExpanded: defineUiStateFamily('settings.agentApp.orphanBackupsExpanded', false, 'preference'),
  },

  attachments: {
    /** Markdown attachments: rendered preview or raw source. */
    markdownView: defineUiState<'preview' | 'source'>('attachments.markdownView', 'preview', 'preference', {
      isValid: oneOf(['preview', 'source']),
    }),
  },
} as const
