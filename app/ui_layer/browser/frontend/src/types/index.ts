// CraftBot Frontend Types

// ─────────────────────────────────────────────────────────────────────
// Chat Types
// ─────────────────────────────────────────────────────────────────────

export interface Attachment {
  name: string
  path: string
  type: string
  size: number
  url: string
  /** A picture's size in pixels, when the server could read it. */
  width?: number
  height?: number
}

export interface ChatMessageOption {
  label: string
  value: string
  style?: 'primary' | 'danger' | 'default'
  url?: string  // If set, clicking also opens this URL in a new tab (e.g. a billing link)
}

export interface PendingChatSubmission {
  replyContext?: { originalMessage: string }
  sessionId: string
  content: string
  attachments: { name: string; type: string; size: number; content: string; serverPath?: string; url?: string }[]
  references: (ReferenceInput & { label: string })[]
}

export interface ReferenceInput {
  kind: 'session' | 'agent_app'
  targetId: string
}
export interface ReferenceSnapshot extends ReferenceInput {
  schemaVersion: 1
  label: string
  capturedAt: string
  contentHash: string
  excerpt: string
  truncated: boolean
  nextCursor?: string | null
}

export interface ChatMessage {
  uiArtifact?: GenerativeUIArtifact | ClosedGenerativeUIArtifact
  sender: string
  content: string
  /** 'fork': the system message under the ones that a fork copied (withForkMark). */
  style: 'user' | 'agent' | 'system' | 'error' | 'info' | 'fork'
  timestamp: number
  messageId: string
  sessionId: string
  references?: ReferenceSnapshot[]
  submissionError?: string
  attachments?: Attachment[]
  options?: ChatMessageOption[]
  requiresChoice?: boolean  // True when options is a blocking choice vs. convenience action links; absent/true means show "Please select a response to continue"
  optionSelected?: string  // Value of the option that was selected
  clientId?: string  // Client-generated UUID for reconciling optimistic pending messages with server echo
  pending?: boolean  // True while an optimistic message is awaiting server acknowledgment
  streaming?: boolean  // True while an agent reply is still being written (streamed draft): its last lines fade out
  errorCategory?: string  // ErrorCategory value (e.g. "auth", "rate_limit") when style === 'error'
  errorCode?: string  // Stable error code (e.g. "LLM_AUTH", "CONFIG_NO_API_KEY")
  errorSeverity?: 'info' | 'warning' | 'error' | 'critical'
  continueWork?: boolean  // True for a mid-run agent progress update (send_message continue_work=true): the run keeps going after this bubble, so it must NOT hide the "Working…" live row
  questions?: AgentQuestion[]  // The set of questions this agent message asks: a question card under the bubble, open until questionResponse is set
  questionResponse?: QuestionResponse  // What the user did with the questions; absent while the set is open
  details?: string  // Expandable payload behind a disclosure (e.g. the raw body of an incoming integration message on the "📩 Incoming …" system stub)
}

export interface GenerativeUIArtifact {
  persistence?: 'controls' | 'manual' | 'none'
  id: string
  title: string
  html: string
  revision: number
  connect_origins?: string[]
  image_origins?: string[]
  /** Preloaded library names (see components/GenerativeUI/assets.ts). */
  libraries?: string[]
  /** By name: stored image paths, read as window.craftbot.images. */
  images?: Record<string, string>
  closed?: false
}

/** What remains of an output the user closed: who it was, never its code. */
export interface ClosedGenerativeUIArtifact {
  id: string
  title: string
  revision: number
  closed: true
  /** Set when this is a card in the chat (show_card), not a closed output. */
  card?: ChatCardContent
}

export interface NumbersCard {
  title: string
  items: { label: string; value: string; note: string; trend: 'up' | 'down' | null }[]
}

export interface ComparisonCard {
  title: string
  options: string[]
  /** `best` and `pick` are positions in `options`. */
  rows: { label: string; values: (string | boolean)[]; best: number[] }[]
  pick: number | null
  reason: string
}

/** An email the user finishes on the card and sends from it. */
export interface EmailCard {
  title: string
  to: string
  subject: string
  body: string
  status: 'open' | 'sending' | 'sent' | 'failed' | 'discarded'
  error: string
}

/** What the user did on a card with a button that acts on the server. */
export type CardAnswer =
  | { decision: 'send'; values: Record<string, string> }
  | { decision: 'discard' }

export interface ChartCard { title: string; kind: 'bar' | 'line'; labels: string[]; values: number[]; prefix: string; suffix: string; x_label?: string; y_label?: string }
export interface TableCard { title: string; columns: string[]; rows: (string | number)[][] }
export interface LinksCard { title: string; items: { title: string; url: string; note: string }[] }
export interface IssueCard { title: string; app: 'github' | 'jira'; key: string; url: string; state: 'open' | 'progress' | 'done' | 'closed'; note: string }
export interface FormCard {
  title: string
  fields: { label: string; kind: 'text' | 'number' | 'date' | 'select'; options: string[]; value: string }[]
}
export interface ConnectCard { title: string; app: string; reason: string }
export interface EventCard {
  title: string; name: string; date: string; start: string; end: string; people: string
  status: EmailCard['status']; error: string
}
export interface MessageCard { title: string; app: string; to: string; text: string; post: boolean }
export interface MascotCard { title: string; mood: 'happy' | 'sorry' | 'thinking' }

/** A ready-made card, already checked by the server (app/chat_cards.py). */
export type ChatCardContent =
  | { type: 'numbers'; data: NumbersCard }
  | { type: 'comparison'; data: ComparisonCard }
  | { type: 'email'; data: EmailCard }
  | { type: 'chart'; data: ChartCard }
  | { type: 'table'; data: TableCard }
  | { type: 'links'; data: LinksCard }
  | { type: 'issue'; data: IssueCard }
  | { type: 'form'; data: FormCard }
  | { type: 'connect'; data: ConnectCard }
  | { type: 'event'; data: EventCard }
  | { type: 'message'; data: MessageCard }
  | { type: 'mascot'; data: MascotCard }

/** One question of a set the agent asks (send_message's questions). */
export interface AgentQuestion {
  question: string
  options: string[]
  /** Whether the user can also type their own answer. */
  allowFreeText: boolean
  /** A checklist: the user ticks every answer that applies. */
  multiSelect?: boolean
}

/** One question's answer: the options picked (several on a checklist) and
 *  at most one typed answer; null = skipped. */
export type QuestionAnswer = string[] | null

/** What the user did with a set of questions. */
export interface QuestionResponse {
  /** One per question. */
  answers: QuestionAnswer[]
  /** True when the user wrote in the chat input instead of answering. */
  closed?: boolean
}

// ─────────────────────────────────────────────────────────────────────
// Session Types
// ─────────────────────────────────────────────────────────────────────

// 'agent_app' sessions never appear in the sidebar's chat list (that list
// keeps only type 'chat').
export type SessionType = 'main' | 'chat' | 'agent_app'

/** How hard the model reasons, picked per chat session in the chat input
 *  (agent_core/core/models/reasoning.py ReasoningChoice). */
export type ReasoningChoice =
  | 'provider_default'
  | 'off'
  | 'minimal'
  | 'low'
  | 'medium'
  | 'high'
  | 'xhigh'
  | 'max'

export const REASONING_CHOICES: readonly ReasoningChoice[] = [
  'provider_default', 'off', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max',
]

/** Where an Agent App build last stopped for the person: its questions, or the requirements review. */
export interface BuildCheckpoint {
  id: string
  kind: 'questions' | 'review'
  round: number
  status: 'pending' | 'answered' | 'approved' | 'changes' | 'cancelled'
  /** `ui`: CraftBot shows it; `chat`: the builder asks in the conversation. */
  shown: 'ui' | 'chat'
  createdAt: string
}

export interface SessionInfo {
  id: string
  type: SessionType
  title: string
  createdAt: string
  lastActiveAt: string
  agentAppProjectId?: string | null
  agentAppFrameworkKey?: string | null
  agentAppFrameworkPending?: boolean
  /** Whether it is its Agent App's main session, where the app's own requests go. */
  agentAppMain?: boolean
  /** The Agent App that opens beside this session. */
  shownAppKey?: string | null
  /** Every Agent App it has shown, latest first: their panels list it. */
  linkedAppKeys?: string[]
  /** The session it was forked from, and when (epoch seconds). */
  forkedFrom?: { sessionId: string; at: number } | null
  agentAppBuild?: { building: boolean; verifying?: boolean; todos: { id: string; content?: string; active_form?: string; status: 'pending' | 'in_progress' | 'completed' }[]; checkpoint?: BuildCheckpoint | null } | null
  /** Always set by the backend; null only on the client-side placeholder for
   *  the main session before the backend has sent it. */
  reasoningEffort: ReasoningChoice | null
  /** The session's last decision request as the provider reported it; null
   *  until its first request (also after a restart). */
  lastRequest: LastRequest | null
  /** The event stream's latest fold; null when it has none since it was
   *  created, restored or cleared. */
  lastFold: LastFold | null
  /** A fold the user asked for (/fold) is summarizing the event stream. */
  folding: boolean
}

/** One LLM request's context size and cache use (the context menu readout). */
export interface LastRequest {
  /** Input tokens the request carried, cached ones included. */
  inputTokens: number
  /** Of those, how many the provider served from its prompt cache. */
  cachedTokens: number
  /** Epoch ms when the request started; cache lifetimes count from here. */
  startedAt: number
  /** Where it was served and by which model: its cache belongs to them. */
  surface: string
  model: string
}

/** A fold that shrank a session's event stream. Until a request after it
 *  reports its size, the context readout takes it off the last request's. */
export interface LastFold {
  /** Epoch ms when it was made. */
  at: number
  /** How many tokens the stream shrank by (the summary's growth subtracted). */
  freedTokens: number
}

// ─────────────────────────────────────────────────────────────────────
// Activity Types (inline actions + reasoning in the session timeline)
// ─────────────────────────────────────────────────────────────────────

export type ActionStatus = 'running' | 'completed' | 'error' | 'pending' | 'cancelled' | 'waiting' | 'paused'
export type ItemType = 'action' | 'reasoning'

/** The background task an action run went on as (run_in_background): its
 *  row stays running until the task ends. Live state from the backend's
 *  task registry; fields arrive as they become known. */
export interface BackgroundTaskInfo {
  taskId?: string
  /** The chat the task belongs to: its own session, or for a sub-agent's
   *  task the chat that spawned the sub-agent. */
  ownerSessionId?: string | null
  /** The task's latest status line (newest output line, sub-agent step). */
  detail?: string | null
  /** The session the task drives (a sub-agent's), whose steps show under it. */
  childSessionId?: string | null
  startedAt?: number
}

export interface ActionItem {
  id: string
  name: string
  status: ActionStatus
  itemType: ItemType
  sessionId: string
  /** What the model said this run does: the row's line. Absent or null:
   *  it said nothing, and the row shows the action's name. */
  description?: string | null
  /** Lucide icon name shown at the start of the row (an action of no
   *  integration). */
  icon?: string
  /** Integration id whose logo is shown at the start of the row. */
  integration?: string
  /** Set when this run went on as a background task. */
  background?: BackgroundTaskInfo
  parentId?: string
  createdAt?: number
  completedAt?: number
  input?: string
  output?: string
  error?: string
  duration?: number
  selectedSkills?: string[]
  workflowId?: string
  inputTokens?: number
  outputTokens?: number
  cacheTokens?: number
}

// ─────────────────────────────────────────────────────────────────────
// Agent State
// ─────────────────────────────────────────────────────────────────────

export type AgentState = 'idle' | 'thinking' | 'working' | 'waiting' | 'error'

export interface AgentStatus {
  state: AgentState
  message: string
  loading: boolean
}

// ─────────────────────────────────────────────────────────────────────
// WebSocket Message Types
// ─────────────────────────────────────────────────────────────────────

export type WSMessageType =
  | 'init'
  | 'message'
  | 'chat_message'
  | 'chat_history'
  | 'chat_clear'
  | 'action_add'
  | 'action_update'
  | 'action_remove'
  // Sessions (creation is lazy: a "message" from a draft makes the
  // backend create the session and broadcast session_created)
  | 'session_delete'
  | 'session_rename'
  | 'session_fork'
  | 'session_forked'
  | 'session_fork_failed'
  | 'session_clear'
  | 'session_list'
  | 'session_created'
  | 'session_updated'
  | 'session_deleted'
  | 'session_cleared'
  | 'session_seen'
  | 'generative_ui_close'
  | 'generative_ui_closed'
  | 'session_busy'
  | 'session_stop'
  | 'agent_state'
  | 'status_update'
  | 'navigate'
  | 'footage_update'
  | 'footage_clear'
  | 'footage_visibility'
  // Mini Browser (client → server)
  | 'mini_browser_subscribe'
  | 'mini_browser_unsubscribe'
  | 'mini_browser_activity_query'
  | 'mini_browser_start'
  | 'mini_browser_shutdown'
  | 'mini_browser_install'
  | 'mini_browser_navigate'
  | 'mini_browser_history'
  | 'mini_browser_input'
  | 'mini_browser_resize'
  | 'mini_browser_tab'
  | 'mini_browser_view'
  | 'mini_browser_control'
  | 'mini_browser_adblock'
  | 'mini_browser_humanlike'
  | 'mini_browser_copy'
  | 'mini_browser_vault_add'
  | 'mini_browser_vault_update'
  | 'mini_browser_vault_delete'
  | 'mini_browser_vault_reset'
  // Mini Browser (server → client; mini_browser_vault_list goes both ways)
  | 'mini_browser_state'
  | 'mini_browser_activity'
  | 'mini_browser_frame'
  | 'mini_browser_last_frame'
  | 'mini_browser_pointer'
  | 'mini_browser_event'
  | 'mini_browser_install_progress'
  | 'mini_browser_nav_result'
  | 'mini_browser_clipboard'
  | 'mini_browser_vault_list'
  | 'mini_browser_vault_result'
  | 'state_update'
  | 'usage_stats_get'
  // File operations
  | 'file_list'
  | 'file_read'
  | 'file_write'
  | 'file_create'
  | 'file_delete'
  | 'file_rename'
  | 'file_batch_delete'
  | 'file_move'
  | 'file_copy'
  | 'file_upload'
  | 'file_download'
  // Chat attachment operations
  | 'chat_attachment_upload'
  | 'open_file'
  | 'open_folder'
  // Skill creation from a session transcript
  | 'create_skill_from_session'
  | 'skill_meta'
  // Option click (interactive buttons in chat)
  | 'option_click'
  // Pinned agent question (suggested responses): answer/dismiss + broadcast
  | 'question_response'
  | 'question_answered'
  // Onboarding
  | 'onboarding_step'
  | 'onboarding_step_get'
  | 'onboarding_step_submit'
  | 'onboarding_submit'
  | 'onboarding_skip'
  | 'onboarding_back'
  | 'onboarding_complete'
  // Local LLM (Ollama)
  | 'local_llm_check'
  | 'local_llm_test'
  | 'local_llm_install'
  | 'local_llm_install_progress'
  | 'local_llm_start'
  | 'local_llm_suggested_models'
  | 'local_llm_pull_model'
  | 'local_llm_pull_progress'
  // Update
  | 'check_update'
  | 'update_check_result'
  | 'do_update'
  | 'update_now'
  | 'update_cancel'
  | 'update_state'
  | 'update_progress'
  // Agent profile picture
  | 'agent_profile_picture_upload'
  | 'agent_profile_picture_remove'
  // Agent App operations
  | 'agent_app_list'
  | 'agent_app_framework_list'
  | 'agent_app_framework_lifecycle'
  | 'prompt_enhanced'

export interface WSMessage {
  type: WSMessageType
  data: Record<string, unknown>
}

export interface InitialState {
  version?: string
  agentState: AgentState
  guiMode: boolean
  messages: ChatMessage[]
  actions: ActionItem[]
  sessions: SessionInfo[]
  /** Sessions with a run in flight — seeds the typing indicator on connect. */
  busySessions?: string[]
  /** Runs waiting for their background tasks: session id -> task ids. */
  waitingSessions?: Record<string, string[]>
  status: string
  needsHardOnboarding?: boolean
  agentName?: string
}

export interface SkillMeta {
  internalWorkflowIds: string[]
  internalSkillNames: string[]
  reservedSkillNames: string[]
}

// ─────────────────────────────────────────────────────────────────────
// Usage Statistics (Settings > Data & Statistics)
// ─────────────────────────────────────────────────────────────────────

/** A window the statistics cover: the last hour, day, week or 30 days, or all time. */
export type UsagePeriod = '1h' | '1d' | '1w' | '1m' | 'total'

/** LLM requests and tokens within one period. */
export interface UsagePeriodStats {
  requests: number
  /** Prompt tokens sent fresh, cache reads excluded. */
  inputTokens: number
  outputTokens: number
  /** Prompt tokens read from the provider's cache. */
  cachedTokens: number
  /** Requests per hour of the day (24 entries, local time). */
  hourly: number[]
}

/** The reply to `usage_stats_get`. */
export interface UsageStats {
  uptimeSeconds: number
  periods: Record<UsagePeriod, UsagePeriodStats>
}

// ─────────────────────────────────────────────────────────────────────
// Settings Types
// ─────────────────────────────────────────────────────────────────────

export interface GeneralSettings {
  language: string
  agentName: string
}

export interface ModelSettings {
  provider: string
  model: string
  apiKey?: string
}

// Model Configuration Types
export interface ProviderInfo {
  id: string
  name: string
  requires_api_key: boolean
  api_key_env?: string
  base_url_env?: string
  llm_model: string | null
  vlm_model: string | null
  has_vlm: boolean
}

export interface ApiKeyStatus {
  has_key: boolean
  masked_key: string
}

export interface ModelSettingsData {
  success: boolean
  llm_provider: string
  vlm_provider: string
  llm_model: string | null
  vlm_model: string | null
  api_keys: Record<string, ApiKeyStatus>
  base_urls: Record<string, string>
  error?: string
}

export interface ConnectionTestResult {
  success: boolean
  message: string
  provider: string
  error?: string
}

export interface ValidationResult {
  success: boolean
  can_save: boolean
  warnings: string[]
  errors: string[]
}

export interface Settings {
  general: GeneralSettings
  model: ModelSettings
}

// ─────────────────────────────────────────────────────────────────────
// MCP Settings Types
// ─────────────────────────────────────────────────────────────────────

export interface MCPActionResponse {
  success: boolean
  message?: string
  name?: string
  error?: string
}

export interface MCPEnvResponse {
  success: boolean
  name: string
  env?: Record<string, string>
  error?: string
}

// ─────────────────────────────────────────────────────────────────────
// Workspace/File Types
// ─────────────────────────────────────────────────────────────────────

export interface FileItem {
  name: string
  path: string
  type: 'file' | 'directory'
  size?: number
  modified?: number
}

export interface FileListResponse {
  directory: string
  files: FileItem[]
  total: number
  hasMore: boolean
  offset: number
  success: boolean
  error?: string
}

export interface FileReadResponse {
  path: string
  content: string | null
  isBinary: boolean
  fileInfo: FileItem
  success: boolean
  error?: string
}

export interface FileWriteResponse {
  path: string
  fileInfo?: FileItem
  success: boolean
  error?: string
}

export interface FileCreateResponse {
  path: string
  fileType: 'file' | 'directory'
  fileInfo?: FileItem
  success: boolean
  error?: string
}

export interface FileDeleteResponse {
  path: string
  success: boolean
  error?: string
}

export interface FileRenameResponse {
  oldPath: string
  newPath?: string
  fileInfo?: FileItem
  success: boolean
  error?: string
}

export interface FileBatchDeleteResponse {
  results: Array<{ path: string; success: boolean; error?: string }>
  success: boolean
}

export interface FileMoveResponse {
  srcPath: string
  destPath: string
  fileInfo?: FileItem
  success: boolean
  error?: string
}

export interface FileCopyResponse {
  srcPath: string
  destPath: string
  fileInfo?: FileItem
  success: boolean
  error?: string
}

export interface FileUploadResponse {
  path: string
  fileInfo?: FileItem
  success: boolean
  error?: string
}

export interface FileDownloadResponse {
  path: string
  content?: string  // base64 encoded
  fileInfo?: FileItem
  success: boolean
  error?: string
}

export interface ChatAttachmentUploadResponse {
  success: boolean
  attachment?: Attachment
  error?: string
}

export interface OpenFileResponse {
  path: string
  success: boolean
  error?: string
}

export interface OpenFolderResponse {
  path: string
  success: boolean
  error?: string
}

// ─────────────────────────────────────────────────────────────────────
// Navigation
// ─────────────────────────────────────────────────────────────────────

export type NavTab = 'chat' | 'screen' | 'workspace' | 'settings' | 'agent-app'

// ─────────────────────────────────────────────────────────────────────
// Onboarding Types
// ─────────────────────────────────────────────────────────────────────

export interface OnboardingStepOption {
  value: string
  label: string
  description: string
  default: boolean
  icon?: string  // Lucide icon name
  requires_setup?: boolean  // Whether this option needs API key or additional setup
  recommended?: boolean  // The option the user's earlier answers point to
}

export interface OnboardingFormField {
  name: string
  label: string
  field_type: 'text' | 'select' | 'multi_checkbox' | 'image_upload'
  options: OnboardingStepOption[]
  default: string | string[]
  placeholder: string
}

export interface OnboardingStep {
  name: string
  title: string
  description: string
  required: boolean
  index: number
  total: number
  options: OnboardingStepOption[]
  default: string | string[] | null
  provider?: string | null   // only present on the api_key step
  goal?: string | null       // only present on the priority step: its goal's id
  // Subscription OAuth (ChatGPT Plus/Pro, SuperGrok) hints — only meaningful on
  // the api_key step. When true the step shows a "Sign in with <provider>"
  // button as an alternative to pasting an API key.
  supports_subscription_oauth?: boolean
  subscription_label?: string | null
  form_fields?: OnboardingFormField[] | null  // present on form steps (e.g., user_profile)
}

// ─────────────────────────────────────────────────────────────────────
// Local LLM (Ollama) Types
// ─────────────────────────────────────────────────────────────────────

export type LocalLLMPhase =
  | 'idle'
  | 'checking'
  | 'not_installed'
  | 'not_running'
  | 'running'
  | 'installing'
  | 'starting'
  | 'connected'
  | 'error'
  | 'selecting_model'
  | 'pulling_model'

export interface SuggestedModel {
  name: string
  label: string
  size: string
  recommended: boolean
}

export interface LocalLLMState {
  phase: LocalLLMPhase
  version?: string
  defaultUrl: string
  installProgress: string[]
  pullProgress: string[]
  pullBytes: { completed: number; total: number; percent: number } | null
  suggestedModels: SuggestedModel[]
  testResult?: { success: boolean; message?: string; error?: string; models?: string[] }
  error?: string
}

export interface LocalLLMCheckResponse {
  success: boolean
  installed: boolean
  running: boolean
  version?: string
  default_url: string
  error?: string
}

export interface LocalLLMTestResponse {
  success: boolean
  message?: string
  models?: string[]
  error?: string
}

export interface LocalLLMInstallResponse {
  success: boolean
  message?: string
  error?: string
}

export interface LocalLLMProgressResponse {
  message: string
}

export interface LocalLLMPullProgressResponse {
  message: string
  total: number
  completed: number
  percent: number
}

export interface OnboardingStepResponse {
  success: boolean
  completed?: boolean
  step?: OnboardingStep
  error?: string
}

export interface OnboardingSubmitResponse {
  success: boolean
  nextStep?: OnboardingStep
  error?: string
  index?: number
}

export interface OnboardingCompleteResponse {
  success: boolean
  agentName?: string
  // The agent bundle "Personalize" chose, and whether it was installed.
  agentBundle?: { slug: string; installed: boolean } | null
  error?: string
}

// One derived "the app is being built" event, produced read-only by the
// framework build view and rendered in the construction dock's feed.
export interface AgentAppBuildEvent {
  id: string
  ts: number
  kind: 'file_write' | 'file_edit' | 'test_run' | 'scaffold' | 'read' | 'search' | 'run' | 'verify' | 'todo'
  area: 'backend' | 'frontend' | 'tests' | 'docs' | 'config' | 'other'
  label: string
  file?: string
  tests?: { passed: number; failed: number }
  /** The build at this moment: the dock's bar, status line and counts follow
   * the row being shown, so they move with the feed rather than ahead of it. */
  snapshot?: BuildSnapshot
}

/** A framework build's progress, as CraftBot's construction dock shows it. */
export interface BuildSnapshot {
  /** Files the builder has written so far. */
  files: number
  /** React components declared or used in those files. */
  components: number
  tasksDone: number
  tasksTotal: number
  /** 0–100, never going back. */
  progress: number
  stage: 'setup' | 'questions' | 'requirements' | 'review' | 'planning' | 'building' | 'checking' | 'verifying' | 'launching'
  /** The next task in the build's ledger. */
  task: string
  /** Repairing what a check or the verifier found. */
  fixing: boolean
}

// Framework snapshots remain separate from legacy project IDs and controls.
export interface FrameworkRegistryApp {
  id: string
  name: string
  path: string
  status: 'running' | 'stopped' | 'missing' | 'unreachable'
  port?: number
  /** The app's address; the list reports it only once the app answered as itself. */
  url?: string | null
  /** Where CraftBot frames the app: its relay for it, on this machine. */
  viewUrl?: string | null
  /** The app serves protocol pages at its port and its interface elsewhere (sidecar blueprint). */
  separateView?: boolean
  /** The app's screenshot (thumbnail.png in its folder), when it has one. */
  thumbnail?: string
  connection?: FrameworkConnectedApp
  marketplace?: { id: string; location: string; ref?: string; repository?: string; commit?: string; path?: string }
  uiTheme?: import('../pages/AgentApp/themeCatalog').AgentAppTheme | null
  themeSupport?: import('../pages/AgentApp/themeCatalog').LegacyThemeSupport
}

export interface FrameworkConnectedApp {
  appId: string | null
  name: string
  origin: string
  credentialId: string | null
  principalName: string | null
  principal: string
  expiresAt?: string
  status: 'online' | 'offline' | 'unreachable' | 'expired'
}

export type FrameworkRegistryResponse =
  | { status: 'loading' }
  | { status: 'success'; data: { apps: FrameworkRegistryApp[]; connected: FrameworkConnectedApp[]; aliases?: Record<string, string> }; stderr?: string }
  | { status: 'error'; message: string }

export interface FrameworkLifecycleResult {
  requestId: string
  path: string
  appId: string
  operation: 'start' | 'stop'
  status: 'running' | 'success' | 'error' | 'unknown'
  code?: string
  message?: string
  stderr?: string
  remaining?: boolean
}

// ─────────────────────────────────────────────────────────────────────
// Mini Browser — every chat session has a real Chromium of its own, shown
// in the chat's browser panel. Wire contract: app/mini_browser/ws.py.
// Frames and agent pointer moves are high-frequency and never enter Redux
// (see components/MiniBrowser).
// ─────────────────────────────────────────────────────────────────────

/** Browser lifecycle, from `mini_browser_state.status`. */
export type MiniBrowserStatus = 'stopped' | 'starting' | 'ready' | 'installing' | 'error'

/** Who a tab belongs to; 'user' is a tab the user opened themselves. */
export type MiniBrowserOwnerKind = 'user' | 'main' | 'session' | 'subagent'

/** A user-presentable backend error (`errors.ui_error`). */
export interface MiniBrowserError {
  code: string
  title: string
  message: string
}

export interface MiniBrowserTab {
  id: string
  /** The session whose browser holds the tab. */
  sessionId: string
  url: string
  title: string
  loading: boolean
  /** Owning session id; null for a tab the user opened. */
  owner: string | null
  /** Human label for the owner (session title, sub-agent name, …). */
  ownerLabel: string
  ownerKind: MiniBrowserOwnerKind
  /** Parent session of a sub-agent owner, when the backend reports it. */
  parentOwner: string | null
  /** The owner's run is in flight, so an agent may act on this tab. */
  busy: boolean
  /** The user took control: agents are paused on this tab until handed back. */
  userControl: boolean
  canGoBack: boolean
  canGoForward: boolean
  crashed: boolean
  /** The site icon, an inline `data:image/…;base64,…` (null: none known). */
  favicon: string | null
}

export interface MiniBrowserViewport {
  width: number
  height: number
}

export interface MiniBrowserSettings {
  humanlike: boolean
  showCursor: boolean
}

/** Payload of `mini_browser_state`: one session's browser. */
export interface MiniBrowserStatePayload {
  sessionId: string
  status: MiniBrowserStatus
  error: MiniBrowserError | null
  /** null until the backend has reported it. */
  adblock: boolean | null
  viewedTabId: string | null
  /** The view jumps to whichever tab an agent is working in. */
  follow: boolean
  viewport: MiniBrowserViewport | null
  tabs: MiniBrowserTab[]
  settings: MiniBrowserSettings
}

/** One entry of `mini_browser_activity`: a session's browser runs, and
 *  whether an agent is browsing in it (true once per run: it opens the
 *  chat's browser panel). */
export interface MiniBrowserActivity {
  sessionId: string
  status: MiniBrowserStatus
  browsing: boolean
}

/** Payload of `mini_browser_frame` (latest-wins; never stored in Redux). */
export interface MiniBrowserFrame {
  sessionId: string
  tabId: string
  /** `data:image/jpeg;base64,…` */
  image: string
  /** CSS px of the page viewport the frame shows. */
  width: number
  height: number
  seq: number
}

/** Where a session's browser left off (`mini_browser_last_frame`): a picture
 *  of the page it had on screen, shown dimmed while the browser starts or is
 *  off. */
export interface MiniBrowserLastFrame {
  /** `data:image/jpeg;base64,…` */
  image: string
  /** CSS px of the page viewport the picture shows. */
  width: number
  height: number
  url: string
  title: string
}

export type MiniBrowserPointerKind = 'move' | 'down' | 'up' | 'click'

/** Payload of `mini_browser_pointer`: the agent's mouse, 0..1 of the frame. */
export interface MiniBrowserPointer {
  sessionId: string
  tabId: string
  x: number
  y: number
  kind: MiniBrowserPointerKind
}

export type MiniBrowserEventLevel = 'info' | 'warning' | 'error'

/** Payload of `mini_browser_event`: dialogs, downloads, blocked pages, crashes… */
export interface MiniBrowserEvent {
  kind: string
  level: MiniBrowserEventLevel
  message: string
  /** The session whose browser it concerns (null: not one session's). */
  sessionId: string | null
  tabId?: string
  /** Saved file for downloads. */
  path?: string
  /** Downloads: the backend judged the file able to run code when opened. */
  dangerous?: boolean
  /** For a failed request: the error code and title (see MiniBrowserError). */
  code?: string
  title?: string
}

/** Payload of `mini_browser_install_progress`. */
export interface MiniBrowserInstallProgress {
  line?: string
  done?: boolean
  ok?: boolean
  error?: MiniBrowserError | string
}

/** Payload of `mini_browser_nav_result` (address bar requests only). */
export interface MiniBrowserNavResult {
  sessionId: string
  ok: boolean
  error?: MiniBrowserError
}

export type CredentialKind = 'login' | 'api_key' | 'secure_note'
export type CredentialGroup = 'work' | 'personal' | 'other'

/** Public metadata only; values are never included in the resource cache. */
export interface MiniBrowserVaultEntry {
  id: string
  site: string
  username: string
  label: string
  kind?: CredentialKind
  group?: CredentialGroup
  createdAt: string | number | null
  updatedAt: string | number | null
  lastUsedAt: string | number | null
}

export interface MiniBrowserVaultStatus {
  ok: boolean
  /** The vault exists but can't be decrypted; writes are refused until reset. */
  unreadable: boolean
  protection: 'dpapi' | 'file'
}

export type MiniBrowserVaultOp = 'add' | 'update' | 'delete' | 'reset'

/** Payload of `mini_browser_vault_result`. */
export interface MiniBrowserVaultResult {
  op: string
  ok: boolean
  error?: MiniBrowserError
}

export type MiniBrowserMouseButton = 'left' | 'middle' | 'right'

export interface MiniBrowserKeyModifiers {
  shift: boolean
  ctrl: boolean
  alt: boolean
  meta: boolean
}

/** The `event` of a `mini_browser_input` message. Coordinates are 0..1 of
 *  the frame the user saw; wheel deltas are CSS px. */
export type MiniBrowserInputEvent =
  | {
      kind: 'mouse'
      action: 'down' | 'up' | 'move'
      x: number
      y: number
      button?: MiniBrowserMouseButton
      clickCount?: number
    }
  | { kind: 'wheel'; x: number; y: number; dx: number; dy: number }
  | { kind: 'key'; key: string; modifiers?: MiniBrowserKeyModifiers }
  | { kind: 'text'; text: string }
  /** Delete what the copy with this requestId took (the second half of a cut). */
  | { kind: 'cut'; requestId: string }
