import { useState, useEffect, useRef } from 'react'
import {
  Check,
  Download,
  ExternalLink,
  X,
  Loader2,
} from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Button, Badge, ConfirmModal } from '../../components/ui'
import { useToast } from '../../contexts/ToastContext'
import { useConfirmModal, usePersistedState, useServerDraft } from '../../hooks'
import styles from './SettingsPage.module.css'
import modelStyles from './ModelSettings.module.css'
import {
  SettingsPanel,
  SettingsSection,
  SettingsRow,
  SettingsBlock,
  SettingsFooter,
  SettingsSegmented,
  SettingsEmpty,
  SettingsToggle,
  SettingsInput,
  settingsLayoutStyles as layout,
} from './SettingsLayout'
import { useSettingsWebSocket } from './useSettingsWebSocket'
import { RemoteChangeHint } from './RemoteChangeHint'
import { useAppDispatch, useAppSelector } from '../../store/hooks'
import { UI_STATE } from '../../store/uiState'
import { RESOURCES, useResource } from '../../store/resources'
import {
  setCurrentLlmModel,
  setCurrentVlmModel,
  setSlowModeEnabled,
  setDecisionReasoningFor,
  setOllamaModels,
  setSubscriptionPending,
  clearSubscriptionPasteback,
} from '../../store/slices/modelSettingsSlice'
import {
  selectModelProviders,
  selectModelProvider,
  selectApiKeys,
  selectBaseUrls,
  selectCurrentLlmModel as selectCurrentLlmModelSel,
  selectCurrentVlmModel as selectCurrentVlmModelSel,
  selectSlowModeEnabled,
  selectDecisionReasoning,
  selectOllamaModels,
  selectOllamaAvailable,
  selectAwsCredentials,
  selectModelHasLoadedProviders,
  selectModelHasLoadedSettings,
  selectModelHasLoadedSlowMode,
  selectModelHasLoadedDecisionReasoning,
  selectImageGenProvider,
  selectCurrentImageGenModel,
  selectVideoGenProvider,
  selectCurrentVideoGenModel,
  selectSubscriptionOauth,
  selectSubscriptionPending,
  selectSubscriptionPasteback,
} from '../../store/selectors/modelSettings'
import { getOllamaInstallPercent } from '../../utils/ollamaInstall'
import { ProviderSelect } from '../../components/providers/ProviderSelect'
import { ModelCombobox } from '../../components/providers/ModelCombobox'
import {
  OpenRouterModelPicker,
  OpenRouterCreditsBanner,
  useOpenRouterCatalog,
} from './OpenRouterModelPicker'

// Types
interface TestResult {
  success: boolean
  message: string
  error?: string
  models?: string[]
}

interface SuggestedModel {
  name: string
  label: string
  size: string
  recommended: boolean
}

export function ModelSettings() {
  const { t } = useTranslation(['settings', 'common'])
  const { send, onMessage, isConnected } = useSettingsWebSocket()
  const { showToast } = useToast()
  const dispatch = useAppDispatch()
  // Slice-backed (modelSettingsSlice) — cached across tab remounts.
  const providers = useAppSelector(selectModelProviders)
  const savedProvider = useAppSelector(selectModelProvider)
  const apiKeys = useAppSelector(selectApiKeys)
  const baseUrls = useAppSelector(selectBaseUrls)
  const currentLlmModel = useAppSelector(selectCurrentLlmModelSel)
  const currentVlmModel = useAppSelector(selectCurrentVlmModelSel)
  const slowModeEnabled = useAppSelector(selectSlowModeEnabled)
  const decisionReasoning = useAppSelector(selectDecisionReasoning)
  const ollamaModels = useAppSelector(selectOllamaModels)
  const ollamaAvailable = useAppSelector(selectOllamaAvailable)
  const awsCredentialsStatus = useAppSelector(selectAwsCredentials)
  const imageGenProvider = useAppSelector(selectImageGenProvider)
  const currentImageGenModel = useAppSelector(selectCurrentImageGenModel)
  const videoGenProvider = useAppSelector(selectVideoGenProvider)
  const currentVideoGenModel = useAppSelector(selectCurrentVideoGenModel)
  const hasLoadedProviders = useAppSelector(selectModelHasLoadedProviders)
  const hasLoadedSlowMode = useAppSelector(selectModelHasLoadedSlowMode)
  const hasLoadedDecisionReasoning = useAppSelector(selectModelHasLoadedDecisionReasoning)
  const subscriptionOauth = useAppSelector(selectSubscriptionOauth)
  const subscriptionPending = useAppSelector(selectSubscriptionPending)
  const subscriptionPasteback = useAppSelector(selectSubscriptionPasteback)
  // Local state for the textbox value while the user types the pasted code.
  // Keyed by provider so multiple Connect attempts don't bleed values.
  const [pastebackInput, setPastebackInput] = useState<Record<string, string>>({})
  // When subscription is connected, the API-key block collapses under a
  // subtle "Use API key instead" toggle so it's clear only one method is
  // needed. This tracks per-provider user intent to expand it manually
  // (a persisted preference).
  const [authViewByProvider, setAuthViewByProvider] = usePersistedState(UI_STATE.settings.modelAuthView)
  const isLoading = !hasLoadedProviders
  const isLoadingSlowMode = !hasLoadedSlowMode

  const hasLoadedSettings = useAppSelector(selectModelHasLoadedSettings)

  // Provider and model fields are drafts over the saved settings: choosing a
  // provider doesn't touch shared state before Save, another tab's save
  // doesn't wipe this form, and a change made elsewhere is flagged.
  const providerDraft = useServerDraft(savedProvider)
  const llmModelDraft = useServerDraft(currentLlmModel)
  const vlmModelDraft = useServerDraft(currentVlmModel)
  const provider = providerDraft.value
  const llmModel = llmModelDraft.value
  const vlmModel = vlmModelDraft.value
  const { set: setProvider, reset: settleProvider } = providerDraft
  const { set: setLlmModel, reset: settleLlmModel } = llmModelDraft
  const { set: setVlmModel, reset: settleVlmModel } = vlmModelDraft
  // Which save this tab has in flight. model_settings_update replies to other
  // tabs' saves only update the slice, never this form.
  const savingSectionRef = useRef<'llm' | 'image' | 'video' | null>(null)

  // Form state (transient — local).
  const [newApiKey, setNewApiKey] = useState('')
  const [newBaseUrl, setNewBaseUrl] = useState('')

  // Bedrock-specific form state — AWS credentials don't fit the api_key shape
  // (multiple fields). All four are blank until the user fills them in;
  // unchanged values fall through to whatever is already in settings.json.
  const [newAwsAccessKeyId, setNewAwsAccessKeyId] = useState('')
  const [newAwsSecretAccessKey, setNewAwsSecretAccessKey] = useState('')
  const [newAwsSessionToken, setNewAwsSessionToken] = useState('')
  const [newAwsRegion, setNewAwsRegion] = useState('')

  // Image generation form state (transient — local).
  const [newImageGenProvider, setNewImageGenProvider] = useState('')
  const [newImageGenModel, setNewImageGenModel] = useState('')
  const [newImageGenApiKey, setNewImageGenApiKey] = useState('')
  const [imageGenHasChanges, setImageGenHasChanges] = useState(false)
  const [isImageGenSaving, setIsImageGenSaving] = useState(false)

  // Video generation form state (transient — local).
  const [newVideoGenProvider, setNewVideoGenProvider] = useState('')
  const [newVideoGenModel, setNewVideoGenModel] = useState('')
  const [newVideoGenApiKey, setNewVideoGenApiKey] = useState('')
  const [videoGenHasChanges, setVideoGenHasChanges] = useState(false)
  const [isVideoGenSaving, setIsVideoGenSaving] = useState(false)

  // UI state (transient — local).
  const [isSaving, setIsSaving] = useState(false)
  const [isTesting, setIsTesting] = useState(false)
  const [hasChanges, setHasChanges] = useState(false)
  const [testResult, setTestResult] = useState<TestResult | null>(null)
  const [testBeforeSave, setTestBeforeSave] = useState(false)
  // Provider whose saved API key this tab is removing (spinner + result toast).
  const [removingKeyFor, setRemovingKeyFor] = useState<string | null>(null)
  const { modalProps: confirmModalProps, confirm } = useConfirmModal()

  // Ollama list loading flag (transient). Models + availability are slice-backed.
  const [ollamaModelsLoading, setOllamaModelsLoading] = useState(false)

  // Generic /v1/models discovery (any provider with has_model_discovery:
  // the new cloud providers + LM Studio/vLLM/llama.cpp). Mirrors the Ollama
  // dropdown but wire-generic. docs/PROVIDER_SETTINGS_UX_FIX.md A2.
  const [discoveredModels, setDiscoveredModels] = useState<string[]>([])
  const [discoveredLoading, setDiscoveredLoading] = useState(false)

  // Ollama auto-install state
  const [ollamaInstallPhase, setOllamaInstallPhase] = useState<'idle' | 'installing' | 'error'>('idle')
  const [ollamaInstallLog, setOllamaInstallLog] = useState<string[]>([])
  const [ollamaInstallError, setOllamaInstallError] = useState('')

  // Ollama model download state
  const [pullPhase, setPullPhase] = useState<'idle' | 'selecting' | 'pulling'>('idle')
  const [suggestedModels, setSuggestedModels] = useState<SuggestedModel[]>([])
  const [selectedPullModel, setSelectedPullModel] = useState('')
  const [modelSearch, setModelSearch] = useState('')
  const [pullBytes, setPullBytes] = useState<{ completed: number; total: number; percent: number } | null>(null)
  const [pullStatus, setPullStatus] = useState('')

  // OpenRouter catalog — fetched once on first OpenRouter selection,
  // shared between the LLM and VLM pickers below.
  const orCatalog = useOpenRouterCatalog(
    send,
    onMessage,
    isConnected,
    provider === 'openrouter',
    newBaseUrl || baseUrls['openrouter'] || undefined,
  )

  const fmtBytes = (n: number) => {
    if (n >= 1_073_741_824) return `${(n / 1_073_741_824).toFixed(1)} GB`
    if (n >= 1_048_576) return `${(n / 1_048_576).toFixed(0)} MB`
    return `${(n / 1024).toFixed(0)} KB`
  }

  // Side-effect message handlers (toasts, loading flag flips, follow-up
  // sends). Slice-owned state is updated by modelSettingsSlice via the
  // registry — those duplicate paths are removed here.
  useEffect(() => {
    if (!isConnected) return

    const cleanups = [
      onMessage('model_settings_update', (data: unknown) => {
        // Every tab receives every save; only the tab that saved resets its form.
        const section = savingSectionRef.current
        if (!section) return
        savingSectionRef.current = null
        const d = data as { success: boolean; error?: string }
        setIsSaving(false)
        setIsImageGenSaving(false)
        setIsVideoGenSaving(false)
        if (d.success) {
          if (section === 'llm') {
            setNewApiKey('')
            setNewBaseUrl('')
            setNewAwsAccessKeyId('')
            setNewAwsSecretAccessKey('')
            setNewAwsSessionToken('')
            setNewAwsRegion('')
            setHasChanges(false)
            settleProvider()
            settleLlmModel()
            settleVlmModel()
          } else if (section === 'image') {
            setNewImageGenProvider('')
            setNewImageGenModel('')
            setNewImageGenApiKey('')
            setImageGenHasChanges(false)
          } else {
            setNewVideoGenProvider('')
            setNewVideoGenModel('')
            setNewVideoGenApiKey('')
            setVideoGenHasChanges(false)
          }
          showToast('success', t('settings:model.toast.saved'))
        } else {
          showToast('error', d.error || t('settings:model.toast.saveFailed'))
        }
      }),
      onMessage('model_connection_test', (data: unknown) => {
        const d = data as { success: boolean; message: string; error?: string; models?: string[] }
        setIsTesting(false)
        setTestResult({
          success: d.success,
          message: d.message,
          error: d.error,
          models: d.models,
        })

        if (testBeforeSave && d.success) {
          setTestBeforeSave(false)
          setIsSaving(true)
          savingSectionRef.current = 'llm'
          const awsCreds = buildAwsCredentialsPayload()
          send('model_settings_update', {
            llmProvider: provider,
            vlmProvider: provider,
            llmModel: llmModel || undefined,
            vlmModel: vlmModel || undefined,
            apiKey: newApiKey || undefined,
            providerForKey: newApiKey ? provider : undefined,
            baseUrl: newBaseUrl || undefined,
            providerForUrl: newBaseUrl ? provider : undefined,
            awsCredentials: awsCreds,
          })
        } else if (testBeforeSave && !d.success) {
          setTestBeforeSave(false)
        }
      }),
      onMessage('model_api_key_remove', (data: unknown) => {
        const d = data as { provider?: string; success: boolean; error?: string }
        // Every tab receives every removal; only the tab that asked toasts.
        if (!d.provider || d.provider !== removingKeyFor) return
        setRemovingKeyFor(null)
        if (d.success) {
          showToast('success', t('settings:model.toast.apiKeyRemoved'))
        } else {
          showToast('error', d.error || t('settings:model.toast.apiKeyRemoveFailed'))
        }
      }),
      onMessage('model_subscription_connect', (data: unknown) => {
        const d = data as { provider?: string; success: boolean; message?: string; error?: string }
        if (d.provider === provider && !d.success) {
          showToast('error', d.message || d.error || t('settings:model.subscription.connectFailed'))
        }
      }),
      onMessage('model_subscription_complete', (data: unknown) => {
        // A rejected paste-back code: the field stays open for another try.
        const d = data as { provider?: string; success: boolean; message?: string; error?: string }
        if (d.provider === provider && !d.success) {
          showToast('error', d.error || d.message || t('settings:model.subscription.connectFailed'))
        }
      }),
      onMessage('model_subscription_disconnect', (data: unknown) => {
        const d = data as { provider?: string; success: boolean; message?: string; error?: string }
        if (d.provider !== provider) return
        showToast(
          d.success ? 'success' : 'error',
          d.message || d.error || t('settings:model.subscription.disconnectFailed'),
        )
      }),
      onMessage('model_subscription_setup', (data: unknown) => {
        const d = data as { provider?: string; success: boolean; message?: string; error?: string }
        if (d.provider !== provider) return
        showToast(
          d.success ? 'success' : 'error',
          d.message || d.error || t('settings:model.subscription.connectFailed'),
        )
      }),
      onMessage('ollama_models_get', (data: unknown) => {
        const d = data as { success: boolean; models: string[] }
        setOllamaModelsLoading(false)
        if (d.success && d.models && d.models.length > 0) {
          // Auto-select first available model if current selection isn't
          // installed (the draft turns dirty, enabling Save).
          setLlmModel(prev => (d.models.includes(prev) ? prev : d.models[0]))
          setVlmModel(prev => (d.models.includes(prev) ? prev : d.models[0]))
        }
      }),
      onMessage('local_llm_suggested_models', (data: unknown) => {
        const d = data as { models: SuggestedModel[] }
        setSuggestedModels(d.models || [])
        const rec = d.models?.find(m => m.recommended)
        if (rec) setSelectedPullModel(rec.name)
      }),
      onMessage('provider_models_get', (data: unknown) => {
        const d = data as { success: boolean; models?: string[]; provider?: string }
        // Responses are broadcast and can arrive after a provider switch —
        // only accept the list that belongs to the currently selected provider.
        if (d.provider && d.provider !== provider) return
        setDiscoveredLoading(false)
        // Offered in the model fields' dropdown; the chosen model is left
        // alone (any id can be typed, and a provider's list may omit one).
        setDiscoveredModels(d.success && d.models ? d.models : [])
      }),
      onMessage('local_llm_pull_progress', (data: unknown) => {
        const d = data as { message: string; total: number; completed: number; percent: number }
        setPullStatus(d.message || '')
        if (d.total > 0) setPullBytes({ completed: d.completed, total: d.total, percent: d.percent })
      }),
      onMessage('local_llm_pull_model', (data: unknown) => {
        const d = data as { success: boolean; model?: string; error?: string }
        if (d.success) {
          setPullPhase('idle')
          setPullBytes(null)
          setPullStatus('')
          const pulledModel = d.model || selectedPullModel
          // Refresh model list in UI
          setOllamaModelsLoading(true)
          send('ollama_models_get', { baseUrl: newBaseUrl || baseUrls['remote'] || undefined })
          // Auto-switch to remote provider with the pulled model and save immediately
          // so chat/tasks start using the local model without requiring manual save
          setProvider('remote')
          setLlmModel(pulledModel)
          setIsSaving(true)
          savingSectionRef.current = 'llm'
          send('model_settings_update', {
            llmProvider: 'remote',
            vlmProvider: 'remote',
            llmModel: pulledModel,
            vlmModel: pulledModel,
            ...(newBaseUrl ? { baseUrl: newBaseUrl, providerForUrl: 'remote' } : {}),
          })
          showToast('success', t('settings:model.toast.modelDownloaded', { model: pulledModel }))
        } else {
          setPullPhase('idle')
          showToast('error', d.error || t('settings:model.toast.modelDownloadFailed'))
        }
      }),
      onMessage('slow_mode_set', (data: unknown) => {
        const d = data as { success: boolean; enabled: boolean; error?: string }
        if (d.success) {
          showToast('success', d.enabled ? t('settings:model.toast.slowModeEnabled') : t('settings:model.toast.slowModeDisabled'))
        } else {
          showToast('error', d.error || t('settings:model.toast.slowModeFailed'))
        }
      }),
      onMessage('decision_reasoning_set', (data: unknown) => {
        const d = data as { success: boolean; enabled: boolean; error?: string }
        if (d.success) {
          showToast('success', d.enabled ? t('settings:model.toast.decisionReasoningEnabled') : t('settings:model.toast.decisionReasoningDisabled'))
        } else {
          showToast('error', d.error || t('settings:model.toast.decisionReasoningFailed'))
        }
      }),
      onMessage('local_llm_install_progress', (data: unknown) => {
        const d = data as { message: string }
        if (d.message) setOllamaInstallLog(prev => [...prev, d.message])
      }),
      onMessage('local_llm_install', (data: unknown) => {
        const d = data as { success: boolean; error?: string }
        if (d.success) {
          setOllamaInstallPhase('idle')
          setOllamaInstallLog([])
          // Re-check if Ollama is now reachable
          setOllamaModelsLoading(true)
          send('ollama_models_get', { baseUrl: newBaseUrl || baseUrls['remote'] || undefined })
        } else {
          setOllamaInstallPhase('error')
          setOllamaInstallError(d.error || t('settings:model.toast.installFailed'))
        }
      }),
    ]

    return () => cleanups.forEach(cleanup => cleanup())
  }, [isConnected, onMessage, send, dispatch, testBeforeSave, provider, newApiKey, newBaseUrl, baseUrls, selectedPullModel, showToast, newAwsAccessKeyId, newAwsSecretAccessKey, newAwsSessionToken, newAwsRegion, llmModel, vlmModel, setProvider, setLlmModel, setVlmModel, settleProvider, settleLlmModel, settleVlmModel, removingKeyFor])

  // Cached in the slice. Providers only change with a backend update; settings
  // and slow mode are refetched whenever they change (a save in any tab, a
  // subscription sign-in) and after every reconnect, so a tab that outlived
  // a backend restart still shows what's actually saved.
  useResource(RESOURCES.modelProviders)
  useResource(RESOURCES.modelSettings)
  useResource(RESOURCES.slowMode)
  useResource(RESOURCES.decisionReasoning)

  // Fetch Ollama models whenever the active provider is 'remote'
  useEffect(() => {
    if (!isConnected || provider !== 'remote') return
    setOllamaModelsLoading(true)
    send('ollama_models_get', { baseUrl: baseUrls['remote'] || undefined })
  }, [provider, isConnected, send, baseUrls])

  const currentProvider = providers.find(p => p.id === provider)
  const testRequiresKey = !!currentProvider?.requires_api_key &&
    !apiKeys[provider]?.has_key && !newApiKey.trim() &&
    !subscriptionOauth[provider]?.connected

  // Live model list: fetch whenever the active provider advertises
  // has_model_discovery (cloud providers with a models endpoint, and the
  // local servers, which list what they have loaded). Ollama keeps its own
  // native path above. Fetched again once a key is saved, since the list
  // needs one.
  const hasSavedKey = !!apiKeys[provider]?.has_key
  useEffect(() => {
    setDiscoveredModels([])
    if (
      !isConnected ||
      !currentProvider?.has_model_discovery ||
      provider === 'remote'
    ) return
    setDiscoveredLoading(true)
    send('provider_models_get', {
      provider,
      baseUrl: newBaseUrl || baseUrls[provider] || undefined,
      apiKey: newApiKey || undefined,
    })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [provider, isConnected, currentProvider?.has_model_discovery, baseUrls, hasSavedKey, send])

  // The model fields' dropdown. Every field stays free text, so an id
  // missing here (a model newer than this version) can still be typed.
  //  - Ollama: the models installed on the server.
  //  - Subscription sign-in: the models the plan runs (the factory runs any
  //    other id as the plan's default), whatever the live list says.
  //  - Otherwise the hand-picked suggestions this version ships. When the
  //    provider's live list arrives it is the authority: suggestions it
  //    lists first, in their order, then its other models newest first;
  //    suggestions it no longer lists drop out.
  const subscriptionModels = subscriptionOauth[provider]?.connected
    ? currentProvider?.subscription_models ?? []
    : []
  const suggestionsFor = (curated: string[] = []): string[] => {
    if (provider === 'remote') return ollamaModels
    if (subscriptionModels.length > 0) return subscriptionModels
    if (discoveredModels.length === 0) return curated
    const live = new Set(discoveredModels)
    const known = curated.filter(m => live.has(m))
    const knownSet = new Set(known)
    return [...known, ...discoveredModels.filter(m => !knownSet.has(m))]
  }
  const llmOptions = suggestionsFor(currentProvider?.suggested_models?.llm)
  const modelsLoading = provider === 'remote' ? ollamaModelsLoading : discoveredLoading

  // Before the saved settings arrive, fall back to registry defaults for the
  // initial render. After that, provider changes set the model drafts
  // explicitly in handleProviderChange.
  useEffect(() => {
    if (hasLoadedSettings) return
    const selectedProvider = providers.find(p => p.id === provider)
    if (selectedProvider && !llmModel) {
      dispatch(setCurrentLlmModel(selectedProvider.llm_model || ''))
    }
    if (selectedProvider && !vlmModel) {
      dispatch(setCurrentVlmModel(selectedProvider.vlm_model || ''))
    }
  }, [hasLoadedSettings, provider, providers, llmModel, vlmModel, dispatch])

  const handleProviderChange = (newProvider: string) => {
    setProvider(newProvider)
    setNewApiKey('')
    setNewBaseUrl('')
    setNewAwsAccessKeyId('')
    setNewAwsSecretAccessKey('')
    setNewAwsSessionToken('')
    setNewAwsRegion('')
    setHasChanges(true)
    // Reset Ollama install state when switching providers
    setOllamaInstallPhase('idle')
    setOllamaInstallLog([])
    setOllamaInstallError('')
    // Show the new provider's registry default models right away. These are
    // drafts: nothing shared changes until Save.
    const selectedProvider = providers.find(p => p.id === newProvider)
    setLlmModel(selectedProvider?.llm_model || '')
    setVlmModel(selectedProvider?.vlm_model || '')
  }

  // Bedrock helper: pack the form's AWS credential fields into the shape the
  // backend's update/test endpoints expect. Returns undefined when none of the
  // bedrock fields have been touched, so the existing flow's "credentials
  // changing" detection still works for the non-bedrock branches.
  const buildAwsCredentialsPayload = () => {
    if (provider !== 'bedrock') return undefined
    const hasAny =
      newAwsAccessKeyId.length > 0 ||
      newAwsSecretAccessKey.length > 0 ||
      newAwsSessionToken.length > 0 ||
      newAwsRegion.length > 0
    if (!hasAny) return undefined
    const payload: Record<string, string> = {}
    if (newAwsAccessKeyId) payload.access_key_id = newAwsAccessKeyId
    if (newAwsSecretAccessKey) payload.secret_access_key = newAwsSecretAccessKey
    if (newAwsSessionToken) payload.session_token = newAwsSessionToken
    if (newAwsRegion) payload.region = newAwsRegion
    return payload
  }

  const handleTestConnection = () => {
    setIsTesting(true)
    // Send the user's actual model so the test exercises it; otherwise a
    // typo passes the test (auth-only) and only fails at first real call.
    send('model_connection_test', {
      provider,
      apiKey: newApiKey || undefined,
      baseUrl: newBaseUrl || baseUrls[provider],
      model: llmModel || undefined,
      awsCredentials: buildAwsCredentialsPayload(),
    })
  }

  const handleSave = () => {
    const isChangingApiKey = newApiKey.length > 0
    const isChangingBaseUrl = newBaseUrl.length > 0
    const awsCreds = buildAwsCredentialsPayload()
    const isChangingAws = awsCreds !== undefined

    if (isChangingApiKey || isChangingBaseUrl || isChangingAws) {
      setTestBeforeSave(true)
      setIsTesting(true)
      send('model_connection_test', {
        provider,
        apiKey: newApiKey || undefined,
        baseUrl: newBaseUrl || baseUrls[provider],
        model: llmModel || undefined,
        awsCredentials: awsCreds,
      })
    } else {
      setIsSaving(true)
      savingSectionRef.current = 'llm'
      send('model_settings_update', {
        llmProvider: provider,
        vlmProvider: provider,
        llmModel: llmModel || undefined,
        vlmModel: vlmModel || undefined,
      })
    }
  }

  const handleImageGenSave = () => {
    setIsImageGenSaving(true)
    savingSectionRef.current = 'image'
    const effectiveProvider = newImageGenProvider || imageGenProvider
    send('model_settings_update', {
      imageGenProvider: effectiveProvider,
      imageGenModel: newImageGenModel || currentImageGenModel || undefined,
      ...(newImageGenApiKey ? {
        apiKey: newImageGenApiKey,
        providerForKey: effectiveProvider,
      } : {}),
    })
  }

  const handleVideoGenSave = () => {
    setIsVideoGenSaving(true)
    savingSectionRef.current = 'video'
    const effectiveProvider = newVideoGenProvider || videoGenProvider
    send('model_settings_update', {
      videoGenProvider: effectiveProvider,
      videoGenModel: newVideoGenModel || currentVideoGenModel || undefined,
      ...(newVideoGenApiKey ? {
        apiKey: newVideoGenApiKey,
        providerForKey: effectiveProvider,
      } : {}),
    })
  }

  // The model factory prefers a subscription sign-in over the stored API key
  // whenever one exists. A Claude sign-in that fails its auth check still
  // owns routing (`configured`) until it is disconnected.
  const subscriptionOwnsAuth = (providerId: string) => {
    const status = subscriptionOauth[providerId]
    return !!(status?.connected || status?.configured)
  }

  // Saved key's Remove button. The active model's only credential can't be
  // removed (the backend refuses it too): the agent would be left without a model.
  const renderRemoveKey = (keyProvider: string) => {
    const locked = keyProvider === savedProvider && !subscriptionOwnsAuth(keyProvider)
    const providerName = providers.find(p => p.id === keyProvider)?.name || keyProvider
    return (
      <Button
        variant="secondary"
        disabled={locked || removingKeyFor !== null}
        title={locked ? t('settings:model.apiKey.removeLocked') : undefined}
        icon={removingKeyFor === keyProvider ? <Loader2 size={14} className={styles.spinning} /> : undefined}
        onClick={() => confirm(
          {
            title: t('settings:model.apiKey.removeTitle'),
            message: t('settings:model.apiKey.removeConfirm', { provider: providerName }),
            confirmText: t('common:actions.remove'),
            variant: 'danger',
          },
          () => {
            setRemovingKeyFor(keyProvider)
            send('model_api_key_remove', { provider: keyProvider })
          },
        )}
      >
        {t('common:actions.remove')}
      </Button>
    )
  }

  // An API key field: a saved key shows masked as the placeholder (typing
  // replaces it), with its Remove button beside the field.
  const renderKeyField = (keyProvider: string, value: string, onChange: (value: string) => void) => {
    const stored = apiKeys[keyProvider]?.has_key
    return (
      <>
        <SettingsInput
          type="password"
          value={value}
          onChange={(e) => onChange(e.target.value)}
          placeholder={stored ? apiKeys[keyProvider].masked_key : t('settings:model.apiKey.enterPlaceholder')}
          aria-label={t('settings:model.apiKey.label')}
          autoComplete="off"
        />
        {stored && renderRemoveKey(keyProvider)}
      </>
    )
  }

  const handleDownloadModelClick = () => {
    setPullPhase('selecting')
    setPullBytes(null)
    setPullStatus('')
    setModelSearch('')
    if (suggestedModels.length === 0) {
      send('local_llm_suggested_models')
    }
  }

  const handleStartPull = () => {
    if (!selectedPullModel) return
    setPullPhase('pulling')
    send('local_llm_pull_model', { model: selectedPullModel, baseUrl: newBaseUrl || baseUrls['remote'] || undefined })
  }

  const spinner = <Loader2 size={14} className={styles.spinning} />

  // ── Ollama (provider 'remote'): install it, then download models ───────
  const ollamaParts = provider === 'remote' && currentProvider && (
    <>
      {!ollamaModelsLoading && ollamaAvailable === false && ollamaInstallPhase === 'idle' && (
        <SettingsRow label={t('settings:model.ollama.notDetected')} warning={t('settings:model.ollama.notDetectedDesc')}>
          <Button
            variant="secondary"
            onClick={() => {
              setOllamaModelsLoading(true)
              dispatch(setOllamaModels({ models: [], available: false }))
              send('ollama_models_get', { baseUrl: newBaseUrl || baseUrls['remote'] || undefined })
            }}
          >
            {t('common:actions.retry')}
          </Button>
          <Button
            variant="primary"
            icon={<Download size={14} />}
            onClick={() => {
              setOllamaInstallPhase('installing')
              setOllamaInstallLog([])
              send('local_llm_install')
            }}
          >
            {t('settings:model.ollama.install')}
          </Button>
        </SettingsRow>
      )}

      {!ollamaModelsLoading && ollamaAvailable === false && ollamaInstallPhase === 'installing' && (() => {
        const pct = getOllamaInstallPercent(ollamaInstallLog)
        return (
          <>
            <SettingsRow label={t('settings:model.ollama.installing')}>
              <span className={`${layout.meta} ${modelStyles.loading}`}>{spinner}{pct}%</span>
            </SettingsRow>
            <SettingsBlock>
              <div className={modelStyles.progress}>
                <div className={modelStyles.progressFill} style={{ width: `${pct}%` }} />
              </div>
              <div className={layout.log}>
                {ollamaInstallLog.length === 0 ? t('settings:model.ollama.starting') : ollamaInstallLog.join('\n')}
              </div>
            </SettingsBlock>
          </>
        )
      })()}

      {!ollamaModelsLoading && ollamaAvailable === false && ollamaInstallPhase === 'error' && (
        <SettingsRow label={t('settings:model.ollama.installFailed')} warning={ollamaInstallError}>
          <Button
            variant="secondary"
            onClick={() => {
              setOllamaInstallPhase('idle')
              setOllamaInstallError('')
            }}
          >
            {t('settings:model.ollama.back')}
          </Button>
        </SettingsRow>
      )}

      {/* Model download: only while Ollama is running */}
      {ollamaAvailable === true && pullPhase === 'idle' && (
        <SettingsRow label={t('settings:model.ollama.downloadLabel')}>
          <Button variant="secondary" icon={<Download size={14} />} onClick={handleDownloadModelClick}>
            {t('common:actions.download')}
          </Button>
        </SettingsRow>
      )}

      {pullPhase === 'selecting' && (
        <>
          <SettingsRow label={t('settings:model.ollama.selectModel')}>
            <Button variant="secondary" onClick={() => setPullPhase('idle')}>
              {t('common:actions.cancel')}
            </Button>
            <Button variant="primary" icon={<Download size={14} />} onClick={handleStartPull} disabled={!selectedPullModel}>
              {t('settings:model.ollama.download')}
            </Button>
          </SettingsRow>
          <SettingsBlock>
            <SettingsInput
              wide
              type="text"
              placeholder={t('settings:model.ollama.searchModels')}
              value={modelSearch}
              onChange={e => setModelSearch(e.target.value)}
              aria-label={t('settings:model.ollama.searchModels')}
            />
            <div className={modelStyles.list}>
              {suggestedModels
                .filter(m =>
                  m.name.toLowerCase().includes(modelSearch.toLowerCase()) ||
                  m.label.toLowerCase().includes(modelSearch.toLowerCase())
                )
                .map(m => (
                  <label
                    key={m.name}
                    className={`${modelStyles.pullItem} ${selectedPullModel === m.name ? modelStyles.pullItemSelected : ''}`}
                  >
                    <input
                      type="radio"
                      checked={selectedPullModel === m.name}
                      onChange={() => setSelectedPullModel(m.name)}
                    />
                    <span className={modelStyles.pullName}>{m.label}</span>
                    <span className={modelStyles.pullSize}>{m.size}</span>
                    {m.recommended && <Badge variant="primary">{t('settings:model.ollama.recommended')}</Badge>}
                  </label>
                ))}
            </div>
          </SettingsBlock>
        </>
      )}

      {pullPhase === 'pulling' && (
        <>
          <SettingsRow label={t('settings:model.ollama.downloading', { model: selectedPullModel })}>
            <span className={`${layout.meta} ${modelStyles.loading}`}>
              {spinner}{pullBytes && pullBytes.total > 0 ? `${pullBytes.percent}%` : null}
            </span>
          </SettingsRow>
          <SettingsBlock>
            <div className={modelStyles.progress}>
              <div
                className={modelStyles.progressFill}
                style={{ width: `${pullBytes && pullBytes.total > 0 ? pullBytes.percent : 0}%` }}
              />
            </div>
            <div className={modelStyles.progressInfo}>
              <span>{pullStatus || t('settings:model.ollama.startingShort')}</span>
              {pullBytes && pullBytes.total > 0 && (
                <span>{fmtBytes(pullBytes.completed)} / {fmtBytes(pullBytes.total)}</span>
              )}
            </div>
          </SettingsBlock>
        </>
      )}
    </>
  )

  // ── Connection: subscription sign-in, API key, AWS, server URL ─────────
  // Either a subscription or an API key authorizes the provider; with
  // both saved, the subscription is used and the key row says so.
  const supportsSub = !!currentProvider?.supports_subscription_oauth
  const subStatus = subscriptionOauth[provider]
  const isSubConnected = !!subStatus?.connected
  const isSubPending = !!subscriptionPending[provider]
  const pb = subscriptionPasteback[provider]
  const codeValue = pastebackInput[provider] || ''
  const hasStoredKey = !!apiKeys[provider]?.has_key
  const requiresKey = !!currentProvider?.requires_api_key
  // Providers that take either a subscription or an API key: one is
  // enough. A saved subscription is used whenever it exists (the model
  // factory prefers it); the key is used only without one.
  const offersBoth = supportsSub && requiresKey
  const authInUse: 'subscription' | 'apiKey' | null =
    supportsSub && subscriptionOwnsAuth(provider) ? 'subscription' : hasStoredKey ? 'apiKey' : null
  // A saved key the subscription overrides.
  const subscriptionInUse = authInUse === 'subscription' && hasStoredKey
  // The method shown: the user's pick, else the one in use.
  const authView = authViewByProvider[provider] ?? authInUse ?? 'subscription'

  // Acting on the subscription keeps its view open, so the sign-in button
  // stays put after a disconnect while the in-use dot moves to the key.
  const keepSubscriptionView = () => {
    if (offersBoth) setAuthViewByProvider({ ...authViewByProvider, [provider]: 'subscription' })
  }

  const disconnectSubscription = () => {
    keepSubscriptionView()
    dispatch(setSubscriptionPending({ provider, pending: true }))
    send('model_subscription_disconnect', { provider })
  }

  const subscriptionWarnings: string[] = []
  if (subStatus?.setup) {
    subscriptionWarnings.push(
      subStatus.setup.action === 'install'
        ? t('settings:model.subscription.claudeCodeMissing')
        : subStatus.setup.version
          ? t('settings:model.subscription.claudeCodeOutdated', { version: subStatus.setup.version })
          : t('settings:model.subscription.claudeCodeOutdatedUnknown'),
    )
  }
  if (!isSubConnected && subStatus?.configured) {
    subscriptionWarnings.push(t('settings:model.subscription.recoveryHint'))
  }
  if (subStatus?.error && !subStatus.setup) subscriptionWarnings.push(subStatus.error)

  // A saved sign-in that still owns routing: Disconnect it to use a key.
  const staleDisconnect = !isSubConnected && subStatus?.configured && (
    <Button variant="secondary" disabled={isSubPending} onClick={disconnectSubscription}>
      {t('common:actions.disconnect')}
    </Button>
  )

  const identity = [subStatus?.email, subStatus?.plan].filter(Boolean).join(' · ')

  const subscriptionRows = supportsSub && (
    <>
      <SettingsRow
        label={t('settings:model.subscription.label')}
        tip={provider === 'anthropic' ? t('settings:model.subscription.claudeProfileNote') : undefined}
        warning={subscriptionWarnings.length > 0 ? subscriptionWarnings : undefined}
      >
        {isSubConnected ? (
          <>
            {identity && (
              <span className={`${layout.meta} ${modelStyles.identity}`} title={identity}>{identity}</span>
            )}
            <Button
              variant="secondary"
              disabled={isSubPending}
              icon={isSubPending ? spinner : undefined}
              onClick={disconnectSubscription}
            >
              {t('common:actions.disconnect')}
            </Button>
          </>
        ) : pb?.awaiting ? (
          <>
            {staleDisconnect}
            {pb.authUrl && (
              <Button
                variant="secondary"
                icon={<ExternalLink size={14} />}
                onClick={() => window.open(pb.authUrl, '_blank', 'noreferrer')}
              >
                {t('settings:model.subscription.reopenSignIn')}
              </Button>
            )}
            <Button
              variant="secondary"
              disabled={isSubPending}
              onClick={() => {
                dispatch(clearSubscriptionPasteback(provider))
                setPastebackInput({ ...pastebackInput, [provider]: '' })
              }}
            >
              {t('common:actions.cancel')}
            </Button>
          </>
        ) : subStatus?.setup ? (
          // Claude Code is missing or too old to sign in: offer to set it
          // up instead of a sign-in that cannot open a browser.
          <>
            {staleDisconnect}
            <Button
              variant="primary"
              disabled={isSubPending}
              icon={isSubPending ? spinner : undefined}
              onClick={() => {
                dispatch(setSubscriptionPending({ provider, pending: true }))
                send('model_subscription_setup', { provider })
              }}
            >
              {subStatus.setup.action === 'install'
                ? (isSubPending
                  ? t('settings:model.subscription.installingClaudeCode')
                  : t('settings:model.subscription.installClaudeCode'))
                : (isSubPending
                  ? t('settings:model.subscription.updatingClaudeCode')
                  : t('settings:model.subscription.updateClaudeCode'))}
            </Button>
          </>
        ) : (
          <>
            {staleDisconnect}
            <Button
              variant="primary"
              disabled={isSubPending}
              icon={isSubPending ? spinner : undefined}
              onClick={() => {
                keepSubscriptionView()
                dispatch(setSubscriptionPending({ provider, pending: true }))
                // OpenAI's OAuth uses a proper loopback callback
                // (http://localhost:1455/auth/callback): the browser
                // redirects back automatically, no paste needed.
                // xAI/Grok's flow ends on a "copy this code" page in
                // most browser contexts, so it goes through the
                // paste-back flow instead.
                // Claude Code manages its own browser callback too.
                const useLoopback = provider === 'openai' || provider === 'anthropic'
                send(
                  useLoopback ? 'model_subscription_connect' : 'model_subscription_prepare',
                  { provider },
                )
                showToast(
                  'success',
                  t('settings:model.toast.openingBrowser', { provider: currentProvider?.name || provider }),
                )
              }}
            >
              {isSubPending
                ? t('settings:model.subscription.openingBrowser')
                : (currentProvider?.subscription_label || t('settings:model.subscription.signInWith', { provider: currentProvider?.name || provider }))}
            </Button>
          </>
        )}
      </SettingsRow>

      {/* Paste-back sign-in: the code shown on the provider's page */}
      {!isSubConnected && pb?.awaiting && (
        <SettingsBlock>
          <div className={modelStyles.inline}>
            <SettingsInput
              wide
              type="text"
              placeholder={t('settings:model.subscription.pastePlaceholder')}
              value={codeValue}
              onChange={(e) => setPastebackInput({ ...pastebackInput, [provider]: e.target.value })}
              disabled={isSubPending}
              aria-label={t('settings:model.subscription.pastePlaceholder')}
            />
            <Button
              variant="primary"
              disabled={isSubPending || !codeValue.trim()}
              icon={isSubPending ? spinner : undefined}
              onClick={() => {
                dispatch(setSubscriptionPending({ provider, pending: true }))
                send('model_subscription_complete', {
                  provider,
                  code: codeValue.trim(),
                  attemptId: pb.attemptId,
                })
              }}
            >
              {t('settings:model.subscription.submitCode')}
            </Button>
          </div>
        </SettingsBlock>
      )}
    </>
  )

  const apiKeyTip = [
    ...(subscriptionInUse ? [t('settings:model.notInUse')] : []),
    ...(currentProvider?.openrouter_proxy
      ? [apiKeys['openrouter']?.has_key
        ? t('settings:model.apiKey.proxyConfigured')
        : t('settings:model.apiKey.proxyFallback')]
      : []),
  ]

  const apiKeyRow = requiresKey && (
    <SettingsRow
      label={t('settings:model.apiKey.label')}
      tip={apiKeyTip.length > 0 ? apiKeyTip : undefined}
      warning={!hasStoredKey && !isSubConnected && !offersBoth ? t('settings:model.apiKey.required') : undefined}
      muted={subscriptionInUse}
    >
      {renderKeyField(provider, newApiKey, (value) => { setNewApiKey(value); setHasChanges(true) })}
    </SettingsRow>
  )

  // Subscription or API key: one choice, the one in use marked by a dot.
  const authRow = offersBoth && (
    <SettingsRow
      label={t('settings:model.auth.label')}
      tip={t('settings:model.auth.onlyOne')}
      warning={authInUse === null ? t('settings:model.auth.required') : undefined}
    >
      <SettingsSegmented
        label={t('settings:model.auth.label')}
        value={authView}
        onChange={(view) => setAuthViewByProvider({ ...authViewByProvider, [provider]: view })}
        options={[
          {
            value: 'subscription',
            label: t('settings:model.subscription.label'),
            dot: authInUse === 'subscription' ? (isSubConnected ? 'on' : 'warn') : undefined,
            dotLabel: t('settings:model.auth.inUse'),
          },
          {
            value: 'apiKey',
            label: t('settings:model.apiKey.label'),
            dot: authInUse === 'apiKey' ? 'on' : undefined,
            dotLabel: t('settings:model.auth.inUse'),
          },
        ]}
      />
    </SettingsRow>
  )

  const bedrockRows = currentProvider?.is_bedrock && (
    <>
      <SettingsRow label={t('settings:model.bedrock.accessKeyId')} tip={t('settings:model.bedrock.accessKeyIdNote')}>
        <SettingsInput
          type="text"
          value={newAwsAccessKeyId}
          onChange={(e) => { setNewAwsAccessKeyId(e.target.value); setHasChanges(true) }}
          placeholder={
            awsCredentialsStatus?.has_access_key_id
              ? awsCredentialsStatus.masked_access_key_id || t('settings:model.bedrock.accessKeyIdReplace')
              : 'AKIA...'
          }
          aria-label={t('settings:model.bedrock.accessKeyId')}
          autoComplete="off"
        />
      </SettingsRow>
      <SettingsRow label={t('settings:model.bedrock.secretAccessKey')}>
        <SettingsInput
          type="password"
          value={newAwsSecretAccessKey}
          onChange={(e) => { setNewAwsSecretAccessKey(e.target.value); setHasChanges(true) }}
          placeholder={
            awsCredentialsStatus?.has_secret_access_key
              ? t('settings:model.bedrock.secretReplace')
              : t('settings:model.bedrock.secretEnter')
          }
          aria-label={t('settings:model.bedrock.secretAccessKey')}
          autoComplete="off"
        />
      </SettingsRow>
      <SettingsRow label={t('settings:model.bedrock.sessionToken')} tip={t('settings:model.bedrock.sessionTokenPlaceholder')}>
        <SettingsInput
          type="password"
          value={newAwsSessionToken}
          onChange={(e) => { setNewAwsSessionToken(e.target.value); setHasChanges(true) }}
          aria-label={t('settings:model.bedrock.sessionToken')}
          autoComplete="off"
        />
      </SettingsRow>
      <SettingsRow label={t('settings:model.bedrock.region')} tip={t('settings:model.bedrock.regionNote')}>
        <SettingsInput
          type="text"
          value={newAwsRegion || awsCredentialsStatus?.region || baseUrls['bedrock'] || ''}
          onChange={(e) => { setNewAwsRegion(e.target.value); setHasChanges(true) }}
          placeholder="us-east-1"
          aria-label={t('settings:model.bedrock.region')}
        />
      </SettingsRow>
    </>
  )

  // Base URL: suppressed for bedrock, whose region is in the AWS rows.
  const serverUrlRow = currentProvider?.base_url_env && provider !== 'bedrock' && (
    <SettingsRow label={t('settings:model.serverUrl')}>
      <SettingsInput
        type="text"
        value={newBaseUrl || baseUrls[provider] || ''}
        onChange={(e) => { setNewBaseUrl(e.target.value); setHasChanges(true) }}
        placeholder={currentProvider?.default_base_url || t('settings:model.enterBaseUrl')}
        aria-label={t('settings:model.serverUrl')}
      />
    </SettingsRow>
  )

  // ── Image / video generation: provider, key, model, own Save ──────────
  const renderGenSection = (opts: {
    title: string
    providers: typeof providers
    effectiveProvider: string
    onProviderChange: (id: string) => void
    apiKeyValue: string
    onApiKeyChange: (value: string) => void
    modelValue: string
    onModelChange: (value: string) => void
    modelOptions: string[]
    modelPlaceholder: string
    onSave: () => void
    saving: boolean
    hasChanges: boolean
  }) => {
    const info = opts.providers.find(p => p.id === opts.effectiveProvider)
    return (
      <SettingsSection title={opts.title}>
        <SettingsRow label={t('settings:model.provider')}>
          <div className={modelStyles.picker}>
            <ProviderSelect
              value={opts.effectiveProvider}
              options={opts.providers}
              ariaLabel={t('settings:model.provider')}
              onChange={opts.onProviderChange}
            />
          </div>
        </SettingsRow>
        {info?.requires_api_key && (
          <SettingsRow
            label={t('settings:model.apiKey.label')}
            warning={!apiKeys[opts.effectiveProvider]?.has_key ? t('settings:model.apiKey.required') : undefined}
          >
            {renderKeyField(opts.effectiveProvider, opts.apiKeyValue, opts.onApiKeyChange)}
          </SettingsRow>
        )}
        <SettingsRow label={t('settings:model.modelLabel')}>
          <div className={modelStyles.picker}>
            <ModelCombobox
              value={opts.modelValue}
              onChange={opts.onModelChange}
              options={opts.modelOptions}
              ariaLabel={t('settings:model.modelLabel')}
              placeholder={opts.modelPlaceholder}
            />
          </div>
        </SettingsRow>
        <SettingsFooter>
          <Button
            variant="primary"
            onClick={opts.onSave}
            disabled={opts.saving || !opts.hasChanges}
            icon={opts.saving ? spinner : undefined}
          >
            {opts.saving ? t('common:status.saving') : t('common:actions.save')}
          </Button>
        </SettingsFooter>
      </SettingsSection>
    )
  }

  const imageGenProviders = providers.filter(p => p.has_image_gen)
  const effectiveImgProvider = newImageGenProvider || imageGenProvider
  const imgProviderInfo = imageGenProviders.find(p => p.id === effectiveImgProvider)
  const videoGenProviders = providers.filter(p => p.has_video_gen)
  const effectiveVidProvider = newVideoGenProvider || videoGenProvider
  const vidProviderInfo = videoGenProviders.find(p => p.id === effectiveVidProvider)

  // Ollama filters its installed list to vision-tagged names; other
  // providers expose opaque ids, so they get their vision suggestions
  // plus the live list.
  const visionKeywords = ['llava', 'vision', 'moondream', 'bakllava', 'vl']
  const vlmOptions = provider === 'remote'
    ? (() => {
        const vm = ollamaModels.filter(m =>
          visionKeywords.some(kw => m.toLowerCase().includes(kw)))
        return vm.length > 0 ? vm : ollamaModels
      })()
    : suggestionsFor(currentProvider?.suggested_models?.vlm)

  return (
    <SettingsPanel title={t('settings:nav.model')}>
      {isLoading ? (
        <SettingsSection title={t('settings:model.sections.agent')}>
          <SettingsEmpty>
            <span className={modelStyles.loading}>{spinner}{t('common:status.loading')}</span>
          </SettingsEmpty>
        </SettingsSection>
      ) : (
        <>
          {/* The provider, then everything that belongs to it: its sign-in or
              key, its endpoint, and its models. */}
          <SettingsSection title={t('settings:model.sections.agent')}>
            <SettingsRow label={t('settings:model.provider')}>
              <div className={modelStyles.picker}>
                <ProviderSelect
                  value={provider}
                  options={providers}
                  onChange={handleProviderChange}
                  ariaLabel={t('settings:model.provider')}
                />
              </div>
            </SettingsRow>
            {authRow}
            {(!offersBoth || authView === 'subscription') && subscriptionRows}
            {(!offersBoth || authView === 'apiKey') && apiKeyRow}
            {/* OpenRouter credits (catalog providers only) */}
            {currentProvider?.supports_catalog && (
              <OpenRouterCreditsBanner
                send={send}
                onMessage={onMessage}
                isConnected={isConnected}
                hasApiKey={!!apiKeys[provider]?.has_key}
              />
            )}
            {bedrockRows}
            {serverUrlRow}
            {currentProvider && !currentProvider.supports_catalog && (
              <SettingsRow label={t('settings:model.llmModel')}>
                <div className={modelStyles.picker}>
                  <ModelCombobox
                    value={llmModel}
                    onChange={setLlmModel}
                    options={llmOptions}
                    loading={modelsLoading}
                    ariaLabel={t('settings:model.llmModel')}
                    placeholder={currentLlmModel || t('settings:model.enterLlmModel')}
                  />
                </div>
              </SettingsRow>
            )}
            {currentProvider?.has_vlm && !currentProvider.supports_catalog && (
              <SettingsRow label={t('settings:model.vlmModel')}>
                <div className={modelStyles.picker}>
                  <ModelCombobox
                    value={vlmModel}
                    onChange={setVlmModel}
                    options={vlmOptions}
                    loading={modelsLoading}
                    ariaLabel={t('settings:model.vlmModel')}
                    placeholder={currentVlmModel || t('settings:model.enterVlmModel')}
                  />
                </div>
              </SettingsRow>
            )}
            {ollamaParts}
            {currentProvider?.supports_catalog && (
              <>
                <OpenRouterModelPicker
                  models={orCatalog.models}
                  loading={orCatalog.loading}
                  error={orCatalog.error}
                  onRefresh={orCatalog.refresh}
                  label={t('settings:model.llmModel')}
                  stateKey="llm"
                  value={llmModel}
                  onChange={(v) => setLlmModel(v)}
                />
                {currentProvider.has_vlm && (
                  <OpenRouterModelPicker
                    models={orCatalog.models}
                    loading={orCatalog.loading}
                    error={orCatalog.error}
                    onRefresh={orCatalog.refresh}
                    label={t('settings:model.vlmModel')}
                    stateKey="vlm"
                    requireVision
                    value={vlmModel}
                    onChange={(v) => setVlmModel(v)}
                  />
                )}
              </>
            )}
            <SettingsFooter>
              {(providerDraft.remoteChanged || llmModelDraft.remoteChanged || vlmModelDraft.remoteChanged) && (
                <RemoteChangeHint
                  onLoadLatest={() => {
                    providerDraft.acceptRemote()
                    llmModelDraft.acceptRemote()
                    vlmModelDraft.acceptRemote()
                  }}
                />
              )}
              <Button
                variant="secondary"
                onClick={handleTestConnection}
                disabled={isTesting || testRequiresKey}
                title={testRequiresKey ? t('settings:model.actions.testRequiresKey') : ''}
                icon={isTesting ? spinner : undefined}
              >
                {isTesting ? t('settings:model.actions.testing') : t('settings:model.actions.testConnection')}
              </Button>
              <Button
                variant="primary"
                onClick={handleSave}
                disabled={
                  isSaving ||
                  isTesting ||
                  !(hasChanges || providerDraft.isDirty || llmModelDraft.isDirty || vlmModelDraft.isDirty)
                }
                icon={isSaving || (isTesting && testBeforeSave) ? spinner : undefined}
              >
                {isSaving
                  ? t('common:status.saving')
                  : isTesting && testBeforeSave
                    ? t('settings:model.actions.testingConnection')
                    : t('common:actions.save')}
              </Button>
            </SettingsFooter>
          </SettingsSection>

          {renderGenSection({
            title: t('settings:model.imageGen.title'),
            providers: imageGenProviders,
            effectiveProvider: effectiveImgProvider,
            onProviderChange: (id) => {
              const sel = imageGenProviders.find(p => p.id === id)
              setNewImageGenProvider(id)
              setNewImageGenModel(sel?.image_gen_model || '')
              setNewImageGenApiKey('')
              setImageGenHasChanges(true)
            },
            apiKeyValue: newImageGenApiKey,
            onApiKeyChange: (value) => { setNewImageGenApiKey(value); setImageGenHasChanges(true) },
            modelValue: newImageGenModel || currentImageGenModel || '',
            onModelChange: (v) => { setNewImageGenModel(v); setImageGenHasChanges(true) },
            modelOptions: imgProviderInfo?.suggested_models?.image_gen ?? [],
            modelPlaceholder: imgProviderInfo?.image_gen_model || t('settings:model.imageGen.defaultModel'),
            onSave: handleImageGenSave,
            saving: isImageGenSaving,
            hasChanges: imageGenHasChanges,
          })}

          {renderGenSection({
            title: t('settings:model.videoGen.title'),
            providers: videoGenProviders,
            effectiveProvider: effectiveVidProvider,
            onProviderChange: (id) => {
              const sel = videoGenProviders.find(p => p.id === id)
              setNewVideoGenProvider(id)
              setNewVideoGenModel(sel?.video_gen_model || '')
              setNewVideoGenApiKey('')
              setVideoGenHasChanges(true)
            },
            apiKeyValue: newVideoGenApiKey,
            onApiKeyChange: (value) => { setNewVideoGenApiKey(value); setVideoGenHasChanges(true) },
            modelValue: newVideoGenModel || currentVideoGenModel || '',
            onModelChange: (v) => { setNewVideoGenModel(v); setVideoGenHasChanges(true) },
            modelOptions: vidProviderInfo?.suggested_models?.video_gen ?? [],
            modelPlaceholder: vidProviderInfo?.video_gen_model || t('settings:model.imageGen.defaultModel'),
            onSave: handleVideoGenSave,
            saving: isVideoGenSaving,
            hasChanges: videoGenHasChanges,
          })}

          <SettingsSection title={t('settings:model.sections.behavior')}>
            {/* Step Reasoning: the setting of the provider chosen above */}
            <SettingsRow label={t('settings:model.decisionReasoning.label')} tip={t('settings:model.decisionReasoning.desc')}>
              <SettingsToggle
                checked={decisionReasoning[provider] ?? false}
                onChange={(enabled) => {
                  dispatch(setDecisionReasoningFor({ provider, enabled }))
                  send('decision_reasoning_set', { provider, enabled })
                }}
                disabled={!hasLoadedDecisionReasoning || !(provider in decisionReasoning)}
                label={t('settings:model.decisionReasoning.label')}
              />
            </SettingsRow>
            <SettingsRow label={t('settings:model.slowMode.label')} tip={t('settings:model.slowMode.desc')}>
              <SettingsToggle
                checked={slowModeEnabled}
                onChange={(enabled) => {
                  dispatch(setSlowModeEnabled(enabled))
                  send('slow_mode_set', { enabled })
                }}
                disabled={isLoadingSlowMode}
                label={t('settings:model.slowMode.label')}
              />
            </SettingsRow>
          </SettingsSection>
        </>
      )}

      {/* Connection Test Result Modal */}
      {testResult && (
        <div className={styles.modalOverlay} onClick={() => { setTestResult(null); setTestBeforeSave(false) }}>
          <div className={styles.testResultModal} onClick={e => e.stopPropagation()}>
            <div className={`${styles.testResultIcon} ${testResult.success ? styles.success : styles.error}`}>
              {testResult.success ? <Check size={32} /> : <X size={32} />}
            </div>
            <h3 className={styles.testResultTitle}>
              {testResult.success ? (
                testBeforeSave ? t('settings:model.testResult.successConfig') : t('settings:model.testResult.success')
              ) : (
                t('settings:model.testResult.failed')
              )}
            </h3>
            <p className={styles.testResultMessage}>
              {testResult.success ? (
                testBeforeSave ? (
                  <span style={{ textAlign: 'center', display: 'block' }}>
                    <span>{testResult.message}</span>
                    <span style={{ marginTop: 12, fontWeight: 600, color: 'var(--color-success)', display: 'block' }}>
                      &#x2713; {t('settings:model.testResult.configSaved')}
                    </span>
                  </span>
                ) : (
                  <span style={{ textAlign: 'center', display: 'block' }}>
                    <span>{testResult.message}</span>
                    {testResult.models && testResult.models.length > 0 && (
                      <span style={{ marginTop: 10, display: 'block', fontSize: '0.85em', color: 'var(--text-secondary)' }}>
                        {testResult.models.map(m => (
                          <span key={m} style={{
                            display: 'inline-block',
                            background: 'var(--bg-tertiary)',
                            borderRadius: 4,
                            padding: '2px 8px',
                            margin: '3px 3px 0 0',
                            fontFamily: 'monospace',
                          }}>{m}</span>
                        ))}
                      </span>
                    )}
                  </span>
                )
              ) : (
                <span style={{ textAlign: 'center', display: 'block' }}>
                  <span>{testResult.error || testResult.message}</span>
                  {currentProvider?.openrouter_proxy && (
                    <span style={{ marginTop: 12, display: 'block', fontSize: '0.82rem', color: 'var(--text-muted, #888)', lineHeight: 1.5 }}>
                      {t('settings:model.testResult.geoNote')}
                      {apiKeys['openrouter']?.has_key
                        ? ` ${t('settings:model.testResult.geoConfigured')}`
                        : ` ${t('settings:model.testResult.geoNotConfigured')}`}
                    </span>
                  )}
                </span>
              )}
            </p>
            <Button variant="secondary" onClick={() => { setTestResult(null); setTestBeforeSave(false) }}>
              {t('common:actions.close')}
            </Button>
          </div>
        </div>
      )}

      <ConfirmModal {...confirmModalProps} />
    </SettingsPanel>
  )
}
